"""The licence text each downloaded model carries, saved beside its weights.

THIRD_PARTY.md says what each model is licensed under; this module puts the text itself
on disk next to the files, so the terms travel with them (Apache-2.0 section 4 and MIT
both ask for that). Review item S9: before this, only the Qwen download fetched a
licence, and a failure there was swallowed.

Every licence is pinned the way the weights are - an immutable revision and a SHA-256 -
and fetched through `download.fetch`, so a changed or substituted text is refused.

Where the repository the weights come from has no licence file of its own (the Kokoro
release, the MiniLM ONNX export and the three detector exports have none), the text is
the upstream project's, and `inherited` says which and why. Nothing here is written by
hand: each text is the file at the pinned URL.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from . import download


@dataclass(frozen=True)
class Licence:
    """One licence text: what it covers, under which terms, and where it is pinned."""

    component: str
    spdx: str
    url: str
    sha256: str
    #: Empty when the text comes from the repository the weights come from; otherwise
    #: the reason the upstream project's text stands in for it.
    inherited: str = ""


class LicenceMissing(RuntimeError):
    """A licence that could not be delivered. Never reported as a finished install."""


_GH = "https://raw.githubusercontent.com/{repo}/{commit}/{path}"

#: Kokoro-82M (the voice). The weights come from thewh1teagle/kokoro-onnx's
#: model-files-v1.1 release; that repository's MIT LICENSE covers its code, not the
#: weights, and hexgrad/Kokoro-82M declares Apache-2.0 on its card but has no LICENSE
#: file. The text is the one in hexgrad/kokoro, the model's own project.
KOKORO = Licence(
    component="Kokoro-82M",
    spdx="Apache-2.0",
    url=_GH.format(repo="hexgrad/kokoro", commit="c5a6658a43c3cdbea4d6d062d929dad6cbdf9fb9",
                   path="LICENSE"),
    sha256="c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    inherited="hexgrad/Kokoro-82M declares Apache-2.0 but has no LICENSE file; the text is "
              "hexgrad/kokoro's",
)

#: all-MiniLM-L6-v2 (meaning search). Xenova/all-MiniLM-L6-v2 is an ONNX export of
#: sentence-transformers/all-MiniLM-L6-v2; neither Hugging Face repository has a LICENSE
#: file (both declare Apache-2.0), so the text is the sentence-transformers project's.
MINILM = Licence(
    component="all-MiniLM-L6-v2",
    spdx="Apache-2.0",
    url=_GH.format(repo="huggingface/sentence-transformers",
                   commit="8df3ee50155394062734fde687fb1936e8396966", path="LICENSE"),
    sha256="624b030fd62b8b989dd502d5bb6322cbc0dbb524ab9c9708f32efe33d7275735",
    inherited="Xenova/all-MiniLM-L6-v2 and sentence-transformers/all-MiniLM-L6-v2 declare "
              "Apache-2.0 but have no LICENSE file; the text is the sentence-transformers "
              "project's",
)

#: YuNet (faces). bukuroo/YuNet-ONNX has no LICENSE file; its `yunet.onnx` is byte for
#: byte opencv/opencv_zoo's `face_detection_yunet_2023mar.onnx` (same git-lfs SHA-256,
#: 8f2383e4...), and that directory is MIT, Copyright (c) 2020 Shiqi Yu - not the
#: Apache-2.0 the bukuroo card declares.
YUNET = Licence(
    component="YuNet",
    spdx="MIT",
    url=_GH.format(repo="opencv/opencv_zoo", commit="bfac311b2b30de4648307d9939d2f9e33e012007",
                   path="models/face_detection_yunet/LICENSE"),
    sha256="c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958",
    inherited="bukuroo/YuNet-ONNX has no LICENSE file; its yunet.onnx is opencv_zoo's "
              "face_detection_yunet_2023mar.onnx, which that directory licenses under MIT",
)

#: RTMDet and RTMPose (people and poses). The bukuroo exports have no LICENSE file; the
#: models are OpenMMLab's RTMPose project (the RTMDet card links it), Apache-2.0.
_MMPOSE = dict(
    spdx="Apache-2.0",
    url=_GH.format(repo="open-mmlab/mmpose", commit="3df883e15ba0aaca86e8f574c36d83c390a45dc6",
                   path="LICENSE"),
    sha256="aa2c6f3408169b96e5547c875deb481c91502514c1885fa0acb4b596c8909cb9",
)
RTMDET = Licence(component="RTMDet", inherited="bukuroo/RTMDet-ONNX has no LICENSE file; "
                 "the model is OpenMMLab's (RTMPose project), and the text is mmpose's",
                 **_MMPOSE)
RTMPOSE = Licence(component="RTMPose", inherited="bukuroo/RTMPose-ONNX has no LICENSE file; "
                  "the model is OpenMMLab's (RTMPose project), and the text is mmpose's",
                  **_MMPOSE)

#: llama.cpp (the translation engine), at the commit tag b12676 points to.
LLAMA_CPP = Licence(
    component="llama.cpp",
    spdx="MIT",
    url=_GH.format(repo="ggml-org/llama.cpp", commit="d35dc4d9e6827db8e08426a2340d8a71ea863cd9",
                   path="LICENSE"),
    sha256="94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d",
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified(spec: Licence, dest: Path) -> bool:
    """The pinned text is on disk at `dest` (a file of other bytes does not count)."""
    try:
        return dest.is_file() and _digest(dest) == spec.sha256.lower()
    except OSError:
        return False


def ensure(spec: Licence, dest: Path, *, timeout: float = 30.0) -> Path:
    """Put the pinned licence text at `dest`, or raise `LicenceMissing` saying why."""
    if verified(spec, dest):
        return dest
    try:
        download.fetch(spec.url, dest, sha256=spec.sha256, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - every failure is the same answer to the caller
        raise LicenceMissing(
            f"the {spec.component} licence ({spec.spdx}) could not be downloaded: {exc}"
        ) from exc
    return dest


def describe(key: str, spec: Licence, dest: Path, *, needed: bool) -> dict:
    """What the UI shows for one licence.

    `needed` is whether the files it covers are on disk: a licence that is absent
    because nothing was downloaded yet is not "missing", one beside installed weights is.
    `url` opens the delivered copy (served by /api/licences/<key>); `source` is the
    pinned original, for a card that has not downloaded anything yet.
    """
    present = verified(spec, dest)
    return {
        "key": key,
        "component": spec.component,
        "name": spec.spdx,
        "present": present,
        "needed": bool(needed),
        "missing": bool(needed) and not present,
        "url": f"/api/licences/{key}",
        "path": str(dest) if present else "",
        "source": spec.url,
        "inherited": spec.inherited,
    }


def resolve(key: str) -> tuple[Path, Licence | None] | None:
    """The file and pin behind a `/api/licences/<key>` link, or None for an unknown key.

    The pin is None for ffmpeg, whose licence is unpacked from its pinned archive
    rather than fetched on its own.
    """
    # Imported here: each of these imports this module for its specs.
    from . import bootstrap, detectors, ffmpeg, localmt, semantic

    if key == "voice":
        return bootstrap.licence_path(), KOKORO
    if key == "search":
        return semantic.licence_path(), MINILM
    if key in detectors.LICENCE_KEYS:
        name = detectors.LICENCE_KEYS[key]
        return detectors.licence_path(name), detectors.LICENCES[name]
    if key == "translator":
        name = localmt.variant()
        return localmt.licence_path(name), localmt.licence_spec(name)
    if key == "translator-engine":
        return localmt.runtime_licence_path(), LLAMA_CPP
    if key == "ffmpeg":
        path = ffmpeg.licence_file()
        return (path if path is not None else ffmpeg.install_root() / "license-txt"), None
    return None
