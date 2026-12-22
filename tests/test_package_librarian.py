"""The packaged app ships a working Librarian, and every build path proves it.

The Librarian's packages are optional, and the app hides the panel when they are
missing, so a build that forgot them looked fine and shipped no Librarian (0.3.6-beta's
specs named none of them). These tests pin the pieces that keep that from coming back.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from murmur import config  # noqa: F401 - fixes config.HOME before a test moves MURMUR_HOME

ROOT = Path(__file__).resolve().parents[1]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def agents_requirements() -> list[str]:
    names = []
    for line in read("requirements-agents.txt").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(re.split(r"[<>=!~;\s\[]", line, 1)[0].lower())
    return names


# Import names for the distributions the frozen app needs. The MCP server is left out on
# purpose: it is launched as `python -m murmur.librarian.mcp_server`, and a packaged app
# has no interpreter for that, so it stays a source-install feature.
FROZEN = {"langgraph": "langgraph", "langgraph-checkpoint-sqlite": "langgraph",
          "anthropic": "anthropic", "keyring": "keyring"}
SOURCE_ONLY = {"mcp"}


class SpecTests(unittest.TestCase):
    def test_every_runtime_agent_requirement_is_collected_by_both_specs(self) -> None:
        wanted = [name for name in agents_requirements() if name not in SOURCE_ONLY]
        self.assertTrue(wanted)
        for spec in ("packaging/Rhapsode-win.spec", "packaging/Rhapsode.spec"):
            text = read(spec)
            match = re.search(r"AGENT_PACKAGES = [\[(](.*?)[\])]", text, re.S)
            self.assertIsNotNone(match, f"{spec} has no AGENT_PACKAGES")
            listed = set(re.findall(r'"([\w.]+)"', match.group(1)))
            for name in wanted:
                self.assertIn(name, FROZEN, f"new agents requirement {name}: map it here")
                self.assertIn(FROZEN[name], listed, f"{spec} does not collect {name}")
            # keyring and langchain-core read package metadata at run time.
            self.assertTrue({"keyring", "langchain_core", "jaraco"} <= listed, spec)

    def test_both_specs_add_the_agent_packages_to_the_collect_loop(self) -> None:
        self.assertIn("packages += AGENT_PACKAGES", read("packaging/Rhapsode-win.spec"))
        self.assertIn(") + AGENT_PACKAGES:", read("packaging/Rhapsode.spec"))


class BuildPathTests(unittest.TestCase):
    def test_every_build_installs_the_agents_extra(self) -> None:
        self.assertIn("-r requirements-agents.txt", read("build_app.sh"))
        installer = read(".github/workflows/installer.yml")
        installs = [line for line in installer.splitlines() if "pip install " in line]
        self.assertTrue(any("-r requirements-agents.txt" in line for line in installs))
        # The build script refuses to run without the language extra; CI never installed
        # it, which is why the Windows installer job had failed since 0.3.6-beta.
        self.assertTrue(any("-r requirements-lang.txt" in line for line in installs))

    def test_the_windows_build_refuses_without_the_extra_and_checks_the_frozen_app(self) -> None:
        script = read("scripts/build_installer.ps1")
        self.assertIn("the agents extra is missing", script)
        self.assertIn("'--check-librarian'", script)
        self.assertIn("if (-not $report.ok) { Fail", script)
        # The check runs before the web assets are copied, i.e. inside the build branch.
        self.assertLess(script.index("'--check-librarian'"), script.index("Say 'web assets'"))

    def test_macos_ci_checks_the_librarian_in_the_bundle(self) -> None:
        self.assertIn("Rhapsode --check-librarian", read(".github/workflows/macos.yml"))

    def test_the_entry_point_routes_the_flag_before_the_app_starts(self) -> None:
        entry = read("packaging/entry.py")
        self.assertIn('"--check-librarian" in sys.argv', entry)
        self.assertLess(entry.index("--check-librarian"), entry.index("from murmur.desktop import main"))


class CheckTests(unittest.TestCase):
    def test_the_check_refuses_to_run_against_another_data_folder(self) -> None:
        from murmur.librarian import selfcheck

        with tempfile.TemporaryDirectory() as other, \
                mock.patch.dict(os.environ, {"MURMUR_HOME": other}):
            with self.assertRaisesRegex(RuntimeError, "throwaway MURMUR_HOME"):
                selfcheck.run()

    def test_the_check_answers_one_question_in_a_fresh_process(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "report.json"
            env = {k: v for k, v in os.environ.items() if k != "MURMUR_HOME"}
            done = subprocess.run([sys.executable, "-m", "murmur.librarian.selfcheck", str(out)],
                                  cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
            report = json.loads(out.read_text(encoding="utf-8"))
        checks = dict(report["checks"])
        if sys.platform.startswith("linux"):
            # A headless Linux runner has no Secret Service; the packaged builds are
            # Windows and macOS, where a missing keychain backend is a real failure.
            checks.pop("keyring")
        else:
            self.assertEqual(0, done.returncode, done.stderr[-800:])
        self.assertTrue(all(c["ok"] for c in checks.values()), report)
        self.assertIn("rhapsode-selfcheck-", report["home"])
        self.assertEqual("SqliteSaver", report["checks"]["ask"]["value"])


if __name__ == "__main__":
    unittest.main()
