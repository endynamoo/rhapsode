# Rhapsode — install and build guide

Everything needed to install, run, build and check Rhapsode, platform by platform.
Read the section for your machine before running commands, and verify each stage as
you go: most problems people hit are a missing `ffmpeg`, a model that never
downloaded, or an engine that was not configured.

Repository root = the directory containing this file. If you are an automated
agent, the rules that apply to you are in [AGENTS.md](AGENTS.md).

---

## 0. Support status (read first)

| Platform | Read / TTS / highlight | Chapter films | Native app bundle | Path to use |
| --- | --- | --- | --- | --- |
| macOS 13+, Apple Silicon | supported | supported (MPS + MLX) | supported (`.app` + DMG) | Section A |
| macOS Intel | supported | on the CPU, 512x288, if the stills interpreter is built by hand | supported (`.app` + DMG) | Section A |
| Windows 10/11 x64 | **preview** (installer or source) | FLUX.2 [klein] via diffusers (CUDA or ROCm); on the CPU without one | **preview** (Inno Setup installer) | Section B |
| Linux x64 | **preview** (source install) | NVIDIA CUDA / AMD ROCm / placeholder | **not yet** | Section C |

Rules:

- Windows has a **preview installer**: `scripts\build_installer.ps1` builds
  `packaging\Rhapsode-win.spec`, then Inno Setup 7 compiles
  `packaging\Rhapsode-setup.iss` into `dist\Rhapsode-<version>-Setup.exe`. It
  installs per-user without admin, and `.github/workflows/installer.yml` installs
  it clean, starts it and waits for `/api/health`. Linux has no package yet.
- `./build_app.sh` is **macOS only** (it uses `sips`, `.icns`, and macOS
  PyInstaller settings). Do not run it on Windows or Linux.
- Windows and Linux source installs remain supported; on Windows the installer
  is the shorter path. Reading, highlighting, audio export, and the UI must
  work; films fall back to the placeholder until a stills engine is set up (GPU or CPU).
- `packaging/Rhapsode-win.spec` (Windows PyInstaller build): from the repo root
  with `.venv` on PATH run `.venv\Scripts\pyinstaller.exe --noconfirm packaging\Rhapsode-win.spec`
  → `dist\Rhapsode\Rhapsode.exe` (one-folder). Then robocopy `web` into
  `dist\Rhapsode\_internal\web` (spec embeds web/ at Analysis time).
  `scripts\build_installer.ps1` does both and refuses a version mismatch.
- Remote access must stay **off** unless the user explicitly asks to enable it
  (Settings → Remote access). Never bind `0.0.0.0` by default.

---

## 1. Detect the machine

Run the block for the host OS, then choose the matching section.

### macOS

```bash
sw_vers
uname -m
sysctl -n machdep.cpu.brand_string 2>/dev/null
system_profiler SPDisplaysDataType 2>/dev/null | head -20
python3 --version
command -v uv; command -v ffmpeg; xcode-select -p
```

### Windows (PowerShell)

```powershell
$PSVersionTable.PSVersion
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, OSArchitecture
Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM
py -0p
Get-Command uv, ffmpeg -ErrorAction SilentlyContinue
```

### Linux

```bash
cat /etc/os-release
uname -m
lspci | grep -Ei 'vga|3d|display'
command -v nvidia-smi && nvidia-smi
command -v rocm-smi && rocm-smi
python3 --version
command -v uv; command -v ffmpeg; command -v fc-list
```

Classify the GPU vendor from the name: `NVIDIA`, `AMD/Radeon`, `Intel`,
`Apple`. If nothing is found, treat it as CPU-only.

---

## 2. Common facts

- **Python**
  - macOS: 3.13 is used by `run.sh` and the app build.
  - Windows/Linux: use **3.11 or 3.12** until DirectML/ROCm wheels support 3.13.
- **uv** manages the virtual environment and installs dependencies.
- **ffmpeg** is required for MP3 export and chapter films.
- **TTS model**: ~340 MB, downloaded once. The installers do not carry it: the app
  fetches it on first start behind a *Getting your voice ready* screen with a progress bar
  (`MURMUR_FIRST_RUN=0` turns that off and leaves the Settings row as the way in). From a
  source checkout, `python -m murmur.bootstrap` downloads it up front, which is also what a
  headless or scripted install should run.
- **Japanese and Chinese voices are an optional extra.** The seven other languages are
  in `requirements.txt`; `misaki` and `pyopenjtalk` are in `requirements-lang.txt`
  because `pyopenjtalk` is published only as source, so pip has to compile it:
  `uv pip install -r requirements-lang.txt`. That needs a C++ toolchain — Microsoft C++
  Build Tools on Windows ("Desktop development with C++"), `xcode-select --install` on
  macOS, `build-essential` and `cmake` on Linux. The Windows and macOS installers already
  include it, so only a source install has to decide. Without the extra the app runs
  normally and the voice picker shows Japanese and Chinese as *(not installed)* with the
  reason on hover.
- **One 23 MB download on the first Japanese sentence.** `pyopenjtalk` fetches its Open
  JTalk dictionary from GitHub the first time a Japanese voice speaks, unless
  `python -m murmur.bootstrap` has already fetched it (it does, when the extra is
  installed). Offline, fetch it beforehand or the first Japanese sentence fails.
- **OCR**: on-device on every platform, nothing to download. macOS uses Apple
  Vision (PyObjC), Windows uses `Windows.Media.Ocr` (installed with
  `requirements.txt` through `winsdk`, reading whatever language packs Windows
  already has), Linux uses Tesseract — install `tesseract-ocr`, the only backend
  that needs a separate binary.
- **Translation**: the first-run screen offers a one-time on-device translator (4.5 GB, or
  1.1 GB for the smaller model): llama.cpp plus Qwen2.5-Instruct, fetched only when the box is
  ticked. Spanish, French, Japanese and Chinese read well; Hindi is measured and needs a model
  server you run. That server, if you have one, is any local OpenAI-compatible endpoint
  (`MURMUR_TRANSLATE_URL`, e.g. `http://127.0.0.1:8091/v1`); with none saved the app probes
  ports 8091, 8080, 8000, 1234 and 11434 on **this machine only** for `/v1/models`. Nothing is
  sent to a remote service.
- **Disk**: roughly 1-2 GB base; +16 GB if you set up the stills engine; +4.5 GB (or +1.1 GB)
  for the on-device translator; +23 MB for the optional search model. Every large piece is a
  download you opt into, and Settings shows each one's state.
- **Data directory** (database, models, cache, films):
  - macOS: `~/.murmur` (kept for compatibility)
  - Windows: `%LOCALAPPDATA%\Rhapsode`
  - Linux: `$XDG_DATA_HOME/rhapsode` or `~/.local/share/rhapsode`
  - Override with `MURMUR_HOME=/path`.
- **Default URL**: `http://127.0.0.1:8765`.
- **Remote access**: off by default; the server binds loopback only.

---

## 3. Section A — macOS

### A1. Development install (fastest)

```bash
cd "/path/to/murmur"

# Prerequisites
brew install uv ffmpeg
xcode-select -p || xcode-select --install   # only for translation/prompt helpers

./run.sh
```

`run.sh` creates `.venv`, installs `requirements.txt` (and film requirements
unless `MURMUR_SKIP_FILM=1`), downloads Kokoro, and serves the UI.

Open `http://127.0.0.1:8765`.

### A2. Build the native app

```bash
cd "/path/to/murmur"
./build_app.sh
./dist/Rhapsode.app/Contents/MacOS/Rhapsode --selftest
./scripts/make_dmg.sh        # optional: dist/Rhapsode-<version>-<arch>.dmg
open dist/Rhapsode.app
```

`scripts/make_dmg.sh` wraps the built app with an `Applications` symlink.
`.github/workflows/macos.yml` runs the same steps on `macos-latest` (arm64) and
`macos-15-intel` (x86_64), self-tests each bundle, and attaches both DMGs to a
`v*` release. Apple translation and prompt writing need the macOS 26 SDK; an
older toolchain warns and builds the app without those helpers.

Expected selftest line:

```
ok http://127.0.0.1:<port> (bind 127.0.0.1)
```

The bundle is ad-hoc signed, not notarized. On another Mac, right-click → Open
the first time.

### A3. Verify

```bash
curl -s http://127.0.0.1:8765/api/health
curl -s http://127.0.0.1:8765/api/network
```

- `health.ok` must be `true`.
- `network.enabled` and `network.remoteAccess` must be `false` unless the user
  explicitly enabled remote access.

### A4. GPU notes

- Apple Silicon: FLUX.2 [klein] through mflux/MLX. Nothing extra to install.
- Intel Mac: no GPU backend. The `cpu` profile paints 512x288 stills once a stills
  interpreter exists (`image-venv` with the CPU torch wheel, diffusers and gguf, built by
  hand - docs/STILLS.md, "Painting on the CPU"); without one, stills are placeholders.

---

## 4. Section B — Windows (preview; installer or source install)

### B1. Install prerequisites (PowerShell)

```powershell
winget install --id Python.Python.3.12 -e
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
winget install --id Microsoft.EdgeWebView2Runtime -e
```

Close and reopen PowerShell so `uv`, `ffmpeg`, and `py` are on `PATH`. Verify:

```powershell
py -3.12 --version
uv --version
ffmpeg -version
```

### B2. Create the environment

```powershell
cd "C:\path\to\murmur"

uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
# optional: Japanese and Chinese voices (needs C++ Build Tools - see Common facts)
# uv pip install --python .venv\Scripts\python.exe -r requirements-lang.txt
```

Optional film dependencies (large, ~2.5 GB):

Cinema stills are set up from the app itself - the first-run card, or Settings -> Stills
engine. Nothing is installed here: the app fetches its own image interpreter and weights
(about 16 GB) into the data directory.

Download the voice model:

```powershell
.venv\Scripts\python.exe -m murmur.bootstrap
```

It prints the data directory. Expected:
`%LOCALAPPDATA%\Rhapsode` (or `MURMUR_HOME` if set).

### B3. Run

```powershell
.\run.ps1
```

`run.ps1` creates the venv, installs dependencies, downloads the voice model, and
starts the server hidden. It only reports success when `/api/health` answers, and
writes each attempt to `server-<timestamp>.log` / `server-<timestamp>.err.log` in
the data directory — if it says the app did not start, those files hold the
reason. `-Desktop` opens the pywebview window instead of a browser tab.

Browser/server mode by hand:

```powershell
$env:MURMUR_PORT = "8765"
.venv\Scripts\python.exe -m murmur
Start-Process "http://127.0.0.1:8765"
```

Desktop window (optional):

```powershell
uv pip install --python .venv\Scripts\python.exe "pywebview>=5.3"
.venv\Scripts\python.exe -m murmur.desktop
```

`murmur.desktop` uses Edge WebView2. If it cannot start, the browser mode above
is sufficient.

### B4. GPU / vendor notes

Current preview status:

- **NVIDIA**
  - Install a CUDA `onnxruntime-gpu` build and a matching CUDA `torch` wheel
    from `https://download.pytorch.org/whl/cu###`.
  - Set `MURMUR_TTS_PROVIDER=CUDAExecutionProvider` before starting.
  - Stills use FLUX.2 [klein] through diffusers when `torch.cuda.is_available()` (CUDA or ROCm). Run `scripts\setup_image.ps1` to build the image interpreter.
    FLUX.2/mflux is Apple-only and is not used on Windows.
- **AMD**
  - ROCm is wired through diffusers: `scripts\setup_image.ps1` reuses an
    interpreter where `torch.cuda.is_available()` is true, which is what a ROCm
    torch wheel reports. Measured on an RX 9070 XT; numbers in `docs\STILLS.md`.
  - DirectML (`torch-directml`, `onnxruntime-directml`) is **planned**, not
    wired in. Without a ROCm torch, treat AMD as CPU-only preview.
- **Intel**
  - OpenVINO/DirectML is **planned**. Until then, use the CPU profile.
- **No usable GPU (or Intel graphics):** choose Settings → Stills engine → CPU, then
  Set up. `scripts\setup_engine.ps1 -Profile cpu` installs the CPU torch wheel and the
  pinned weights (~11 GB). Stills are 512x288 and take minutes each (about 3 on four
  fast cores); it needs ~13.4 GiB of free RAM. Say "minutes per still", never "real time".
  `MURMUR_ALLOW_CPU_FILM=1` remains the hand-run switch for other profiles.

### B5. Verify

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
Invoke-RestMethod http://127.0.0.1:8765/api/network
```

Then open the UI, add a text document, press play, and confirm the word
highlight moves with the voice.

---

## 5. Section C — Linux (preview, source install)

### C1. Packages (Ubuntu/Debian; adapt for Fedora/Arch)

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv ffmpeg \
  libgtk-3-0 libwebkit2gtk-4.1-0 tesseract-ocr
```

`libwebkit2gtk` is only needed for the desktop window; the browser mode works
without it. Tesseract is the OCR fallback on Linux (Apple Vision is macOS-only).

### C2. Install uv and the environment

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
cd "/path/to/murmur"

uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
# optional: Japanese and Chinese voices (needs build-essential and cmake)
# uv pip install --python .venv/bin/python -r requirements-lang.txt
```

Optional films:

Cinema stills are set up from the app itself (first-run card, or Settings -> Stills engine)
on Windows. Linux has no setup script yet: the editor's manual `image-venv` steps are in
`docs/STILLS.md`, or stills stay placeholders.

NVIDIA only (match the driver):

```bash
uv pip install --python .venv/bin/python onnxruntime-gpu
uv pip install --python .venv/bin/python --index-url https://download.pytorch.org/whl/cu124 torch
export MURMUR_TTS_PROVIDER=CUDAExecutionProvider
```

AMD ROCm uses the same diffusers path as CUDA: install a ROCm `torch` wheel
matching the driver into the stills interpreter. The reader does not need it,
and without one film generation is a placeholder only.

Download the model:

```bash
.venv/bin/python -m murmur.bootstrap
```

### C3. Run

```bash
export MURMUR_PORT=8765
.venv/bin/python -m murmur
```

Open `http://127.0.0.1:8765`.

Desktop window (optional, needs WebKitGTK):

```bash
uv pip install --python .venv/bin/python "pywebview>=5.3"
.venv/bin/python -m murmur.desktop
```

### C4. Verify

```bash
curl -s http://127.0.0.1:8765/api/health
curl -s http://127.0.0.1:8765/api/network
```

Expect `health.ok: true` and remote access off. If `health.ocr` is false,
install `tesseract-ocr`.

---

## 6. End-to-end verification (all platforms)

1. Open the UI. Book is the default view.
2. Add a text document (Add document → Paste text) and press play.
3. Confirm the current word highlights and advances.
4. Open Settings:
   - 20 themes are listed and changing one recolors the app.
   - The reading-font list contains fonts installed on this machine.
5. `GET /api/network` shows `enabled: false` and `remoteAccess: false`.
6. Optional TTS smoke test:

```bash
curl -s -X POST http://127.0.0.1:8765/api/tts \
  -H 'content-type: application/json' \
  -d '{"text":"Rhapsode is installed.","voice":"af_heart"}'
```

Expect JSON with `url` and `duration`. A `503` means the model is missing or
still loading.

7. Optional film smoke test: open a document → Manga → Review scenes. If the
   image backend is unavailable, frames stay as placeholders; that is expected
   on unsupported GPUs.

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| Port 8765 in use | another Rhapsode/dev server | stop it, or accept the random port the desktop app picks |
| `modelReady: false` forever | Kokoro weights missing | run `python -m murmur.bootstrap` |
| `ocr: false` on Linux | Tesseract missing | install `tesseract-ocr` |
| `ocr: false` on Windows | no language pack for `Windows.Media.Ocr`, or `winsdk` missing | add a language in Settings → Time & language, or `uv pip install winsdk` |
| `translate: false` on Windows/Linux | `MURMUR_TRANSLATE_URL` unset | point it at a local OpenAI-compatible server, then restart |
| No desktop window on Linux | WebKitGTK missing | install `libwebkit2gtk-4.1-0` or use browser mode |
| No desktop window on Windows | WebView2 missing | install the Evergreen runtime |
| `Could not render that page` | PDF source missing | re-upload the document |
| Films stuck on placeholder | no supported image backend | set up the stills engine (Settings → Stills engine); a machine with no GPU uses the CPU profile, which still needs the engine installed |
| `ONNX_PROVIDER ... not available` | provider mismatch | unset `MURMUR_TTS_PROVIDER` or install the matching onnxruntime build |
| CUDA out of memory | model too large for VRAM | use Fast quality, close other GPU apps, or set `MURMUR_FLUX_OFFLOAD=1` |
| `Permission denied` writing data | sandboxed install | set `MURMUR_HOME` to a writable directory |
| Remote URL asks for token | remote access enabled | use the link with `?token=…` from Settings → Remote access |
| Search finds nothing | the index has not been built yet | open search and press **Index library**, or `POST /api/search/index`; check `GET /api/search/status` for `pending` |
| Search says "keyword only" | optional meaning model not downloaded | press **Download** in the search panel (23 MB, Apache-2.0, CPU only), or set `MURMUR_SEMANTIC=off` to stop offering it |

Logs go to the terminal that started the server. The desktop app writes to
stdout; run it from a terminal to see errors.

---

## 8. Ground rules

1. **Do not enable remote access** or bind `0.0.0.0` unless the user explicitly
   requests it. If requested, confirm and restart, then use the tokenized link.
2. **Do not commit** `.venv/`, `dist/`, `build/`, models, caches, or
   `~/.murmur` / `%LOCALAPPDATA%\Rhapsode`.
3. **Do not use the system Python**; always use the project `.venv`.
4. **Do not run as root** on Linux. Use a normal user and `sudo` only for
   system packages.
5. **Do not delete** the data directory to “fix” an install; back it up first.
   The library and settings live there.
6. **Do not run `build_app.sh`** outside macOS.
7. **Do not claim GPU support** that the preview does not have: NVIDIA CUDA,
   AMD ROCm and Apple Silicon are live; AMD DirectML and Intel OpenVINO are
   roadmap items in `docs/PLATFORMS.md`.
8. **Verify before reporting success**: run the checks in Section 6.

---

## 9. Where to read more

- `docs/ARCHITECTURE.md` — modules, UML diagrams, API, security model.
- `docs/PLATFORMS.md` — Windows/Linux/GPU plan, backend interfaces, packaging.
- `docs/SEARCH.md` — library search: chunks and anchors, ranking, recency, the
  optional embedding model, the API and its limits.
- `README.md` — feature overview and developer quick start.

---

## 10. Working on the code

Sections 0-9 are about installing and running. This section is about changing the code.

- **More than one agent.** Another session may be working in this repository. Take your own
  worktree (`git worktree add ..\rhapsode-<slug> feat/<slug>`) instead of `git switch` in a
  checkout someone else is using, never `git add -A` in a shared checkout, and run
  `.\scripts\check-ladder.ps1` when you finish.
- **Branches.** Cut `feat/<slug>` or `fix/<slug>` from `main`; merge to `main` only. Never
  push to `testing` or `stable`, and never create `known-good-*` tags - promotion is the
  user's decision, via `scripts/promote.ps1`. Details: `docs/BRANCHING.md`.
- **Tests.** `python -m unittest discover -s tests -v`. Quote the summary line in your
  report. The suite excludes the TTS weights, the film stack, pywebview and `winsdk`, so
  green CI does not prove the app runs - say which manual step you did instead of implying
  it was verified. The browser suite is separate: `pip install "playwright>=1.47"` and
  `python -m playwright install chromium`, then `python -m unittest tests.ui.test_smoke -v`.
  It boots its own server on a throwaway `MURMUR_HOME`, so it needs the runtime
  requirements, not just the test ones; on Windows, `set PLAYWRIGHT_CHANNEL=msedge` reuses
  the installed Edge instead of downloading Chromium. Those tests skip themselves when
  playwright is missing.
- **Report shape.** What changed (files), what you ran, what the output was, and what you
  did **not** verify. Never describe unverified work as working.
- **Data.** Never delete or rewrite the library directory, `*.db`, or downloaded weights to
  "fix" a problem; back up first and say so.
- **Search index.** `search.db` is derived data: safe to delete, rebuilt by the next
  pass. It is never migrated by hand. `murmur/search.py` and `murmur/semantic.py` must
  derive their paths from `config.HOME` / `config.MODELS_DIR` at call time (tests move
  them), `note_document()` only queues, and only `start_background()` may spawn the
  indexing thread. `onnxruntime` is imported lazily so the test suite never needs it.
  Details: `docs/SEARCH.md`.
- **Changelog.** `CHANGELOG.md` is a running history: add an entry under `## [Unreleased]` in the
  same commit as the change (Added / Changed / Fixed / Removed / Security), and move it under
  `## [<version>] - YYYY-MM-DD` when a version is cut. Then run
  `python scripts\changelog_render.py` - it mirrors a truncated copy into the `## Changelog` block
  at the bottom of `README.md`, and `tests/test_changelog.py` fails when that copy is stale. A
  GitHub release carries the detailed section, not the truncated one:
  `python scripts\changelog_render.py --release 0.2.0-alpha > notes.md` then
  `gh release create v0.2.0-alpha --notes-file notes.md`.
- **Scope.** Do not reformat or tidy files outside the task, and do not add dependencies
  without a reason in the commit body.

