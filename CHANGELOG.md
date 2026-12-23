# Changelog

Notable changes to Rhapsode, newest first. Versions are the app's own
(`murmur.__version__`); `known-good-*` tags are checkpoints of the `stable`
branch and do not get a heading here.

The format follows Keep a Changelog. Add an entry under `## [Unreleased]` in the
same commit as the change, grouped Added / Changed / Fixed / Removed / Security and
phrased for a user, not for a diff reader.

## [Unreleased]

### Added

- **Stills paint on the CPU.** A machine with no usable graphics card used to get
  placeholder cards in Cinema. The CPU profile (Settings → Stills engine → CPU, chosen
  automatically when there is no GPU) now paints real FLUX.2 [klein] stills there, at
  512x288 in two steps: about three minutes each on four fast cores, with about
  13.4 GiB of free memory needed while the model is loaded. Settings says what a still costs
  before the first one starts, then this machine's own time once it has painted one. On this
  profile each scene is painted once (no character reference, repaint, polish or face
  repair), Scenes ahead is turned off, and the painter runs below normal priority so the
  narration does not stutter. Set up from Settings installs the CPU build of torch and the
  same pinned weights as the GPU profiles. (#81)
- **Cinema shows what the painter is doing, and can cancel it.** While a still paints,
  Cinema says whether it is reading the prompt, on step 1 or 2, or finishing, with the time
  spent, and the bar fills by step instead of sliding. A Cancel button drops the book's
  queued scenes and stops the still in hand within moments, not at the end of its step;
  cancelling a chapter film stops its still the same way. (#81)

### Removed

- **OpenCV is no longer a dependency.** It was there for two calls: YuNet face detection
  for the polish pass, and image resizing. Face detection now runs through onnxruntime like
  the other two detectors, at each still's own size and with the same decoding OpenCV used,
  and resizing is done in numpy the same way. The wheel was 162 MB installed (the 39 MB of
  FFmpeg inside it was already stripped from builds); its licence notice is gone from
  `licenses/` too. (#84)

### Security

- **A web page import connects to the address it checked.** Importing a URL checked that the
  host resolved to a public address, then let the HTTP client look the name up again to
  connect, so a host that answered a public address first and this computer's own address
  second (DNS rebinding) could reach the app's own API. The import now connects to the
  address it checked, at every redirect, and sends the name only as the Host header and the
  TLS server name, so the certificate is still checked against the name. (#169)
- **The stills engine's FLUX.2 weights are pinned and checked like every other download.**
  The setup and the painter fetched them from Hugging Face with no revision and no checksum,
  so they took whatever the repositories held that day. Each repository is now pinned to a
  fixed commit, and every file the engine loads (the q4 transformer, the text encoder, the
  VAE, the tokenizer and, on a Mac, the mflux build) is checked against its SHA-256 before it
  is used; a file that does not match is refused and the setup stops. Each file is hashed
  once, so a later start only checks it has not changed. Weights already on disk from an
  earlier setup are checked, not downloaded again, when they are the same files. A Mac whose
  stills engine predates this change needs `scripts/setup_flux.sh` run once more.

### Fixed

- **Settings shows how long the last still took.** The line was read from a record nothing
  ever wrote, so it never appeared.
- **`python murmur/fluxgen.py` runs.** Run as a script, it found `murmur/profile.py` in place
  of Python's own `profile` module and torch failed to import. The app always ran it the
  other way, so only a hand-run ever hit this.
- **`scripts\setup_engine.ps1 -DryRun` changes nothing.** It still wrote the marker that
  makes Settings say the stills engine is installed, even though a dry run fetches nothing.
- **Every download now brings its licence, and the app links it:** the voice, the search
  model, the three stills detectors and the translation engine each save their full licence
  text beside the files, pinned by revision and checksum like the weights, and every download
  card in Settings and on first start has a link to it. Before, only the translation model
  fetched one, a failed fetch was ignored, and the search model wrote just the word
  "Apache-2.0". A licence that cannot be fetched now fails the download, and weights installed
  before this show "licence missing" until a download fetches it. `THIRD_PARTY.md` now names
  YuNet's licence as MIT, the licence of the file the app downloads, and lists where each
  text comes from (#169, S9).
- **The licence notice names the versions a release actually ships.** Release builds
  installed whatever PyPI had that day, while `licenses/SOURCES.md` named the versions
  someone had checked by hand, and they had drifted: a fresh install picks up `pillow-heif`
  1.9.0, which bundles libheif 1.23.7, not the 1.23.6 the notice named. The Windows
  installer and both macOS bundles are now built from exact per-platform pins in
  `constraints/`, generated by `scripts/release_lock.py`; `SOURCES.md` lists every package
  at the version in those pins, and a build whose packages differ from them, or from the
  notice, fails in CI instead of being released (issue #169, S12).
- **The Apple Silicon DMG is held to an onnxruntime that supports macOS 13.** An unpinned
  build could take onnxruntime 1.32.0, which publishes wheels for macOS 14 and later only, while the app declares
  macOS 13. The lock holds both macOS builds to onnxruntime 1.23.2, the newest with
  macOS 13 wheels; Windows keeps 1.32.0.

## [0.4.0-beta] - 2026-12-22

The Librarian: ask a question about your books and get a short answer in which every claim
links to the sentence it came from. It runs on the model on this computer or, if you choose,
on Claude with your own API key, and it saves notes and flashcards or translates only after
you approve. Also in this release: the fixes from a full read-through of the code, safer
downloads and remote access, and a search index that rebuilds once after the update.
Windows is the tested platform: this installer was built and checked on Windows, and the
Librarian was checked inside the packaged app. The macOS bundles are built and checked by CI
but have not been tried on a Mac in this release; Linux runs from source. The MCP server
for Claude Desktop and Claude Code needs a source install.

### Changed

- **The README banner says what Rhapsode is now:** read-aloud, search and translation with a
  Claude-powered librarian, local or Claude. It said "local only", which stopped being true
  when the Librarian's own-key Claude option shipped.

### Added

- **The Librarian (off by default, Settings > Librarian).** Ask a question about your books and
  get a short answer in which every claim links to the sentence it came from; open "What the
  Librarian did" to see each search it ran. It uses the model server on this computer. A
  citation the Librarian did not actually read is greyed out instead of trusted, and text
  inside a book is never followed as an instruction.
- **The Librarian can save notes and flashcards, and translate, with your approval.** Ask it
  to note a passage, make flashcards from what it read, or export a deck for Anki: it shows
  you exactly what it would save, which you can edit, and nothing is written until you click
  Approve. A question waiting on you is still there when you reopen the panel, and after
  Rhapsode restarts. Ask for a
  translation of a passage and the Translator drafts it (using your glossary for that
  language) while the Reviewer checks it without rewriting it: a changed number, a lost or
  added "not", or a missing glossary term is marked for you to check. With a cloud model, a
  translation costs two more calls, so it asks first and shows an estimate.
- **Use your library from Claude Desktop or Claude Code (MCP).** A source install can serve
  your books to an MCP client: Claude can search them, read passages around a result, list
  them and look up your glossary, and cite what it finds. It is read-only (Rhapsode's files
  are opened read-only by SQLite itself), never starts indexing, and works while Rhapsode is
  open. A Claude Skill (`skills/rhapsode-librarian`) teaches Claude to search first, cite
  every claim and treat book text as data. What Claude reads this way is sent to Anthropic.
- **See what the Librarian spent, and let n8n ask it.** Each answer shows how long it took
  and, on a cloud model, about what it cost; Settings shows the week's total. Every run is
  traced (steps, timings, tokens, cost, never your question or the book's text), and the
  same runs are reported to OpenTelemetry if you set it up. Under Settings > Librarian >
  Automations, a token lets a workflow tool on this computer, such as n8n, ask the
  Librarian; it can never save anything, and uses your cloud key only if you allow it.
  An example n8n workflow emails a cited summary of every book you drop into a folder.
- **Local or cloud AI for the Librarian is your choice.** Settings > Librarian model: "On this
  computer" (private, free, less accurate) or Claude with your own API key (much better answers;
  your question and the passages it reads are sent to Anthropic). The key is checked with
  Anthropic, then kept in the system keychain (Windows Credential Manager, macOS Keychain, Linux
  Secret Service), never in Rhapsode's files or logs, and is never shown again. Nothing is sent
  until you have saved a key and accepted a notice that says what is sent, and only this
  computer, not a remote device, can turn the cloud option on.

### Security

- **Nothing of an interrupted Librarian answer stays on disk.** If Rhapsode is closed or
  crashes mid-answer, the next start removes what that run had stored. Traces and
  OpenTelemetry spans keep error types only, never their messages, and never a tool name the
  model made up. The MCP launch command uses Python's `-P`, so a file planted in a project
  folder cannot be imported by the server.
- **Imported web pages are cleaned with a patched HTML sanitizer** (`lxml_html_clean` 0.4.7 or
  later), which closes two ways script could survive cleaning.
- **Saved Librarian questions hold plain data only.** A question waiting for approval is kept
  in `librarian.db` in your data folder, read back with a strict setting that refuses to
  rebuild any program object named in the file, so a tampered file cannot run code.
- **The Librarian's answers, proposals and notes are never kept in the browser cache,** and
  only one question at a time can run on a cloud model, so a stuck page or script cannot start
  many paid requests at once.
- **A device using the remote-access link can read, listen and change reading settings,
  but cannot install or reconfigure anything.** Downloads (voice, translation model,
  stills engine, ffmpeg, search model), connecting a translation server, restarting the
  engine and switching remote access itself are now refused unless they come from this
  computer.
- **Every download is checked against a pinned checksum before it is used.** The
  translation engine for macOS and Linux, the Kokoro voice, the search model and the
  face and pose detectors were checked by size at most, and some were fetched from a
  moving branch. Each is now pinned to a fixed version and refused unless its SHA-256
  matches, and a redirect that would drop from https to plain http is refused.
- **The remote-access token is no longer written to the log.** With remote access on, the
  addresses printed at startup carried the token, and the installed app writes that output
  to `app.log`, the file people attach to bug reports. The addresses are printed without
  it; the token stays in Settings and the private token file.
- **A translation server set through `MURMUR_TRANSLATE_URL` must be on this machine,** like
  one saved in Settings. An address elsewhere is now ignored instead of receiving the book.
- **The engine sidecar answers only this machine.** It has no token of its own, so started
  by hand on a wider address it now refuses every other device.
- **A remote token set in `MURMUR_TOKEN` must be at least 16 characters,** and a new token
  file is private from the moment it is created.
- **Markup inside an EPUB is never served as a live page.** The route that hands a chapter
  its images and stylesheets also served the book's own `.xhtml` files as they were, on the
  app's address, so a script in a book opened in its own tab could read the library and the
  settings. Book markup now comes back as plain text, and every file from inside a book
  carries a policy that forbids script and network access.
- **An EPUB that expands to gigabytes is refused instead of filling memory.** Upload size
  limited the compressed file only; a small book could unpack one part to tens of gigabytes.
  Each part is now checked against 64 MB, and the whole book against 768 MB unpacked, with
  a message saying which.
- **A saved translation server must be on this machine.** Connecting one already required a
  local address, but the setting could be written directly, after which every sentence was
  sent wherever it pointed. A saved address that is not local is now ignored.
- **The translation engine's archive is unpacked safely.** On macOS and Linux the
  llama.cpp download was extracted with no filter, so a tampered archive could write
  outside its folder.
- **The engine sidecar refuses requests from other websites.** `python -m murmur.engine_api`
  listens on this machine only, but a web page open in the browser could still send it
  requests to repaint or delete film files. It now checks where a request came from, as
  the main app does.
- A style block in an EPUB chapter could be closed early with `</STYLE>` in capitals.
  Harmless under the chapter's policy, now closed off as well.

### Fixed

- **The Windows and macOS installers include the Librarian.** Its packages are an optional
  install, and a missing one only hides the panel, so a build that left them out looked fine
  and shipped no Librarian. Both builds now install them, the Windows build refuses to start
  without them, and both run `Rhapsode --check-librarian`, which answers one question in the
  packaged app with a canned model in a throwaway folder, before anything is published. The
  Windows installer build also installs the language extra it requires, which had made that
  CI job fail since 0.3.6-beta. The MCP server stays a source-install feature.
- **Claude no longer fails on questions that need several searches.** A question that used
  the Librarian's last search round ended in an error from Claude, because the next request
  changed what came before Claude's earlier reasoning. Every request now repeats the previous
  one exactly, the Librarian may search up to six rounds, and a failed run's trace keeps its
  HTTP status for diagnosis.
- **An open window hears quick-read requests again.** The connection a window keeps open for
  them failed every time after a restructuring; it now works and has its own test.
- **The Librarian can answer about a book added a moment ago.** A new book waits to be indexed
  until you open search or restart; asking the Librarian now starts indexing too, and until it
  finishes the answer names the books it could not search yet instead of saying they are not in
  your library.
- **A Librarian question always ends.** Each request to Claude now gives up after 60 seconds and
  a whole question after 150, with a message, where a stalled connection could keep the panel
  waiting for many minutes.
- **Quitting while a sentence is being spoken no longer raises an error,** a failed audio
  write no longer leaves temporary files behind, and the voice download screen can no
  longer freeze when the voice is already installed.
- **Stills keep painting on Linux and macOS after the app was closed mid-paint.** The
  painter's lock was never cleared there, so the next session reported "another painter
  is running" for good. It is also kept in the app's data folder, not your home folder.
- **Repainting a scene no longer loses the picture you had** when the painter returns
  without a new image; the old still is put back and the reason is shown.
- **The retry for a still with panel borders really repaints,** two requests for the same
  scene no longer paint it twice, and a stuck video encode stops after an hour or when
  you cancel instead of holding up every later chapter.
- **Chapter videos burn their subtitles in from any folder,** including one with an
  apostrophe in its name, and the word highlight starts with the first word instead of
  running ahead of the voice.
- **Deleting the search index while Rhapsode runs no longer breaks search until restart.**
  The new, empty index never got its tables, and the error was hidden as "no results".
  Real index errors are now reported instead of looking like an empty search.
- **Search rebuilds its index once after this update.** The index format changed so a
  passage can be cited reliably; reading history is kept.
- **Connecting Ollama (or any server with named models) in Settings now translates.** Only
  the address was saved, so requests went out with a placeholder model name the server
  refused. The model it offered is saved with the address; for a server connected before
  this, the app asks it once.
- **Translation no longer fails at random while the app looks for a server.** Finding a
  server briefly cleared the address other sentences were being sent to.
- **A translation made by the fallback engine is cached as the fallback's,** so fixing or
  replacing the first engine is not undone by its old cached sentences.
- **Books in Russian, Greek, Korean, Arabic, Hebrew and Hindi can be imported.** Only
  Latin letters, digits and Japanese or Chinese characters counted as readable, so these
  books were refused as "Nothing readable was found". The Devanagari danda and the Arabic
  question mark and full stop now end a sentence.
- **Text in angle brackets and leading numbers are kept in PDFs, EPUBs and text files.**
  Markdown clean-up ran on every format, so "<b and c>" vanished and "1." was dropped;
  it now runs only on markdown and pasted text.
- **An RTF file with emoji or other characters beyond the basic plane imports** instead
  of failing to save.
- **Translated dialogue keeps its quotation marks.** Quotes were stripped from both ends
  of every translation; now only a pair wrapping the whole answer is removed.
- **The translation engine downloads on 64-bit ARM Linux.** It pointed at an archive
  name llama.cpp does not publish; it now fetches the Ubuntu ARM build.
- **A face-detector download no longer blocks other detection,** and a stalled one
  times out instead of hanging.
- **A quick read from the clipboard reaches open tabs at once,** instead of sometimes
  waiting for the next 20-second keep-alive, and saving it no longer pauses audio that is
  playing. Text over 5 MB is refused with a clear message.
- **The word mark follows the voice through numbers, dates and prices.** Kokoro reports when
  each sound is spoken, but a word like "1984," or "$3.50" is spoken as several words, and any
  sentence holding one fell back to guessing every word's time from its length - so the mark
  drifted ahead of or behind the voice for the whole sentence. Each word is now matched to the
  sounds it actually produced, so "In 1984, Dr. Smith paid $3.50" is marked word for word, and
  a dash that is not spoken is never the marked word. Clips cached before this are made again
  the next time they are read.
- **A missing voice model is reported before the TTS package is imported.** The engine imported
  `kokoro_onnx` first, so on a machine without the runtime stack the reader saw a
  `ModuleNotFoundError` instead of the actionable "Download it again" advice. CI runs the suite
  without `kokoro-onnx`, which is how this surfaced.
- **A short paste now says what it needs.** The button disabled below three words while the
  handler silently rejected anything under ten characters, so `a b c` looked ready and then did
  nothing when clicked (issue #148). Both use one rule now, and the hint reads
  "2 of 3 words - a sentence or two is enough".
- **Languages chosen for your own translation server are remembered.** The setting is a
  list, and the settings store dropped every list, so the choice never saved.
- **A translator that breaks no longer stops the reading.** If the on-device translator
  could not start (a large model on a small machine), every foreign sentence failed with
  "Internal Server Error" and playback stopped. The sentence is now read as written, with
  a note saying why it was not translated, and a start that times out no longer leaves a
  llama-server running in the background for the next attempt to duplicate.
- **Importing a scanned PDF no longer freezes the app.** The page-by-page text recognition
  ran on the thread that serves everything else, so reading aloud, the status checks and
  every other request waited for it. Clipboard OCR had the same problem.
- **Opening a scanned page cannot fail on its own cache.** The page image and its word
  boxes render the same page at once and used to collide on one temporary file.
- **Repainting a scene keeps the old picture if the repaint fails,** and says why
  (out of memory, engine stopped) instead of a bare server error.
- **A chapter film that fails or is cancelled cleans up after itself.** Its scene clips,
  subtitles and narration - gigabytes for a long chapter - stayed on disk until the book
  was deleted. Cancel now also stops the narration instead of finishing every sentence
  first, and a still that failed inside a film render no longer leaves Cinema on
  "Painting...".
- **A PDF that fails part-way reports the real reason on Windows.** The file stayed open,
  so cleaning it up raised a permission error that replaced the actual message.
- **An interrupted ffmpeg install no longer replaces a working ffmpeg.** A half-unpacked
  copy was used as soon as its file existed; it now counts only once the install finishes.
- **A search model download that is cut short is not kept.** A connection that closed early
  left a short model file that counted as present and could not be repaired from Settings.
- **Stills switch from placeholders once the engine finishes installing,** instead of after
  a restart, and a painter that is running reports its own error instead of a misleading
  "close the other GPU job".
- **A book imported while the search index finishes is still indexed.**
- **Cancelling an export that is waiting its turn stops it before it starts.**
- **A sentence fetched for one book can no longer play in another.** A sentence still being
  prepared when you opened another book (or changed voice, or turned translation on or off)
  was kept as the new book's sentence at the same position, so it played the old book's
  audio with its word marks over the new text.
- **A search result in the book you are listening to moves the voice, not just the mark.**
  The old sentence kept playing with its timings drawn across the new one, and the sentence
  after it - not the one you chose - played next.
- **On a PDF page, the word box no longer sits one word too far.** A sentence that starts
  with a dash, a quotation mark or a bullet shifted every box after it for the whole
  sentence.
- **With translation on, the page caption and the word box each follow their own text.**
  The caption shows the translation and the box marks the original; each was given the
  other's position.
- **Late answers no longer land in the wrong place:** a slow PDF page's word boxes on
  another PDF, a stills prefetch on another book's scene, or the first of two books
  clicked quickly opening instead of the second.
- **An export is saved once.** A slow status check could save the file twice, the second
  attempt failing with "The export file could not be read".
- **A setting that fails to save is not announced as changed,** and the ffmpeg and stills
  setup buttons no longer stay greyed out after a failed or lost download.

## [0.3.6-beta] - 2026-11-26

The first release since 0.3.4-beta: the 23 findings from a full read of the code, on-device
translation that works on a first install, the stills engine offered at first start, and
ffmpeg installable from Settings. Windows is the tested platform; the release notes state
what still needs a Mac, a Linux machine and an Intel GPU.

### Added

- **ffmpeg can be installed from Settings.** Without it MP3 export fell back to WAV and
  chapter films could not be cut, and the error told every platform to use Homebrew. Settings
  → ffmpeg fetches the pinned gyan.dev release build (9.1, 113 MB, sha256 checked) into the
  data directory; `config.find_tool` prefers that copy over PATH. That build is **GPL-3.0**, so
  `licenses/NOTICE.txt`, `licenses/SOURCES.md` (source commit and written offer) and
  `THIRD_PARTY.md` name it, and the archive's own LICENSE is kept beside the binary. Nothing
  GPL is added to the installer: the reader asks for the download.
- **The stills engine is offered on first start, not discovered inside Cinema.** A machine
  with a supported GPU used to meet Manga as "no stills engine" with advice to run a
  PowerShell script. The first-run sequence now ends with a third card - after the voice and
  translation - offering *Set up the stills engine, about 16 GB, one time*: one tick, the
  same script the installer's optional task runs, its output on screen, and Settings →
  Stills engine to start it again. A machine with no usable GPU is not offered it, because
  a placeholder is the right answer there.
- **Translation works on a first install, without installing anything else.** Until now a
  foreign voice needed a model server you already ran (llama.cpp, LM Studio, Ollama), so a
  fresh install answered "Translation is not set up on this machine" the first time someone
  chose one. The first start now offers a one-time download of an on-device translator -
  llama.cpp plus Qwen2.5-Instruct, 4.5 GB, or a 1.1 GB smaller model - fetched only when the
  box is ticked, with the same progress the voice download uses. Settings -> Translation can
  start it again at any time. Nothing leaves the computer.
- Settings -> **Send these to my server** routes individual languages to a server you run,
  for the ones the bundled model cannot do. Hindi is measured and stated as such: Spanish,
  French, Japanese and Chinese read well, Hindi needs that server (or reads the original
  text with an accent).
- Translation requests now carry a token cap and, for the bundled server, a repetition
  penalty. At temperature 0 an unstable decode repeated one clause until the context ended -
  measured on Japanese and Hindi - which is a read that never finishes.
- **Hindi is refused rather than answered.** Every bundled model measured produced fluent
  nonsense in Hindi (issue #150), and Rhapsode would read that aloud. A Hindi voice now says
  plainly that Hindi needs a model server you run, and reads the original text with the
  voice's accent until one is connected. The translation cache key also carries the backend,
  so a sentence cached from one engine is never served after switching engines.
- **A machine with no Python can still set up stills.** The Windows installer now carries `uv` (MIT, sha256 pinned), and `setup_engine.ps1` uses it to fetch its own CPython 3.12 when no 3.11/3.12 can be started - the case a stranger with a fresh Windows account hits. The script also names `MURMUR_BASE_PYTHON` for people who keep their own interpreter elsewhere.
- **An existing GPU torch is reused.** Upgrading a machine that already had a working `image-venv` used to re-download torch; setup now finds `MURMUR_TORCH_PYTHON` or the existing engine first and layers the rest on top.

### Changed

- The installer's optional engine task said "~3 GB of models"; it now says about 16 GB, which is what the setup fetches (interpreter, FLUX.2 [klein], 8.2 GB text encoder).
- `requirements-film.txt` is gone. It was three comments and a no-op, yet five entry points presented it as the film dependency set; Cinema is set up by the app itself.
- macOS bundles are labelled ad-hoc signed, not notarized, in the platform table.
- **The stills setup now fetches the text encoder.** Before, it installed torch and the q4
  transformer and left the encoder (FLUX.2 [klein]'s text encoder, VAE and tokenizer - 8.2 GB
  on a clean fetch) to download during the first still, which assumed the machine already had it. The
  card now says *about 16 GB* and the setup is complete when it says ready; Settings says
  "the text encoder is missing" for an install that predates this.
- The stills offer is Windows-only. Apple Silicon paints through mflux with nothing to
  install, and Linux has no setup script - a Mac no longer gets a card whose only possible
  answer is "the script is missing".
- `/api/health` reports **ffmpeg**, because MP3 export silently falls back to WAV and chapter
  films need it; the film error now names the install command for the platform instead of
  `brew install ffmpeg` on Windows.
- The installer still ships Japanese and Chinese voices; a build made without
  `requirements-lang.txt` now stops instead of shipping them greyed out.

### Fixed

- **The Linux launcher starts.** `run.sh` runs with `set -u` and read `$MURMUR_HOME`, which is exported only on macOS, so the documented Linux install died before it reached the app. It asks the app where its data lives instead.
- **Ticking *Smaller download* on the translation card did nothing.** The smaller option only
  relabelled the size; the other checkbox was silently the start button, so a reader who chose
  the 1.1 GB model saw a dead control (issue #165). Either box now starts the download it
  names, and a browser test ticks only the smaller one and asserts the request carries
  `{"variant": "1.5b", "download": true}`.
- **A download's status call could deadlock.** `state()` takes the lock and the early returns
  inside `start_download()` called it while already holding a plain `Lock`, so the second call
  hung forever. Both the ffmpeg and the translation-model downloaders are reentrant now; the
  ffmpeg test that asks "already installed?" is what caught it.
- **A packaged install never fetched the Japanese dictionary.** `fetch_language_data` was only
  called by `python -m murmur.bootstrap`, which a frozen app never runs, so the first Japanese
  sentence pulled 23 MB with no progress. The app's voice download now fetches it too.
- **The stills setup could report success with nothing to paint with.** The q4 transformer
  download could return without error and the script carried on, and the "ready" marker was
  written before the weights - so the card said *Installed* with no transformer on disk. The
  marker is now written last, the download's exit code is checked, and a transformer smaller
  than 1 GB counts as missing.
- **Downloads no longer stall forever on Xet.** huggingface_hub's chunked transfer sat at zero
  bytes with no error and no timeout on Windows (seen on the 2.4 GB transformer and on the
  first still's text encoder). The setup script and every painter process now set
  `HF_HUB_DISABLE_XET=1`, which uses the classic HTTP path that finishes.
- The release check that installs the app into a throwaway profile no longer damages the
  machine's own Rhapsode entry in Apps. An entry left behind by a previous run of that check
  was saved as if it were the machine's and put back later, pointing at a temp directory that
  had been deleted - which is how a real 0.2.0-alpha entry was lost on 2026-11-23. Such an
  entry is now recognised at the start of the run and removed at the end, while a genuine
  entry is still saved and restored exactly as it was.
- Keyboard hints and the shortcuts behind them now match the machine. On Windows and Linux the
  Add document button advertised `⌘N` and the cog advertised "Settings (⌘,)", and the handlers
  only accepted the Apple key, so the hint named a key the keyboard did not have and the
  shortcut a reader actually had (`Ctrl+N`, `Ctrl+,`) did nothing. The hint is written per
  platform now, `Ctrl` works everywhere and `⌘` stays on Apple keyboards.
- **A translation server you connected in Settings or on the first-run screen now actually
  translates.** The address was stored as an OpenAI base (`…/v1`) and POSTed as one, which
  every compatible server answers with 404, so the app promised translation and then read the
  original text. The completion endpoint is appended for a base, a `/v1` URL or a full
  `…/chat/completions` alike.
- **Chapter films keep their ending.** Every scene clip already carried the crossfade, and the
  output was cut by one crossfade per join on top of that: a ten-scene chapter lost about 11
  seconds of narration, mid-sentence. The film is now cut at the narration's own length.
- **A stills engine that fails to warm up says so instead of leaving "Loading".** The failure
  handler used a phase the activity record rejects, so it raised inside its own thread and the
  reader waited on a spinner with no explanation.
- **The installer builds its language gate on every build, and launches the app once.** The
  Japanese/Chinese check sat after a `fail` that had already exited, so a build without the
  language extra shipped greyed-out voices; and two postinstall entries started Rhapsode twice.
- **Two sentences synthesised at the same moment no longer fight over one temp file.** Playback
  and an export asking for the same sentence shared a temp name derived from the cache key.
- **The fresh-install check can now see an orphaned stills engine.** It searched for a process
  named `fluxgen`, but the painter runs as `murmur.fluxgen` under the image-venv Python, so
  "nothing is left running" could pass while a painter still held the card.
- **A missing language extra answers 400 with the advice, not 500.** The phoneme stage raised
  the actionable error and the synthesis wrapper replaced it.
- **Deleting a document deletes its page word-box caches,** not just the page images.
- **Stopping the painter closes `painter.log` and drops its exit hook,** so repeated "Restart
  engine" stops leaking a locked log handle and piling up `atexit` entries.
- **Suffix range requests return the last bytes, not the first.** `bytes=-500` used to answer
  bytes 0-500.
- **An export without ffmpeg is offered and saved as the WAV it is.** The dialog and toast
  named `.mp3` whatever the server produced, and a failed status poll could leave "Exporting…"
  on screen forever.
- **`run.sh` leaves the data directory to the platform** (only macOS is pinned to `~/.murmur`)
  and opens the page with `xdg-open` on Linux, where `open` does not exist.
- **`python -m murmur.bootstrap` now fetches the Japanese dictionary it always promised.**
  The function for it was never called and would have raised `NameError`; the weight download
  also gained a timeout, so a stalled connection fails instead of hanging the first-run screen.
- **A Linux machine with a GPU is no longer given the CPU profile.** VRAM detection was
  Windows-only, which put the painter on a profile it refuses to run; the stills docs pointed
  Linux at a Windows-only script and the wrong interpreter.
- **`uvicorn murmur.server:app --host 0.0.0.0` turns the token guard on.** The bind was read
  from `MURMUR_HOST` only, so that start left the socket open to the network with no token.
  The access guard has tests for the first time.
- **A failed settings save says so and restores the real values,** instead of leaving a switch
  showing a preference the server never stored.
- **`POST /api/search/index {"doc": …}` starts the worker it reports as started,** instead of
  queueing the book for a worker that may not be running.
- `docs/ARCHITECTURE.md` gives one test count (406) in both places.

### Security

- **A page on another website can no longer act on the app.** Any page the reader had open could POST to `127.0.0.1` - `Quit`, a 16 GB engine setup, model downloads - because a no-body POST needs no CORS preflight. Unsafe methods now require a same-origin `Origin`/`Sec-Fetch-Site`; command-line clients that send neither still work. The standalone engine sidecar refuses non-loopback binds, the film-image route validates its document id instead of joining it into a path, and the translation endpoint check parses the host rather than matching a prefix (`127.0.0.1@evil.example` was accepted).
- **The ffmpeg download is pinned to an immutable artefact.** The URL was the moving `ffmpeg-release-essentials.zip` alias, so the next upstream release would have failed the 9.1 checksum and broken the new Settings download.
- A `SECURITY.md` now documents private reporting; build jobs in CI are read-only and only tag jobs may attach release files; `.gitignore` covers the library databases, downloaded weights and the remote-access token.

## [0.3.5-beta] - 2026-11-23

- **Translation is detected and connected before it is needed, not discovered at the first
  foreign sentence.** The first-run screen gained a second step: Rhapsode scans the usual
  local ports for an OpenAI-compatible server (llama.cpp, LM Studio, Ollama, vLLM), lists what
  it finds, takes an address if nothing is running, checks that address actually answers, and
  remembers it. **Not now** turns the *Translate to voice language* setting off instead of
  leaving a promise the app cannot keep. A saved endpoint is re-checked each time the screen
  opens, so moving or stopping the server is reported rather than silently failing. The scan
  is asked once per install, not once per restart.
- **A first start now prepares the voice instead of failing at the first play.** A new
  install had no voice model and said nothing about it: the app opened empty, and the first
  press of Listen answered with an error whose fix was hidden in Settings. The window now
  opens on a *Getting your voice ready* screen with a real progress bar (bytes and speed),
  starts the 340 MB download itself, and disappears when the voice is there - and a failed
  play opens that screen rather than a toast. `MURMUR_FIRST_RUN=0` keeps the old behaviour
  for tests and for anyone who would rather meet it in Settings. The installer also starts
  the app when setup finishes, because the app is where a progress bar can exist.
- **Audio you can actually play, and one sentence in three languages.** The demo now includes
  `docs/demo/audio/one-sentence-four-voices.mp3` (one sentence read in English, Japanese, Spanish
  and French, the last three translated locally) and `reading-sample.mp3` (26 seconds of the demo
  book), both produced through the app's own `/api/tts` and published as files because GitHub
  renders no media from a repository. A three-panel clip shows the same sentence with the Japanese,
  Spanish and French bar, so the front page still shows the feature working.


### Added

- **A fresh-install check that runs the artefact instead of the checkout.**
  `scripts\\fresh-user.ps1` gives the installer a brand-new profile - its own
  `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` and `TEMP`, no models, no stills engine - then
  installs, starts, asks it what a first-time user would, quits, uninstalls, and proves
  nothing was written outside that profile and that the real uninstall entry was restored.
  22 checks in about two minutes; `-FullFirstRun` includes the 340 MB voice-model
  download. It exists because "works on my machine" is not evidence: this development box
  has the weights, the image environment and a populated data directory that no stranger
  has.

- **Five demo clips, recorded from this build.** The README now shows the reader marking the
  spoken word, a scanned PDF page marked on the page itself, a library search across three
  books, a chapter read over a still the stills engine painted, and an English sentence read
  in Japanese through a local translation server - the last one with sound, muxed from the
  audio the app actually played. The GIFs sit in the README, and every clip's full-motion MP4,
  the demo corpus and the recording method live in `docs/demo/`, so a clip can be reproduced
  rather than trusted.

- **A Quit control, for browser mode.** Closing a tab never stopped the server, so the
  voice model - and, once Cinema had been opened, the stills engine holding most of the
  card - stayed loaded with nothing on screen to say so, and there was no endpoint to
  ask it to stop. Settings now has **Quit Rhapsode**: it asks once, then releases
  everything and stops the server. It refuses requests from other devices, so a phone on
  the network cannot stop the app.

### Changed

- **A scripted start can keep the app out of the default browser.** When WebView2 is missing,
  the packaged app opens the page in the browser - the right first-run behaviour, and the
  wrong thing for an automated start, which put a tab on whatever screen was attached in the
  middle of a test. `MURMUR_NO_BROWSER=1` suppresses it; the fresh-install harness sets it so
  the person decides when to look.

- **The installer is 12 MB smaller and carries one fewer copyleft binary.** OpenCV ships a
  39 MB FFmpeg videoio DLL that nothing here calls - the app uses `FaceDetectorYN`, `resize`
  and a log-level call, and with the DLL renamed aside all three still work - so both build
  paths now drop it. The Windows installer goes from 166.5 MB to 154.5 MB, and the LGPL
  binary it used to ship with no purpose is gone. Replacing OpenCV itself is still #84.

- **The README opens with the clips.** "In motion" - the five recordings of this build -
- **Linux and macOS free the models the same way Windows does.** There is no job object
  on POSIX, so every long-lived child is now started in its own session and told its
  parent's pid, and the stills painter watches that pid: when the app disappears -
  including when it is killed in the middle of painting a tile - the painter exits
  instead of holding the card. Verified on Linux: a parent killed with SIGKILL, a child
  started by the app's own `proc.spawn`, gone within a second. A painter started by hand
  is unaffected.

- **The README says who the app is for**: somebody turning anything they can read into an audiobook, somebody who likes generated manga stills, and somebody who wants to lift the parts into a different program. It now also says what to expect from pull requests (bugs first, reviews slow) and where the family of apps is going, including what the next one does (Opsis turns a book into a film of directed, generated and polished scenes; an alpha is running, and the open beta is targeted for before the new year) - and it replaces "the parts that were actually hard" with what each technology in the build is and why this mix works: the voice returns phoneme timings, so the highlight, the warm-ahead, the still beats and the MP4 cut are all read off the same clock instead of being guessed. It also corrects two stale claims: a platform table that still promised CPU stills, and a version badge stuck one release behind.

### Fixed

- **Three things the live translation test caught.** A pasted `…/v1/chat/completions` was
  turned into `…/v1/chat/completions/v1` and reported as a 404, so the address every OpenAI
  client shows was the one address the app refused - it is reduced to its base now. A server
  the reader connected was overridden by an old `MURMUR_TRANSLATE_URL` in the environment, so
  **Connect** looked broken; the UI's choice wins, the variable is the fallback. And
  `MURMUR_NO_BROWSER=1` now means headless - it suppressed the browser fallback but still
  opened a WebView2 window, whose page started the 340 MB download before anyone could look at
  the screen offering it.

- **The first-run screen asks about the right thing.** `/api/health` reported "needs
  weights" from the model's *loaded* state, which is false on a healthy install until the
  first sentence is spoken; it now asks whether the weights are on disk, so only a real
  first run sees the screen.
- **An old CPU engine profile no longer leaves the stills engine switched off for good.**
  0.3.0 offered a CPU profile that turned every scene into a placeholder; the button is gone,
  but the saved `engine.json` stayed, and Settings blamed the hardware instead of saying the
  machine was set to CPU. The profile is now reconciled on start - `cpu` on a machine whose
  card can paint becomes the recommended profile, the file is rewritten so it does not come
  back, and the engine panel says once what happened. A machine that really has no GPU keeps
  `cpu`.
- **`build_app.sh` creates `build_assets/` before the Swift helpers write their logs into
  it.** On a fresh clone both redirects failed, so the warning explaining *why* a helper did
  not build had nothing to print - the reason was the one thing worth keeping.

- **The Japanese and Chinese voices are an optional extra, and say so.** `pyopenjtalk`
  ships only as source, so a source install had to compile it: a contributor who picked a
  Japanese voice was told by pip to install Microsoft C++ Build Tools, which nothing here
  documented. `requirements.txt` no longer pulls it; `requirements-lang.txt` adds `misaki`
  and `pyopenjtalk` for those two languages, and the installers already ship them. Without
  the extra the app runs normally and every surface that offers the voice says why:
  `/api/health` reports each language's availability, the voice picker shows
  *(not installed)* and disables those options with the reason on hover, and speaking
  anyway returns that sentence instead of a compiler traceback. `python -m murmur.bootstrap`
  also fetches the 23 MB Open JTalk dictionary, so a downloaded install speaks Japanese
  offline instead of reaching for GitHub at the first sentence.

- **The missing-model message is something an installer user can follow now.** A packaged
  build told them to run `python -m murmur.bootstrap`, which does not exist in a frozen
  install; it points at Settings -> Voice model -> **Download it again** instead, while a
  source checkout keeps the command. Found by the new harness on its first run.

- **The README stopped shipping broken characters.** A text round-trip through Windows'
  legacy encoding had double-encoded the punctuation in 44 lines of the front page - every
  em dash, the multiplication sign, the middle dots, the `§` in a cross-reference - so a
  reader saw three-character debris where a dash belonged. The same damage was in the
  stills module's comments and labels and in the installer's first line; all 51 places are
  repaired byte for byte, with no other change to those files. `tests/test_encoding.py`
  now fails if any shipped text file is not plain UTF-8, carries a BOM, loses a character,
  or contains a double-encoded run - and it is checked against the exact string that
  shipped, so the check itself cannot rot.

- **Quitting gives the models back.** The stills painter is a child process holding most
  of the card, and it was supposed to be reaped by the operating system through a
  kill-on-close job object. That job was never created: `murmur/proc.py` passed Windows a
  64-byte struct where the API requires 144, then read the returned 64-bit handle as a
  32-bit integer, and both failures were swallowed. So ending the app mid-paint left an
  orphan: measured at 5,156 MiB of dedicated GPU memory still held, plus a stale
  `flux-painter.lock` that stopped the next session from painting at all. The job is
  created now and checked, a child dies with the app even in the middle of a tile, and a
  deliberate quit releases the painter, the voice model, the indexer and the database in
  that order - from the lifespan, from the quit route and from the desktop entry.

## [0.3.4-beta] - 2026-11-19

### Added

- **Licensing now matches what actually ships, and the build is compliant**: `THIRD_PARTY.md` called YuNet MIT (it is Apache-2.0), blamed the MIT `espeakng-loader` for eSpeak's GPL-3.0, and omitted the copyleft inside wheels (libsndfile, libheif, 41 MB of OpenCV FFmpeg we never call). Every download now also carries a `licenses/` folder: the GPL-3.0 and LGPL texts, OpenCV's notice, a `NOTICE.txt` the installer shows, and `SOURCES.md` with versions, upstream links and the written offer. `tests/test_licences.py` keeps it true.
- **Run the CI workflows locally, Linux included**: `scripts\ci-local.ps1` mirrors `.github/workflows/` job for job - the suite in a venv built from `requirements-test.txt` alone, the browser journeys, a real server asked for `/api/health`, and the PyInstaller + Inno cycle with a silent install, the `licenses\` check and the uninstall. `-Job linux` runs `linux.yml` inside WSL through `scripts/ci-local-linux.sh`: the suite, a real server asserting the **Tesseract** OCR backend, and the browser journeys. For when Actions minutes run out. The macOS job needs a Mac and reports itself skipped, never passed.

### Changed

- **A hidden search note removes its own progress bar**, so nothing from the meaning-model download can be left painted above the results.
- **Repository housekeeping**: the source-tarball script works from any checkout, six files lost their byte-order marks, `.gitignore` covers a contributor's caches, and a workshop script plus a stale generator claim are gone.

### Fixed

- **First-run setup no longer dies on a plain console**: the download progress and its tick marks were printed as Unicode, which a legacy (cp1252) console cannot encode - the download aborted with an encoding error while reporting itself. The text now degrades to whatever the console can print.
- **Follow along now works in Book view**: both scroll paths ignored the switch: the chapter highlight kept the spoken sentence in sight and the advance to the next one scrolled regardless, so turning it off changed nothing. A sentence you jump to is still brought into view.
- **The translated-sentence bar no longer covers the sidebar**: centred on the window it landed on the theme and settings buttons and swallowed their clicks. It is anchored to the reading column and takes no pointer events.
- **Export asks where the file should go**: the save dialog comes first, the export is written to the chosen file, and the copy under the data folder is removed once the reader has it. Browsers that cannot choose a path say which folder the download went to.
- **A voice model file that is a stub is now named and repaired**: a 4-byte `kokoro-v1.0.onnx` passed every "does the model exist" check, so play threw a raw ONNX error and `python -m murmur.bootstrap` reported nothing to do. The engine, the downloader and `/api/health` now share one size check, bootstrap re-downloads a bad file, and Settings offers **Download it again**.
- **Dark themes: the voice dropdown opens a dark popup** instead of the platform's light default, because its options are painted with the theme's colours.
- **The Search dialog's footer sits inside the card**, so the keyboard hint and the button no longer touch the border.
- **HEIC imports work in an installed build**: the frozen app never bundled `pillow-heif`, so a `.heic` file opened from an installer would be refused while the same file worked from a source checkout.
- **The README badge caught up, and so did three visible messages**: the badge said 0.3.2 while the app said 0.3.3, and the setup banner, the private-access notice and an untitled chapter's exported film still said Murmur - that film now exports as "Rhapsode - chapter 1".

## [0.3.2-beta] - 2026-11-19
### Added

- **Highlight the spoken word** is now a switch in Settings (on by default), covering Book view and translated text. Manga never highlights — there are no words on screen to follow — so it stays still whatever the switch says.

### Fixed

- A damaged or mislabelled file is now **refused with a sentence** instead of a bare 500, and every setting keeps to its own type and range, so a playback rate arriving as text cannot break playback.
- **A scanned page now marks the word on the page itself**: the reader asks the on-device recogniser where each word sat, then draws the mark there. Text-layer pages never call it.
- Every sentence now starts with its first word already marked. The clip is held
  until it can decode, its opening word is highlighted, and only then does the
  voice start, so a sentence the reader reached by finishing the one before it can
  no longer begin with the sound a frame or two ahead of the highlight.
  `tests/ui/test_smoke.py` records what the page looks like at the instant the
  player is asked to start, and fails if a sentence has no word marked then.

- The word highlight is bound to the **clip that is actually playing**: each sentence's timings are stored beside the audio it was made for, so a sentence still synthesising while the previous one finishes can no longer lend its word times to the next one under a slow machine. If the highlight still drifts behind the voice after this build, that is a separate measurement and the recording of it is welcome.

## [0.3.0-beta] - 2026-11-19
### Added

- **Repair faces** is a new opt-in pass under Polish stills: each detected face is cropped, upsampled to 1024 px, re-drawn at a strength that can actually rebuild an eye, blended back through a feathered mask, and kept only if the repaint still contains a face and the region kept its ink - otherwise that face is restored from the copy taken before it. Two faces per still by default, `MURMUR_POLISH_FACE_MAX` to raise it. **Off by default**, because a crop repaint can redraw a character's face into someone else. `tests/test_face_repair.py` covers the crop maths, the cap, both revert paths and the cache variant without needing a GPU.
- A **26-second demo cut** for the landing page and the README, from `scripts/record_quick.py`: a title card that settles in, then one sentence of the book read aloud in **English, Spanish and Japanese**, then the manga view showing a painted scene and the review grid with three finished stills. The reading clip is the feature rather than a montage: each voice is selected on camera and the app translates the sentence into that voice's language before it speaks, with the translated line mirrored word by word under the player. Three takes are recorded separately, the waiting between a voice change is cut away, and they are joined with hard cuts, so every spoken word survives and the dead air does not; the language labels are lettered from an ASS file because a Windows command line cannot carry an em dash or a kana intact. Scenes are painted before the camera rolls, so the manga clip only ever shows finished art, and the audio is the app's own `/api/tts` output, placed where it played. `tests/test_record_quick.py` fails if the demo story stops planning three scenes, if the sentence it speaks stops being the reader's own first speech unit, or if the three languages collapse onto fewer than three voices.
- `scripts/record_demo.py` records the demo from the app itself: it boots its own server on a free port with a throwaway data folder, seeds a short book, paints the first still before the camera rolls, then drives library -> reading -> search -> Manga view -> Settings with Playwright and writes `dist/demo/demo.mp4` **with the voice**, a muted copy for autoplay, and six stills. Playwright records pixels only, so the audio is tapped off the app's own `<audio>` element through WebAudio and shifted by the measured delay, which puts the speech on the highlighted sentence. Re-run it after a release instead of re-shooting by hand: `python scripts/record_demo.py --models-from <folder with kokoro-v1.0.onnx>`.
- `docs/ARCHITECTURE.md` ends with **the decisions and the roads not taken**: loopback HTTP instead of Electron/Tauri, SQLite + FTS5 instead of a vector database, no telemetry, weights downloaded rather than bundled, the painter as a child process with a lock and a budget, polled jobs, one segmentation shared by speech/highlight/film/search, and the changelog living in the repository — each with what was rejected and what the choice costs.
- A browser smoke suite (`tests/ui/test_smoke.py`, Playwright) covering the library, opening a book, search, the theme dropdown, the Auto Generate switches and adding a document through the modal. It starts its own server on a throwaway data directory, runs in CI on Linux, and skips itself when playwright is not installed.
- **Auto Generate** in Settings (off by default): once you start a chapter film, the remaining chapters queue after it, one at a time, without a confirmation per chapter. A **Stop auto-generation** button drains the queued chapters and leaves the one already painting alone.
- Cinema reports what the stills engine is actually doing — planning, loading the model, painting, cleaning up, polishing, or showing a placeholder — instead of one static "Painting scene…", with the backend, model and profile on screen and a Retry button when a scene fails.

### Changed
- The first manga still now arrives **sooner, and says what it is doing**. Two
  changes, both measured rather than assumed. Checking whether the stills engine is
  installed used to launch the image interpreter and import torch and diffusers,
  which cost **6.0 s** of every cold first still to answer a question a directory
  listing answers in a millisecond; it now reads the environment and only falls
  back to importing when it finds a layout it does not recognise. And opening
  Cinema - which asks for the plan before any scene is clicked - now starts loading
  the engine while the reader is looking at the plan, instead of after the click.
  Settings -> Stills engine gains a **Load the engine when Cinema opens** switch
  (on by default) for machines where holding the GPU is unwelcome.

- The Linux CI job **retries its package install** instead of reporting the runner's
  mirror as a test failure. Two of this repository's CI failures were `apt-get`
  fetching from `security.ubuntu.com` - once a long stall, once "Connection failed" -
  so the step now asks for five transport retries, makes three attempts of its own,
  and prints the `ffmpeg` and `tesseract` versions it ended up with.
- Opening a book now **synthesises the sentence on screen in the background**, so
  pressing play starts almost immediately. The cost was always the voice model, not
  the network: a unit of about four seconds of speech takes roughly 0.8 s of CPU to
  render, and it was paid after the click, which made it the whole time-to-first-
  sound. Measured in the app's own browser journey on this machine: **1257 ms**
  from pressing Listen to the first audio frame before the change, **75 ms**
  after. A browser test asserts that opening a book issues the `/api/tts`
  request with no play interaction.
- The Settings panel moved out of `web/app.js` into `web/views/settings.js`, and the browser now loads `app.js` as an ES module. No bundler, no new build step, and no behaviour change: the view receives `$`, `$$`, `api`, `state` and the few helpers it needs instead of reaching into the module scope, so what it depends on is visible at the top of the file. This is the first slice of the UI split (#36); the browser suite grew a test that fails if the panel stops being wired.
- Startup work moved from FastAPI's deprecated `on_event("startup")` hook to a `lifespan` on both the server and the engine sidecar. Same calls, same order - store init, the voice model warm-up, the cache-prune thread, search indexing, the network banner - but a start no longer prints a `DeprecationWarning`. `tests/test_lifespan.py` holds the behaviour: no app registers an `on_event` handler, importing one raises no deprecation, and entering the app's context leaves an initialised store behind.
- The install and build guide is now **[INSTALL.md](INSTALL.md)**, written for a person rather than an automated agent: support status, per-platform prerequisites, GPU notes, verification steps and troubleshooting, unchanged in substance. `AGENTS.md` keeps the rules an agent must work to.
- The README now reads as an argument rather than a feature list: what it does, **the parts that were actually hard** (phoneme-timed highlight, the two-lane search index, the painter's memory budget, one loopback server), how it was built, and then how to try it — with a link to Releases for the prebuilt Windows installer and macOS DMGs.
- The server's system routes (health, engine profile, settings, voices, fonts, speech, audio, the event stream, quick read and clipboard OCR) moved out of `server.py` into `murmur/system_api.py`, and the "is this caller local, and which token did it present" logic into `murmur/access.py`.
- The `/api/docs` routes — add text, upload a file, import a URL, PDF page images and word boxes, EPUB chapters and assets, patch and delete — moved into `murmur/library_api.py`, with the PDFium lock and the chapter theming helpers. `server.py` is 1,080 lines down to 253: the app, the access guard, audio export and the static mounts. No route, status code or response body changed by either move.
- Auto Generate is two switches instead of one: **Scenes** (on by default — stills are painted a few scenes ahead while you read) and **Chapter films** (off by default — the remaining chapters queue when one finishes). An install that had the old single switch on keeps chapter films on.
- Theme is a dropdown in Settings — grouped Dark and Light, with a live preview of the selected palette beside it — instead of a scrollable grid of twenty swatches.
- Settings → Engine is now **Stills engine** and reads the same activity object as Cinema, so the two can no longer disagree about what is running.
- A scene that falls back to the placeholder is treated as delivered: it is shown, counted as done, and labelled, rather than re-planned on every poll.
- The in-app mark now uses the purple app icon's palette instead of white strokes on near-black, and its halo is purple rather than cyan, so the sidebar, the empty state, the favicon and the installed icon read as one brand.

### Fixed

- **The ladder scripts never open a credential dialog.** `check-ladder.ps1` and
  `promote.ps1` now take the token sentinel already holds instead of reaching for the
  credential manager, which on a machine driven by agents popped a window nobody could
  answer and hung the command. `check-ladder.ps1` also keeps going when it cannot fetch
  (saying so, and comparing the refs the clone already has) and reads its CI column
  through sentinel's read token instead of the deliberately logged-out `gh` CLI.
- A scene that failed and was then repainted no longer keeps its old error. Cinema's
  **Retry** paints in the request thread, so the still landed on disk while the queue
  still held the earlier failure: the panel reported **"Scene 1 ready"** and
  *"refusing to paint: only 2.3 GiB of 31 GiB system memory is free"* at the same
  time, under a still that was right there. A recorded failure now stops counting
  as soon as the scene has a still to show for it.
- **Remote access no longer calls this machine a Mac.** The row read "Off — this
  Mac only", the Tailscale note blamed "this Mac", and five modules filtered the
  advertised addresses by the literal label `This Mac` — which is wrong on
  Windows, where remote access is a first-class path. The label is now
  `netinfo.LOCAL_LABEL` ("This computer") in one place, the panel says "this
  computer", and the token note points at *the app's data folder* instead of the
  macOS-only `~/.murmur/access_token`. A test keeps the shared surfaces free of
  operating-system names.
- **Assets are revalidated instead of cached by heuristic**, so a reload cannot keep
  running an old `app.js` or view module after the files on disk changed. The
  browser was free to reuse whatever it already held, which made an update look
  like it had not been applied - it is how a shipped fix went missing during the
  0.3.0-beta cut. A local file answers the conditional request with `304` in well
  under a millisecond.
- The **Reading font row is never blank** while its list loads. Enumerating the
  machine's fonts is a scan, and the control used to stay empty until the answer
  arrived: a first-time reader opening Settings saw a nameless dropdown that reads
  like "this machine has no fonts". It now shows the saved font from the first
  frame and swaps in the installed families when they arrive.
- A polish pass no longer aborts when **opencv** is missing. `detectors.faces()`, `cv2_resize()` and the pose path imported `cv2` directly, so on a source install without it a `ModuleNotFoundError` escaped `detectors.inspect()` instead of being reported in its `error` field - the still then failed to polish at all, rather than polishing with the global pass only. Every cv2 use now goes through `detectors._cv2()`, which raises `DetectorUnavailable` with a reason the pass already knows how to record. Found by CI on a runner without opencv, not on a dev box. `detectors._session()` does the same for a missing **onnxruntime**, so the person and pose detectors report unavailability instead of raising it.
- The line under the book title in the player no longer reads *"Add a document to begin"* while a book is open. An unplayed book says *"Press play, or click any paragraph to start there"*, and a finished book says it is finished, instead of the empty-library prompt staying on screen until something is spoken.
- The Stills engine panel no longer says *"below the RAM floor - painting will refuse"* while the engine is resident and painting: the floor is a **cold-load** guard, and a resident worker holds the model, so free memory sits under it by design. It now only warns when no worker is running, which is the only time a load can be refused.
- Settings no longer reports the stills engine as **idle** while it is starting. During a cold load the panel read *"stills engine idle · Loading the stills engine — first still this session"*: the worker is not yet `running` while its weights load, so the summary claimed idle and the activity line immediately contradicted it. The summary now says *"stills engine starting"* for as long as a phase other than `idle` is reported and the worker is not up yet.
- Stills could not be painted from a **source install** at all: the painter was started as `python murmur/fluxgen.py`, which puts `murmur/` on `sys.path`, so `import profile` inside torch resolved to `murmur/profile.py` and the child died with `module 'profile' has no attribute 'run'` before it could load a model. The frozen build ships `fluxgen.py` where no sibling `profile.py` exists, which is why only source installs were affected. The painter (resident and one-shot) now runs with `-I`, isolated from the script directory and from user site-packages.
- The **Add document** panel no longer steals the first keystrokes from the title. `openAdd()` moved focus into the paste box from a 40 ms timer, so anyone who clicked the title field and started typing had those characters pulled into the text box and their document saved as *"Untitled"*. Focus now moves on the next frame and only when the user is not already in a field.
- Playback no longer warns "translation is not set up" when nothing needed translating. A new `murmur/language.py` reads the sentence's language first — script ranges decide Japanese, Chinese and Hindi, a function-word profile separates English, Spanish, French, Italian and Portuguese — so an English book read by an English voice never asks for a translation, and the warning appears only when the text really is in another language. `scripts/verify_translation.py` checks every voice language against a running lane.
- A voice model installed while the app was open no longer leaves the sidebar on "Loading voice model…" forever: the engine re-checks the weights, and if they are genuinely missing the pill says so and names the fix instead of spinning.
- RTF import falls back to the built-in reader when `textutil` cannot parse the file, so an unclosed RTF no longer arrives as an empty document.
- A placeholder scene says **why** it is a placeholder instead of blaming the machine. `imaging.placeholder_reason()` distinguishes the three causes a reader can act on: no stills engine in this data folder (naming the interpreter path and `scripts\setup_image.ps1`), an engine that exists but cannot import torch and diffusers, and a Mac build shipped without the stills helper. The sentence appears on the Cinema chip's tooltip and in Settings → Stills engine, where someone goes looking for the fix.
- The Windows installer's two task checkboxes share one left edge; splitting them into two group headings had pushed the stills row out of line.
- On macOS the "translation is not set up" warning names the real cause — Apple Translation needs macOS 26, or this build shipped without the Swift helper — instead of telling the reader to set an environment variable they have no reason to know.

### Removed

- **`docs/CONCURRENCY.md` is no longer part of the repository.** It is a note about running
- **The CPU stills profile is no longer offered**: it could not paint anything - every scene came back as a placeholder - so choosing it read as a failure rather than a choice. Reading, narration and export are unaffected. CPU painting is planned for the 0.4 refactor.
- `launch.bat` and `zip_and_relaunch.ps1` are no longer tracked. They were local shortcuts, and a repository someone is meant to read should not open with two scripts that only work on the author's machine.

## [0.2.0-alpha] - 2026-11-18

### Added

- Linux is verified on a clean runner: `.github/workflows/linux.yml` runs the unit suite, then a real `python -m murmur` server with Tesseract as the OCR backend, asserting `/api/health` is healthy and remote access is off.
- macOS release builds on clean runners: `.github/workflows/macos.yml` builds and self-tests the `.app` for arm64 (`macos-latest`) and x86_64 (`macos-15-intel`), wraps each in a drag-install DMG, and attaches both to a `v*` release; the Windows installer workflow attaches its Setup.exe the same way.
- `scripts/make_dmg.sh` for a local drag-install DMG.
- Search across your whole library with `Ctrl+F` / `⌘F` or the magnifier: results grouped by book, the matching passage marked, and a jump straight to that sentence, chapter or page. Keywords work with nothing extra installed; the optional 23 MB meaning model (Apache-2.0, CPU only) is offered as a download in the panel and can be switched off with `MURMUR_SEMANTIC=off`.
- "Read this week" and "Read this month" filters for search, based on when a book was actually opened or its position saved.
- Live progress for library indexing and the model download, plus an Index library button; an interrupted index resumes where it stopped instead of duplicating rows.
- Troubleshooting page in the app: the three guards, where the logs live, and what was already fixed.
- The RAM probe the painting guard calls, and the RAM it measured shown in Settings.
- Named engine profiles (`lite`, `balanced`, `max`, `cpu`) with auto-install, and an Engine panel in Settings: profile summary, painter status and Restart engine.
- Stills polish pass: pose detection, a masked redraw of the hands, off by default, reported in `/api/health`.
- q4 GGUF transformer path — FLUX.2 klein on an 8 GB card, precision tier chosen from free VRAM.
- Resident painter: one model load per session, guarded by a lock that survives restarts.
- Instrumentation for the painter and the model caches; health reports the painter's precision.
- Measured q4 numbers and per-card precision tiers in the docs.

### Changed

- The Windows installer and the macOS `.app` read their version from `murmur.__version__`, so a version bump is one line instead of three files.
- The macOS bundle identifier is `com.endynamoo.rhapsode`, not `local.rhapsode`.
- The prompt helper and the translation helper are optional at build time: a toolchain without Foundation Models or the macOS 26 Translation SDK still produces a working app, without that helper.
- The front page, the third-party notices and the app's copyright string say "license", not "licence".
- Opening or resuming a book now records reading activity, so recent-only search can tell a book you read last week from one you imported and never touched.
- The README front page states what actually ships: the per-user Windows installer, ROCm stills, and the real test count.
- The generated changelog block no longer repeats the "Changelog" heading above it.
- `AGENTS.md` is plain UTF-8 text again, so its arrows and dashes render as arrows and dashes.
- Hot caches are memory-resident and the database connection is shared.
- The installer says when to prefer the shared-card profile.

### Fixed

- Importing the app on macOS and Linux no longer crashes in `config.py` (a `str / str` while building the stills interpreter path); Windows never hit it because it takes the other branch.
- `./run.sh`, `./build_app.sh` and the other shell scripts are executable in git again; a fresh macOS or Linux checkout could not run them.
- `scripts\build_installer.ps1` builds on a clean machine without `.venv`, and survives PyInstaller's stderr logging under Windows PowerShell, so the installer workflow on CI can run it.
- Painting refuses to start without enough free system RAM, and reports what was left instead of dying mid-still.
- A resident painter survives an out-of-memory kill instead of dying, and is reaped with the app, including the one-shot fallback.
- A still that is already painted is never repainted on a later session.
- Both halves of the app log to file, because the window and the server have each died silently.
- The engine switch posts JSON — the shared api helper sets no content type.
- Hand repair works against quantized weights, accepts wrists only inside the person's box, and the arm-ratio flag is relaxed.
- A placeholder card is treated as missing art everywhere; `probe_imports` got its `pathlib` import back.

## [0.1.0-alpha] - 2026-11-16

### Added

- First Windows-capable build of the reader and stills app: PDF, EPUB, DOCX, RTF, TXT, Markdown and HTML imports.
- OCR through Windows' own engine, and translation through any local OpenAI-compatible server.
- FLUX.2 [klein] as the only stills engine, on every platform.
- Import-flow tests, spawn guards, and a Windows CI workflow.
- An ink-logo banner and an AI-provenance section in the README.

### Fixed

- No console windows on Windows, and real VRAM numbers reported.
- `run.ps1` is ASCII only, writes timestamped logs, and reports failures instead of claiming success.
- The two 500s the installed build threw, and hardened painting.
