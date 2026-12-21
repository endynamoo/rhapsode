"""Every download the app runs or loads is pinned by SHA-256 (review item S2).

A size check catches a truncated file, not a substituted one. These tests fail if a
new download is added without a checksum, if a URL follows a moving branch instead of
a fixed revision, or if a redirect is allowed to drop from https to http.
"""
from __future__ import annotations

import re
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from murmur import config, detectors, download, localmt, semantic

SHA = re.compile(r"^[0-9a-f]{64}$")


class FetchRequiresAChecksumTests(unittest.TestCase):
    def test_sha256_is_required(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(TypeError):
                download.fetch("https://example.invalid/x", Path(folder) / "x")  # type: ignore[call-arg]

    def test_a_redirect_to_plain_http_is_refused(self) -> None:
        handler = download._HttpsOnlyRedirect()
        request = urllib.request.Request("https://example.org/file")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 302, "Found", {},
                                     "http://example.org/file")

    def test_an_https_redirect_is_followed(self) -> None:
        handler = download._HttpsOnlyRedirect()
        request = urllib.request.Request("https://github.com/file")
        followed = handler.redirect_request(request, None, 302, "Found", {},
                                            "https://objects.githubusercontent.com/file")
        self.assertIsNotNone(followed)


class EverySourceIsPinnedTests(unittest.TestCase):
    def test_llama_cpp_archives(self) -> None:
        for key, (url, _floor, sha) in localmt.ASSETS.items():
            with self.subTest(platform=key):
                self.assertRegex(sha, SHA)
                self.assertIn(f"/{localmt.TAG}/", url)

    def test_the_linux_arm_archive_exists_under_its_published_name(self) -> None:
        url = localmt.ASSETS["linux-aarch64"][0]
        self.assertTrue(url.endswith(f"llama-{localmt.TAG}-bin-ubuntu-arm64.tar.gz"), url)

    def test_translation_weights_and_licence(self) -> None:
        for name, spec in localmt.VARIANTS.items():
            with self.subTest(variant=name):
                self.assertRegex(spec["revision"], r"^[0-9a-f]{40}$")
                self.assertRegex(spec["licence_sha256"], SHA)
                for _file, _size, sha in spec["files"]:
                    self.assertRegex(sha, SHA)

    def test_kokoro_weights(self) -> None:
        self.assertEqual(set(config.MODEL_URLS), set(config.MODEL_SHA256))
        for name, sha in config.MODEL_SHA256.items():
            with self.subTest(name=name):
                self.assertRegex(sha, SHA)

    def test_search_model(self) -> None:
        self.assertRegex(semantic.REVISION, r"^[0-9a-f]{40}$")
        self.assertNotIn("/resolve/main", semantic._BASE_URL)
        for name, entry in semantic.FILES.items():
            with self.subTest(name=name):
                self.assertRegex(entry[2], SHA)

    def test_detector_models(self) -> None:
        self.assertEqual(set(detectors.MODEL_URLS), set(detectors.MODEL_SHA256))
        for name, url in detectors.MODEL_URLS.items():
            with self.subTest(name=name):
                self.assertNotIn("/resolve/main/", url)
                self.assertRegex(detectors.MODEL_SHA256[name], SHA)


class DetectorDownloadTests(unittest.TestCase):
    def test_detectors_download_through_the_checked_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(detectors, "models_dir", return_value=Path(folder)), \
             mock.patch.object(detectors, "_download_failed", False), \
             mock.patch.object(download, "fetch") as fetch:
            fetch.side_effect = lambda url, dest, **kw: dest.write_bytes(b"x" * 2048) or dest
            detectors._fetch(detectors.FACES_MODEL)
        self.assertEqual(detectors.MODEL_SHA256[detectors.FACES_MODEL],
                         fetch.call_args.kwargs["sha256"])


if __name__ == "__main__":
    unittest.main()
