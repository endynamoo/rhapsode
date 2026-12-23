"""Find faces, hands and bodies in a painted still.

Two detectors, both small and both permissively licensed:

* **YuNet** (MIT, see `licences.YUNET`) for faces — precise boxes, ~10 ms.
* **RTMDet** (Apache-2.0) for people — a box per person, which the anatomy
  check and the pose model both hang off.

The models are fetched once into ``<data>/models/polish`` and cached. Detection
is CPU work: the boxes cost milliseconds, the GPU is for painting.

All three run through onnxruntime. YuNet used to go through OpenCV's FaceDetectorYN,
the only reason the app carried OpenCV (issue #84): `_yunet_decode` is the same
decoding, done here, and `resize_linear` stands in for `cv2.resize`.
"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from . import config, download, licences, onnxdims

FACES_MODEL = "yunet.onnx"
PERSON_MODEL = "rtmdet-n-person.onnx"
POSE_MODEL = "rtmpose-m.onnx"

# Pinned to fixed commits of third-party repositories, and checked by SHA-256 before
# onnxruntime ever loads them.
MODEL_URLS = {
    FACES_MODEL: "https://huggingface.co/bukuroo/YuNet-ONNX/resolve/"
                 "cc03ce6103f571464119cec6eda306ed04b020a6/yunet.onnx",
    PERSON_MODEL: "https://huggingface.co/bukuroo/RTMDet-ONNX/resolve/"
                  "0aad4e073d3734576910b25ed7cbe81eb830e58c/rtmdet-n-person.onnx",
    POSE_MODEL: "https://huggingface.co/bukuroo/RTMPose-ONNX/resolve/"
                "17b0269964906abde92830696d3040d41fa4c67f/rtmpose-m.onnx",
}
MODEL_SHA256 = {
    FACES_MODEL: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    PERSON_MODEL: "02c067786c150044fea7ede0e802dd18a1114ee7d776a3125d2d2989b846eb26",
    POSE_MODEL: "8ed9cd4724582d00e7978c297472365946277185ecc448d4ad47f4f376ae3208",
}

#: The licence text each model carries, saved beside it as `<stem>.LICENSE` (the three
#: share a folder). None of the three source repositories has a licence file; see
#: `licences` for where each text comes from.
LICENCES = {
    FACES_MODEL: licences.YUNET,
    PERSON_MODEL: licences.RTMDET,
    POSE_MODEL: licences.RTMPOSE,
}
#: The key each one is linked by (/api/licences/<key>).
LICENCE_KEYS = {"faces": FACES_MODEL, "person": PERSON_MODEL, "pose": POSE_MODEL}

# mmdet's preprocessing: BGR, ImageNet means in BGR order, no rescale.
_MEAN = np.array([103.53, 116.28, 123.675], dtype=np.float32)
_STD = np.array([57.375, 57.12, 58.395], dtype=np.float32)

# RTMPose wants RGB at 192x256 with the same means in RGB order.
_POSE_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_POSE_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)

KEYPOINTS = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
)

_lock = threading.Lock()
_sessions: dict[str, object] = {}
_download_failed = False
_licence_failed: dict[str, str] = {}
_fetch_lock = threading.Lock()


class DetectorUnavailable(Exception):
    pass


def models_dir() -> Path:
    return config.HOME / "models" / "polish"


def model_path(name: str) -> Path:
    return models_dir() / name


def licence_path(name: str) -> Path:
    return models_dir() / (Path(name).stem + ".LICENSE")


def _weights_present(name: str) -> bool:
    path = model_path(name)
    return path.exists() and path.stat().st_size > 1024


def licence_states() -> list[dict]:
    """Each detector's licence for the status routes ("missing" beside installed weights)."""
    out = []
    for key, name in LICENCE_KEYS.items():
        entry = licences.describe(key, LICENCES[name], licence_path(name),
                                  needed=_weights_present(name))
        entry["error"] = _licence_failed.get(name, "")
        out.append(entry)
    return out


def _fetch(name: str) -> Path:
    """Download a detector once, licence first; offline machines get a clear error.

    A new download fails as a whole when its licence cannot be fetched. Weights that are
    already on disk without one (installed before the licence was delivered) are still
    used - polish keeps working offline - and the licence is tried once per run; a
    failure is kept and shown as "licence missing" in Settings, not swallowed.
    """
    global _download_failed
    path = model_path(name)
    if _weights_present(name):
        if name not in _licence_failed:
            try:
                licences.ensure(LICENCES[name], licence_path(name), timeout=30)
            except licences.LicenceMissing as exc:
                _licence_failed[name] = str(exc)
        return path
    url = MODEL_URLS.get(name)
    if not url:
        raise DetectorUnavailable(f"no download URL for {name}")
    if _download_failed:
        raise DetectorUnavailable(
            f"{name} is missing and could not be downloaded — polish needs it."
        )
    try:
        licences.ensure(LICENCES[name], licence_path(name), timeout=30)
        _licence_failed.pop(name, None)
        # Timeout, .part file, pinned SHA-256 and an https-only redirect policy.
        download.fetch(url, path, sha256=MODEL_SHA256[name], timeout=60)
    except Exception as exc:  # noqa: BLE001 - surfaced as an app-level error
        _download_failed = True
        raise DetectorUnavailable(
            f"could not download {name} ({exc}); connect once so polish can fetch it"
        ) from exc
    return path


def _session(name: str):
    """One onnxruntime session per model, created on first use.

    YuNet is loaded from bytes whose input dims were made symbolic (see `onnxdims`), so it
    runs at each still's own size. The bytes come from the file `_fetch` just checked
    against its pinned SHA-256; nothing on disk is changed.
    """
    try:
        import onnxruntime as ort
    except Exception as exc:  # noqa: BLE001 - any import failure means unavailable
        raise DetectorUnavailable(f"onnxruntime is not installed ({exc})") from exc

    with _lock:
        if name in _sessions:
            return _sessions[name]
    # Download outside the lock: a slow first fetch must not block every other
    # detector call. A second caller racing here re-checks the file before fetching.
    with _fetch_lock:  # one download at a time, so two callers never share a .part
        model = _fetch(name)
    with _lock:
        if name in _sessions:
            return _sessions[name]
        source = str(model)
        if name == FACES_MODEL:
            try:
                source = onnxdims.symbolic_spatial_input(model.read_bytes())
            except (OSError, onnxdims.OnnxFormatError) as exc:
                raise DetectorUnavailable(f"{name} could not be prepared ({exc})") from exc
        session = ort.InferenceSession(source, providers=["CPUExecutionProvider"])
        _sessions[name] = session
        return session


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def _letterbox(array_bgr: np.ndarray, size: int) -> tuple[np.ndarray, float, tuple[int, int]]:
    height, width = array_bgr.shape[:2]
    scale = min(size / width, size / height)
    new = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    resized = resize_linear(array_bgr, new)
    canvas = np.zeros((size, size, 3), dtype=np.float32)
    pad = ((size - new[0]) // 2, (size - new[1]) // 2)
    canvas[pad[1]:pad[1] + new[1], pad[0]:pad[0] + new[0]] = resized.astype(np.float32)
    normalised = (canvas - _MEAN) / _STD
    return normalised.transpose(2, 0, 1)[None], scale, pad


def _taps(source: int, target: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Where each output pixel samples the input along one axis, as cv2 INTER_LINEAR does:
    pixel centres aligned (`(i + 0.5) * scale - 0.5`), no antialiasing, edges clamped."""
    position = (np.arange(target, dtype=np.float64) + 0.5) * (source / target) - 0.5
    low = np.floor(position)
    weight = position - low
    weight[low < 0] = 0.0
    low = np.clip(low, 0, source - 1)
    weight[low >= source - 1] = 0.0
    low = low.astype(np.intp)
    high = np.minimum(low + 1, source - 1)
    return low, high, weight.astype(np.float32)


def resize_linear(array: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Bilinear resize to (width, height), sampling like `cv2.resize(..., INTER_LINEAR)`.

    Pillow's bilinear widens its filter when shrinking (antialiasing), so its output, and
    therefore the detectors' scores, would drift from what they were tuned on. Integer
    input comes back rounded to its own dtype, as cv2 returns it.
    """
    width, height = int(size[0]), int(size[1])
    src = np.asarray(array)
    rows_low, rows_high, row_weight = _taps(src.shape[0], height)
    cols_low, cols_high, col_weight = _taps(src.shape[1], width)
    data = src.astype(np.float32)
    shape = (-1, 1) + (1,) * (data.ndim - 2)
    top = data[rows_low]
    bottom = data[rows_high]
    rows = top + (bottom - top) * row_weight.reshape(shape)
    left = rows[:, cols_low]
    right = rows[:, cols_high]
    shape = (1, -1) + (1,) * (data.ndim - 2)
    out = left + (right - left) * col_weight.reshape(shape)
    if np.issubdtype(src.dtype, np.integer):
        info = np.iinfo(src.dtype)
        return np.clip(np.rint(out), info.min, info.max).astype(src.dtype)
    return out.astype(src.dtype, copy=False)


#: YuNet's three output scales, and the multiple its input must be padded to.
_YUNET_STRIDES = (8, 16, 32)
_YUNET_DIVISOR = 32


def _yunet_decode(outputs: list[np.ndarray], pad_w: int, pad_h: int,
                  threshold: float) -> list[tuple[float, float, float, float, float]]:
    """Faces as (x, y, w, h, score) before NMS - OpenCV's FaceDetectorYN::postProcess.

    For each stride the outputs are cls, obj, bbox and kps over a grid of
    (pad_h / stride) x (pad_w / stride) cells. Score is sqrt(cls * obj), each clamped to
    [0, 1]; the box centre is (cell + offset) * stride and its size exp(raw) * stride.
    """
    count = len(_YUNET_STRIDES)
    found = []
    for level, stride in enumerate(_YUNET_STRIDES):
        cols, rows = pad_w // stride, pad_h // stride
        cls = np.clip(outputs[level].reshape(-1), 0.0, 1.0)
        obj = np.clip(outputs[level + count].reshape(-1), 0.0, 1.0)
        bbox = outputs[level + 2 * count].reshape(-1, 4)
        if rows * cols != cls.size:
            raise DetectorUnavailable(
                f"YuNet answered {cls.size} cells at stride {stride}, expected {rows * cols}")
        score = np.sqrt(cls * obj)
        keep = np.nonzero(score >= threshold)[0]
        if not keep.size:
            continue
        r, c = np.divmod(keep, cols)
        cx = (c + bbox[keep, 0]) * stride
        cy = (r + bbox[keep, 1]) * stride
        w = np.exp(bbox[keep, 2]) * stride
        h = np.exp(bbox[keep, 3]) * stride
        for x0, y0, ww, hh, sc in zip(cx - w / 2, cy - h / 2, w, h, score[keep]):
            found.append((float(x0), float(y0), float(ww), float(hh), float(sc)))
    return found


def _nms(faces: list[tuple[float, float, float, float, float]], threshold: float,
         top_k: int) -> list[tuple[float, float, float, float, float]]:
    """cv::dnn::NMSBoxes over integer rects, as FaceDetectorYN calls it: best score
    first, a box is dropped when it overlaps a kept one by more than `threshold`."""
    order = sorted(range(len(faces)), key=lambda i: -faces[i][4])[:top_k]
    rects = [tuple(int(v) for v in faces[i][:4]) for i in range(len(faces))]
    kept: list[int] = []
    for i in order:
        x, y, w, h = rects[i]
        for j in kept:
            kx, ky, kw, kh = rects[j]
            ix = max(0, min(x + w, kx + kw) - max(x, kx))
            iy = max(0, min(y + h, ky + kh) - max(y, ky))
            inter = ix * iy
            union = w * h + kw * kh - inter
            if union > 0 and inter / union > threshold:
                break
        else:
            kept.append(i)
    return [faces[i] for i in kept]


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def faces(image_bgr: np.ndarray, threshold: float = 0.6) -> list[tuple[float, float, float, float]]:
    """Face boxes in pixel coordinates, best first.

    The still goes in at its own size, padded right and bottom to a multiple of 32 -
    exactly what FaceDetectorYN fed the same model - as BGR floats with no scaling.
    """
    session = _session(FACES_MODEL)
    height, width = image_bgr.shape[:2]
    pad_w = ((width - 1) // _YUNET_DIVISOR + 1) * _YUNET_DIVISOR
    pad_h = ((height - 1) // _YUNET_DIVISOR + 1) * _YUNET_DIVISOR
    canvas = np.zeros((pad_h, pad_w, 3), dtype=np.float32)
    canvas[:height, :width] = image_bgr[:, :, :3]
    outputs = session.run(None, {session.get_inputs()[0].name: canvas.transpose(2, 0, 1)[None]})
    found = _nms(_yunet_decode(outputs, pad_w, pad_h, threshold), 0.3, 5000)
    return [(x, y, x + w, y + h) for x, y, w, h, _score in found]


def people(image_bgr: np.ndarray, threshold: float = 0.35) -> list[tuple[float, float, float, float]]:
    """Person boxes in pixel coordinates (RTMDet-n, NMS already applied)."""
    session = _session(PERSON_MODEL)
    tensor, scale, (pad_x, pad_y) = _letterbox(image_bgr, 320)
    dets, _labels = session.run(None, {"input": tensor})
    height, width = image_bgr.shape[:2]
    boxes = []
    for det in dets[0]:
        score = float(det[4])
        if score < threshold:
            continue
        box = (
            (float(det[0]) - pad_x) / scale,
            (float(det[1]) - pad_y) / scale,
            (float(det[2]) - pad_x) / scale,
            (float(det[3]) - pad_y) / scale,
        )
        if (box[2] - box[0]) < 16 or (box[3] - box[1]) < 16:
            continue
        if box[0] > width or box[1] > height or box[2] < 0 or box[3] < 0:
            continue
        boxes.append(box)
    # The export leaves near-duplicates behind; keep the best of each cluster.
    boxes.sort(key=lambda b: -((b[2] - b[0]) * (b[3] - b[1])))
    kept: list[tuple[float, float, float, float]] = []
    for box in boxes:
        if all(_iou(box, other) < 0.6 for other in kept):
            kept.append(box)
    return kept


def pose(image_bgr: np.ndarray, box: tuple[float, float, float, float]) -> list[dict]:
    """17 COCO keypoints for one person, in image pixels.

    RTMPose outputs SimCC: separate x/y logits per keypoint over 384/512 bins.
    Per-bin probability is meaningless (a good pose still scores ~0.004 because
    the mass is spread over hundreds of bins), so the geometry is what counts.
    """
    session = _session(POSE_MODEL)
    x1, y1, x2, y2 = box
    height, width = image_bgr.shape[:2]
    x1, y1 = max(0.0, x1), max(0.0, y1)
    x2, y2 = min(float(width), x2), min(float(height), y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return []

    crop = image_bgr[int(y1):int(y2), int(x1):int(x2)]
    rgb = crop[:, :, ::-1]
    resized = resize_linear(rgb, (192, 256)).astype(np.float32)
    tensor = ((resized - _POSE_MEAN) / _POSE_STD).transpose(2, 0, 1)[None]
    simcc_x, simcc_y = session.run(None, {"input": tensor})

    xs = simcc_x[0].argmax(axis=1) / 2.0
    ys = simcc_y[0].argmax(axis=1) / 2.0
    crop_w, crop_h = x2 - x1, y2 - y1
    points = []
    for index, name in enumerate(KEYPOINTS):
        points.append({
            "name": name,
            "x": float(x1 + xs[index] / 192.0 * crop_w),
            "y": float(y1 + ys[index] / 256.0 * crop_h),
        })
    return points


def hands(image_bgr: np.ndarray) -> list[tuple[float, float, float, float]]:
    """Hand boxes derived from wrist keypoints, one per visible hand."""
    height, width = image_bgr.shape[:2]
    found: list[tuple[float, float, float, float]] = []
    for person in people(image_bgr):
        points = pose(image_bgr, person)
        if not points:
            continue
        by_name = {point["name"]: point for point in points}
        body = max(48.0, (person[2] - person[0]) * 0.18)
        for side in ("left", "right"):
            wrist = by_name.get(f"{side}_wrist")
            elbow = by_name.get(f"{side}_elbow")
            if not wrist:
                continue
            # A wrist outside the person's box is a decode failure, not a hand.
            margin = (person[2] - person[0]) * 0.08
            if not (person[0] - margin <= wrist["x"] <= person[2] + margin
                    and person[1] - margin <= wrist["y"] <= person[3] + margin):
                continue
            size = body
            if elbow:
                dx, dy = wrist["x"] - elbow["x"], wrist["y"] - elbow["y"]
                length = max(1.0, (dx * dx + dy * dy) ** 0.5)
                # Push the box past the wrist, in the direction the arm travels.
                size = min(body * 1.4, max(body, length * 0.6))
            found.append((
                wrist["x"] - size / 2,
                wrist["y"] - size / 2,
                wrist["x"] + size / 2,
                wrist["y"] + size / 2,
            ))
    kept: list[tuple[float, float, float, float]] = []
    for box in found:
        clipped = (max(0.0, box[0]), max(0.0, box[1]),
                   min(float(width), box[2]), min(float(height), box[3]))
        if clipped[2] - clipped[0] < 12 or clipped[3] - clipped[1] < 12:
            continue
        if all(_iou(clipped, other) < 0.5 for other in kept):
            kept.append(clipped)
    return kept


def anatomy_flags(image_bgr: np.ndarray) -> list[str]:
    """Cheap sanity checks on each detected skeleton. Empty list means plausible."""
    flags: list[str] = []
    for index, person in enumerate(people(image_bgr)):
        points = {point["name"]: point for point in pose(image_bgr, person)}
        if not points:
            continue
        height = max(1.0, person[3] - person[1])
        width = max(1.0, person[2] - person[0])
        for side in ("left", "right"):
            shoulder = points.get(f"{side}_shoulder")
            elbow = points.get(f"{side}_elbow")
            wrist = points.get(f"{side}_wrist")
            if not (shoulder and elbow and wrist):
                continue
            upper = _distance(shoulder, elbow)
            lower = _distance(elbow, wrist)
            if upper < 1 or lower < 1:
                continue
            ratio = upper / lower
            if ratio > 2.6 or ratio < 0.35:
                flags.append(f"person {index}: {side} arm segments out of proportion ({ratio:.2f})")
            if _distance(shoulder, wrist) > height * 1.1:
                flags.append(f"person {index}: {side} arm longer than the body")
        if points.get("left_wrist") and points.get("right_wrist"):
            if _distance(points["left_wrist"], points["right_wrist"]) < width * 0.04:
                flags.append(f"person {index}: both wrists in the same place")
    return flags


def _distance(a: dict, b: dict) -> float:
    return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5


def inspect(image_bgr: np.ndarray, face_threshold: float = 0.45) -> dict:
    """Everything the polisher needs to decide whether a still is worth repair.

    The face threshold sits below YuNet's default: clean ink linework scores lower
    than a photograph, so 0.6 misses faces that are plainly there.
    """
    result = {"faces": [], "people": [], "hands": [], "flags": [], "error": None}
    try:
        result["faces"] = faces(image_bgr, threshold=face_threshold)
    except DetectorUnavailable as exc:
        result["error"] = str(exc)
    try:
        result["people"] = people(image_bgr)
        if result["people"]:
            result["hands"] = hands(image_bgr)
            result["flags"] = anatomy_flags(image_bgr)
    except DetectorUnavailable as exc:
        result["error"] = result["error"] or str(exc)
    return result
