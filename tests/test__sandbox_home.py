"""Point the whole suite at a throwaway data directory, before anything reads it.

`murmur.config` fixes HOME (the database, the clip cache, exports, models) the moment it
is imported. Several tests start `TestClient(server.app)`, whose lifespan opens the
database, warms the voice model and prunes week-old exports - and without this they did
all of that in the developer's real `%LOCALAPPDATA%\\Rhapsode`.

The double underscore is load-bearing: `unittest discover` imports test modules in
sorted order, and `test__` sorts before every `test_<letter>` module, so this runs
before any of them imports `murmur`. A caller that sets MURMUR_HOME itself (a CI job
that wants a fixed folder) is left alone.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import unittest

if "MURMUR_HOME" not in os.environ:
    _SANDBOX = tempfile.mkdtemp(prefix="rhapsode-tests-")
    os.environ["MURMUR_HOME"] = _SANDBOX
    atexit.register(shutil.rmtree, _SANDBOX, True)


class SandboxHomeTests(unittest.TestCase):
    def test_the_suite_never_touches_the_real_data_directory(self) -> None:
        from murmur import config

        if "MURMUR_HOME" in os.environ and os.environ["MURMUR_HOME"] != globals().get("_SANDBOX"):
            self.skipTest("MURMUR_HOME was chosen by the caller")
        self.assertEqual(config.HOME, config.Path(os.environ["MURMUR_HOME"]).resolve())
        real = config._default_home().expanduser().resolve()
        self.assertNotEqual(config.HOME, real)


if __name__ == "__main__":
    unittest.main()
