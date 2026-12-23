"""Give an ONNX model's input symbolic height and width, without the `onnx` package.

YuNet (`yunet.onnx`) declares a fixed 1x3x640x640 input, but its graph is fully
convolutional and reshapes with -1, so it runs at any size that is a multiple of 32.
OpenCV's FaceDetectorYN relied on that: it fed each still at its own size. onnxruntime
checks the declared shape instead, so the declaration has to change - in memory, after
the pinned file has passed its SHA-256 check, never on disk.

An ONNX file is a protobuf `ModelProto`. This walks the wire format just far enough to
rewrite one input's shape, drop the outputs' fixed shapes and drop the graph's inferred
`value_info` (onnxruntime infers both again). Field numbers are from onnx.proto3:

    ModelProto.graph = 7
    GraphProto.input = 11, output = 12, value_info = 13
    ValueInfoProto.type = 2;  TypeProto.tensor_type = 1;  Tensor.shape = 2
    TensorShapeProto.dim = 1; Dimension.dim_value = 1, dim_param = 2
"""
from __future__ import annotations

from collections.abc import Callable, Iterator

_GRAPH = 7
_INPUT, _OUTPUT, _VALUE_INFO = 11, 12, 13
_TYPE, _TENSOR, _SHAPE, _DIM, _DIM_PARAM = 2, 1, 2, 1, 2


class OnnxFormatError(ValueError):
    pass


def _varint(buf: bytes, index: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        if index >= len(buf):
            raise OnnxFormatError("truncated varint")
        byte = buf[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, index
        shift += 7
        if shift > 63:
            raise OnnxFormatError("varint too long")


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _fields(buf: bytes) -> Iterator[tuple[int, int, bytes | None, bytes]]:
    """(field number, wire type, payload if length-delimited, raw bytes) for each field."""
    index = 0
    while index < len(buf):
        start = index
        key, index = _varint(buf, index)
        number, wire = key >> 3, key & 7
        payload = None
        if wire == 0:
            _, index = _varint(buf, index)
        elif wire == 1:
            index += 8
        elif wire == 5:
            index += 4
        elif wire == 2:
            length, body = _varint(buf, index)
            index = body + length
            payload = buf[body:index]
        else:
            raise OnnxFormatError(f"unsupported wire type {wire}")
        if index > len(buf):
            raise OnnxFormatError("field runs past the end of the message")
        yield number, wire, payload, buf[start:index]


def _length_delimited(number: int, payload: bytes) -> bytes:
    return _encode_varint((number << 3) | 2) + _encode_varint(len(payload)) + payload


def _rewrite(buf: bytes, path: list[int], change: Callable[[bytes], bytes | None]) -> bytes:
    """Apply `change` to every message at `path`; a None answer drops that field."""
    out = bytearray()
    for number, wire, payload, raw in _fields(buf):
        if wire == 2 and number == path[0] and payload is not None:
            new = change(payload) if len(path) == 1 else _rewrite(payload, path[1:], change)
            if new is not None:
                out += _length_delimited(number, new)
        else:
            out += raw
    return bytes(out)


def _dims(shape: bytes) -> list[bytes]:
    return [payload for number, wire, payload, _raw in _fields(shape)
            if number == _DIM and payload is not None]


def symbolic_spatial_input(model: bytes, names: tuple[str, str] = ("height", "width")) -> bytes:
    """The model with its 4-D image input's last two dims made symbolic.

    Only the declaration changes: weights and nodes pass through byte for byte. Raises
    OnnxFormatError when the model is not the shape this expects, rather than guessing.
    """
    seen = []

    def shape(payload: bytes) -> bytes:
        dims = _dims(payload)
        if len(dims) != 4:
            raise OnnxFormatError(f"expected a 4-D image input, found {len(dims)} dims")
        seen.append(len(dims))
        out = bytearray()
        for index, dim in enumerate(dims):
            if index >= 2:
                dim = _length_delimited(_DIM_PARAM, names[index - 2].encode("ascii"))
            out += _length_delimited(_DIM, dim)
        return bytes(out)

    model = _rewrite(model, [_GRAPH, _INPUT, _TYPE, _TENSOR, _SHAPE], shape)
    if len(seen) != 1:
        raise OnnxFormatError(f"expected one image input, found {len(seen)}")
    # The outputs' sizes follow the input's, so their fixed shapes would now be wrong;
    # so would every shape the exporter inferred. onnxruntime infers them again.
    model = _rewrite(model, [_GRAPH, _OUTPUT, _TYPE, _TENSOR, _SHAPE], lambda _payload: None)
    model = _rewrite(model, [_GRAPH, _VALUE_INFO], lambda _payload: None)
    return model
