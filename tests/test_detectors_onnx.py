"""Face detection without OpenCV (issue #84): the ONNX input rewrite, the resize that
stands in for cv2.resize, and YuNet's decoding.

None of this needs onnxruntime, OpenCV or the model: the ONNX bytes are built here from
the wire format, and the decoder is fed hand-made outputs. Parity with OpenCV on real
stills was measured by hand (see the PR for #84).
"""
from __future__ import annotations

import unittest

import numpy as np

from murmur import detectors, onnxdims


def ld(number: int, payload: bytes) -> bytes:
    return onnxdims._length_delimited(number, payload)


def varint_field(number: int, value: int) -> bytes:
    return onnxdims._encode_varint(number << 3) + onnxdims._encode_varint(value)


def value_info(name: str, dims: list[int]) -> bytes:
    shape = b"".join(ld(1, varint_field(1, d)) for d in dims)
    tensor = varint_field(1, 1) + ld(2, shape)  # elem_type FLOAT, shape
    return ld(1, name.encode()) + ld(2, ld(1, tensor))


def model(input_dims: list[int]) -> bytes:
    node = ld(1, b"input") + ld(2, b"cls_8") + ld(4, b"Conv")  # an opaque node
    graph = (ld(1, node) + ld(2, b"g")
             + ld(11, value_info("input", input_dims))
             + ld(12, value_info("cls_8", [1, 6400, 1]))
             + ld(13, value_info("hidden", [1, 16, 320, 320])))
    return varint_field(1, 8) + ld(7, graph)  # ir_version, graph


def parse(buf: bytes, path: list[int]) -> list[bytes]:
    found = []
    for number, wire, payload, _raw in onnxdims._fields(buf):
        if number == path[0] and payload is not None:
            found += [payload] if len(path) == 1 else parse(payload, path[1:])
    return found


class OnnxDimsTests(unittest.TestCase):
    def test_the_image_input_gets_symbolic_height_and_width(self) -> None:
        out = onnxdims.symbolic_spatial_input(model([1, 3, 640, 640]))
        dims = parse(out, [7, 11, 2, 1, 2, 1])
        self.assertEqual(4, len(dims))
        self.assertEqual([b"height", b"width"], [parse(d, [2])[0] for d in dims[2:]])
        # Batch and channels keep their values.
        self.assertEqual([[], []], [parse(d, [2]) for d in dims[:2]])

    def test_output_shapes_and_inferred_shapes_are_dropped(self) -> None:
        out = onnxdims.symbolic_spatial_input(model([1, 3, 640, 640]))
        self.assertEqual([], parse(out, [7, 12, 2, 1, 2]), "the output kept its fixed shape")
        self.assertEqual([], parse(out, [7, 13]), "inferred value_info survived")
        self.assertEqual([b"cls_8"], parse(out, [7, 12, 1]), "the output itself is gone")

    def test_nodes_pass_through_byte_for_byte(self) -> None:
        source = model([1, 3, 640, 640])
        out = onnxdims.symbolic_spatial_input(source)
        self.assertEqual(parse(source, [7, 1]), parse(out, [7, 1]))

    def test_an_unexpected_model_is_refused_not_guessed(self) -> None:
        with self.assertRaises(onnxdims.OnnxFormatError):
            onnxdims.symbolic_spatial_input(model([1, 640, 640]))
        with self.assertRaises(onnxdims.OnnxFormatError):
            onnxdims.symbolic_spatial_input(b"\x0a\xff")  # a field that runs off the end


class ResizeTests(unittest.TestCase):
    def test_upscaling_samples_pixel_centres_like_cv2(self) -> None:
        # cv2.resize([[0, 100]], (4, 1), INTER_LINEAR) == [[0, 25, 75, 100]]
        row = np.array([[0, 100]], dtype=np.uint8)
        self.assertEqual([[0, 25, 75, 100]], detectors.resize_linear(row, (4, 1)).tolist())

    def test_downscaling_does_not_antialias(self) -> None:
        # Halving samples between each pair (cv2), not a wider filter (Pillow).
        row = np.array([[0, 0, 200, 200, 0, 0, 200, 200]], dtype=np.uint8)
        self.assertEqual([[0, 200, 0, 200]], detectors.resize_linear(row, (4, 1)).tolist())

    def test_colour_images_keep_their_channels_and_dtype(self) -> None:
        image = np.random.default_rng(1).integers(0, 255, (90, 160, 3), dtype=np.uint8)
        out = detectors.resize_linear(image, (192, 256))
        self.assertEqual((256, 192, 3), out.shape)
        self.assertEqual(np.uint8, out.dtype)
        same = detectors.resize_linear(image, (160, 90))
        self.assertTrue(np.array_equal(image, same), "a same-size resize changed pixels")


class YunetDecodeTests(unittest.TestCase):
    def outputs(self, pad_w: int, pad_h: int, cell=None):
        """Zeroed YuNet outputs, with one confident face at stride 8 if `cell` is given."""
        out = []
        for kind, width in (("cls", 1), ("obj", 1), ("bbox", 4), ("kps", 10)):
            for stride in detectors._YUNET_STRIDES:
                out.append(np.zeros((1, (pad_w // stride) * (pad_h // stride), width), np.float32))
        if cell is not None:
            row, col = cell
            index = row * (pad_w // 8) + col
            out[0][0, index, 0] = 0.9   # cls_8
            out[3][0, index, 0] = 0.9   # obj_8
            out[6][0, index] = [0.5, 0.5, np.log(4.0), np.log(5.0)]  # bbox_8
        return out

    def test_a_cell_decodes_to_opencvs_box(self) -> None:
        found = detectors._yunet_decode(self.outputs(64, 32, cell=(2, 3)), 64, 32, 0.6)
        self.assertEqual(1, len(found))
        x, y, w, h, score = found[0]
        # centre = (cell + offset) * stride = (3.5 * 8, 2.5 * 8); size = exp(raw) * stride
        self.assertAlmostEqual(28 - 16, x, places=4)
        self.assertAlmostEqual(20 - 20, y, places=4)
        self.assertAlmostEqual(32, w, places=4)
        self.assertAlmostEqual(40, h, places=4)
        self.assertAlmostEqual(0.9, score, places=5)  # sqrt(0.9 * 0.9)

    def test_scores_are_clamped_and_thresholded(self) -> None:
        outputs = self.outputs(64, 32, cell=(0, 0))
        outputs[0][0, 0, 0] = 1.7   # cls above 1 counts as 1
        outputs[3][0, 0, 0] = 0.25  # sqrt(1 * 0.25) = 0.5
        self.assertEqual([], detectors._yunet_decode(outputs, 64, 32, 0.6))
        self.assertAlmostEqual(0.5, detectors._yunet_decode(outputs, 64, 32, 0.45)[0][4], places=5)

    def test_nms_keeps_the_best_of_overlapping_faces(self) -> None:
        faces = [(10, 10, 50, 50, 0.7), (12, 12, 50, 50, 0.9), (200, 10, 40, 40, 0.8)]
        kept = detectors._nms(faces, 0.3, 5000)
        self.assertEqual([0.9, 0.8], [face[4] for face in kept])


if __name__ == "__main__":
    unittest.main()
