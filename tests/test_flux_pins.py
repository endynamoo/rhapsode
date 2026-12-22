"""The FLUX.2 weights are pinned and checked like every other download (review item S7).

The rest of the app fetches through `download.fetch(..., sha256=...)` from fixed commits.
The stills engine fetched through the Hugging Face hub with no revision (whatever `main`
was that day) and no checksum. These tests fail if a hub download of the FLUX weights
loses its fixed commit, if a pin is not a commit or a SHA-256, or if a file that does not
match its pin is used. None of them touches the network.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from murmur import config, fluxgen, fluxweights, imaging

ROOT = Path(__file__).resolve().parent.parent
COMMIT = re.compile(r"^[0-9a-f]{40}$")
SHA = re.compile(r"^[0-9a-f]{64}$")
HUB_CALLS = ("hf_hub_download(", "snapshot_download(", "from_pretrained(", "from_single_file(")


def _calls(text: str, name: str) -> list[str]:
    """The argument text of every `name(...)` call, parentheses balanced."""
    found = []
    start = text.find(name)
    while start != -1:
        depth, i = 0, start + len(name) - 1
        while i < len(text):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        if not text[:start].rstrip(" ").endswith("def"):
            found.append(text[start:i + 1])
        start = text.find(name, i)
    return found


class PinShapeTests(unittest.TestCase):
    def test_every_repository_is_pinned_to_a_commit(self) -> None:
        for repo, rev in fluxweights.REVISIONS.items():
            with self.subTest(repo=repo):
                self.assertRegex(rev, COMMIT)

    def test_every_file_has_a_size_and_a_sha256(self) -> None:
        for name, (repo, files) in fluxweights.SETS.items():
            self.assertIn(repo, fluxweights.REVISIONS, name)
            self.assertTrue(files, name)
            for filename, (size, sha) in files.items():
                with self.subTest(set=name, file=filename):
                    self.assertIsInstance(size, int)
                    self.assertGreater(size, 0)
                    self.assertRegex(sha, SHA)

    def test_the_names_the_app_uses_are_the_pinned_repositories(self) -> None:
        self.assertEqual(fluxgen.DEFAULT_MODEL_ID, fluxweights.DIFFUSERS_REPO)
        self.assertEqual(config.FLUX_MODEL_ID, fluxweights.MFLUX_REPO)
        self.assertIn(fluxweights.GGUF_FILE, fluxweights.SETS["gguf"][1])

    def test_the_pipeline_set_covers_what_diffusers_loads(self) -> None:
        # Every folder the q4 pipeline reads, so nothing reaches the hub unchecked.
        files = fluxweights.SETS["pipeline"][1]
        for folder in ("scheduler/", "text_encoder/", "tokenizer/", "vae/"):
            self.assertTrue(any(f.startswith(folder) for f in files), folder)
        self.assertIn("model_index.json", files)
        self.assertIn("transformer/config.json", files)


class SourcesPassARevisionTests(unittest.TestCase):
    """A source scan: no hub download of the FLUX weights without a fixed commit."""

    def _sources(self):
        for folder in ("murmur", "scripts"):
            for path in sorted((ROOT / folder).rglob("*")):
                if path.suffix in {".py", ".ps1", ".sh"} and path.is_file():
                    yield path

    def test_every_hub_call_passes_a_revision(self) -> None:
        seen = 0
        for path in self._sources():
            text = path.read_text("utf-8", errors="replace")
            for name in HUB_CALLS:
                for call in _calls(text, name):
                    seen += 1
                    with self.subTest(file=path.relative_to(ROOT).as_posix(), call=call[:80]):
                        self.assertRegex(call, r"\b(config_)?revision=")
        self.assertGreater(seen, 0, "the scan found no hub calls at all; is it looking in the right place?")

    def test_setup_scripts_fetch_through_fluxweights(self) -> None:
        engine = (ROOT / "scripts" / "setup_engine.ps1").read_text("utf-8")
        self.assertIn("fetch gguf", engine)
        self.assertIn("fetch pipeline", engine)
        self.assertIn("_internal\\fluxweights.py", engine)
        self.assertIn("fluxweights.py fetch gguf", (ROOT / "scripts" / "setup_image.ps1").read_text("utf-8"))
        flux = (ROOT / "scripts" / "setup_flux.sh").read_text("utf-8")
        self.assertIn("fluxweights.py fetch mflux", flux)
        self.assertNotIn('--model "mflux-community/', flux)
        for script in ("setup_engine.ps1", "setup_image.ps1", "setup_flux.sh"):
            text = (ROOT / "scripts" / script).read_text("utf-8")
            with self.subTest(script=script):
                self.assertNotIn("hf_hub_download", text)
                self.assertNotIn("snapshot_download", text)

    def test_the_windows_bundle_ships_fluxweights_beside_fluxgen(self) -> None:
        spec = (ROOT / "packaging" / "Rhapsode-win.spec").read_text("utf-8")
        self.assertIn('"fluxweights.py"), ".")', spec)


class FluxgenLoadsThePinnedCommitTests(unittest.TestCase):
    def test_default_model_uses_the_pin_and_an_override_does_not(self) -> None:
        with mock.patch.object(fluxgen, "MODEL_ID", fluxgen.DEFAULT_MODEL_ID):
            self.assertEqual(fluxgen._pinned_revision(),
                             fluxweights.REVISIONS[fluxweights.DIFFUSERS_REPO])
        with mock.patch.object(fluxgen, "MODEL_ID", "someone/else"):
            self.assertIsNone(fluxgen._pinned_revision())

    def _load(self, plan: dict):
        calls = {}

        class Pipeline:
            @staticmethod
            def from_pretrained(model_id, **kwargs):
                calls["pipeline"] = (model_id, kwargs)
                return mock.MagicMock()

        class Transformer:
            @staticmethod
            def from_single_file(path, **kwargs):
                calls["single_file"] = (path, kwargs)
                return mock.MagicMock()

        fake = types.SimpleNamespace(
            Flux2KleinPipeline=Pipeline, Flux2Transformer2DModel=Transformer,
            GGUFQuantizationConfig=lambda **kw: None)
        torch = types.SimpleNamespace(bfloat16="bf16", float32="f32")
        with mock.patch.dict(sys.modules, {"diffusers": fake}), \
             mock.patch.object(fluxgen, "MODEL_ID", fluxgen.DEFAULT_MODEL_ID), \
             mock.patch.object(fluxgen, "_ensure_weights") as ensure, \
             mock.patch.object(fluxgen, "_verified_gguf", side_effect=lambda p: p):
            fluxgen._load(torch, "cuda", plan)
        return calls, ensure

    def test_bf16_load_passes_the_revision(self) -> None:
        calls, ensure = self._load({"precision": "bf16"})
        ensure.assert_called_once_with(False)
        model_id, kwargs = calls["pipeline"]
        self.assertEqual(model_id, fluxweights.DIFFUSERS_REPO)
        self.assertRegex(kwargs["revision"], COMMIT)

    def test_q4_load_passes_the_revision_to_both_loaders(self) -> None:
        calls, ensure = self._load({"precision": "q4", "gguf": Path("q4.gguf")})
        ensure.assert_called_once_with(True)
        self.assertRegex(calls["pipeline"][1]["revision"], COMMIT)
        # from_single_file reads the config through config_revision, not revision.
        self.assertRegex(calls["single_file"][1]["config_revision"], COMMIT)

    def test_a_q4_file_that_does_not_match_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(os.environ, {"HF_HOME": folder}), \
             mock.patch.dict(os.environ, {}, clear=False) as env:
            env.pop("MURMUR_FLUX_GGUF", None)
            env.pop("HF_HUB_CACHE", None)
            bad = Path(folder) / "flux-2-klein-4b-Q4_K_M.gguf"
            bad.write_bytes(b"not the model")
            with self.assertRaises(SystemExit) as caught:
                fluxgen._verified_gguf(bad)
            self.assertIn("refusing", str(caught.exception))

    def test_fluxgen_finds_fluxweights_when_run_as_a_plain_file(self) -> None:
        # The app starts fluxgen.py with -I: no package, no script folder on sys.path.
        code = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('fluxgen_plain', sys.argv[1])\n"
            "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
            "print(module._weights().REVISIONS[module.DEFAULT_MODEL_ID])\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", code, str(ROOT / "murmur" / "fluxgen.py")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), fluxweights.REVISIONS[fluxweights.DIFFUSERS_REPO])


class FetchRefusesAMismatchTests(unittest.TestCase):
    """A tiny fake set and a patched downloader: the check, with no network."""

    REPO = "example/tiny"
    REV = "0123456789abcdef0123456789abcdef01234567"
    GOOD = b"the pinned bytes"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.hub = Path(self._tmp.name) / "hub"
        sha = hashlib.sha256(self.GOOD).hexdigest()
        self.addCleanup(self._tmp.cleanup)
        for patcher in (
            mock.patch.dict(fluxweights.REVISIONS, {self.REPO: self.REV}),
            mock.patch.dict(fluxweights.SETS, {"tiny": (self.REPO, {"sub/w.bin": (len(self.GOOD), sha)})}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.dest = fluxweights.snapshot_dir("tiny", self.hub) / "sub" / "w.bin"
        self.requests = []

    def _downloader(self, payload: bytes):
        def download(repo_id, filename, *, revision, cache_dir, force_download):
            target = Path(cache_dir) / ("models--" + repo_id.replace("/", "--")) / "snapshots" / revision / filename
            self.requests.append((repo_id, filename, revision, Path(cache_dir), force_download,
                                  target.exists()))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            return str(target)
        return download

    def test_a_download_that_does_not_match_is_deleted_and_refused(self) -> None:
        tampered = b"X" * len(self.GOOD)  # same size: only the hash can tell
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(tampered)):
            with self.assertRaises(fluxweights.WeightsError) as caught:
                fluxweights.fetch("tiny", self.hub)
        self.assertIn("SHA-256", str(caught.exception))
        self.assertFalse(self.dest.exists(), "a refused download was left on disk")
        self.assertEqual(self.requests[0][:3], (self.REPO, "sub/w.bin", self.REV))
        self.assertEqual(self.requests[0][3], self.hub)

    def test_a_truncated_download_is_refused(self) -> None:
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(self.GOOD[:-1])):
            with self.assertRaises(fluxweights.WeightsError):
                fluxweights.fetch("tiny", self.hub)
        self.assertFalse(self.dest.exists())

    def test_a_matching_download_is_kept_and_not_hashed_again(self) -> None:
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(self.GOOD)):
            folder = fluxweights.fetch("tiny", self.hub)
        self.assertEqual(folder, fluxweights.snapshot_dir("tiny", self.hub))
        self.assertEqual(self.dest.read_bytes(), self.GOOD)
        self.assertTrue((self.hub.parent / fluxweights.MARKER_NAME).is_file())
        with mock.patch.object(fluxweights, "_hub_download") as download, \
             mock.patch.object(fluxweights, "sha256_file") as hashed:
            fluxweights.fetch("tiny", self.hub)
            fluxweights.verified_snapshot("tiny", self.hub)
        download.assert_not_called()
        hashed.assert_not_called()

    def test_a_file_changed_after_it_was_checked_is_refused(self) -> None:
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(self.GOOD)):
            fluxweights.fetch("tiny", self.hub)
        self.dest.write_bytes(b"Y" * len(self.GOOD))
        stat = self.dest.stat()
        os.utime(self.dest, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        with self.assertRaises(fluxweights.WeightsError):
            fluxweights.verified_snapshot("tiny", self.hub)

    def test_a_present_file_that_does_not_match_is_fetched_again(self) -> None:
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(b"Z" * len(self.GOOD))
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(self.GOOD)):
            fluxweights.fetch("tiny", self.hub)
        self.assertTrue(self.requests[0][4], "the bad copy was not force-downloaded")
        # The hub returns a pinned file that is on disk without looking at it, so the bad
        # copy has to be gone before the download is asked for.
        self.assertFalse(self.requests[0][5], "the bad copy was still in place")
        self.assertEqual(self.dest.read_bytes(), self.GOOD)

    def test_an_identical_file_from_an_older_snapshot_is_reused(self) -> None:
        old = self.dest.parents[1].parent / ("f" * 40) / "sub" / "w.bin"
        old.parent.mkdir(parents=True)
        old.write_bytes(self.GOOD)
        with mock.patch.object(fluxweights, "_hub_download") as download:
            fluxweights.fetch("tiny", self.hub)
        download.assert_not_called()
        self.assertEqual(self.dest.read_bytes(), self.GOOD)

    def test_a_different_file_in_an_older_snapshot_is_not_reused(self) -> None:
        old = self.dest.parents[1].parent / ("f" * 40) / "sub" / "w.bin"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"W" * len(self.GOOD))
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(self.GOOD)):
            fluxweights.fetch("tiny", self.hub)
        self.assertEqual(len(self.requests), 1)

    def test_verified_snapshot_never_downloads(self) -> None:
        with mock.patch.object(fluxweights, "_hub_download") as download:
            with self.assertRaises(fluxweights.WeightsError):
                fluxweights.verified_snapshot("tiny", self.hub)
        download.assert_not_called()

    def test_the_command_line_fails_closed_and_keeps_stdout_clean(self) -> None:
        with mock.patch.object(fluxweights, "_hub_download", self._downloader(b"X" * len(self.GOOD))), \
             mock.patch.object(fluxweights, "hub_cache", return_value=self.hub), \
             mock.patch("sys.stdout") as stdout:
            code = fluxweights.main(["fetch", "tiny"])
        self.assertEqual(code, 2)
        stdout.write.assert_not_called()


class StandaloneTests(unittest.TestCase):
    def test_fluxweights_has_no_package_imports(self) -> None:
        text = (ROOT / "murmur" / "fluxweights.py").read_text("utf-8")
        self.assertNotRegex(text, r"(?m)^\s*from \.")
        self.assertNotRegex(text, r"(?m)^\s*(from|import) murmur")

    def test_it_runs_as_a_plain_file_and_refuses_missing_weights(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            env = {k: v for k, v in os.environ.items() if k not in {"HF_HUB_CACHE", "HF_HOME"}}
            env["HF_HOME"] = folder
            result = subprocess.run(
                [sys.executable, "-I", str(ROOT / "murmur" / "fluxweights.py"), "verify", "gguf"],
                capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("missing", result.stderr)


class MfluxUsesTheCheckedFolderTests(unittest.TestCase):
    def test_mflux_is_given_the_verified_folder_not_the_repo_name(self) -> None:
        backend = imaging.FluxKleinBackend()
        folder = Path("/data/hub/models--mflux-community--flux2-klein-4b-mflux-q4/snapshots/x")
        with mock.patch.object(fluxweights, "verified_snapshot", return_value=folder), \
             mock.patch.object(imaging.FluxKleinBackend, "_run") as run:
            backend.generate("a prompt", 64, 64, 1, Path("out.png"))
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--model") + 1], str(folder))
        self.assertNotIn(config.FLUX_MODEL_ID, cmd)

    def test_without_the_checked_weights_it_refuses_to_paint(self) -> None:
        backend = imaging.FluxKleinBackend()
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(os.environ, {"HF_HOME": folder}), \
             mock.patch.object(imaging.FluxKleinBackend, "_run") as run:
            os.environ.pop("HF_HUB_CACHE", None)
            with self.assertRaises(imaging.ImageError) as caught:
                backend.generate("a prompt", 64, 64, 1, Path("out.png"))
        run.assert_not_called()
        self.assertIn("setup_flux.sh", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
