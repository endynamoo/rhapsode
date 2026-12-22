# Source for the copyleft components in a Rhapsode build

Rhapsode's own code is MIT (see [`../LICENSE`](../LICENSE)). Some components that a
**built** Rhapsode runs are under the GNU GPL-3.0 or LGPL, so a distributed binary
carries those licences for those components. This file is the written offer it
needs: every copyleft component, the exact version in the build, and where its
source is.
The last section lists every package a release build installs, at its exact version.

Nothing here applies to a source checkout — `run.sh` / `setup.ps1` install these
from PyPI into your own environment, and you hold the licences directly.

## Components under the GPL-3.0

| Component | Version | Source | Licence text |
| --- | --- | --- | --- |
| `phonemizer` (Python bindings to eSpeak NG) | 3.6.0 | <https://github.com/bootphon/phonemizer/tree/v3.6.0> · sdist: <https://pypi.org/project/phonemizer/3.6.0/#files> | [`GPL-3.0.txt`](GPL-3.0.txt) |
| eSpeak NG (`espeak-ng.dll` + `espeak-ng-data`) | 1.52.0 | <https://github.com/espeak-ng/espeak-ng/tree/1.52.0> | [`GPL-3.0.txt`](GPL-3.0.txt) |
| `espeakng-loader` (packages the eSpeak NG build above) | 0.2.4 | <https://github.com/thewh1teagle/espeakng-loader> · sdist: <https://pypi.org/project/espeakng-loader/0.2.4/#files> | MIT (loader only) |
| FFmpeg binary build (Settings -> ffmpeg; downloaded by the app, not bundled) | 9.1, gyan.dev release essentials | <https://github.com/FFmpeg/FFmpeg/commit/74e4393595> - binaries: <https://www.gyan.dev/ffmpeg/builds/> - build scripts: <https://github.com/GyanD/codexffmpeg> | [`GPL-3.0.txt`](GPL-3.0.txt) |

`espeakng-loader` is MIT; the library and data it carries are the GPL-3.0 part. The
FFmpeg row is a **separately downloaded** binary: the installer does not contain it, and
Settings -> ffmpeg fetches the pinned build when a reader wants MP3 export or chapter films.
The Windows installer and the macOS bundles include both, because
`kokoro-onnx`'s tokenizer phonemises through them.

## Components under the LGPL

These are separate, unmodified, dynamically loaded libraries, which is the
arrangement the LGPL is written for: you may replace them in your installation.

| Component | Version | Source | Licence text |
| --- | --- | --- | --- |
| `libsndfile` (`libsndfile_x64.dll`, inside the `soundfile` wheel) | 1.2.2 | <https://github.com/libsndfile/libsndfile/releases/tag/1.2.2> | [`LGPL-2.1.txt`](LGPL-2.1.txt) |
| `libheif` (`libheif-*.dll`, inside the `pillow-heif` wheel) | 1.23.7 | <https://github.com/strukturag/libheif/releases/tag/v1.23.7> | [`LGPL-3.0.txt`](LGPL-3.0.txt) (supplement to GPL-3.0, also in this folder) |
| FFmpeg inside the OpenCV wheel (`opencv_videoio_ffmpeg510_64.dll`; stripped from built distributions) | FFmpeg 5.1 | <https://ffmpeg.org/releases/ffmpeg-5.1.tar.xz> | [`LGPL-2.1.txt`](LGPL-2.1.txt) |

The OpenCV wheel ships further binaries; its own complete notice is included as
[`opencv-LICENSE-3RD-PARTY.txt`](opencv-LICENSE-3RD-PARTY.txt). Rhapsode itself
calls OpenCV only for face detection and resizing — the bundled FFmpeg is unused
and is scheduled for removal (issue #84).

## The offer

If any of the above is missing from a download, or you would rather receive it on
physical media, ask: open an issue at <https://github.com/endynamoo/rhapsode/issues>
or write to the address on the repository's profile. The source will be provided
for no more than the cost of the media, and this offer is valid for three years
after the release it accompanies, or for as long as that release is supported,
whichever is longer.

Every Rhapsode release is built from a tag in
<https://github.com/endynamoo/rhapsode>, and the PyInstaller recipes that assemble
the bundles are in `packaging/` (`Rhapsode.spec`, `Rhapsode-win.spec`,
`Rhapsode-setup.iss`, `build_installer.ps1`, `make_dmg.sh`) — they are part of the
Corresponding Source.

## What this does not cover

- **Model weights** (Kokoro, FLUX.2 [klein], the detector ONNX files, the Qwen2.5
  translation weights) are Apache-2.0 (YuNet: MIT) and are downloaded at runtime, not
  bundled; each download saves its licence text beside it. The
  translation runtime (`llama-server`, MIT) is fetched the same way. See
  [`../THIRD_PARTY.md`](../THIRD_PARTY.md).
- **Per-MPL-2.0 packages** (`certifi`, `tqdm`) keep their own licences; they are
  unmodified and their notices travel with the wheel.
- **ffmpeg, Tesseract** and other system tools are invoked from `PATH`; they are
  the user's copies, not distributed here.

## Every package in a release build

A release is built from exact pins, one file per platform: `constraints/release-windows.txt`
for the Windows installer and `constraints/release-macos-arm64.txt` /
`constraints/release-macos-x86_64.txt` for the two DMGs. The table below is generated from
those files (`python scripts/release_lock.py inventory`), the versions in the copyleft tables
above are checked against them, and CI fails a release build whose installed packages or
bundled package metadata differ from them. The build tools (PyInstaller and what it needs)
are in the build environment, not in the app. `-` means the platform does not install it.

<!-- BEGIN release-lock: generated by `python scripts/release_lock.py inventory`; do not edit by hand -->
| Package | Windows x64, Python 3.12 | macOS arm64, Python 3.13 | macOS x86_64, Python 3.13 |
| --- | --- | --- | --- |
| `addict` | 2.4.0 | 2.4.0 | 2.4.0 |
| `aiosqlite` | 0.22.1 | 0.22.1 | 0.22.1 |
| `altgraph` | 0.17.5 | 0.17.5 | 0.17.5 |
| `annotated-doc` | 0.0.7 | 0.0.7 | 0.0.7 |
| `annotated-types` | 0.8.0 | 0.8.0 | 0.8.0 |
| `anthropic` | 2.25.0 | 2.25.0 | 2.25.0 |
| `anyio` | 4.16.0 | 4.16.0 | 4.16.0 |
| `attrs` | 26.1.0 | 26.1.0 | 26.1.0 |
| `beautifulsoup4` | 4.15.0 | 4.15.0 | 4.15.0 |
| `bottle` | 0.13.5 | 0.13.5 | 0.13.5 |
| `certifi` | 2026.11.20 | 2026.11.20 | 2026.11.20 |
| `cffi` | 2.1.1 | 2.1.1 | 2.1.1 |
| `charset-normalizer` | 3.5.3 | 3.5.3 | 3.5.3 |
| `click` | 8.5.1 | 8.5.1 | 8.5.1 |
| `cloudpickle` | 3.1.3 | 3.1.3 | 3.1.3 |
| `clr-loader` | 0.3.1 | - | - |
| `cn2an` | 0.5.24 | 0.5.24 | 0.5.24 |
| `colorama` | 0.4.6 | - | - |
| `coloredlogs` | - | 15.0.1 | 15.0.1 |
| `courlan` | 1.5.0 | 1.5.0 | 1.5.0 |
| `cryptography` | 51.0.1 | 51.0.1 | 51.0.1 |
| `dateparser` | 1.5.1 | 1.5.1 | 1.5.1 |
| `distro` | 1.9.0 | 1.9.0 | 1.9.0 |
| `dlinfo` | 2.0.0 | 2.0.0 | 2.0.0 |
| `docstring-parser` | 0.18.0 | 0.18.0 | 0.18.0 |
| `espeakng-loader` | 0.2.4 | 0.2.4 | 0.2.4 |
| `fastapi` | 0.168.4 | 0.168.4 | 0.168.4 |
| `flatbuffers` | 26.12.11 | 26.12.11 | 26.12.11 |
| `fugashi` | 1.5.2 | 1.5.2 | 1.5.2 |
| `h11` | 0.16.0 | 0.16.0 | 0.16.0 |
| `htmldate` | 1.11.0 | 1.11.0 | 1.11.0 |
| `httpcore` | 1.0.9 | 1.0.9 | 1.0.9 |
| `httpcore2` | 2.18.1 | 2.18.1 | 2.18.1 |
| `httptools` | 0.9.0 | 0.9.0 | 0.9.0 |
| `httpx` | 0.29.0 | 0.29.0 | 0.29.0 |
| `httpx2` | 2.18.1 | 2.18.1 | 2.18.1 |
| `humanfriendly` | - | 10.1 | 10.1 |
| `idna` | 3.22 | 3.22 | 3.22 |
| `jaconv` | 0.5.0 | 0.5.0 | 0.5.0 |
| `jaraco-classes` | 3.4.0 | 3.4.0 | 3.4.0 |
| `jaraco-context` | 6.1.2 | 6.1.2 | 6.1.2 |
| `jaraco-functools` | 4.6.0 | 4.6.0 | 4.6.0 |
| `jieba` | 0.42.1 | 0.42.1 | 0.42.1 |
| `jiter` | 0.21.0 | 0.21.0 | 0.21.0 |
| `joblib` | 1.6.0 | 1.6.0 | 1.6.0 |
| `jsonpatch` | 1.49 | 1.49 | 1.49 |
| `jsonpointer` | 3.12 | 3.12 | 3.12 |
| `jsonschema` | 4.26.0 | 4.26.0 | 4.26.0 |
| `jsonschema-specifications` | 2025.9.1 | 2025.9.1 | 2025.9.1 |
| `keyring` | 25.7.0 | 25.7.0 | 25.7.0 |
| `kokoro-onnx` | 0.6.1 | 0.6.1 | 0.6.1 |
| `langchain-core` | 1.9.6 | 1.9.6 | 1.9.6 |
| `langchain-protocol` | 0.0.22 | 0.0.22 | 0.0.22 |
| `langgraph` | 1.3.6 | 1.3.6 | 1.3.6 |
| `langgraph-checkpoint` | 4.4.2 | 4.4.2 | 4.4.2 |
| `langgraph-checkpoint-sqlite` | 3.2.0 | 3.2.0 | 3.2.0 |
| `langgraph-prebuilt` | 1.2.0 | 1.2.0 | 1.2.0 |
| `langgraph-sdk` | 0.4.17 | 0.4.17 | 0.4.17 |
| `langsmith` | 0.18.2 | 0.18.2 | 0.18.2 |
| `lxml` | 6.2.1 | 6.2.1 | 6.2.1 |
| `lxml-html-clean` | 0.4.8 | 0.4.8 | 0.4.8 |
| `macholib` | - | 1.16.4 | 1.16.4 |
| `mcp` | 2.4.0 | 2.4.0 | 2.4.0 |
| `mcp-types` | 2.4.0 | 2.4.0 | 2.4.0 |
| `meteorjson` | 3.13.0 | 3.13.0 | 3.13.0 |
| `misaki` | 0.9.4 | 0.9.4 | 0.9.4 |
| `mojimoji` | 0.0.13 | 0.0.13 | 0.0.13 |
| `more-itertools` | 11.2.1 | 11.2.1 | 11.2.1 |
| `mpmath` | - | 1.3.0 | 1.3.0 |
| `numpy` | 2.5.5 | 2.5.5 | 2.5.5 |
| `onnxruntime` | 1.32.0 | 1.23.2 | 1.23.2 |
| `opencv-contrib-python-headless` | 5.1.0.95 | 5.1.0.95 | 5.1.0.95 |
| `opentelemetry-api` | 1.46.2 | 1.46.2 | 1.46.2 |
| `ordered-set` | 4.1.0 | 4.1.0 | 4.1.0 |
| `ormsgpack` | 1.13.1 | 1.13.1 | 1.13.1 |
| `packaging` | 26.4 | 26.4 | 26.4 |
| `pefile` | 2024.8.26 | - | - |
| `phonemizer` | 3.6.0 | 3.6.0 | 3.6.0 |
| `pillow` | 13.0.0 | 13.0.0 | 13.0.0 |
| `pillow-heif` | 1.9.0 | - | - |
| `plac` | 1.4.7 | 1.4.7 | 1.4.7 |
| `proces` | 0.1.7 | 0.1.7 | 0.1.7 |
| `protobuf` | 7.37.1 | 7.37.1 | 7.37.1 |
| `proxy-tools` | 0.1.0 | 0.1.0 | 0.1.0 |
| `pycparser` | 3.12 | 3.12 | 3.12 |
| `pydantic` | 2.14.4 | 2.14.4 | 2.14.4 |
| `pydantic-core` | 2.50.5 | 2.50.5 | 2.50.5 |
| `pyinstaller` | 6.22.3 | 6.22.3 | 6.22.3 |
| `pyinstaller-hooks-contrib` | 2026.11 | 2026.11 | 2026.11 |
| `pyjwt` | 2.15.1 | 2.15.1 | 2.15.1 |
| `pyobjc-core` | - | 13.1 | 13.1 |
| `pyobjc-framework-cocoa` | - | 13.1 | 13.1 |
| `pyobjc-framework-coreml` | - | 13.1 | 13.1 |
| `pyobjc-framework-quartz` | - | 13.1 | 13.1 |
| `pyobjc-framework-security` | - | 13.1 | 13.1 |
| `pyobjc-framework-uniformtypeidentifiers` | - | 13.1 | 13.1 |
| `pyobjc-framework-vision` | - | 13.1 | 13.1 |
| `pyobjc-framework-webkit` | - | 13.1 | 13.1 |
| `pyopenjtalk` | 0.4.1 | 0.4.1 | 0.4.1 |
| `pypdfium2` | 5.16.0 | 5.16.0 | 5.16.0 |
| `pypinyin` | 0.56.0 | 0.56.0 | 0.56.0 |
| `pypinyin-dict` | 0.9.0 | 0.9.0 | 0.9.0 |
| `python-dateutil` | 4.0.0 | 4.0.0 | 4.0.0 |
| `python-docx` | 1.2.0 | 1.2.0 | 1.2.0 |
| `python-dotenv` | 1.2.4 | 1.2.4 | 1.2.4 |
| `python-multipart` | 0.0.37 | 0.0.37 | 0.0.37 |
| `pythonnet` | 3.2.1 | - | - |
| `pytz` | 2026.6 | 2026.6 | 2026.6 |
| `pywebview` | 6.2.1 | 6.2.1 | 6.2.1 |
| `pywin32` | 312 | - | - |
| `pywin32-ctypes` | 0.2.3 | - | - |
| `pyyaml` | 6.0.5 | 6.0.5 | 6.0.5 |
| `referencing` | 0.37.0 | 0.37.0 | 0.37.0 |
| `regex` | 2026.12.19 | 2026.12.19 | 2026.12.19 |
| `requests` | 2.34.2 | 2.34.2 | 2.34.2 |
| `requests-toolbelt` | 1.0.0 | 1.0.0 | 1.0.0 |
| `rpds-py` | 2026.9.1 | 2026.9.1 | 2026.9.1 |
| `setuptools` | 84.2.1 | 84.2.1 | 84.2.1 |
| `sniffio` | 1.3.1 | 1.3.1 | 1.3.1 |
| `soundfile` | 0.14.0 | 0.14.0 | 0.14.0 |
| `soupsieve` | 4.1.6 | 4.1.6 | 4.1.6 |
| `sqlite-vec` | 0.1.9 | 0.1.9 | 0.1.9 |
| `sse-starlette` | 4.0.1 | 4.0.1 | 4.0.1 |
| `starlette` | 1.11.2 | 1.11.2 | 1.11.2 |
| `sympy` | - | 1.14.0 | 1.14.0 |
| `tenacity` | 9.2.1 | 9.2.1 | 9.2.1 |
| `tqdm` | 4.70.2 | 4.70.2 | 4.70.2 |
| `trafilatura` | 2.4.0 | 2.4.0 | 2.4.0 |
| `truststore` | 0.10.5 | 0.10.5 | 0.10.5 |
| `typing-extensions` | 4.16.0 | 4.16.0 | 4.16.0 |
| `typing-inspection` | 0.4.5 | 0.4.5 | 0.4.5 |
| `tzdata` | 2026.6 | 2026.6 | 2026.6 |
| `tzlocal` | 5.4.5 | 5.4.5 | 5.4.5 |
| `unidic` | 1.1.0 | 1.1.0 | 1.1.0 |
| `urllib3` | 2.8.1 | 2.8.1 | 2.8.1 |
| `uuid-utils` | 1.3.0 | 1.3.0 | 1.3.0 |
| `uvicorn` | 0.58.0 | 0.58.0 | 0.58.0 |
| `uvloop` | - | 0.24.0 | 0.24.0 |
| `wasabi` | 0.10.1 | 0.10.1 | 0.10.1 |
| `watchfiles` | 1.3.0 | 1.3.0 | 1.3.0 |
| `websockets` | 17.4 | 17.4 | 17.4 |
| `winsdk` | 1.0.0b10 | - | - |
| `xxhash` | 4.1.0 | 4.1.0 | 4.1.0 |
| `zstandard` | 0.26.0 | 0.26.0 | 0.26.0 |
<!-- END release-lock -->
