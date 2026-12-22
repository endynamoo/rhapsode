"""Every download delivers its licence text, and a licence that fails is never "done" (S9).

Review item S9: Kokoro and the detectors fetched no licence, MiniLM wrote the string
"Apache-2.0" into a JSON file, the Qwen licence fetch swallowed its failure, and no
download card linked a licence. These tests pin the fix:

* each download saves the pinned licence text beside its files (no network: the fetch
  is replaced by one that writes known bytes, and the pins are pointed at those bytes);
* a licence that cannot be fetched fails the download, or shows as "missing" beside
  weights that were installed before licences were delivered;
* every download card in the page carries a licence link the server can resolve.
"""
from __future__ import annotations

import dataclasses
import hashlib
import re
import tempfile
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

from murmur import (
    bootstrap,
    config,
    detectors,
    download,
    ffmpeg,
    licences,
    localmt,
    models_api,
    semantic,
)

ROOT = Path(__file__).resolve().parent.parent
TEXT = b"Fake licence text for the tests\n"
TEXT_SHA = hashlib.sha256(TEXT).hexdigest()


class FakeFetch:
    """Stands in for download.fetch: licences get TEXT, everything else a weight file."""

    def __init__(self, fail: set[str] | None = None, weight_bytes: int = 4096) -> None:
        self.fail = fail or set()
        self.urls: list[str] = []
        self.weight_bytes = weight_bytes

    @staticmethod
    def is_licence(url: str) -> bool:
        return url.rsplit("/", 1)[-1] == "LICENSE"

    def __call__(self, url: str, dest: Path, *, sha256: str, **_kw) -> Path:
        self.urls.append(url)
        if any(part in url for part in self.fail):
            raise download.DownloadError(f"{url}: HTTP Error 503: offline")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(TEXT if self.is_licence(url) else b"w" * self.weight_bytes)
        return dest

    @property
    def weights(self) -> list[str]:
        return [url for url in self.urls if not self.is_licence(url)]


def pinned_to_fake(spec: licences.Licence) -> licences.Licence:
    return dataclasses.replace(spec, sha256=TEXT_SHA)


def wait_until_idle(state, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        snapshot = state()
        if not snapshot.get("running"):
            return snapshot
        time.sleep(0.02)
    raise AssertionError("the download thread did not finish")


class TempHome(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.patch(config, "MODELS_DIR", self.root)
        self.patch(config, "HOME", self.root)

    def patch(self, target, name, value) -> None:
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)


# ---------------------------------------------------------------- the pins
class LicencePinTests(unittest.TestCase):
    def test_every_licence_is_pinned_to_a_commit_and_a_checksum(self) -> None:
        specs = [licences.KOKORO, licences.MINILM, licences.YUNET, licences.RTMDET,
                 licences.RTMPOSE, licences.LLAMA_CPP]
        specs += [localmt.licence_spec(name) for name in localmt.VARIANTS]
        for spec in specs:
            with self.subTest(component=spec.component):
                self.assertRegex(spec.sha256, r"^[0-9a-f]{64}$")
                self.assertRegex(spec.url, r"/[0-9a-f]{40}/")
                self.assertTrue(spec.url.startswith("https://"))
                self.assertTrue(spec.spdx)

    def test_texts_not_from_the_downloads_own_repository_say_so(self) -> None:
        # Only the Qwen and llama.cpp texts come from the repository the files come from.
        for spec in (licences.KOKORO, licences.MINILM, licences.YUNET, licences.RTMDET,
                     licences.RTMPOSE):
            with self.subTest(component=spec.component):
                self.assertTrue(spec.inherited)

    def test_a_licence_of_other_bytes_does_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "LICENSE"
            path.write_bytes(b"something else")
            self.assertFalse(licences.verified(licences.KOKORO, path))


# ---------------------------------------------------------------- Kokoro
class VoiceLicenceTests(TempHome):
    def setUp(self) -> None:
        super().setUp()
        self.patch(config, "MODEL_PATH", self.root / "kokoro-v1.0.onnx")
        self.patch(config, "VOICES_PATH", self.root / "voices-v1.0.bin")
        self.patch(config, "MODEL_MIN_BYTES", 1024)
        self.patch(config, "VOICES_MIN_BYTES", 1024)
        self.patch(licences, "KOKORO", pinned_to_fake(licences.KOKORO))
        self.addCleanup(bootstrap._STATE.update, running=False, done=False, error=None,
                        progress=None)

    def test_the_licence_is_saved_beside_the_weights(self) -> None:
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            bootstrap.download_weights()
        licence = self.root / "kokoro-v1.0.LICENSE"
        self.assertEqual(TEXT, licence.read_bytes())
        self.assertEqual(licence, bootstrap.licence_path())
        self.assertEqual(2, len(fetch.weights))
        self.assertTrue(FakeFetch.is_licence(fetch.urls[0]), "licence first, before 340 MB")
        state = bootstrap.licence_state()
        self.assertTrue(state["present"])
        self.assertFalse(state["missing"])
        self.assertEqual("Apache-2.0", state["name"])

    def test_a_failed_licence_fails_the_download_before_the_weights(self) -> None:
        fetch = FakeFetch(fail={"hexgrad/kokoro"})
        with mock.patch.object(download, "fetch", fetch):
            with self.assertRaises(licences.LicenceMissing):
                bootstrap.download_weights()
        self.assertEqual([], fetch.weights)

    def test_the_background_download_reports_a_failed_licence_as_an_error(self) -> None:
        fetch = FakeFetch(fail={"hexgrad/kokoro"})
        with mock.patch.object(download, "fetch", fetch):
            bootstrap.start_download()
            state = wait_until_idle(bootstrap.state)
        self.assertFalse(state["done"])
        self.assertIn("licence", state["error"])

    def test_weights_without_a_licence_show_it_missing_and_a_repair_fetches_it(self) -> None:
        config.MODEL_PATH.write_bytes(b"w" * 2048)
        config.VOICES_PATH.write_bytes(b"w" * 2048)
        self.assertTrue(bootstrap.licence_state()["missing"])
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch), \
             mock.patch.object(bootstrap, "fetch_language_data", return_value=True):
            bootstrap.start_download()
            state = wait_until_idle(bootstrap.state)
        self.assertTrue(state["done"], state)
        self.assertEqual([], fetch.weights, "only the licence is fetched")
        self.assertFalse(bootstrap.licence_state()["missing"])

    def test_setup_with_the_voice_installed_still_finishes_offline(self) -> None:
        """`python -m murmur.bootstrap` re-run with no network (scripts/setup.ps1 runs it
        every time) must not fail on a licence for weights that are already installed."""
        config.MODEL_PATH.write_bytes(b"w" * 2048)
        config.VOICES_PATH.write_bytes(b"w" * 2048)
        said: list[str] = []
        fetch = FakeFetch(fail={"hexgrad/kokoro"})
        with mock.patch.object(download, "fetch", fetch), \
             mock.patch.object(bootstrap, "_emit", said.append), \
             mock.patch.object(bootstrap, "fetch_language_data", return_value=True), \
             mock.patch("murmur.store.init") as init:
            bootstrap.main()
        init.assert_called_once()
        self.assertEqual([], fetch.weights)
        self.assertTrue(any("could not be fetched" in line for line in said), said)
        self.assertTrue(bootstrap.licence_state()["missing"])

    def test_the_status_route_reports_the_licence(self) -> None:
        status = models_api.voice_model_status()
        self.assertIn("licence", status)
        self.assertEqual("/api/licences/voice", status["licence"]["url"])


# ---------------------------------------------------------------- MiniLM
class SearchLicenceTests(TempHome):
    def setUp(self) -> None:
        super().setUp()
        self.patch(licences, "MINILM", pinned_to_fake(licences.MINILM))
        self.addCleanup(semantic._download.update, state="idle", progress=0.0, error="")

    def test_the_licence_text_is_saved_not_just_its_name(self) -> None:
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            semantic._download_files()
        self.assertEqual(TEXT, (semantic.folder() / "LICENSE").read_bytes())
        status = semantic.status()
        self.assertEqual("idle", semantic._download["state"])
        self.assertTrue(status["licence"]["present"])

    def test_a_failed_licence_is_an_error_state_not_ready(self) -> None:
        fetch = FakeFetch(fail={"sentence-transformers"})
        with mock.patch.object(download, "fetch", fetch):
            semantic._download_files()
        status = semantic.status()
        self.assertEqual("error", status["state"])
        self.assertIn("licence", status["error"])
        self.assertEqual([], fetch.weights)

    def test_weights_without_a_licence_are_not_treated_as_finished(self) -> None:
        semantic.folder().mkdir(parents=True)
        for name in semantic.FILES:
            (semantic.folder() / name).write_bytes(b"w")
        self.assertTrue(semantic.status()["licence"]["missing"])
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            semantic.start_download()
            thread = semantic._download.get("thread")
            if thread is not None:
                thread.join(10)
        self.assertEqual([], fetch.weights)
        self.assertFalse(semantic.status()["licence"]["missing"])


# ---------------------------------------------------------------- detectors
class DetectorLicenceTests(TempHome):
    def setUp(self) -> None:
        super().setUp()
        self.patch(detectors, "_download_failed", False)
        self.patch(detectors, "_licence_failed", {})
        patcher = mock.patch.dict(detectors.LICENCES, {
            name: pinned_to_fake(spec) for name, spec in detectors.LICENCES.items()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_each_detector_saves_its_licence_beside_it(self) -> None:
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            for name in detectors.MODEL_URLS:
                detectors._fetch(name)
        for name in detectors.MODEL_URLS:
            with self.subTest(name=name):
                licence = detectors.licence_path(name)
                self.assertEqual(detectors.models_dir(), licence.parent)
                self.assertEqual(TEXT, licence.read_bytes())
        self.assertTrue(all(entry["present"] for entry in detectors.licence_states()))

    def test_a_new_download_fails_when_its_licence_does(self) -> None:
        fetch = FakeFetch(fail={"opencv_zoo"})
        with mock.patch.object(download, "fetch", fetch):
            with self.assertRaises(detectors.DetectorUnavailable):
                detectors._fetch(detectors.FACES_MODEL)
        self.assertEqual([], fetch.weights)
        self.assertFalse(detectors.model_path(detectors.FACES_MODEL).exists())

    def test_installed_weights_keep_working_and_show_the_licence_missing(self) -> None:
        weights = detectors.model_path(detectors.POSE_MODEL)
        weights.parent.mkdir(parents=True)
        weights.write_bytes(b"w" * 4096)
        fetch = FakeFetch(fail={"mmpose"})
        with mock.patch.object(download, "fetch", fetch):
            self.assertEqual(weights, detectors._fetch(detectors.POSE_MODEL))
        pose = next(e for e in detectors.licence_states() if e["key"] == "pose")
        self.assertTrue(pose["missing"])
        self.assertIn("could not be downloaded", pose["error"])


# ---------------------------------------------------------------- translator
class TranslatorLicenceTests(TempHome):
    def setUp(self) -> None:
        super().setUp()
        localmt.stop()
        self.patch(licences, "LLAMA_CPP", pinned_to_fake(licences.LLAMA_CPP))
        for name in localmt.VARIANTS:
            patcher = mock.patch.dict(localmt.VARIANTS[name], {"licence_sha256": TEXT_SHA})
            patcher.start()
            self.addCleanup(patcher.stop)
        self.patch(localmt, "variant", lambda: "1.5b")
        self.addCleanup(localmt._STATE.update, running=False, done=False, error=None)

    def _binary(self) -> None:
        binary = localmt.runtime_dir() / "llama-server.exe"
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(b"binary")
        (localmt.runtime_dir() / "llama-server").write_bytes(b"binary")

    def test_the_model_licence_is_saved_beside_the_weights(self) -> None:
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            localmt._fetch_weights("1.5b")
        self.assertEqual(TEXT, localmt.licence_path("1.5b").read_bytes())
        self.assertEqual(localmt.model_dir("1.5b"), localmt.licence_path("1.5b").parent)

    def test_a_failed_model_licence_is_not_swallowed(self) -> None:
        fetch = FakeFetch(fail={"/LICENSE"})
        with mock.patch.object(download, "fetch", fetch):
            with self.assertRaises(licences.LicenceMissing):
                localmt._fetch_weights("1.5b")
        self.assertEqual([], fetch.weights)

    def test_the_background_download_ends_in_an_error_not_done(self) -> None:
        self._binary()
        fetch = FakeFetch(fail={"Qwen2.5-1.5B-Instruct-GGUF"})
        with mock.patch.object(download, "fetch", fetch):
            localmt.start_download("1.5b")
            localmt._download_thread.join(10)
        state = localmt.state()
        self.assertFalse(state["done"])
        self.assertIn("licence", state["error"])

    def test_the_engine_licence_is_fetched_even_for_an_unpacked_runtime(self) -> None:
        self._binary()
        fetch = FakeFetch()
        with mock.patch.object(download, "fetch", fetch):
            localmt._fetch_runtime("1.5b")
        self.assertEqual(TEXT, localmt.runtime_licence_path().read_bytes())
        self.assertEqual([], fetch.weights)

    def test_status_reports_both_licences(self) -> None:
        status = localmt.status()
        self.assertEqual("/api/licences/translator", status["licence"]["url"])
        self.assertEqual("MIT", status["engineLicence"]["name"])
        self.assertFalse(status["licence"]["missing"], "nothing installed, nothing missing")


# ---------------------------------------------------------------- the route
class LicenceRouteTests(TempHome):
    def test_a_delivered_licence_is_served_as_text(self) -> None:
        self.patch(config, "MODEL_PATH", self.root / "kokoro-v1.0.onnx")
        self.patch(licences, "KOKORO", pinned_to_fake(licences.KOKORO))
        (self.root / "kokoro-v1.0.LICENSE").write_bytes(TEXT)
        response = models_api.licence_text("voice")
        self.assertEqual(TEXT.decode(), response.body.decode())

    def test_a_missing_licence_answers_404_naming_its_source(self) -> None:
        self.patch(config, "MODEL_PATH", self.root / "kokoro-v1.0.onnx")
        with self.assertRaises(HTTPException) as caught:
            models_api.licence_text("voice")
        self.assertEqual(404, caught.exception.status_code)
        self.assertIn(licences.KOKORO.url, caught.exception.detail)

    def test_a_file_of_other_bytes_is_not_served(self) -> None:
        self.patch(config, "MODEL_PATH", self.root / "kokoro-v1.0.onnx")
        (self.root / "kokoro-v1.0.LICENSE").write_text("not the licence")
        with self.assertRaises(HTTPException):
            models_api.licence_text("voice")

    def test_ffmpeg_reports_the_licence_from_its_archive(self) -> None:
        root = ffmpeg.install_root()
        (root / "bin").mkdir(parents=True)
        (root / "bin" / "ffmpeg.exe").write_bytes(b"x")
        ffmpeg.marker_path().write_text("{}")
        self.assertTrue(ffmpeg.licence_state()["missing"])
        (root / "license").write_text("GNU GENERAL PUBLIC LICENSE")
        state = ffmpeg.state()["licenceFile"]
        self.assertTrue(state["present"])
        self.assertIn("GNU", models_api.licence_text("ffmpeg").body.decode())


# ---------------------------------------------------------------- the page
class _Cards(HTMLParser):
    """Collects the licence links inside each element with an id."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str | None]] = []
        self.links: dict[str, list[dict]] = {}
        self.all_links: list[dict] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a" and "licence-link" in (attributes.get("class") or "").split():
            self.all_links.append(attributes)
            for _tag, ident in self.stack:
                if ident:
                    self.links.setdefault(ident, []).append(attributes)
        if tag not in {"input", "br", "img", "meta", "link", "hr"}:
            self.stack.append((tag, attributes.get("id")))

    def handle_endtag(self, tag):
        while self.stack:
            open_tag, _ = self.stack.pop()
            if open_tag == tag:
                break


class CardLinkTests(unittest.TestCase):
    #: Every card that downloads something, and the licences it must link.
    CARDS = {
        "voiceModelRow": {"voice"},
        "firstRun": {"voice"},
        "translateModelRow": {"translator", "translator-engine"},
        "translateSetup": {"translator", "translator-engine"},
        "polishRow": {"faces", "person", "pose"},
        "ffmpegRow": {"ffmpeg"},
    }

    @classmethod
    def setUpClass(cls) -> None:
        cls.page = _Cards()
        cls.page.feed((ROOT / "web" / "index.html").read_text(encoding="utf-8"))
        cls.script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    def test_every_download_card_links_its_licence(self) -> None:
        for card, keys in self.CARDS.items():
            with self.subTest(card=card):
                links = self.page.links.get(card, [])
                self.assertEqual(keys, {link.get("data-licence") for link in links})
                for link in links:
                    self.assertEqual(f"/api/licences/{link['data-licence']}", link["href"])
                    self.assertEqual("_blank", link.get("target"))

    def test_every_linked_licence_resolves_on_the_server(self) -> None:
        for link in self.page.all_links:
            with self.subTest(key=link["data-licence"]):
                self.assertIsNotNone(licences.resolve(link["data-licence"]))

    def test_the_search_model_note_links_its_licence(self) -> None:
        body = re.search(r"function renderSearchNote\(\)[\s\S]*?\n}\n", self.script).group(0)
        self.assertIn("licenceLink(semantic.licence)", body)
        self.assertIn("licence.missing", body)

    def test_the_cards_are_painted_from_the_status_routes(self) -> None:
        for call in ("paintLicence('voice', health.modelLicence)",
                     "paintLicence('voice', status.licence)",
                     "paintLicence('translator', local.licence)",
                     "paintLicence('translator-engine', local.engineLicence)",
                     "paintLicence('ffmpeg', state.licenceFile)",
                     "health.polish.licences"):
            with self.subTest(call=call):
                self.assertIn(call, self.script)


if __name__ == "__main__":
    unittest.main()
