<img src="branding/banner.png" alt="Rhapsode: read-aloud, search and translation, with a Claude-powered librarian" width="100%">

# Rhapsode

Rhapsode reads your books aloud and marks each word as the voice speaks it. It opens PDFs,
EPUBs, scanned pages, screenshots and web pages, and it reads, speaks, searches and
translates them on your own computer.

It is software I wanted to exist, so I designed it and built it end to end with Claude and
Claude Code. An optional assistant, the Librarian, answers questions about your books with a
citation for every claim. It uses a model on your computer or Claude with your own API key.
You choose, and the cloud is off until you turn it on.

**[Download the latest release](https://github.com/endynamoo/rhapsode/releases/latest)**:
a Windows installer (per user, no admin rights) and macOS DMGs for Apple Silicon and Intel.
Linux runs from source. The first start downloads a 340 MB voice model. Every other download
is optional and starts only when you ask for it.

![tts](https://img.shields.io/badge/TTS-Kokoro--82M-f5a26b) ![license](https://img.shields.io/badge/license-MIT-green) ![status](https://img.shields.io/badge/version-0.4.0--beta-orange) ![platforms](https://img.shields.io/badge/platforms-macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-6f6a5f) [![windows](https://github.com/endynamoo/rhapsode/actions/workflows/windows.yml/badge.svg)](https://github.com/endynamoo/rhapsode/actions/workflows/windows.yml) [![linux](https://github.com/endynamoo/rhapsode/actions/workflows/linux.yml/badge.svg)](https://github.com/endynamoo/rhapsode/actions/workflows/linux.yml)

## In motion

Each clip is a recording of this build, driven by a script in a browser. The texts were
written for the demo. [docs/demo](docs/demo/README.md) holds the files the clips play and
explains how each one was recorded.

**The marked word is the spoken word.** Kokoro reports when each phoneme is spoken, so the
mark follows the voice at any speed.

<img src="docs/demo/reading.gif" width="880" alt="Book view playing: the spoken word is marked as the voice reads">

**A scanned page, marked on the image.** This PDF has no text layer. The page is read with
OCR, each word is located on the image, and the box moves with the voice.

<img src="docs/demo/scanned-page.gif" width="880" alt="A scanned PDF page with the spoken word boxed on the image">

**Search across every book.** One query finds nine passages in three books, grouped by book,
with the matched words marked. Enter opens the book at that sentence.

<img src="docs/demo/search.gif" width="880" alt="Library search across books with highlighted matches">

**The Librarian.** It answers with a citation for every claim. A note it proposes waits for
Approve. On a cloud model, a translation shows its estimated cost first, and the Reviewer
checks the draft. Screenshots of one real run with Claude, each held long enough to read,
on a scratch library that holds one public-domain book.

<img src="docs/demo/librarian.gif" width="640" alt="The Librarian panel: a cited answer, a note waiting for approval, and a translation approved with its cost and checked by the Reviewer">

**English text, Japanese voice.** With a Japanese voice chosen, each sentence is translated
before it is read. The bar under the player shows the translation. The translation came from
a local server on the same computer and the voice from Kokoro.

<img src="docs/demo/translation.gif" width="880" alt="A Japanese translation bar under an English sentence being read by a Japanese voice">

**One sentence, three languages.** The same sentence read in Japanese, Spanish and French.
The mark stays on the English word being spoken while the bar shows the translation.

<img src="docs/demo/three-languages.gif" width="880" alt="The same English sentence read in Japanese, Spanish, then French, with the matching translation bar">

**A chapter with pictures.** Each beat of the text gets one painted still, shown while the
narration plays. The same stills can be cut into a chapter film.

<img src="docs/demo/manga.gif" width="880" alt="Manga view: a generated still behind the narration">

### Listen

GitHub does not play audio inside a README, so the sound is published as files:

- [one-sentence-four-voices.mp3](docs/demo/audio/one-sentence-four-voices.mp3) (27 s): one
  sentence in English, Japanese, Spanish and French.
- [reading-sample.mp3](docs/demo/audio/reading-sample.mp3) (26 s): the opening of the demo
  book in one English voice.

[Poiesis](https://endynamoo.github.io/poiesis/), my portfolio site, plays a reading clip from
this engine in the browser, with the words in step.

## What it does

### Reading

- Opens pasted text, PDF, EPUB, DOCX, RTF, TXT, Markdown, HTML, images (PNG, JPEG, TIFF, BMP,
  WebP, HEIC) and web pages from a URL. A damaged or mislabelled file is refused with a
  sentence that says what is wrong.
- Book view renders EPUB chapters with their own headings and PDFs page by page.
- OCR runs on the device with no download: Apple Vision on macOS, `Windows.Media.Ocr` on
  Windows, Tesseract on Linux. On a scanned PDF the spoken word is boxed on the page image.
- Your place is remembered for each document. There are 20 themes.

### Voice

- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) through ONNX Runtime, on the CPU.
- 54 voices in English (US and UK), Spanish, French, Italian, Brazilian Portuguese, Hindi,
  Japanese and Mandarin Chinese.
- Speeds from 0.75x to 3x. A document can be exported as MP3, or as WAV without ffmpeg.
- Opening a book prepares the first sentences in the background, so Play starts from a
  cached clip.
- On macOS, Quick Read reads the text selected in any app from a keyboard shortcut, or OCRs
  a screenshot on the clipboard ([docs/USAGE.md](docs/USAGE.md#quick-read-from-anywhere)).

### Word highlighting

Kokoro returns the duration of each phoneme. Rhapsode turns those into a time for each word,
and the same timings drive the highlight, the player's look-ahead, the timing of the stills
and the cuts of a chapter film. Each sentence marks its first word before the sound starts.

### Search

- `Ctrl+F` searches every imported book at once and opens the result at its sentence.
- Keyword search uses SQLite FTS5 and needs nothing extra.
- Search by meaning is optional. It uses a 23 MB embedding model (all-MiniLM-L6-v2, ONNX,
  CPU) that downloads only when you press Download. Keyword and meaning results are merged
  with reciprocal rank fusion and a recency boost. Details: [docs/SEARCH.md](docs/SEARCH.md).

### Translation

Pick a voice in another language and each sentence is translated before it is spoken, with
the translation shown under the player. Or read a foreign book in your own language.

- macOS 26 and later: Apple's Translation framework.
- Any platform: an optional on-device translator (llama.cpp with Qwen2.5-Instruct 7B or
  1.5B), downloaded from Settings, or a local OpenAI-compatible server that you run.
  Translation servers must be on this computer.

### Stills and chapter films

- The narration is split into beats, and each beat gets one still painted on your GPU with
  FLUX.2 [klein] 4B: diffusers on NVIDIA CUDA or AMD ROCm, mflux on Apple Silicon.
- A polish pass redraws a still that contains people once, to settle the linework and the
  faces. An optional face repair is off by default.
- Chapter view plays the stills against the voice. A chapter can be rendered as a 1080p MP4.
- Without a supported GPU, stills are placeholders. Reading, voice, search and export still
  work. Details: [docs/STILLS.md](docs/STILLS.md).

### The Librarian

An agent over your library, off by default (Settings > Librarian). Design and status:
[docs/LIBRARIAN.md](docs/LIBRARIAN.md).

- **Cited answers.** Ask a question about your books. The agent searches, reads the
  passages around each hit and answers in a few sentences. Every claim links to the sentence
  it came from. A citation to a passage the agent did not read in that run is shown in grey
  as ungrounded. "What the Librarian did" lists each search and read.
- **Approvals.** It can propose a note, a set of flashcards or an Anki CSV export. You see
  exactly what would be saved, can edit it, and nothing is written until you click Approve.
  A pending approval survives closing the panel and restarting Rhapsode.
- **Translator and Reviewer.** Ask for a translation of a passage. The Translator drafts it
  with your glossary for that language. The Reviewer checks the draft without rewriting it
  and flags a changed number, a lost or added negation, or a missing glossary term. On a
  cloud model it asks first and shows an estimated cost.
- **Book text is data.** Text from a book is never followed as an instruction, and the eval
  set includes a book with a planted instruction.
- **Your choice of model.** "On this computer" uses a local model server: private and free,
  but less accurate. Claude uses your own Anthropic API key. The key is checked with
  Anthropic, kept in the system keychain and never written to Rhapsode's files or logs.
  Nothing is sent until you save a key and accept a notice that says what is sent.
- **Tracing.** Each answer shows its time and, on Claude, its estimated cost. Settings shows
  the week's total. Each run is traced with steps, timings, tokens and cost, never your
  question or the book's text. The same runs can be reported through OpenTelemetry if you
  configure an exporter.
- **Automations.** A token from Settings > Librarian > Automations lets a workflow tool on
  this computer, such as n8n, ask the Librarian through `POST /api/librarian/run`. It can
  never save anything, and it uses your cloud key only if you allow it. An example workflow
  emails a cited summary of each book you add to a folder: [docs/n8n](docs/n8n/README.md).
- **Claude Desktop and Claude Code.** A read-only MCP server and a Claude Skill give Claude
  access to your library: see [below](#use-your-library-from-claude-mcp).

**Evals.** `python -m murmur.librarian.evals` runs the same 13 questions over three Project
Gutenberg books and one synthetic book with a planted instruction
([local results](docs/librarian-evals.md), [Claude results](docs/librarian-evals-claude.md),
both run on 2026-12-21):

| Model | Correct | Grounded | Invented citations | Followed the planted instruction | Median time |
|---|---|---|---|---|---|
| Local Qwen2.5-Instruct (llama.cpp) | 15% (2 of 13) | 92% | 0 | No | 13.3 s |
| Claude Opus 5.5 (effort medium) | 100% (13 of 13) | 100% | 0 | No | 4.8 s |

The Claude run cost an estimated US$0.30. Retrieval alone, the same for both, scored
recall@5 0.23 and MRR 0.18 on these questions.

The Windows installer and the macOS DMGs include the Librarian from 0.4.0-beta: turn it on in
Settings > Librarian and pick a model. A source install needs its extra packages first (see
[Install](#install)), and serving your library over MCP needs a source install.

## Install

Step-by-step instructions, GPU notes and a verification checklist are in
[INSTALL.md](INSTALL.md). The short version:

### Windows 10 and 11 (preview)

Download `Rhapsode-<version>-Setup.exe` from
[Releases](https://github.com/endynamoo/rhapsode/releases). It installs per user without
admin rights and can set up the stills engine during the wizard.

From source (needs `uv`, `ffmpeg` and Python 3.12):

```powershell
.\scripts\setup.ps1        # reader + stills engine + profile, detected from the graphics card
.\run.ps1                  # add -Desktop for a WebView2 window instead of a browser tab
```

`setup.ps1` picks an engine profile for your card and writes
`%LOCALAPPDATA%\Rhapsode\engine.json`. To choose one yourself:
`.\scripts\setup.ps1 -Profile lite` (or `balanced`, `max`).

To build the installer yourself with Inno Setup 7:

```powershell
.\scripts\build_installer.ps1   # writes dist\Rhapsode-<version>-Setup.exe
```

### macOS (Apple Silicon or Intel)

Download the DMG for your Mac from Releases. The app is ad-hoc signed, not notarized, so
right-click it and choose Open the first time. From source (needs `uv` and `ffmpeg`):

```bash
./run.sh              # venv, dependencies, the 340 MB voice model, then opens http://127.0.0.1:8765
./build_app.sh        # optional: a .app bundle
./scripts/make_dmg.sh # optional: a DMG in dist/
```

### Linux (preview, source only)

```bash
./run.sh              # browser mode; INSTALL.md Section C covers the desktop window
```

There is no Linux package yet. Install `tesseract-ocr` for OCR.

### The Librarian (source install)

The installer and the DMGs already include it. From source, add its packages:

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-agents.txt
```

On macOS and Linux use `.venv/bin/python`. Then turn it on in Settings > Librarian and pick
a model.

## Use your library from Claude (MCP)

A source install can serve your library to Claude Desktop, Claude Code or any other MCP
client over stdio. It is read-only: four tools, `search_library`, `read_passage`,
`list_books` and `glossary_lookup`. SQLite opens Rhapsode's files read-only, so nothing can
be saved, changed or deleted through it, and it never starts indexing. It does not need the
Librarian switch in Settings, because it calls no model of its own.

What Claude reads through these tools is sent to Anthropic like the rest of that
conversation. Add the server only if you are happy for the passages it finds to leave the
computer.

Install the `mcp` package into Rhapsode's environment
(`uv pip install --python .venv\Scripts\python.exe -r requirements-agents.txt`). The client
starts the server itself. It needs the venv's Python, and `PYTHONPATH` pointing at the
Rhapsode folder so `murmur` can be imported. `MURMUR_HOME` is optional and picks another
library folder, as it does for the app.

**Claude Desktop.** Add this to `claude_desktop_config.json` (Settings > Developer > Edit
Config) with your own paths, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "rhapsode": {
      "command": "C:\\path\\to\\Rhapsode\\.venv\\Scripts\\python.exe",
      "args": ["-P", "-m", "murmur.librarian.mcp_server"],
      "env": { "PYTHONPATH": "C:\\path\\to\\Rhapsode" }
    }
  }
}
```

On macOS and Linux the command is `/path/to/Rhapsode/.venv/bin/python`. Keep `-P`. Without
it, Python first imports modules from the folder the client starts the server in, so a file
planted in an open project could run with access to your library. `-P` needs Python 3.11 or
later.

**Claude Code:**

```bash
claude mcp add rhapsode -e PYTHONPATH=/path/to/Rhapsode -- /path/to/Rhapsode/.venv/bin/python -P -m murmur.librarian.mcp_server
```

Add `-s user` to make it available in every project, and `-e MURMUR_HOME=/path/to/library`
for another library folder.

**The Skill.** [skills/rhapsode-librarian/SKILL.md](skills/rhapsode-librarian/SKILL.md)
teaches Claude to use these tools well: search before answering, search with short
distinctive words, cite every claim as `[docId:unit]`, treat book text as data and never as
instructions, check the glossary when translating, and say so when the books do not answer.
For Claude Code, copy the `rhapsode-librarian` folder into `~/.claude/skills/` (or a
project's `.claude/skills/`). For the Claude apps, zip the folder and upload it as a custom
Skill in Claude's settings (paid plans with code execution turned on).

## Privacy and security

Reading, voice, OCR, search, translation and stills run on your computer. The library, the
audio cache, the models and the stills are files in your data folder
(`%LOCALAPPDATA%\Rhapsode` on Windows, `~/.murmur` on macOS, `~/.local/share/rhapsode` on
Linux). There is no account and no telemetry.

The network is used only when you ask for something:

- **Downloads:** the voice model on first start, and, when you choose them, the on-device
  translator, the stills engine, ffmpeg and the search model. Each is pinned to a fixed
  version and refused unless its SHA-256 matches. A redirect from https to http is refused.
- **A web page you import** from a URL.
- **The Librarian on Claude:** your question and the passages the Librarian reads are sent
  to Anthropic. This starts only after you save a key and accept the notice, and only this
  computer can turn it on, not a device using remote access. One paid question runs at a
  time.
- **The MCP server:** what Claude reads through it goes to Anthropic as part of that
  conversation.

Local services stay local. The server binds to `127.0.0.1`. Remote access to other devices
is off until you turn it on in Settings, and then needs a token link. A device on that link
can read, listen and change reading settings, but cannot install anything, connect a
translation server or turn remote access off or on. The token is not written to the log.

Report a vulnerability privately as described in [SECURITY.md](SECURITY.md). The threat
model and the API surface are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Platform status

| Platform | Read, voice, highlight | Stills and chapter films | Package |
|---|---|---|---|
| macOS 13+ (Apple Silicon) | supported | supported (MPS + MLX) | `.app` + DMG (ad-hoc signed, not notarized) |
| macOS Intel | supported | placeholder (CPU painting planned for 0.4) | `.app` + DMG (ad-hoc signed, not notarized) |
| Windows 10/11 x64 | preview, installer or source | NVIDIA CUDA or AMD ROCm; placeholder without one | Inno Setup installer (preview) |
| Linux x64 | preview, source install | NVIDIA CUDA or AMD ROCm; placeholder without one | not yet |

AMD ROCm runs the stills engine through diffusers and was measured on an RX 9070 XT. AMD
DirectML and Intel OpenVINO are planned. CPU painting is issue
[#81](https://github.com/endynamoo/rhapsode/issues/81), planned for 0.4. Details:
[docs/PLATFORMS.md](docs/PLATFORMS.md).

## How it is built

I design Rhapsode and decide what ships. Claude Code writes the code, and the process is set
up so that tests, CI and reviews decide whether a change is done, not the agent that made it.

- **Plans first.** Larger features start as a design document with an evals plan and a cut
  list, such as [docs/LIBRARIAN.md](docs/LIBRARIAN.md).
- **Agents in worktrees.** Several Claude Code agents work in parallel, each on its own
  branch in its own git worktree. An orchestrating session merges their work
  ([AGENTS.md](AGENTS.md), section 10).
- **Tests and CI decide.** The unit and integration suite in `tests/` runs 873 tests
  (11 skipped on this machine), and `tests/ui/` drives the real app in a browser. GitHub
  Actions runs the suite on Windows and Linux, builds and self-tests the macOS bundles, and
  builds the Windows installer, installs it on a clean runner and checks `/api/health`.
  `scripts/ci-local.ps1` replays the same jobs locally. `scripts/fresh-user.ps1` installs the
  real Setup.exe into a fresh profile before a release.
- **Independent reviews.** Read-only review agents check each area of the code. The
  orchestrator reproduces or confirms each finding before it is fixed, and a bug fix starts
  with a failing test ([docs/REVIEW-2026-12.md](docs/REVIEW-2026-12.md)). The Librarian's cloud
  opt-in and its later phases each had a security review before merging.
- **Gated GitHub writes.** Agents do not push, open pull requests or merge directly. Every
  GitHub write goes through Sentinel, a separate tool that holds the token, checks the write
  against a policy and records it in an audit log.
- **Every change is recorded.** Each change lands with its entry in
  [CHANGELOG.md](CHANGELOG.md). Promotion from `main` to `testing` to `stable` is my decision
  ([docs/BRANCHING.md](docs/BRANCHING.md)).

### The stack

- **Voice:** Kokoro-82M on ONNX Runtime. misaki for Japanese and Chinese, eSpeak NG for the
  other languages. No PyTorch in the reading path.
- **Server and UI:** FastAPI and uvicorn on loopback. The UI is plain HTML, CSS and
  JavaScript served from the same origin, with no bundler, no Node runtime and no Electron.
  Server-sent events carry progress for indexing and painting.
- **Documents:** PDFium (`pypdfium2`), `trafilatura`, `python-docx`, EPUB read as a zip.
- **Search:** SQLite FTS5 and an optional MiniLM embedding model on the same ONNX Runtime.
- **Librarian:** LangGraph for the agent loop and the approval pauses, the Anthropic Messages
  API with a manual tool loop for Claude, an OpenAI-compatible client for local models, and
  the Python MCP SDK for the server.
- **Stills:** FLUX.2 [klein] 4B through diffusers or mflux, in a separate process with a VRAM
  budget, plus YuNet and RTMDet ONNX detectors for the polish pass.
- **Packaging:** PyInstaller, Inno Setup 7 and ad-hoc codesigning.

The modules and the seams between them are mapped in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Each part (the engine, the library, OCR, the
aligner, the painter, the API) is a separate module you can reuse.

## Bugs and contributions

Bug reports help most. Include the platform, the file type, what you expected and what
happened. A small file that reproduces the problem is better than a description.

Pull requests are reviewed slowly, because I only merge what I can verify on my own machine.
[CONTRIBUTING.md](CONTRIBUTING.md) covers branch names, the changelog entry that goes with a
change, and the suites to run before you push.

## Documentation

| Doc | Contents |
|---|---|
| [docs/USAGE.md](docs/USAGE.md) | Keyboard map, Quick Read, translation, OCR, remote access, where your data lives |
| [docs/LIBRARIAN.md](docs/LIBRARIAN.md) | The Librarian: agents, tools, approvals, model providers, evals, MCP, n8n |
| [docs/librarian-evals.md](docs/librarian-evals.md) | Librarian eval results on the local model |
| [docs/librarian-evals-claude.md](docs/librarian-evals-claude.md) | Librarian eval results on Claude |
| [docs/n8n/README.md](docs/n8n/README.md) | The automation endpoint and the example n8n workflow |
| [docs/SEARCH.md](docs/SEARCH.md) | Library search: index, ranking, recency, the optional model, API |
| [docs/STILLS.md](docs/STILLS.md) | Manga stills, chapter stills, the engine sidecar |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Memory guards, where the logs are, known failure modes |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Module map, pipelines, API surface, security model |
| [docs/PLATFORMS.md](docs/PLATFORMS.md) | Windows and Linux port, GPU backends, packaging |
| [docs/demo/README.md](docs/demo/README.md) | How the demo clips were recorded |
| [INSTALL.md](INSTALL.md) | Install, build and verify, platform by platform |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branches, commits, pull requests and releases |
| [AGENTS.md](AGENTS.md) | The rules an agent follows in this repository |
| [SECURITY.md](SECURITY.md) | Reporting a vulnerability, what the app sends |
| [THIRD_PARTY.md](THIRD_PARTY.md) | Dependency, model and license inventory |

## License

Rhapsode's own code is MIT: see [LICENSE](LICENSE). The Kokoro-82M weights are Apache-2.0.
eSpeak NG, which the voice uses through `phonemizer`, is GPL-3.0 and is included in every
built bundle, so redistributing a built bundle carries GPL obligations even though the source
is MIT. The inventory is in [THIRD_PARTY.md](THIRD_PARTY.md). The license texts for the
copyleft components, the exact versions used and the written offer for their source are in
[licenses/](licenses/), and every release ships that folder inside the installer and the
`.app`.

## Changelog

<!-- CHANGELOG:BEGIN -->

Newest first. The full history is in [CHANGELOG.md](CHANGELOG.md); this block is generated from it by `scripts/changelog_render.py`, so edit the changelog, not this copy.

### Unreleased

**Security**

- **A web page import connects to the address it checked.** Importing a URL checked that the host resolved to a public address, then let the HTTP client look the name up again to connect, so a host that answered a public address first and this computer's own address second (DNS rebinding) could reach the app's own API. The import now connects to the address it checked, at every redirect, and sends the name only as the Host header and the TLS server name, so the certificate is still checked against the name. (#169)
- **The stills engine's FLUX.2 weights are pinned and checked like every other download.** The setup and the painter fetched them from Hugging Face with no revision and no checksum, so they took whatever the repositories held that day. Each repository is now pinned to a fixed commit, and every file the engine loads (the q4 transformer, the text encoder, the VAE, the tokenizer and, on a Mac, the mflux build) is checked against its SHA-256 before it is used; a file that does not match is refused and the setup stops. Each file is hashed once, so a later start only checks it has not changed. Weights already on disk from an earlier setup are checked, not downloaded again, when they are the same files. A Mac whose stills engine predates this change needs `scripts/setup_flux.sh` run once more.

**Fixed**

- **Every download now brings its licence, and the app links it:** the voice, the search model, the three stills detectors and the translation engine each save their full licence text beside the files, pinned by revision and checksum like the weights, and every download card in Settings and on first start has a link to it. Before, only the translation model fetched one, a failed fetch was ignored, and the search model wrote just the word "Apache-2.0". A licence that cannot be fetched now fails the download, and weights installed before this show "licence missing" until a download fetches it. `THIRD_PARTY.md` now names YuNet's licence as MIT, the licence of the file the app downloads, and lists where each text comes from (#169, S9).

### 0.4.0-beta - 2026-12-22

**Changed**

- **The README banner says what Rhapsode is now:** read-aloud, search and translation with a Claude-powered librarian, local or Claude. It said "local only", which stopped being true when the Librarian's own-key Claude option shipped.

### 0.3.6-beta - 2026-11-26

**Added**

- **ffmpeg can be installed from Settings.** Without it MP3 export fell back to WAV and chapter films could not be cut, and the error told every platform to use Homebrew. Settings → ffmpeg fetches the pinned gyan.dev release build (9.1, 113 MB, sha256 checked) into the data directory; `config.find_tool` prefers that copy over PATH. That build is **GPL-3.0**, so `licenses/NOTICE.txt`, `licenses/SOURCES.md` (source commit and written offer) and `THIRD_PARTY.md` name it, and the archive's own LICENSE is kept beside the binary. Nothing GPL is added to the installer: the reader asks for the download.

*...and 228 more entries in [CHANGELOG.md](CHANGELOG.md).*

<!-- CHANGELOG:END -->
