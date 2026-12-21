"""Film pipeline fixes from docs/REVIEW-2026-12.md (B9, B10, B11, B12 film items)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from murmur import config, film, fluxgen, imaging


class PainterLockTests(unittest.TestCase):
    """B9: on Linux and macOS a stale flux-painter.lock stopped painting for good."""

    def test_posix_liveness_does_not_use_windows_calls(self) -> None:
        with mock.patch.object(fluxgen.os, "name", "posix"), \
             mock.patch.object(fluxgen, "_pid_alive_posix", return_value=False) as probe:
            self.assertFalse(fluxgen._parent_alive(4242))
        probe.assert_called_once_with(4242)

    @unittest.skipIf(os.name == "nt", "os.kill(pid, 0) terminates a process on Windows")
    def test_a_dead_pid_is_dead(self) -> None:
        import subprocess
        import sys

        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        self.assertFalse(fluxgen._pid_alive_posix(child.pid))
        self.assertTrue(fluxgen._pid_alive_posix(os.getpid()))

    def test_exiting_with_the_app_removes_the_lock(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "flux-painter.lock"
            lock.write_text("1 2", "utf-8")
            with mock.patch.object(fluxgen, "_LOCK", lock), \
                 mock.patch.object(fluxgen.os, "_exit") as exit_:
                fluxgen._exit_now()
            self.assertFalse(lock.exists())
            exit_.assert_called_once_with(0)

    def test_the_painter_writes_its_lock_in_the_app_folder(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MURMUR_HOME", None)
            self.assertEqual(str(config.HOME), imaging.painter_env()["MURMUR_HOME"])


class RegenerateWithoutAnImageTests(unittest.TestCase):
    """B10: a repaint that returned without a real still deleted the reader's picture."""

    def test_the_old_still_comes_back(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            still = Path(folder) / "c0_s00000.png"
            still.write_bytes(b"the picture the reader had")
            scene = mock.Mock(index=0, seed=7)
            with mock.patch.object(film, "plan_chapter", return_value=[scene]), \
                 mock.patch.object(film, "film_model", return_value=("m", None, None)), \
                 mock.patch.object(film, "scene_image_path", return_value=still), \
                 mock.patch.object(film, "ensure_scene_image", return_value=None):
                with self.assertRaises(RuntimeError):
                    film.regenerate_scene({"id": "abc"}, 0, 0)
            self.assertEqual(b"the picture the reader had", still.read_bytes())
            self.assertFalse(still.with_name(still.name + ".bak").exists())


class GutterRetryTests(unittest.TestCase):
    """B11: the gutter retry found the first attempt on disk and answered "cached"."""

    def generate(self, force: bool) -> tuple[str, mock.Mock]:
        gen = imaging.FilmImages()
        backend = mock.Mock()
        backend.name = "flux"
        gen._warm = True
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(gen, "backend", return_value=backend), \
             mock.patch.object(imaging, "activity"):
            still = Path(folder) / "c0_s00000.png"
            still.write_bytes(b"x" * imaging.MIN_STILL_BYTES)
            answer = gen.generate("prompt", still, 7, force=force)
        return answer, backend

    def test_a_forced_paint_repaints(self) -> None:
        answer, backend = self.generate(force=True)
        self.assertEqual("flux", answer)
        backend.generate.assert_called_once()

    def test_an_unforced_paint_keeps_the_still(self) -> None:
        answer, backend = self.generate(force=False)
        self.assertEqual("cached", answer)
        backend.generate.assert_not_called()


class OnePaintPerSceneTests(unittest.TestCase):
    """B11: two callers painting the same scene each paid for a full GPU paint."""

    def test_the_second_caller_waits_and_does_not_paint_again(self) -> None:
        import threading
        import time

        paints: list[int] = []
        scene = mock.Mock(index=0)

        def slow_paint(*_args, **_kwargs):
            if paints:
                return Path("done")  # the re-check inside the lock found it final
            paints.append(1)
            time.sleep(0.2)
            return Path("done")

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(film, "film_model", return_value=("m", 8, 8)), \
             mock.patch.object(film, "scene_image_path",
                               return_value=Path(folder) / "c0_s00000.png"), \
             mock.patch.object(film, "_paint_scene", side_effect=slow_paint) as paint:
            threads = [threading.Thread(target=film.ensure_scene_image,
                                        args=({"id": "abc"}, 0, scene)) for _ in range(2)]
            for thread in threads:
                thread.start()
            time.sleep(0.05)
            self.assertEqual(1, paint.call_count, "the second caller must wait for the lock")
            for thread in threads:
                thread.join()
        self.assertEqual([1], paints)


class KaraokeTimingTests(unittest.TestCase):
    """B12: the first word's offset was ignored and the remainder mixed up units."""

    def ass_text(self, entry: dict) -> str:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.ass"
            film.write_ass(path, [entry])
            return path.read_text("utf-8").splitlines()[-1]

    def test_the_line_starts_silent_until_the_first_word(self) -> None:
        line = self.ass_text({"start": 0.0, "duration": 2.0, "spoken": "Hi there",
                              "words": [{"text": "Hi", "start": 0.5},
                                        {"text": "there", "start": 1.0}]})
        self.assertIn("{\\k50}{\\k50}Hi {\\k100}there", line)

    def test_every_centisecond_is_accounted_for(self) -> None:
        import re

        line = self.ass_text({"start": 0.0, "duration": 3.0, "spoken": "a , b",
                              "words": [{"text": "a", "start": 0.2},
                                        {"text": " ", "start": 0.9},
                                        {"text": "b", "start": 1.4}]})
        total = sum(int(n) for n in re.findall(r"\\k(\d+)", line))
        self.assertEqual(300, total)


class FfmpegRunTests(unittest.TestCase):
    """B11: ffmpeg had no timeout and no cancel check."""

    def sleeper(self) -> list[str]:
        import sys

        return [sys.executable, "-c", "import time; time.sleep(30)"]

    def test_a_hung_run_times_out(self) -> None:
        import time

        started = time.monotonic()
        with self.assertRaises(RuntimeError) as caught:
            film._run(self.sleeper(), timeout=1.5)
        self.assertIn("did not finish", str(caught.exception))
        self.assertLess(time.monotonic() - started, 10)

    def test_a_cancelled_job_stops_the_run(self) -> None:
        with self.assertRaises(RuntimeError) as caught:
            film._run(self.sleeper(), job={"cancelled": True})
        self.assertEqual("cancelled", str(caught.exception))

    def test_a_failing_run_reports_its_output(self) -> None:
        import sys

        with self.assertRaises(RuntimeError) as caught:
            film._run([sys.executable, "-c", "import sys; sys.stderr.write('bad input'); sys.exit(1)"])
        self.assertIn("bad input", str(caught.exception))

    def test_subtitles_are_named_relative_to_the_work_folder(self) -> None:
        source = (Path(film.__file__)).read_text("utf-8")
        self.assertIn("subtitles=filename=subtitles.ass", source)
        self.assertIn("_run(command, job=job, cwd=work)", source)


class JobPruningTests(unittest.TestCase):
    def test_old_finished_jobs_go_and_running_ones_stay(self) -> None:
        from murmur import jobs

        table = {
            "old-done": {"state": "done", "created": 0},
            "old-running": {"state": "running", "created": 0},
            "new-done": {"state": "done", "created": 10_000},
        }
        self.assertEqual(1, jobs.prune(table, now=10_000 + 60, keep=3600))
        self.assertEqual({"old-running", "new-done"}, set(table))
        self.assertEqual(1, jobs.active(table))


if __name__ == "__main__":
    unittest.main()
