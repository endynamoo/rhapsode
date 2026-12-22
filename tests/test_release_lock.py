"""The release build installs exact versions, and the licence notice names those versions.

Issue #169 S12: the requirements files are open lower bounds, so a release used to ship
whatever PyPI had that day while licenses/SOURCES.md named the versions somebody checked
once. These tests hold the three pieces together: the per-platform locks in constraints/,
the release workflows that install with them, and the version data in the notice.
"""
import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release_lock.py"


def load():
    spec = importlib.util.spec_from_file_location("release_lock", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def step(workflow: str, name: str) -> str:
    """The text of one workflow step, from its `- name:` line to the next step."""
    match = re.search(r"- name: " + re.escape(name) + r"\n(.*?)(?=\n      - (?:name|uses):|\Z)",
                      workflow, re.S)
    if match is None:
        raise AssertionError(f"no step named {name!r}")
    return match.group(1)


class LockFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock = load()

    def test_every_release_platform_has_a_lock(self):
        for name in ("windows", "macos-arm64", "macos-x86_64"):
            path = ROOT / "constraints" / f"release-{name}.txt"
            self.assertTrue(path.exists(), f"{path.relative_to(ROOT)} is missing")

    def test_every_line_is_an_exact_pin(self):
        for target in self.lock.TARGETS.values():
            pins, problems = self.lock.parse_lock(target.lock_path.read_text(encoding="utf-8"))
            self.assertEqual(problems, [], target.name)
            # The full resolved set, not just the top-level names.
            self.assertGreater(len(pins), 100, target.name)
            for name in ("kokoro-onnx", "phonemizer", "espeakng-loader", "misaki",
                         "pyopenjtalk", "langgraph", "anthropic", "pyinstaller", "pywebview"):
                self.assertIn(name, pins, f"{target.name} lock does not pin {name}")

    def test_platform_packages_are_in_their_own_lock_only(self):
        windows = self.lock.read_lock(self.lock.TARGETS["windows"])
        self.assertIn("winsdk", windows)
        self.assertIn("pythonnet", windows)
        self.assertNotIn("pyobjc-framework-vision", windows)
        for name in ("macos-arm64", "macos-x86_64"):
            mac = self.lock.read_lock(self.lock.TARGETS[name])
            self.assertIn("pyobjc-framework-vision", mac)
            self.assertNotIn("winsdk", mac)
            self.assertNotIn("pillow-heif", mac)  # requirements.txt skips it on darwin

    def test_each_lock_says_what_it_was_resolved_for(self):
        for target in self.lock.TARGETS.values():
            self.assertIn(self.lock.header_line(target),
                          target.lock_path.read_text(encoding="utf-8"), target.name)

    def test_the_locks_satisfy_the_requirements_files(self):
        # A raised lower bound without a re-lock would otherwise install the old pin.
        if importlib.util.find_spec("packaging") is None:
            self.skipTest("packaging is not installed")
        for target in self.lock.TARGETS.values():
            self.assertEqual(self.lock.unsatisfied_requirements(target), [], target.name)

    def test_the_targets_match_the_builds(self):
        installer = read(ROOT / ".github" / "workflows" / "installer.yml")
        self.assertIn(f'python-version: "{self.lock.TARGETS["windows"].python}"', installer)
        build = read(ROOT / "build_app.sh")
        for name in ("macos-arm64", "macos-x86_64"):
            self.assertIn(f"uv venv -p {self.lock.TARGETS[name].python} ", build)
            # Wheels are resolved for the oldest macOS the bundle says it runs on.
            self.assertEqual(self.lock.TARGETS[name].macos, self.lock.macos_minimum())


class NoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock = load()

    def test_the_notice_matches_the_locks(self):
        self.assertEqual(self.lock.inventory_problems(), [])

    def test_sources_carries_the_generated_table(self):
        sources = read(ROOT / "licenses" / "SOURCES.md")
        self.assertIn(self.lock.BEGIN, sources)
        self.assertIn(self.lock.END, sources)
        for target in self.lock.TARGETS.values():
            self.assertIn(target.label, sources)

    def test_a_stale_version_in_the_notice_is_caught(self):
        sources = read(ROOT / "licenses" / "SOURCES.md")
        phonemizer = self.lock.read_lock(self.lock.TARGETS["windows"])["phonemizer"]
        stale = sources.replace(f"| {phonemizer} |", "| 0.0.1 |", 1)
        self.assertNotEqual(stale, sources)
        problems = self.lock.inventory_problems(sources=stale)
        self.assertTrue(any("phonemizer" in p for p in problems), problems)

    def test_a_moved_wheel_with_an_unchecked_library_is_caught(self):
        locks = {name: self.lock.read_lock(t) for name, t in self.lock.TARGETS.items()}
        locks["windows"]["soundfile"] = "99.0.0"
        problems = self.lock.inventory_problems(locks=locks)
        self.assertTrue(any("libsndfile" in p and "99.0.0" in p for p in problems), problems)


class WorkflowTests(unittest.TestCase):
    def test_the_windows_release_installs_with_the_lock(self):
        installer = read(ROOT / ".github" / "workflows" / "installer.yml")
        body = step(installer, "Install build dependencies")
        installs = [line for line in body.splitlines()
                    if re.search(r"\bpip install\b.*-r ", line)]
        self.assertTrue(installs)
        for line in installs:
            self.assertIn("-c constraints/release-windows.txt", line)
        for name in ("requirements.txt", "requirements-lang.txt", "requirements-agents.txt",
                     "requirements-build.txt"):
            self.assertIn(f"-r {name}", body)

    def test_the_windows_release_builds_in_its_own_venv(self):
        """The runner's Python carries pipx and its dependencies, which failed the
        environment check; a fresh .venv holds exactly the lock."""
        installer = read(ROOT / ".github" / "workflows" / "installer.yml")
        body = step(installer, "Install build dependencies")
        self.assertIn("python -m venv .venv", body)
        installs = [line for line in body.splitlines()
                    if re.search(r"\bpip install\b.*-r ", line)]
        self.assertTrue(all(line.strip().startswith(".venv\\Scripts\\python.exe")
                            for line in installs), installs)
        check = step(installer, "The bundle matches the lock and the licence notice")
        self.assertIn(".venv\\Scripts\\python.exe scripts/release_lock.py check-build", check)

    def test_the_macos_build_installs_with_the_lock(self):
        build = read(ROOT / "build_app.sh")
        installs = [line for line in build.splitlines() if "uv pip install" in line]
        self.assertTrue(installs)
        for line in installs:
            self.assertIn('-c "$LOCK"', line)
        self.assertIn("constraints/release-macos-arm64.txt", build)
        self.assertIn("constraints/release-macos-x86_64.txt", build)

    def test_ci_checks_the_built_bundle_against_the_lock(self):
        installer = read(ROOT / ".github" / "workflows" / "installer.yml")
        check = step(installer, "The bundle matches the lock and the licence notice")
        self.assertIn("scripts/release_lock.py check-build --target windows --bundle dist/Rhapsode",
                      check)
        self.assertLess(installer.index("- name: Build the app and the installer"),
                        installer.index("- name: The bundle matches the lock"))

        macos = read(ROOT / ".github" / "workflows" / "macos.yml")
        check = step(macos, "The bundle matches the lock and the licence notice")
        self.assertIn(".venv/bin/python scripts/release_lock.py check-build "
                      "--target macos-${{ matrix.arch }} --bundle dist/Rhapsode.app", check)
        self.assertLess(macos.index("- name: Build the app"),
                        macos.index("- name: The bundle matches the lock"))
        # Every matrix arch has a lock to check against.
        lock = load()
        for arch in re.findall(r"arch: (\S+)", macos):
            self.assertIn(f"macos-{arch}", lock.TARGETS)

    def test_a_lock_change_triggers_both_release_builds(self):
        for name in ("installer.yml", "macos.yml"):
            workflow = read(ROOT / ".github" / "workflows" / name)
            self.assertIn('"constraints/**"', workflow, name)
            self.assertIn('"scripts/release_lock.py"', workflow, name)


class BuildCheckTests(unittest.TestCase):
    """The CI step's logic, on made-up environments and bundles."""

    @classmethod
    def setUpClass(cls):
        cls.lock = load()

    def test_an_environment_that_matches_passes(self):
        lock = {"numpy": "2.3.0", "phonemizer": "3.6.0"}
        installed = {"numpy": "2.3.0", "phonemizer": "3.6.0", "pip": "25.3"}
        self.assertEqual(self.lock.compare_environment(installed, lock), [])

    def test_drift_extras_and_gaps_in_the_environment_fail(self):
        lock = {"numpy": "2.3.0", "phonemizer": "3.6.0", "soundfile": "0.14.0"}
        installed = {"numpy": "2.4.0", "phonemizer": "3.6.0", "requests": "2.33.0"}
        problems = "\n".join(self.lock.compare_environment(installed, lock))
        self.assertIn("numpy 2.4.0", problems)
        self.assertIn("requests", problems)
        self.assertIn("soundfile", problems)

    def test_the_bundle_is_read_from_its_dist_info_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, version in (("Phonemizer", "3.6.0"), ("numpy", "2.4.0"),
                                  ("left_over", "1.0")):
                info = Path(tmp) / "_internal" / f"{name}-{version}.dist-info"
                info.mkdir(parents=True)
                (info / "METADATA").write_text(
                    f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nbody\n",
                    encoding="utf-8")
            found = self.lock.bundle_distributions(Path(tmp))
        self.assertEqual(found, {"phonemizer": {"3.6.0"}, "numpy": {"2.4.0"},
                                 "left-over": {"1.0"}})
        problems = "\n".join(self.lock.compare_bundle(
            found, lock={"phonemizer": "3.6.0", "numpy": "2.3.0"},
            notice={"phonemizer": "3.6.0", "numpy": "2.3.0"}))
        self.assertIn("numpy 2.4.0", problems)
        self.assertIn("left-over", problems)
        self.assertNotIn("phonemizer", problems)

    def test_a_copy_vendored_inside_a_locked_package_is_not_a_separate_install(self):
        """setuptools/_vendor/importlib_metadata-8.7.1.dist-info failed the first CI run:
        a vendored copy ships with its parent, so only the parent has to be locked."""
        with tempfile.TemporaryDirectory() as tmp:
            for rel, name, version in (
                    ("_internal/setuptools-84.2.1.dist-info", "setuptools", "84.2.1"),
                    ("_internal/setuptools/_vendor/importlib_metadata-8.7.1.dist-info",
                     "importlib_metadata", "8.7.1")):
                info = Path(tmp) / rel
                info.mkdir(parents=True)
                (info / "METADATA").write_text(
                    f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nbody\n",
                    encoding="utf-8")
            found = self.lock.bundle_distributions(Path(tmp))
            vendored = self.lock.vendored_distributions(Path(tmp))
        self.assertEqual({"setuptools": {"84.2.1"}}, found)
        self.assertEqual({"importlib-metadata": {("8.7.1", "setuptools")}}, vendored)
        self.assertEqual([], self.lock.compare_vendored(vendored, {"setuptools": "84.2.1"}))
        self.assertTrue(self.lock.compare_vendored(vendored, {}),
                        "a vendored copy whose parent is not locked still fails")

    def test_a_bundled_package_the_notice_does_not_list_fails(self):
        problems = self.lock.compare_bundle({"phonemizer": {"3.6.0"}},
                                            lock={"phonemizer": "3.6.0"}, notice={})
        self.assertTrue(any("phonemizer" in p and "SOURCES.md" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
