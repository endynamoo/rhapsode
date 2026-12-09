"""Late answers must land where they were asked for, and failures must be said once.

Source-level guards in the style of test_follow_along: each names the bug it stops.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
APP = WEB / "app.js"
SETTINGS = WEB / "views" / "settings.js"


def body_of(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    depth = 0
    # The body's brace, not one in a destructured parameter list.
    for index in range(source.index(") {", start) + 2, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index]
    raise AssertionError(f"{name} never closes")


class ClipCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = APP.read_text(encoding="utf-8")

    def test_a_clip_is_cached_only_for_the_epoch_that_asked(self) -> None:
        # A prefetch still running when another book opened cached its audio and
        # word times as the new book's sentence i.
        body = body_of(self.source, "getClip")
        self.assertIn("const epoch = state.clipEpoch", body)
        self.assertRegex(body, r"epoch === state\.clipEpoch[^\n]*\n\s*state\.clips\.set")

    def test_a_finished_request_only_forgets_itself(self) -> None:
        body = body_of(self.source, "getClip")
        self.assertNotRegex(body, r"(?<!=== promise\) )state\.pending\.delete\(i\);\n\s*return clip")
        self.assertEqual(2, body.count("state.pending.get(i) === promise"))

    def test_every_cache_reset_moves_the_epoch(self) -> None:
        # Clearing the maps without bumping the epoch lets an in-flight request refill them.
        for name in ("openDoc", "setVoice"):
            with self.subTest(name=name):
                body = body_of(self.source, name)
                self.assertIn("resetClips()", body)
                self.assertNotIn("state.clips.clear()", body)
        self.assertIn("state.clipEpoch++", body_of(self.source, "resetClips"))
        self.assertEqual(1, self.source.count("state.clips.clear()"),
                         "a cache reset outside resetClips() skips the epoch")


class OpenDocTests(unittest.TestCase):
    def setUp(self) -> None:
        self.body = body_of(APP.read_text(encoding="utf-8"), "openDoc")

    def test_the_book_clicked_last_wins(self) -> None:
        self.assertIn("const seq = ++state.openSeq", self.body)
        self.assertIn("if (seq !== state.openSeq) return;", self.body)

    def test_a_search_hit_in_the_open_book_moves_the_voice(self) -> None:
        # Moving only the highlight left the old sentence playing under the new one.
        head = self.body[: self.body.index("stopAudio();\n  const seq")]
        self.assertIn("playUnit(target, { restart: true })", head)


class LateAnswerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = APP.read_text(encoding="utf-8")

    def test_word_boxes_belong_to_the_pdf_that_asked(self) -> None:
        body = body_of(self.source, "loadPdfWords")
        self.assertIn("state.doc.id !== docId", body)

    def test_cinema_prefetch_writes_into_its_own_book(self) -> None:
        body = body_of(self.source, "prefetchCinema")
        self.assertIn("const cinema = state.cinema", body)
        self.assertNotIn("state.cinema.cache.set", body)
        self.assertIn("data.ready", body)

    def test_an_export_is_saved_once(self) -> None:
        # Overlapping polls both saw "done" and saved twice.
        start = self.source.index("Exporting 0 of")
        region = self.source[start:start + 2500]
        self.assertIn("if (polling || finished) return;", region)
        self.assertIn("polling = false", region)


class SettingsSaveTests(unittest.TestCase):
    def test_save_settings_reports_whether_it_saved(self) -> None:
        body = body_of(SETTINGS.read_text(encoding="utf-8"), "saveSettings")
        self.assertIn("return true;", body)
        self.assertIn("return false;", body)

    def test_toggles_do_not_announce_a_change_that_was_not_saved(self) -> None:
        source = APP.read_text(encoding="utf-8")
        bare = re.findall(r"^\s+await saveSettings\(\{ \w+: next \}\);$", source, re.M)
        self.assertEqual([], bare, "a toggle ignores whether its save worked")


class SetupControlTests(unittest.TestCase):
    def test_every_end_of_the_stills_setup_gives_the_controls_back(self) -> None:
        body = body_of(APP.read_text(encoding="utf-8"), "startEngineSetup")
        self.assertGreaterEqual(body.count("releaseEngineSetupControls()"), 3)

    def test_a_failed_ffmpeg_status_is_not_the_end_of_the_download(self) -> None:
        body = body_of(APP.read_text(encoding="utf-8"), "startFfmpegDownload")
        self.assertIn("state.available === undefined", body)
        self.assertGreaterEqual(body.count("release()"), 3)


if __name__ == "__main__":
    unittest.main()
