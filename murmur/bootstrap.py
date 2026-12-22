"""First-run setup: download Kokoro-82M weights with progress output."""
from __future__ import annotations

import pathlib
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import config, download, licences

#: Kokoro's licence text, beside the weights (THIRD_PARTY.md, review item S9).
LICENCE_NAME = "kokoro-v1.0.LICENSE"


def _emit(text: str) -> None:
    """Write a line a legacy console encoding may not be able to encode.

    bootstrap tells a person what it is doing, and on a cp1252 console the tick
    mark raises UnicodeEncodeError - which used to abort the download itself.
    Degrade the text instead of failing the run.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(text.encode(encoding, "replace").decode(encoding, "replace"))


def _write(text: str) -> None:
    """The same guard for the in-place progress line."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding, "replace"))
    sys.stdout.flush()


def _download(url: str, dest: Path, label: str, minimum: int, sha256: str) -> None:
    problem = config.weight_problem(dest, minimum)
    if problem is None:
        _emit(f"  ✓ {label} ({dest.stat().st_size / 1e6:.0f} MB)")
        return
    if dest.exists():
        # A stub left by an interrupted download would otherwise be kept forever.
        _emit(f"  ! {problem} - downloading it again")
    _emit(f"  ↓ {label}")
    last = 0.0

    def progress(downloaded: int, total: int, speed: float) -> None:
        nonlocal last
        now = time.time()
        if now - last < 0.4 and (total <= 0 or downloaded < total):
            return
        last = now
        pct = (downloaded / total * 100) if total > 0 else 0
        _STATE["progress"] = {
            "label": label,
            "downloaded": downloaded,
            "total": total,
            "percent": round(pct, 1),
            "mbPerSecond": round(speed, 1),
        }
        bar = "█" * int(pct / 4) + "░" * (25 - int(pct / 4))
        _write(f"\r    [{bar}] {pct:5.1f}%  {speed:5.1f} MB/s ")

    # Shared with the on-device translator: write a .part, rename it into place, and
    # give the socket a timeout - urlretrieve had none, so a stalled connection held
    # the first-run screen open forever with no error and no way to retry.
    download.fetch(url, dest, progress=progress, sha256=sha256)
    _STATE["progress"] = {"label": label, "downloaded": dest.stat().st_size,
                          "total": dest.stat().st_size, "percent": 100.0,
                          "mbPerSecond": 0.0}
    _emit(f"\r    ✓ {label} ({dest.stat().st_size / 1e6:.0f} MB)          ")


# `progress` is what a first-run screen draws: the file being fetched, how many bytes are
# in, and the percentage. Everything else in this dict is state, not progress.
_STATE = {"running": False, "done": False, "error": None, "size": 0,
          "progress": None}
_STATE_LOCK = threading.RLock()  # state() is called while start_download holds it


def state() -> dict:
    """What the on-demand download is doing, for /api/health and the Settings row."""
    with _STATE_LOCK:
        return dict(_STATE)


def licence_path() -> Path:
    """Where Kokoro's licence text lives: beside the weights.

    A bundle that ships the weights (macOS) ships the licence beside them too; one that
    does not gets it fetched into the data directory, the folder the app can write.
    """
    beside = config.MODEL_PATH.parent / LICENCE_NAME
    if beside.is_file() or config.MODEL_PATH.parent == config.MODELS_DIR:
        return beside
    return config.MODELS_DIR / LICENCE_NAME


def licence_state() -> dict:
    """Kokoro's licence for the status routes: name, link, and whether it is on disk."""
    return licences.describe("voice", licences.KOKORO, licence_path(),
                             needed=config.voice_model_ready())


def licence_ready() -> bool:
    return licences.verified(licences.KOKORO, licence_path())


def fetch_licence() -> Path:
    """Save Kokoro's licence text beside the weights; raises LicenceMissing on failure."""
    path = licences.ensure(licences.KOKORO, licence_path())
    _emit(f"  \u2713 Licence ({licences.KOKORO.spdx}) - {path.name}")
    return path


def download_weights() -> None:
    """Fetch the licence, then whichever weight file is missing or too small.

    The licence comes first: it is a few kilobytes, and a failure there should stop the
    install before 340 MB, not after it with the weights in place and no terms beside
    them. A failure raises - the download is reported failed, never finished.
    """
    fetch_licence()
    problem = config.voice_model_problem()
    if problem:
        _emit(f"  {problem}")
        _emit("  Downloading Kokoro-82M (one time, ~340 MB)\u2026")
        _download(
            config.MODEL_URLS["kokoro-v1.0.onnx"], config.MODEL_PATH,
            "Kokoro-82M model", config.MODEL_MIN_BYTES,
            config.MODEL_SHA256["kokoro-v1.0.onnx"],
        )
        _download(
            config.MODEL_URLS["voices-v1.0.bin"], config.VOICES_PATH,
            "Voice styles", config.VOICES_MIN_BYTES,
            config.MODEL_SHA256["voices-v1.0.bin"],
        )
        remaining = config.voice_model_problem()
        if remaining:
            raise RuntimeError(f"The download did not produce a usable model: {remaining}")
    _STATE["size"] = config.MODEL_PATH.stat().st_size if config.MODEL_PATH.exists() else 0


def start_download() -> dict:
    """Start the repair in the background; safe to call twice."""
    with _STATE_LOCK:
        if _STATE["running"]:
            raise RuntimeError("The voice model is already downloading.")
        if config.voice_model_ready() and licence_ready():
            _STATE.update(running=False, done=True, error=None)
            return state()
        _STATE.update(running=True, done=False, error=None, progress=None)

    def _run() -> None:
        try:
            download_weights()
            # The installer promises Japanese voices, and pyopenjtalk fetches a 23 MB Open JTalk
            # dictionary on the first Japanese sentence otherwise - at the one moment a reader
            # may be offline. The CLI setup does this; a packaged app never runs that CLI, so
            # the app does it here, once, behind the same progress the voice download shows.
            fetch_language_data()
            with _STATE_LOCK:
                _STATE.update(running=False, done=True, error=None, progress=None)
        except Exception as exc:  # pragma: no cover - network failures
            with _STATE_LOCK:
                _STATE.update(running=False, done=False, error=str(exc), progress=None)

    threading.Thread(target=_run, name="kokoro-download", daemon=True).start()
    return state()


def fetch_language_data(log: Callable[[str], None] | None = None) -> bool:
    """Make sure the extra languages have what they need beyond their wheels.

    `pyopenjtalk` ships its Open JTalk dictionary inside the wheel on 0.4.x and fetches it
    on first use when it is absent - either a 23 MB surprise at the first Japanese sentence,
    or nothing at all offline. Doing it here means "the model is downloaded" also means "the
    voices work". This function existed for that and was never called, and its check was
    wrong anyway: OPEN_JTALK_DICT_DIR is bytes on 0.4.x, so str() wrapped it as "b'...'".

    Returns True when there was nothing to do or it succeeded; never raises - a missing
    dictionary is not a reason to fail a download.
    """
    try:
        import importlib.util

        if importlib.util.find_spec("pyopenjtalk") is None:
            return True
    except Exception:  # noqa: BLE001
        return True
    try:
        import pyopenjtalk

        def dictionary_ready() -> bool:
            raw = getattr(pyopenjtalk, "OPEN_JTALK_DICT_DIR", "")
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
            path = pathlib.Path(text)
            return bool(text) and path.exists() and any(path.iterdir())

        if dictionary_ready():
            if log:
                log("Japanese dictionary: already present")
            return True
        if log:
            log("Japanese dictionary: fetching it now (one time, 23 MB)")
        # 0.4.x downloads on first use through its private init; older releases exposed a
        # public download(). Either name is called if it is there, then re-checked.
        starter = getattr(pyopenjtalk, "_lazy_init", None) or getattr(pyopenjtalk, "download", None)
        if callable(starter):
            starter()
        if dictionary_ready():
            return True
        if log:
            log("Japanese dictionary: still missing after setup")
        return False
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        if log:
            log(f"Japanese dictionary: could not fetch it ({exc})")
        return False


def main() -> None:
    config.ensure_dirs()
    _emit("Rhapsode setup")
    _emit(f"  Home: {config.HOME}")
    # The same predicate the engine uses: a stub file must be repaired here, not
    # reported as "already downloaded".
    if config.voice_model_ready():
        _emit("  \u2713 Kokoro-82M already downloaded")
        # Weights installed before licences were delivered: fetch the licence if we can,
        # but an offline re-run of setup must not fail on it. Settings shows the licence
        # as missing, with a button to fetch it, until it is on disk.
        try:
            fetch_licence()
        except licences.LicenceMissing as exc:
            _emit(f"  ! Kokoro's licence text could not be fetched ({exc}); "
                  "Settings offers it again")
    else:
        download_weights()

    from . import store

    store.init()
    _emit("  ✓ Library ready")
    # The installer promises Japanese and Chinese voices. pyopenjtalk fetches a 23 MB
    # dictionary on the first Japanese sentence otherwise - at the one moment a reader
    # has no network and no explanation. This function existed for that and was never
    # called, so the promise was not kept.
    fetch_language_data(lambda text: _emit(f"  {text}"))
    _emit("Done. Start Rhapsode.")


if __name__ == "__main__":
    main()
