"""A translator that breaks must not stop the reading, or leave servers behind.

When the on-device server could not start (a 7B model on a small machine, a slow disk)
every foreign sentence answered 500 and playback stopped, and each timed-out start left
its llama-server running while the next sentence spawned another.
"""
from __future__ import annotations

import unittest
from unittest import mock

from murmur import localmt, speak, translate


class ChainTests(unittest.TestCase):
    def test_a_local_start_failure_is_unavailable_not_a_crash(self) -> None:
        chain = translate.TranslatorChain()
        with mock.patch.object(chain, "_pick", return_value=chain.local), \
             mock.patch.object(chain.local, "translate",
                               side_effect=RuntimeError("llama-server did not answer")), \
             mock.patch.object(chain.http, "available", return_value=False):
            with self.assertRaises(translate.TranslateUnavailable) as caught:
                chain.translate("Hola.", "en")
        self.assertIn("did not answer", str(caught.exception))

    def test_prepare_reads_the_original_when_translation_breaks(self) -> None:
        broken = mock.Mock()
        broken.backend.return_value = "local"
        broken.available.return_value = True
        broken.translate.side_effect = OSError("socket closed")
        with mock.patch.object(translate, "translator", broken), \
             mock.patch.object(speak.store, "translation_get", return_value=None), \
             mock.patch.object(speak.language, "detect", return_value="en"):
            result = speak.prepare("The original sentence.", "ef_dora")
        self.assertEqual("The original sentence.", result["text"])
        self.assertFalse(result["translated"])
        self.assertIn("socket closed", result["error"])


class FakeChild:
    def __init__(self, exits: bool) -> None:
        self.exits = exits
        self.killed = False

    def poll(self):
        return 1 if (self.exits or self.killed) else None

    def terminate(self) -> None:
        self.killed = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout=None) -> int:
        return 0


class ServerStartTests(unittest.TestCase):
    def setUp(self) -> None:
        localmt.stop()
        self.addCleanup(localmt.stop)

    def start(self, child: FakeChild, timeout: float):
        import tempfile
        from pathlib import Path

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(localmt, "installed", return_value=True), \
             mock.patch.object(localmt, "binary_path", return_value=Path("llama-server")), \
             mock.patch.object(localmt, "model_paths", return_value=[Path("m.gguf")]), \
             mock.patch.object(localmt, "runtime_root", return_value=Path(folder.name)), \
             mock.patch.object(localmt.proc, "spawn", return_value=child), \
             mock.patch.object(localmt.urllib.request, "urlopen", side_effect=OSError("refused")), \
             mock.patch.object(localmt.time, "sleep"):
            return localmt.ensure_server(timeout=timeout)

    def test_a_start_that_times_out_stops_the_child_and_closes_the_log(self) -> None:
        child = FakeChild(exits=False)
        with self.assertRaises(RuntimeError):
            self.start(child, timeout=0.05)
        self.assertTrue(child.killed, "the server was left running")
        self.assertFalse(localmt.running())
        self.assertIsNone(localmt._server)
        self.assertIsNone(localmt._server_log)
        self.assertEqual("", localmt.endpoint())

    def test_a_child_that_exits_is_reported_and_cleared(self) -> None:
        with self.assertRaises(RuntimeError) as caught:
            self.start(FakeChild(exits=True), timeout=5)
        self.assertIn("exited", str(caught.exception))
        self.assertIsNone(localmt._server)


if __name__ == "__main__":
    unittest.main()
