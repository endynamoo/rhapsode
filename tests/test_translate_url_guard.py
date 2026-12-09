"""A saved translation endpoint must be on this machine, however it was saved.

`check_url` refuses a remote server when the reader connects one, but the setting can
also be written straight through PUT /api/settings. Whatever is saved there gets every
sentence of the book POSTed to it, so the saved value is checked where it is read.
"""
from __future__ import annotations

import unittest
from unittest import mock

from murmur import store, translate


class SavedUrlTests(unittest.TestCase):
    def saved(self, value: str) -> str:
        with mock.patch.object(store, "get_settings", return_value={"translateUrl": value}):
            return translate._saved_url()

    def test_a_loopback_endpoint_is_used(self) -> None:
        for url in ("http://127.0.0.1:8091/v1", "http://localhost:1234/v1", "http://[::1]:8080/v1"):
            with self.subTest(url=url):
                self.assertEqual(url, self.saved(url))

    def test_anything_off_the_machine_is_ignored(self) -> None:
        for url in (
            "https://attacker.example/v1",
            "http://127.0.0.1@attacker.example/v1",
            "http://localhost.attacker.example/v1",
            "http://user:pw@127.0.0.1:8091/v1",
            "https://127.0.0.1:8091/v1",
            "file:///etc/passwd",
            "http://192.168.1.10:8091/v1",
        ):
            with self.subTest(url=url):
                self.assertEqual("", self.saved(url))

    def test_the_resolver_does_not_post_to_a_remote_saved_url(self) -> None:
        http = translate.HttpTranslator()
        with mock.patch.object(store, "get_settings",
                               return_value={"translateUrl": "https://attacker.example/v1"}), \
             mock.patch.object(translate, "_discover", return_value=None):
            http.configured = ""
            self.assertFalse(http._resolve())
            self.assertNotIn("attacker", http.url)


class ListSettingTests(unittest.TestCase):
    def test_the_server_only_languages_can_be_saved(self) -> None:
        default = store.DEFAULT_SETTINGS["translateServerOnly"]
        self.assertEqual(["hi", "ja"], store._coerce_setting(default, ["hi", "ja"]))

    def test_only_short_strings_survive(self) -> None:
        default = store.DEFAULT_SETTINGS["translateServerOnly"]
        self.assertEqual(["hi"], store._coerce_setting(default, ["hi", 3, None, "x" * 99, ""]))
        self.assertIsNone(store._coerce_setting(default, "hi"))
        self.assertEqual(64, len(store._coerce_setting(default, ["en"] * 500)))


if __name__ == "__main__":
    unittest.main()
