"""UI smoke tests: the journeys a reader takes, driven in a real browser.

This is the safety net for splitting `web/app.js` into modules. It runs against
a real server (same command CI's Linux `run` job uses) with a throwaway
`MURMUR_HOME`, and only covers what a break silently ruins: the library, opening
a book, search, Settings and adding a document.

Run it with playwright installed:

    python -m unittest tests.ui.test_smoke -v

On Windows, point it at an already-installed Edge so no browser download is
needed:  set PLAYWRIGHT_CHANNEL=msedge
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx

try:  # pragma: no cover - the suite is skipped when playwright is absent
    from playwright.sync_api import sync_playwright

    HAVE_PLAYWRIGHT = True
except ImportError:  # pragma: no cover
    HAVE_PLAYWRIGHT = False

ROOT = Path(__file__).resolve().parents[2]

TITLE = "Smoke Test Book"
BODY = (
    "Chapter One\n\n"
    "The lantern keeper counted the ships that evening, as she had done every "
    "evening for eleven years.\n\n"
    "Chapter Two\n\n"
    "The ledger answered on the seventh night, and the answer was a single line "
    "in her grandmother's hand.\n"
)
PHRASE = "lantern"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wav_base64(seconds: float, rate: int = 22050) -> str:
    """A short silent WAV as base64, so a test can play a sentence without a model."""
    import base64
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def wait_for(url: str, timeout: float = 45.0) -> dict:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            body = httpx.get(url, timeout=2).json()
            if body.get("ok"):
                return body
        except Exception as exc:  # server still starting
            last = exc
        time.sleep(0.3)
    raise AssertionError(f"{url} never answered: {last}")


@unittest.skipUnless(HAVE_PLAYWRIGHT, "playwright is not installed")
class SmokeTests(unittest.TestCase):
    """One server, one browser, a handful of journeys."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = {
            **os.environ,
            "MURMUR_HOME": cls.home.name,
            # The UI journey opens Cinema; a real painter must not start.
            "MURMUR_WARM_STILLS": "0",
            # This server has no voice weights, i.e. it looks like a first run. The gate is
            # tested on its own below; every other journey wants it out of the way.
            "MURMUR_FIRST_RUN": "0",
            # A GPU machine with no stills engine would offer a third card on every page,
            # but only on such a machine (CI has none). The card's own test fakes /api/engine.
            "MURMUR_ENGINE_SETUP": "0",
            "MURMUR_PORT": str(cls.port),
            "MURMUR_SEMANTIC": "off",
        }
        # The engine profile comes from the card, so a runner with no GPU (CI) got the CPU
        # profile and a desktop got a GPU one - and since issue #81 the CPU profile locks
        # the polish and quality controls these journeys click. Pin a GPU profile so every
        # machine runs the same journeys; the CPU locks have their own test below.
        (Path(cls.home.name) / "engine.json").write_text(
            json.dumps({"profile": "balanced", "format": 2}), "utf-8")
        cls.log = (Path(cls.home.name) / "server.log").open("wb")
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "murmur"],
            cwd=str(ROOT),
            env=env,
            stdout=cls.log,
            stderr=subprocess.STDOUT,
        )
        wait_for(f"{cls.base}/api/health")

        cls.doc = httpx.post(
            f"{cls.base}/api/docs",
            json={"title": TITLE, "text": BODY},
            timeout=20,
        ).json()
        httpx.post(f"{cls.base}/api/search/index", timeout=30)
        cls._wait_for_index()

        cls.playwright = sync_playwright().start()
        # "chromium" is the bundled build CI installs; a machine that would
        # rather not download it can name an installed channel, e.g. msedge.
        kwargs: dict = {
            "headless": True,
            "channel": os.environ.get("PLAYWRIGHT_CHANNEL", "chromium"),
        }
        try:
            cls.browser = cls.playwright.chromium.launch(**kwargs)
        except Exception as exc:
            # No browser on this machine: skip rather than fail, so `unittest
            # discover` stays useful where playwright is installed but its
            # Chromium has not been downloaded.
            cls.playwright.stop()
            cls.server.terminate()
            cls.server.wait(timeout=10)
            cls.log.close()
            cls.home.cleanup()
            raise unittest.SkipTest(f"no Chromium to drive ({exc})") from exc

    @classmethod
    def _wait_for_index(cls) -> None:
        deadline = time.time() + 60
        while time.time() < deadline:
            status = httpx.get(f"{cls.base}/api/search/status", timeout=5).json()
            if not status.get("pending") and not status.get("indexing", {}).get("running"):
                return
            time.sleep(0.4)
        raise AssertionError("the search index never finished")

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.browser.close()
            cls.playwright.stop()
        finally:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:  # pragma: no cover
                cls.server.kill()
            cls.log.close()
            if cls._outcome_failed():
                log = Path(cls.home.name) / "server.log"
                if log.exists():
                    print("\n--- server log ---")
                    print(log.read_text("utf-8", "replace")[-4000:])
            cls.home.cleanup()

    @classmethod
    def _outcome_failed(cls) -> bool:
        result = getattr(cls, "_outcome", None)
        return bool(getattr(result, "errors", None) or getattr(result, "failures", None))

    def setUp(self) -> None:
        self.page = self.browser.new_page()
        self.page.set_default_timeout(15000)
        self.console: list[str] = []
        self.page.on("console", lambda message: self.console.append(message.text))
        self.page.on("pageerror", lambda error: self.console.append(f"pageerror: {error}"))

    def tearDown(self) -> None:
        if self.console:
            print("\nconsole:", *self.console, sep="\n  ")
        self.page.close()

    # ---------------------------------------------------------------- helpers
    def open_app(self) -> None:
        self.page.goto(self.base + "/", wait_until="load")
        self.page.wait_for_selector(".lib-item, .lib-empty, .empty-title")
        # The first-run cards open only after server probes return. Wait (briefly) for that
        # decision, so a card cannot open after it has been dismissed.
        try:
            self.page.wait_for_selector("html[data-cards-decided='1']", state="attached",
                                        timeout=5000)
        except Exception:
            pass  # the voice step before it is still running: nothing to race yet
        # The first-run overlays are part of the product, but a journey that is about the
        # library must not be blocked by one. They appeared on Linux CI but not on the
        # developer's machine, which turned every click into a 15-second timeout.
        self.dismiss_first_run_overlays()

    def dismiss_first_run_overlays(self) -> None:
        for card, button in (("#firstRun:not([hidden])", "#firstRunSkip"),
                             ("#translateSetup:not([hidden])", "#translateSkip")):
            if self.page.locator(card).count():
                control = self.page.locator(button)
                if control.count() and control.first.is_visible():
                    control.first.click()

    def open_settings(self) -> None:
        self.page.click("#settingsBtn")
        self.page.wait_for_selector("#settingsModal:not([hidden])")

    # ---------------------------------------------------------------- journeys
    def test_the_library_lists_the_book(self) -> None:
        self.open_app()
        titles = self.page.locator(".lib-item .lib-title").all_inner_texts()
        self.assertTrue(any(TITLE in title for title in titles), titles)

    def test_shortcut_hints_name_the_keys_this_keyboard_has(self) -> None:
        # index.html advertised ⌘N and "Settings (⌘,)" on every operating system, and
        # onKeyDown only accepted the Apple modifier, so the shortcut a Windows or
        # Linux reader was shown did nothing - and the keys they do have did nothing
        # either. Both halves are checked here because either alone still lies.
        self.open_app()
        mac = sys.platform == "darwin"
        self.assertEqual(
            "⌘N" if mac else "Ctrl+N",
            self.page.locator("#addBtn kbd").inner_text().strip(),
            "the add-document hint must name this keyboard's modifier",
        )
        self.assertEqual(
            "Settings (⌘,)" if mac else "Settings (Ctrl+,)",
            self.page.locator("#settingsBtn").get_attribute("title"),
        )
        self.page.keyboard.press("Meta+n" if mac else "Control+n")
        self.page.wait_for_selector("#addModal:not([hidden])")
        self.page.locator("#addModal").evaluate("(el) => { el.hidden = true }")
        self.page.keyboard.press("Meta+," if mac else "Control+,")
        self.page.wait_for_selector("#settingsModal:not([hidden])")

    def test_opening_a_book_shows_its_text(self) -> None:
        self.open_app()
        self.page.locator(".lib-item", has_text=TITLE).first.click()
        self.page.wait_for_selector("#reader .unit, #reader p")
        meta = self.page.locator("#docMeta").inner_text()
        self.assertIn("words", meta)
        text = self.page.locator("#reader").inner_text()
        self.assertIn("lantern keeper", text)
        # The bar must not still be advertising the empty library: that line was
        # written once at startup and survived opening a book (issue #52).
        subtitle = self.page.locator("#nowSub").inner_text()
        self.assertNotIn("Add a document to begin", subtitle, subtitle)
        self.assertIn("Press play", subtitle, subtitle)

    def test_opening_a_book_warms_the_audio(self) -> None:
        # A unit of ~4 s of speech costs ~0.8 s of CPU. Paid after the click, that
        # is the whole time-to-first-sound; paid while the reader is looking at the
        # page, pressing play is instant. This asserts the request happens without
        # any play interaction.
        requests: list[str] = []
        self.page.on("request", lambda request: requests.append(request.url)
                     if request.url.endswith("/api/tts") else None)
        try:
            self.open_app()
            self.page.locator(".lib-item", has_text=TITLE).first.click()
            self.page.wait_for_selector("#reader .unit, #reader p")
            deadline = time.time() + 20
            while time.time() < deadline and not requests:
                self.page.wait_for_timeout(200)
        finally:
            self.page.remove_listener("request", lambda request: None)
        self.assertTrue(requests, "opening a book did not warm any audio")
        # And it is the sentence on screen, not something arbitrary.
        self.assertNotIn("#", requests[0].split("/api/tts")[0])

    def test_the_font_row_names_a_font_before_the_list_arrives(self) -> None:
        # The font list comes from a scan of the machine. Hold the answer back for
        # good, which is the far end of "a slow first scan": the row must name the
        # saved font the whole time rather than rendering as an empty control that
        # reads like "this machine has no fonts".
        self.page.add_init_script(
            """
            (() => {
              const realFetch = window.fetch.bind(window);
              window.fetch = (input, init) => {
                const url = typeof input === 'string' ? input : (input && input.url) || '';
                if (url.includes('/api/fonts')) {
                  return new Promise(() => {});
                }
                return realFetch(input, init);
              };
            })();
            """
        )
        self.open_app()
        self.page.click("#settingsBtn")
        self.page.wait_for_selector("#settingsModal:not([hidden])")
        value = self.page.evaluate("document.querySelector('#setFontFamily').value")
        options = self.page.evaluate("document.querySelector('#setFontFamily').options.length")
        self.assertTrue(value, "the Reading font row rendered blank while the list loaded")
        self.assertGreaterEqual(options, 1, "the Reading font row had no options at all")

    def test_quitting_takes_two_clicks_and_leaves_the_server_alone(self) -> None:
        # Browser mode has no window to close, so quitting is a button - and a button
        # that stops the server must not fire because somebody tapped it once. The
        # first click only arms it; the test stops there, so the suite keeps its
        # server for the next test.
        self.open_app()
        self.open_settings()
        button = self.page.locator("#quitBtn")
        button.wait_for(timeout=15_000)
        self.assertEqual(button.inner_text().strip(), "Quit Rhapsode")
        button.click()
        self.page.wait_for_timeout(150)
        self.assertEqual(button.inner_text().strip(), "Quit Rhapsode?")
        health = self.page.evaluate("fetch('/api/health').then(r => r.json()).then(j => j.ok)")
        self.assertTrue(health, "the first click already stopped the server")

    def test_the_settings_panel_is_wired(self) -> None:
        # The settings view used to be 450 lines in the middle of app.js; it is a
        # module now, so this checks the seam rather than the styling: the panel
        # opens, its remote fetches land, and nothing threw while it did.
        self.open_app()
        self.open_settings()
        self.page.wait_for_selector("#setEngineProfile button")
        summary = self.page.locator("#engineSummary").inner_text()
        self.assertTrue(summary.strip(), "the engine summary never filled in")
        self.assertNotIn("unavailable", summary.lower(), summary)
        status = self.page.locator("#remoteStatus").inner_text()
        self.assertIn("off", status.lower(), status)
        profiles = self.page.locator("#setEngineProfile button")
        self.assertEqual(profiles.count(), 4, "the engine offers exactly four profiles")
        names = [profiles.nth(i).inner_text().strip() for i in range(profiles.count())]
        self.assertEqual(names, ["Lite", "Balanced", "Max", "CPU"])
        # CPU paints now (issue #81), and the row says what a still costs before anyone
        # picks it: the size, and minutes, from /api/engine's estimate.
        note = self.page.locator("#engineCpuNote")
        self.page.wait_for_function(
            "() => /min each/.test(document.querySelector('#engineCpuNote').textContent)")
        self.assertIn("512x288", note.inner_text())
        self.assertNotIn("0.4", note.inner_text())
        # The font list comes from a scan, and the control used to stay empty until
        # the request returned: a first-time reader saw a blank row where the font
        # belongs. It must name the saved font from the first frame.
        value = self.page.locator("#setFontFamily").input_value()
        self.assertTrue(value.strip(), "the Reading font row rendered blank")
        self.assertGreater(self.page.locator("#setFontFamily option").count(), 1)
        # Repair faces is a real switch in the panel: the pass may redraw a
        # character's face into someone else, so it ships off - the default itself is
        # asserted in test_the_face_repair_switch_persists, which owns its own state.
        faces = self.page.locator("#setPolishFaces")
        self.assertEqual(faces.count(), 1, "the Repair faces switch is missing")
        self.assertIn(faces.get_attribute("aria-checked"), ("true", "false"))
        errors = [line for line in self.console if line.startswith("pageerror:")]
        self.assertEqual(errors, [], "the page threw while opening Settings")

    def test_the_face_repair_switch_persists(self) -> None:
        # Establish the state this test asserts instead of inheriting whatever the
        # previous run left behind: the data folder is shared across the suite.
        httpx.post(f"{self.base}/api/settings", json={"polishFaces": False}, timeout=10)
        self.open_app()
        self.open_settings()
        faces = self.page.locator("#setPolishFaces")
        self.assertEqual("false", faces.get_attribute("aria-checked"), "Repair faces defaults off")
        faces.click()
        self.page.wait_for_selector("#setPolishFaces[aria-checked='true']")
        saved = httpx.get(f"{self.base}/api/settings", timeout=10).json()
        self.assertTrue(saved["polishFaces"], saved)
        self.page.reload(wait_until="load")
        self.open_settings()
        self.assertEqual(
            "true",
            self.page.locator("#setPolishFaces").get_attribute("aria-checked"),
            "the switch is saved through /api/settings, so a reload must keep it",
        )
        # Leave the suite's data folder as it found it.
        httpx.post(f"{self.base}/api/settings", json={"polishFaces": False}, timeout=10)

    def test_the_cpu_profile_locks_the_extra_passes(self) -> None:
        # Issue #81: on the CPU every extra pass is another paint of minutes, so polish
        # and face repair cannot be turned on and Manga quality has one size there.
        if sys.platform == "darwin" and os.uname().machine == "arm64":
            self.skipTest("Apple Silicon paints through mflux whatever the profile says")
        before = httpx.get(f"{self.base}/api/settings", timeout=10).json()
        httpx.post(f"{self.base}/api/engine/profile", json={"profile": "cpu"}, timeout=30)
        try:
            self.open_app()
            self.open_settings()
            self.page.wait_for_function(
                "() => document.querySelector('#setPolish').disabled === true")
            for switch in ("#setPolish", "#setPolishFaces"):
                control = self.page.locator(switch)
                self.assertTrue(control.is_disabled(), f"{switch} can still be turned on")
                self.assertEqual("false", control.get_attribute("aria-checked"))
            self.assertTrue(self.page.locator('#setFilmQuality button[data-film-quality="high"]')
                            .is_disabled())
            self.assertIn("Painting on the CPU", self.page.locator("#engineCpuNote").inner_text())
            saved = httpx.get(f"{self.base}/api/settings", timeout=10).json()
            self.assertFalse(saved["autoScenes"], "choosing CPU leaves Scenes painting ahead")
        finally:
            # Back to the suite's pinned profile, with the reading settings it had.
            httpx.post(f"{self.base}/api/engine/profile", json={"profile": "balanced"}, timeout=30)
            httpx.post(f"{self.base}/api/settings", timeout=10, json={
                key: before[key] for key in ("autoScenes", "polishStills", "polishFaces",
                                             "filmQuality") if key in before})

    def test_the_highlight_switch_flips_and_persists(self) -> None:
        httpx.put(f"{self.base}/api/settings", json={"highlightWords": True}, timeout=10)
        self.open_app()
        self.open_settings()
        words = self.page.locator("#setHighlightWords")
        self.assertEqual("true", words.get_attribute("aria-checked"), "highlighting defaults on")
        words.click()
        self.page.wait_for_selector("#setHighlightWords[aria-checked='false']")
        saved = httpx.get(f"{self.base}/api/settings", timeout=10).json()
        self.assertFalse(saved["highlightWords"], saved)
        self.page.reload(wait_until="load")
        self.open_settings()
        self.assertEqual(
            "false",
            self.page.locator("#setHighlightWords").get_attribute("aria-checked"),
            "the switch is saved through /api/settings, so a reload must keep it",
        )
        # Leave the suite's data folder as it found it.
        httpx.put(f"{self.base}/api/settings", json={"highlightWords": True}, timeout=10)

    def test_a_proposed_note_waits_for_approval_and_sends_the_reader_s_edit(self) -> None:
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)
        self.open_app()
        self.page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
        doc_id = self.doc["id"]
        cite = f"{doc_id}:2"
        self.page.route("**/api/librarian", lambda route: route.fulfill(json={
            "enabled": True, "installed": True, "ready": True, "reason": "", "provider": "local",
            "providers": [{"id": "local", "name": "On this computer", "cloud": False}]}))
        self.page.route("**/api/librarian/pending", lambda route: route.fulfill(json={"pending": []}))
        self.page.route("**/api/librarian/ask", lambda route: route.fulfill(json={
            "status": "needs_approval", "thread": "t1", "question": "q", "steps": [], "usage": {},
            "approval": {"callId": "c1", "tool": "save_note",
                         "arguments": {"cite": cite, "text": "Keeper climbs at dusk."},
                         "preview": {"title": "Save a note on Cited", "book": "Cited",
                                     "passage": "<img src=x onerror=alert(1)>", "note": "Keeper climbs at dusk."}}}))
        sent = []

        def approve(route):
            sent.append(json.loads(route.request.post_data or "{}"))
            route.fulfill(json={"status": "answered", "question": "q", "seconds": 0.5,
                                "grounded": True, "answer": "Saved your note.", "citations": [],
                                "ungrounded": [], "steps": [{"tool": "save_note", "error": None,
                                "summary": "You approved: Save a note on Cited"}]})

        self.page.route("**/api/librarian/approve", approve)
        self.open_settings()
        self.page.click("#setLibrarian")
        self.page.wait_for_selector("#setLibrarian[aria-checked='true']")
        self.page.locator("#settingsModal [data-close]").first.click()
        self.page.wait_for_selector("#settingsModal", state="hidden")
        self.page.click("#librarianBtn")
        self.page.fill("#librarianInput", "Save a note about the keeper")
        self.page.click("#librarianAsk")
        self.page.wait_for_selector("#librarianApproval:not([hidden])")
        self.assertIn("Save a note on Cited", self.page.text_content("#librarianApproval") or "")
        self.assertEqual(0, self.page.locator("#librarianApproval img").count(),
                         "book text is shown as text, never as markup")
        self.assertEqual([], sent, "nothing is sent before the reader decides")
        self.page.fill("#librarianApproval textarea", "My own words.")
        self.page.click("#librarianApproval .btn-primary")
        self.page.wait_for_selector("#librarianResult:not([hidden])")
        self.assertEqual([{"thread": "t1", "decision": "approve",
                           "arguments": {"cite": cite, "text": "My own words."}}], sent)
        self.assertTrue(self.page.locator("#librarianApproval").is_hidden())
        self.assertIn("Saved your note.", self.page.text_content("#librarianAnswer") or "")
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)

    def test_a_reviewed_translation_shows_the_draft_and_what_to_check(self) -> None:
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)
        self.open_app()
        self.page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
        self.page.route("**/api/librarian", lambda route: route.fulfill(json={
            "enabled": True, "installed": True, "ready": True, "reason": "", "provider": "local",
            "providers": [{"id": "local", "name": "On this computer", "cloud": False}]}))
        self.page.route("**/api/librarian/pending", lambda route: route.fulfill(json={"pending": []}))
        self.page.route("**/api/librarian/ask", lambda route: route.fulfill(json={
            "status": "answered", "question": "q", "seconds": 2, "grounded": True,
            "answer": "Here is the translation.", "citations": [], "ungrounded": [], "steps": [],
            "reviews": [{"cite": "x:0", "targetLang": "es", "glossary": None, "needsHuman": True,
                         "reviewComplete": True, "draft": "Pagó <b>1.520</b> libras.",
                         "issues": [{"type": "number", "span": "1.520", "severity": "high",
                                     "suggestion": "The source says 1,250.", "confidence": 0.7,
                                     "glossary_term": None, "source": "check"}]}]}))
        self.open_settings()
        self.page.click("#setLibrarian")
        self.page.wait_for_selector("#setLibrarian[aria-checked='true']")
        self.page.locator("#settingsModal [data-close]").first.click()
        self.page.wait_for_selector("#settingsModal", state="hidden")
        self.page.click("#librarianBtn")
        self.page.fill("#librarianInput", "Translate the ledger line")
        self.page.click("#librarianAsk")
        self.page.wait_for_selector("#librarianResult:not([hidden])")
        text = self.page.text_content("#librarianAnswer") or ""
        self.assertIn("Pagó <b>1.520</b> libras.", text, "the draft is shown as text")
        self.assertEqual(0, self.page.locator("#librarianAnswer .librarian-draft b").count())
        self.assertIn("for you to check", text)
        self.assertIn("The source says 1,250.", text)
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)

    def test_an_automation_token_is_shown_once_and_can_be_revoked(self) -> None:
        self.open_app()
        self.page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
        self.open_settings()
        self.page.wait_for_selector("#librarianAutomationState:has-text('No token')")
        self.page.click("#librarianAutomationCreate")
        field = self.page.locator("#librarianAutomationToken")
        field.wait_for(state="visible")
        self.assertTrue(field.input_value().startswith("rla_"))
        self.assertIn("not shown again", self.page.text_content("#librarianAutomationState") or "")
        self.page.click("#librarianAutomationRevoke")
        self.page.wait_for_selector("#librarianAutomationToken", state="hidden")
        self.assertEqual("", field.input_value())
        self.assertIn("No token", self.page.text_content("#librarianAutomationState") or "")
        self.page.locator("#settingsModal [data-close]").first.click()

    def test_the_librarian_is_off_then_answers_with_a_citation_that_opens_the_book(self) -> None:
        # Only this test's own setting: the server is shared by the whole suite, and a
        # changed first-run setting here would put a setup card over later tests.
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)
        self.open_app()
        # The first-run cards (voice, translation, stills engine) depend on this machine
        # and arrive asynchronously; this journey is about the Librarian, so keep them shut.
        self.page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
        self.assertFalse(self.page.locator("#librarianBtn").is_visible(), "off by default")
        doc_id = self.doc["id"]
        # The real agent needs a model server; the panel's job is to render what it says.
        self.page.route("**/api/librarian", lambda route: route.fulfill(json={
            "enabled": True, "installed": True, "ready": True, "reason": "", "provider": "local",
            "providers": [{"id": "local", "name": "On this computer", "cloud": False}]}))
        self.page.route("**/api/librarian/ask", lambda route: route.fulfill(json={
            "question": "q", "seconds": 1.2, "grounded": False,
            "answer": f"It opens the book [{doc_id}:2] and not [ffffffffffff:9].",
            "citations": [{"cite": f"{doc_id}:2", "docId": doc_id, "unit": 2,
                           "title": "Cited", "text": "<b>not markup</b>"}],
            "ungrounded": ["ffffffffffff:9"],
            "steps": [{"tool": "search_library", "summary": "Searched your library for \u201cbook\u201d (1 passages)",
                       "error": None}],
            "stillIndexing": ["<i>New Book</i>"],
        }))
        self.open_settings()
        self.page.click("#setLibrarian")
        self.page.wait_for_selector("#setLibrarian[aria-checked='true']")
        self.page.locator("#settingsModal [data-close]").first.click()
        self.page.wait_for_selector("#settingsModal", state="hidden")
        self.page.wait_for_selector("#librarianBtn:not([hidden])")
        self.page.click("#librarianBtn")
        self.page.fill("#librarianInput", "Where is it?")
        self.page.click("#librarianAsk")
        self.page.wait_for_selector("#librarianResult:not([hidden])")
        chips = self.page.locator(".cite-chip")
        self.assertEqual(2, chips.count())
        self.assertTrue(chips.nth(1).is_disabled(), "an invented citation is not clickable")
        self.assertEqual(0, self.page.locator("#librarianSources b").count(),
                         "book text is shown as text, never as markup")
        answer = self.page.text_content("#librarianAnswer") or ""
        self.assertIn("still being indexed: <i>New Book</i>", answer,
                      "a book added a moment ago is named, not called missing")
        self.assertEqual(0, self.page.locator("#librarianAnswer i").count())
        chips.first.click()
        self.page.wait_for_selector("#librarianModal", state="hidden")
        self.page.wait_for_selector("#reader .unit, #reader p")
        httpx.put(f"{self.base}/api/settings", json={"librarianEnabled": False}, timeout=10)

    def test_choosing_cloud_shows_the_notice_and_never_keeps_the_key_in_the_page(self) -> None:
        key = "sk-ant-api03-" + "Z" * 40 + "-ui-marker"
        state = {"hasKey": False, "consented": False}

        def status(route):
            route.fulfill(json={
                "enabled": True, "installed": True, "ready": False, "reason": "", "provider": "local",
                "providers": [
                    {"id": "local", "name": "On this computer", "cloud": False},
                    {"id": "claude", "name": "Claude (Anthropic)", "cloud": True,
                     "hasKey": state["hasKey"], "consented": state["consented"],
                     "where": "console.anthropic.com > API keys",
                     "notice": "With Claude, your question and the passages are sent to Claude."},
                ]})

        def save(route):
            state["hasKey"] = True
            route.fulfill(json={"provider": "claude", "hasKey": True})

        self.page.route("**/api/librarian", status)
        self.page.route("**/api/librarian/key", save)
        self.open_app()
        self.page.add_style_tag(content="#firstRun,#translateSetup,#engineSetup{display:none!important}")
        self.open_settings()
        self.page.select_option("#librarianProvider", "claude")
        self.page.wait_for_selector("#librarianCloud:not([hidden])")
        self.assertIn("passages", self.page.text_content("#librarianNotice") or "")
        self.page.fill("#librarianKey", key)
        self.page.click("#librarianKeySave")
        self.page.wait_for_selector("#librarianConsent:not([hidden])")
        self.assertEqual("", self.page.input_value("#librarianKey"), "the key field is cleared")
        self.assertNotIn(key, self.page.content(), "the key is nowhere in the page")
        self.assertIn("keychain", self.page.text_content("#librarianKeyState") or "")

    def test_the_mark_is_on_the_page_before_the_voice_starts(self) -> None:
        # At a sentence boundary the clip used to start playing and the mark only
        # arrived on the next animation frame, so every sentence began with the
        # voice a frame or two ahead of the highlight. The clip is now held until
        # it can decode and its first word is painted, so no call to play() may
        # happen while the sentence on screen has no word marked.
        #
        # The voice is stubbed with silence: the ordering asserted here is
        # client-side, and real synthesis would make CI depend on the weights.
        payload = {
            "duration": 0.9,
            "words": [
                {"text": f"w{index}", "start": round(0.04 + index * 0.2, 3),
                 "end": round(0.22 + index * 0.2, 3)}
                for index in range(4)
            ],
            "spoken": "stub",
            "translated": False,
            "urls": [],
        }
        # Record what the page looks like at the instant the player is asked to
        # make a sound, which is the moment this test is about.
        self.page.add_init_script(
            """
            (() => {
              window.__plays = [];
              const realPlay = HTMLMediaElement.prototype.play;
              HTMLMediaElement.prototype.play = function (...args) {
                window.__plays.push({
                  marks: document.querySelectorAll('#reader .w.is-active').length,
                  t: +this.currentTime.toFixed(3),
                });
                return realPlay.apply(this, args);
              };
            })();
            """
        )
        self.open_app()
        # The app's CSP allows media from this page and blob:, but not data:, so
        # the silent clip is handed over as a blob URL.
        payload["urls"] = self.page.evaluate(
            """(base64) => {
                const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
                const urls = [];
                for (let i = 0; i < 6; i += 1) {
                    urls.push(URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' })));
                }
                return urls;
            }""",
            wav_base64(0.9),
        )
        handed_out: list[str] = []

        def handle(route) -> None:
            index = min(len(handed_out), len(payload["urls"]) - 1)
            handed_out.append(payload["urls"][index])
            body = dict(payload, url=payload["urls"][index])
            body.pop("urls")
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        self.page.route("**/api/tts", handle)
        try:
            self.page.locator(".lib-item", has_text=TITLE).first.click()
            self.page.wait_for_selector("#reader .unit, #reader p")
            self.page.click("#playBtn")
            deadline = time.time() + 10
            while time.time() < deadline:
                if self.page.evaluate("() => (window.__plays || []).length"):
                    break
                self.page.wait_for_timeout(100)
            plays = self.page.evaluate("() => window.__plays || []")
        finally:
            self.page.unroute("**/api/tts", handle)

        self.assertTrue(plays, "the player was never asked to start, so nothing was measured")
        unmarked = [entry for entry in plays if not entry["marks"]]
        self.assertEqual(
            unmarked, [],
            f"the voice was started while no word was marked: {unmarked}",
        )

    def test_follow_along_off_stops_the_page_following_the_voice(self) -> None:
        # Book view has two scroll paths - the unit ticker and the chapter
        # highlight - and the natural unit advance used to scroll unconditionally,
        # so the switch changed nothing while reading. Reading must now leave the
        # page alone; a sentence the reader asked for must still be brought into
        # view, which is also the proof that nothing here is merely inert.
        payload = {
            "duration": 0.9,
            "words": [
                {"text": f"w{index}", "start": round(0.04 + index * 0.2, 3),
                 "end": round(0.22 + index * 0.2, 3)}
                for index in range(4)
            ],
            "spoken": "stub",
            "translated": False,
            "urls": [],
        }
        self.page.add_init_script(
            """
            (() => {
              window.__scrolls = [];
              const chip = () => {
                const el = document.getElementById('autoBtn');
                return el ? el.classList.contains('is-on') : null;
              };
              const realInto = Element.prototype.scrollIntoView;
              Element.prototype.scrollIntoView = function (...args) {
                window.__scrolls.push({ via: 'scrollIntoView', follow: chip(), id: this.id || '' });
                return realInto.apply(this, args);
              };
              const realTo = Element.prototype.scrollTo;
              Element.prototype.scrollTo = function (...args) {
                window.__scrolls.push({ via: 'scrollTo', follow: chip(), id: this.id || '' });
                return realTo.apply(this, args);
              };
            })();
            """
        )
        self.open_app()
        payload["urls"] = self.page.evaluate(
            """(base64) => {
                const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
                return Array.from({ length: 8 }, () => URL.createObjectURL(
                    new Blob([bytes], { type: 'audio/wav' })));
            }""",
            wav_base64(0.9),
        )

        def handle(route) -> None:
            body = dict(payload, url=payload["urls"][0])
            body.pop("urls")
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        # A short window makes the reader scrollable, so "it did not move" is a
        # measurement rather than a coincidence of the text fitting.
        self.page.set_viewport_size({"width": 900, "height": 480})
        self.page.route("**/api/tts", handle)
        try:
            self.page.locator(".lib-item", has_text=TITLE).first.click()
            self.page.wait_for_selector("#reader .unit, #reader p")
            if self.page.evaluate("() => document.getElementById('autoBtn').classList.contains('is-on')"):
                self.page.click("#autoBtn")
            self.page.evaluate("() => { window.__scrolls.length = 0; }")
            self.page.click("#playBtn")
            self.page.wait_for_timeout(3500)
            while_reading = self.page.evaluate("() => window.__scrolls || []")
        finally:
            self.page.unroute("**/api/tts", handle)

        followed = [call for call in while_reading if call["follow"] is False]
        self.assertEqual(
            followed, [],
            f"the page followed the voice with Follow along off: {followed[:3]}",
        )
    def test_search_finds_a_phrase_in_the_book(self) -> None:
        self.open_app()
        self.page.click("#searchBtn")
        self.page.fill("#searchInput", PHRASE)
        self.page.wait_for_selector(".search-hit", timeout=20000)
        hit = self.page.locator(".search-hit").first
        self.assertIn(PHRASE, hit.inner_text().lower())

    def test_theme_changes_and_survives_a_reload(self) -> None:
        self.open_app()
        self.open_settings()
        before = self.page.evaluate("document.documentElement.dataset.theme")
        options = self.page.locator("#setThemeSelect option")
        self.assertGreater(options.count(), 1)
        values = [options.nth(i).get_attribute("value") for i in range(options.count())]
        other = next(value for value in values if value != before)
        self.page.select_option("#setThemeSelect", other)
        self.assertNotEqual(
            before,
            self.page.evaluate("document.documentElement.dataset.theme"),
        )
        self.page.reload(wait_until="load")
        self.page.wait_for_selector(".lib-item")
        self.assertEqual(
            other,
            self.page.evaluate("document.documentElement.dataset.theme"),
            "the theme is saved through /api/settings, so a reload must keep it",
        )

    def test_auto_generate_switches_flip_and_persist(self) -> None:
        self.open_app()
        self.open_settings()
        scenes = self.page.locator("#setAutoScenes")
        films = self.page.locator("#setAutoFilms")
        self.assertEqual("true", scenes.get_attribute("aria-checked"), "Scenes defaults on")
        self.assertEqual("false", films.get_attribute("aria-checked"), "Chapter films defaults off")

        films.click()
        self.page.wait_for_selector("#setAutoFilms[aria-checked='true']")
        saved = httpx.get(f"{self.base}/api/settings", timeout=10).json()
        self.assertTrue(saved["autoFilms"])
        self.assertNotIn("autoGenerate", saved, "the old single switch is gone")

        films.click()
        self.page.wait_for_selector("#setAutoFilms[aria-checked='false']")

    # ------------------------------------------- reported defects, 0.3.3
    def test_the_cog_is_reachable_while_a_translation_shows(self) -> None:
        # The translated-sentence bar is a fixed overlay. Centred on the window it
        # sat over the sidebar footer and swallowed the click, so Settings could not
        # be opened while reading with a foreign voice.
        self.open_app()
        self.page.set_viewport_size({"width": 808, "height": 420})
        self.page.evaluate(
            """
            () => {
              const bar = document.getElementById('translationBar');
              document.getElementById('translationLang').textContent = 'ES';
              document.getElementById('translationText').textContent =
                'La oración número once tiene suficientes palabras para llenar un ritmo.';
              bar.hidden = false;
            }
            """
        )
        self.page.wait_for_timeout(200)
        geometry = self.page.evaluate(
            """
            () => {
              const bar = document.getElementById('translationBar').getBoundingClientRect();
              const side = document.querySelector('.sidebar').getBoundingClientRect();
              const cog = document.querySelector('#settingsBtn').getBoundingClientRect();
              const top = document.elementsFromPoint(
                cog.x + cog.width / 2, cog.y + cog.height / 2)[0];
              return {
                overlap: bar.left < side.right,
                topTag: top.tagName,
                topIsCog: !!top.closest('#settingsBtn'),
              };
            }
            """
        )
        self.assertFalse(geometry["overlap"], "the bar reaches into the sidebar")
        self.assertTrue(geometry["topIsCog"], f"the cog is covered by {geometry['topTag']}")
        self.page.click("#settingsBtn")
        self.page.wait_for_selector("#settingsModal:not([hidden])")

    def test_the_search_footer_sits_inside_the_card(self) -> None:
        # The footer had no padding while the header and body inset their content by
        # 20px, so the hint and the button sat on the card's border.
        self.open_app()
        self.page.click("#searchBtn")
        self.page.wait_for_selector("#searchModal:not([hidden])")
        gaps = self.page.evaluate(
            """
            () => {
              const card = document.querySelector('.modal-card.search-card').getBoundingClientRect();
              const hint = document.querySelector('.search-card .modal-foot .hint')
                .getBoundingClientRect();
              const button = document.querySelector('#searchIndexBtn').getBoundingClientRect();
              return {
                left: hint.left - card.left,
                right: card.right - button.right,
              };
            }
            """
        )
        self.assertGreaterEqual(gaps["left"], 18, f"hint is {gaps['left']}px from the edge")
        self.assertGreaterEqual(gaps["right"], 18, f"button is {gaps['right']}px from the edge")

    def test_the_voice_options_carry_the_theme_colours(self) -> None:
        # A transparent control made Chromium paint the popup light under a dark
        # theme; the options are painted now.
        self.open_app()
        colours = self.page.evaluate(
            """
            () => {
              const option = document.querySelector('#voiceSel option');
              const style = getComputedStyle(option);
              const main = getComputedStyle(document.querySelector('.main'));
              return { option: style.backgroundColor, main: main.backgroundColor };
            }
            """
        )
        self.assertNotIn(
            colours["option"], ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"),
            "the option is unpainted, so the platform default wins",
        )

    def test_the_voice_model_row_names_a_broken_file(self) -> None:
        # The row only exists when the weights cannot be used, and it has to say
        # which file is wrong: the failure used to surface as a raw ONNX error when
        # the reader pressed play.
        health = httpx.get(f"{self.base}/api/health", timeout=10).json()
        health["modelReady"] = False
        health["modelError"] = "stub"
        health["modelProblem"] = "kokoro-v1.0.onnx is 4 bytes, not the 100 MB it should be"
        health["modelDownload"] = {"running": False, "done": False, "error": None, "size": 0}
        self.page.route(
            "**/api/health",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(health)
            ),
        )
        self.open_app()
        self.open_settings()
        self.page.wait_for_selector("#voiceModelRow:not([hidden])")
        problem = self.page.locator("#voiceModelProblem").inner_text()
        self.assertIn("4 bytes", problem)
        button = self.page.locator("#voiceModelRepair")
        self.assertEqual(
            button.inner_text().strip(), "Download it again", "the repair must be offered"
        )
        self.assertFalse(button.is_disabled())

    def test_the_voice_model_row_hides_when_the_model_works(self) -> None:
        # The suite runs on a home with no weights, so a healthy model has to be
        # served: the row must disappear rather than nag a working install.
        health = httpx.get(f"{self.base}/api/health", timeout=10).json()
        health["modelReady"] = True
        health["modelError"] = None
        health["modelProblem"] = None
        health["modelDownload"] = {"running": False, "done": False, "error": None, "size": 0}
        self.page.route(
            "**/api/health",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(health)
            ),
        )
        self.open_app()
        self.open_settings()
        self.assertTrue(
            self.page.locator("#voiceModelRow").is_hidden(),
            "a healthy install should not show a repair row",
        )

    def test_an_idle_search_note_paints_nothing(self) -> None:
        # The report was a purple sliver between the status line and the results. The
        # note now removes its own children when it hides, so no part of it can
        # outlive it.
        self.open_app()
        self.page.click("#searchBtn")
        self.page.wait_for_selector("#searchModal:not([hidden])")
        state = self.page.evaluate(
            """
            () => {
              const note = document.getElementById('searchNote');
              const bar = note.querySelector('.search-progress');
              const stray = [...document.querySelectorAll('.search-progress')]
                .filter(el => !el.closest('#searchNote'));
              return {
                noteHidden: note.hidden,
                noteChildren: note.childElementCount,
                strayBars: stray.length,
              };
            }
            """
        )
        self.assertEqual(state["strayBars"], 0, "a progress bar lives outside the note")
        if state["noteHidden"]:
            self.assertEqual(state["noteChildren"], 0, "the hidden note kept its children")

    def test_a_document_can_be_added_through_the_modal(self) -> None:
        self.open_app()
        self.page.click("#addBtn")
        self.page.wait_for_selector("#addModal:not([hidden])")
        self.page.fill("#pasteTitle", "Added Through The UI")
        self.page.fill("#pasteText", "A short passage added by the smoke test. It has two sentences.")
        # Assert what was typed before submitting: on a cold runner the fills can
        # land before the modal finishes rendering, and the failure then reads as a
        # wrong document title far from the cause.
        self.assertEqual("Added Through The UI", self.page.input_value("#pasteTitle"))
        self.page.click("#pasteAdd")
        # A hidden modal is not "visible", so this must wait for the hidden state.
        self.page.locator("#addModal").wait_for(state="hidden", timeout=20000)
        # Wait for the row we just added, not for "a second row": the library is
        # seeded, so nth-child(2) can match before the new title is painted.
        row = self.page.locator(".lib-title", has_text="Added Through The UI").first
        row.wait_for(timeout=20000)
        titles = self.page.locator(".lib-title").all_inner_texts()
        self.assertTrue(any("Added Through The UI" in title for title in titles), titles)


    def test_a_short_paste_says_what_it_needs_instead_of_ignoring_the_click(self) -> None:
        """Issue #148: the button disabled below three words while the handler silently
        rejected anything under ten characters, so "a b c" looked ready and did nothing."""
        self.open_app()
        self.page.click("#addBtn")
        self.page.wait_for_selector("#addModal:not([hidden])")
        self.page.fill("#pasteText", "two words")
        self.page.wait_for_function(
            "() => document.querySelector('#pasteAdd').disabled", timeout=5000)
        hint = self.page.text_content("#pasteCount") or ""
        self.assertIn("3 words", hint, f"the hint must say what is missing: {hint!r}")
        # Three short words is valid text: the button must enable *and* the click must work,
        # which is exactly the case the old pair of thresholds disagreed about.
        self.page.fill("#pasteTitle", "Three Words")
        self.page.fill("#pasteText", "a b c")
        self.page.wait_for_function(
            "() => !document.querySelector('#pasteAdd').disabled", timeout=5000)
        self.page.click("#pasteAdd")
        self.page.locator("#addModal").wait_for(state="hidden", timeout=20000)
        row = self.page.locator(".lib-title", has_text="Three Words").first
        row.wait_for(timeout=20000)

    def test_a_fresh_install_prepares_the_voice_instead_of_failing_at_play(self) -> None:
        """The stranger's first screen: progress, not a play button that 503s.

        The server under test has no weights, so the only thing hidden is the gate's
        consent: /api/health is rewritten to claim a first run, and the download route is
        answered by the test rather than by the network.
        """
        page = self.page
        calls = {"post": 0, "get": 0, "health": 0}

        def rewrite_health(route):
            response = route.fetch()
            body = response.json()
            body["modelReady"] = False
            body["modelProblem"] = "kokoro-v1.0.onnx is missing"
            body["firstRun"] = {"needed": True, "auto": True}
            calls["health"] += 1
            route.fulfill(response=response, json=body)

        def download_post(route):
            calls["post"] += 1
            route.fulfill(json={"started": True, "state": {"running": True, "progress": None}})

        def download_status(route):
            calls["get"] += 1
            if calls["get"] < 2:
                route.fulfill(json={
                    "ready": False,
                    "state": {"running": True, "progress": {
                        "label": "Kokoro-82M model", "downloaded": 120_000_000,
                        "total": 310_000_000, "percent": 38.7, "mbPerSecond": 12.4}},
                })
            else:
                route.fulfill(json={"ready": True, "state": {"running": False, "done": True}})

        page.route("**/api/health", rewrite_health)
        page.route("**/api/voice-model", lambda route: (
            download_post(route) if route.request.method == "POST" else download_status(route)))
        page.goto(self.base, wait_until="domcontentloaded")

        page.wait_for_selector("#firstRun:not([hidden])", timeout=15000)
        page.wait_for_function(
            "() => document.querySelector('#firstRunDetail').textContent.includes('MB')",
            timeout=15000)
        detail = page.text_content("#firstRunDetail") or ""
        self.assertIn("Kokoro-82M model", detail)
        self.assertGreater(calls["post"], 0, "the gate never asked for a download")

        # And it gets out of the way once the voice is there.
        page.wait_for_function(
            "() => document.querySelector('#firstRun').hidden", timeout=20000)
        self.assertGreaterEqual(calls["get"], 2, "the bar never polled for progress")

    def test_the_gate_can_be_declined(self) -> None:
        page = self.page
        page.route("**/api/health", lambda route: route.fulfill(json={
            **(route.fetch().json()),
            "modelReady": False,
            "modelProblem": "kokoro-v1.0.onnx is missing",
            "firstRun": {"needed": True, "auto": True},
        }))
        page.route("**/api/voice-model", lambda route: route.fulfill(
            json={"started": True, "state": {"running": True, "progress": None}}))
        page.goto(self.base, wait_until="domcontentloaded")
        page.wait_for_selector("#firstRun:not([hidden])", timeout=15000)
        page.click("#firstRunSkip")
        page.wait_for_function(
            "() => document.querySelector('#firstRun').hidden", timeout=5000)
        # The library is still usable: the app is not held hostage by the download.
        self.assertTrue(page.is_visible("#library"))

    def test_the_gate_offers_a_translation_server_and_connects_it(self) -> None:
        """Detect and connect, in a real browser: no server is found, an address is typed,
        the endpoint says yes, and the card closes."""
        page = self.page
        page.route("**/api/translate?probe=true", lambda route: route.fulfill(json={
            "available": False, "backend": None, "apple": False, "configuredUrl": "",
            "savedUrl": "", "servers": [],
            "reason": "Translation needs a local model server.", "ports": [8091, 8080]}))

        def connect(route):
            route.fulfill(json={
                "available": True, "backend": "http",
                "configuredUrl": "http://127.0.0.1:8091/v1", "savedUrl": "",
                "servers": [], "reason": "", "ports": [8091],
                "connected": {"url": "http://127.0.0.1:8091/v1", "model": "qwen2.5-3b"},
            })

        page.route("**/api/translate", lambda route: connect(route))
        page.route("**/api/settings", lambda route: route.fulfill(json={"ok": True}))
        page.goto(self.base, wait_until="domcontentloaded")

        page.wait_for_selector("#translateSetup:not([hidden])", timeout=15000)
        self.assertIn("Nothing answered", page.text_content("#translateStatus") or "")
        # The server path lives behind "I already run a model server" now that the
        # on-device download is the primary offer.
        page.click("#translateSetup summary")
        page.fill("#translateUrl", "http://127.0.0.1:8091/v1")
        page.click("#translateConnect")
        page.wait_for_function(
            "() => document.querySelector('#translateSetup').hidden", timeout=10000)

    def test_checking_the_box_fetches_the_on_device_translator(self) -> None:
        """The first-run offer: a checkbox, no extra button, and it starts the download."""
        page = self.page
        posts: list[dict] = []
        state = {"installed": False, "running": True}

        def local() -> dict:
            return {
                "enabled": True, "variant": "7b", "installed": state["installed"],
                "runtime": True, "server": {"running": False, "url": ""},
                "download": {"running": state["running"], "done": state["installed"],
                             "error": None,
                             "progress": {"percent": 100, "label": "the model"}},
                "variants": {"7b": {"label": "7B", "bytes": 4_500_000_000, "note": ""}},
                "reason": "",
            }

        def model(route):
            if route.request.method == "POST":
                posts.append(route.request.post_data_json or {})
                state["installed"] = True
                state["running"] = False
            route.fulfill(json=local())

        def status(route):
            route.fulfill(json={
                "available": state["installed"],
                "backend": "local" if state["installed"] else None,
                "apple": False, "configuredUrl": "", "savedUrl": "", "servers": [],
                "local": local(), "serverOnly": [], "reason": "", "ports": [8091],
            })

        page.route("**/api/translate/model", model)
        page.route("**/api/translate", status)
        page.route("**/api/translate?probe=true", status)
        page.route("**/api/settings", lambda route: route.fulfill(json={"ok": True}))
        page.goto(self.base, wait_until="domcontentloaded")
        page.wait_for_selector("#translateSetup:not([hidden])", timeout=15000)
        self.assertIn("4.5", page.text_content("#translateLocalSize") or "")
        page.check("#translateLocalInstall")
        page.wait_for_function(
            "() => document.querySelector('#translateSetup').hidden", timeout=15000)
        self.assertTrue(posts, "checking the box must start the download")
        self.assertEqual("7b", posts[0].get("variant"))

    def test_checking_the_smaller_download_also_starts_it(self) -> None:
        """Issue #165: the smaller option was a modifier with no visible effect.

        A reader who ticks "Smaller download" and nothing else expects that download to
        start; the only control that started anything used to be the other checkbox.
        """
        page = self.page
        posts: list[dict] = []
        state = {"installed": False, "running": True}

        def local() -> dict:
            variant = posts[0].get("variant") if posts else "7b"
            return {
                "enabled": True, "variant": variant, "installed": state["installed"],
                "runtime": True, "server": {"running": False, "url": ""},
                "download": {"running": state["running"], "done": state["installed"],
                             "error": None, "variant": variant,
                             "progress": {"percent": 100, "label": "the model"}},
                "variants": {
                    "7b": {"label": "7B", "bytes": 4_500_000_000, "note": ""},
                    "1.5b": {"label": "1.5B", "bytes": 1_100_000_000, "note": ""},
                },
                "reason": "",
            }

        def model(route):
            if route.request.method == "POST":
                posts.append(route.request.post_data_json or {})
                state["installed"] = True
            route.fulfill(json=local())

        def status(route):
            route.fulfill(json={
                "available": state["installed"],
                "backend": "local" if state["installed"] else None,
                "apple": False, "configuredUrl": "", "savedUrl": "", "servers": [],
                "local": local(), "serverOnly": [], "reason": "", "ports": [8091],
            })

        page.route("**/api/translate/model", model)
        page.route("**/api/translate", status)
        page.route("**/api/settings", lambda route: route.fulfill(json={"ok": True}))
        page.goto(self.base, wait_until="domcontentloaded")
        page.wait_for_selector("#translateSetup:not([hidden])", timeout=15000)
        page.check("#translateLocalSmall")
        page.wait_for_function(
            "() => document.querySelector('#translateSetup').hidden", timeout=15000)
        self.assertTrue(posts, "ticking the smaller download must start it")
        self.assertEqual("1.5b", posts[0].get("variant"))
        self.assertTrue(posts[0].get("download"))
        self.assertIn("1.1", page.text_content("#translateLocalSize") or "")

    def test_the_stills_engine_is_offered_after_translation(self) -> None:
        """A GPU machine with no image-venv gets the third card, and the tick runs setup."""
        page = self.page
        posts: list[str] = []
        state = {"running": False, "done": False}

        def setup() -> dict:
            return {
                "available": True, "installed": state["done"], "needed": not state["done"],
                "python": "C:/tmp/image-venv/Scripts/python.exe", "profile": "balanced",
                "run": {"running": state["running"], "done": state["done"], "error": None,
                        "lines": ["gpu: AMD Radeon RX 9070 XT (amd)", "installing torch"]},
                "reason": "",
            }

        def engine(route):
            if route.request.method == "POST":
                posts.append(route.request.url)
                state["running"] = True
                state["done"] = True
            route.fulfill(json={"setup": setup()})

        # Apple makes prepareTranslation return before it shows a card, so the engine
        # offer is what a fresh first run sees after the voice.
        page.route("**/api/translate?probe=true", lambda route: route.fulfill(json={
            "available": False, "backend": None, "apple": True, "configuredUrl": "",
            "savedUrl": "", "servers": [], "reason": "", "ports": [8091]}))
        page.route("**/api/engine/setup", engine)
        page.route("**/api/engine", engine)
        page.route("**/api/settings", lambda route: route.fulfill(json={"ok": True}))
        page.goto(self.base, wait_until="domcontentloaded")
        page.wait_for_selector("#engineSetup:not([hidden])", timeout=15000)
        self.assertIn("about 16", page.text_content("#engineSetup") or "")
        page.check("#engineLocalInstall")
        page.wait_for_function(
            "() => document.querySelector('#engineSetup').hidden", timeout=15000)
        self.assertTrue(posts, "checking the box must start the setup")

    def test_declining_translation_turns_the_setting_off(self) -> None:
        page = self.page
        page.route("**/api/translate?probe=true", lambda route: route.fulfill(json={
            "available": False, "backend": None, "apple": False, "configuredUrl": "",
            "savedUrl": "", "servers": [], "reason": "needs a server", "ports": [8091]}))
        sent: list[dict] = []

        def settings(route):
            if route.request.method == "PUT":
                sent.append(route.request.post_data_json or {})
            route.fulfill(json={"ok": True})

        page.route("**/api/settings", settings)
        page.goto(self.base, wait_until="domcontentloaded")
        page.wait_for_selector("#translateSetup:not([hidden])", timeout=15000)
        page.click("#translateSkip")
        page.wait_for_function(
            "() => document.querySelector('#translateSetup').hidden", timeout=5000)
        self.assertTrue(sent, "Not now did not save anything")
        self.assertFalse(sent[-1].get("translateToVoice", True), "the setting stayed on")
        self.assertTrue(sent[-1].get("translateAsked"), "the question was not marked asked")

if __name__ == "__main__":
    unittest.main()
