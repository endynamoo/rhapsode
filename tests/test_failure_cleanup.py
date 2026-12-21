"""When something fails part-way, the reader keeps what they had and the disk is tidy.

- Regenerate deleted the current still before repainting, so a repaint that failed
  (out of memory, engine stopped) left the scene with no picture at all.
- A chapter film that failed or was cancelled left its scene clips (12 Mb/s each),
  subtitles and narration behind until the document was deleted.
- Cancel was not checked while the narration was synthesised.
- Two requests rendering the same page shared one temp file name.
"""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from murmur import config, film, imaging, library_api, server

from test_import_flow import temp_home


class RegenerateKeepsTheStillTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.still = Path(folder.name) / "c0_s00000.png"
        self.still.write_bytes(b"the picture the reader had")
        scene = mock.Mock(index=0, seed=7)
        patches = [
            mock.patch.object(film, "plan_chapter", return_value=[scene]),
            mock.patch.object(film, "film_model", return_value=("m", None, None)),
            mock.patch.object(film, "scene_image_path", return_value=self.still),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_failed_repaint_restores_the_old_still(self) -> None:
        with mock.patch.object(film, "ensure_scene_image", side_effect=MemoryError("CUDA OOM")):
            with self.assertRaises(MemoryError):
                film.regenerate_scene({"id": "abc"}, 0, 0)
        self.assertEqual(b"the picture the reader had", self.still.read_bytes())
        self.assertFalse(self.still.with_name(self.still.name + ".bak").exists())

    def test_a_successful_repaint_leaves_no_backup(self) -> None:
        def paint(*_args, **_kwargs):
            self.assertFalse(self.still.exists(), "the painter must see no still to skip")
            self.still.write_bytes(b"new" * imaging.MIN_STILL_BYTES)

        with mock.patch.object(film, "ensure_scene_image", side_effect=paint):
            film.regenerate_scene({"id": "abc"}, 0, 0)
        self.assertEqual(b"new" * imaging.MIN_STILL_BYTES, self.still.read_bytes())
        self.assertFalse(self.still.with_name(self.still.name + ".bak").exists())

    def test_the_route_says_why_instead_of_a_bare_500(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            with mock.patch("murmur.film_api._document", return_value={"id": "abc"}), \
                 mock.patch("murmur.film_api._chapter", return_value=0), \
                 mock.patch.object(film, "ensure_scene_image",
                                   side_effect=RuntimeError("painter stopped")):
                response = client.post(
                    "/api/film/scene/regenerate", json={"doc": "abc", "chapter": 0, "index": 0}
                )
        self.assertEqual(503, response.status_code, response.text[:300])
        self.assertIn("painter stopped", response.json()["detail"])


class RenderCleanupTests(unittest.TestCase):
    def test_a_failed_compose_removes_clips_subtitles_and_narration(self) -> None:
        with temp_home() as home:
            doc = {"id": "d1", "title": "Book"}
            base = home / "film" / "d1"
            work = base / "chapter_0"
            work.mkdir(parents=True)
            scenes_dir = base / "scenes"
            scenes_dir.mkdir()
            still = scenes_dir / "c0_s00000.png"
            still.write_bytes(b"keep me")
            narration = base / "chapter_0_narration.wav"

            def compose(*_args, **_kwargs):
                (work / "clip_00000.mp4").write_bytes(b"x" * 100)
                (work / "subtitles.ass").write_text("ass")
                raise RuntimeError("ffmpeg failed")

            def narrate(*_args, **_kwargs):
                narration.write_bytes(b"wav")
                return [], narration, 1.0

            job: dict = {}
            with mock.patch.object(film, "plan_chapter", return_value=[]), \
                 mock.patch.object(film, "_has_libass", return_value=False), \
                 mock.patch.object(film, "_ffmpeg", return_value="ffmpeg"), \
                 mock.patch.object(film, "_narrate", side_effect=narrate), \
                 mock.patch.object(film, "_compose", side_effect=compose):
                film.render_chapter(doc, 0, "af_heart", job)

            self.assertEqual("error", job["state"])
            self.assertIn("ffmpeg failed", job["error"])
            self.assertEqual([], list(work.glob("clip_*.mp4")))
            self.assertFalse((work / "subtitles.ass").exists())
            self.assertFalse(narration.exists())
            self.assertEqual(b"keep me", still.read_bytes())

    def test_cancel_is_honoured_during_narration(self) -> None:
        import numpy as np
        import soundfile as sf

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        wav = Path(folder.name) / "one.wav"
        sf.write(wav, np.zeros(2400, dtype=np.float32), 24000)

        job = {"cancelled": False}
        spoken = []

        def synthesize(text, voice):
            spoken.append(text)
            job["cancelled"] = True  # the reader presses Cancel during the first sentence
            return {"path": str(wav), "words": []}

        doc = {"id": "d1", "units": ["One.", "Two.", "Three."]}
        with mock.patch.object(film, "chapter_unit_indices", return_value=[0, 1, 2]), \
             mock.patch.object(film.store, "get_settings", return_value={}), \
             mock.patch.object(film.speak, "prepare", side_effect=lambda t, v, e: {"text": t}), \
             mock.patch.object(film.engine.engine, "synthesize", side_effect=synthesize):
            with self.assertRaises(RuntimeError) as caught:
                film._narrate(doc, 0, "af_heart", job)
        self.assertEqual("cancelled", str(caught.exception))
        self.assertEqual(["One."], spoken, "sentences after Cancel were still synthesised")


class PublishTests(unittest.TestCase):
    def test_concurrent_writers_of_one_page_never_fail(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "doc_3_140.png"
            errors: list[BaseException] = []
            barrier = threading.Barrier(6)

            def writer(n: int) -> None:
                try:
                    barrier.wait()
                    library_api._publish(target, lambda tmp: tmp.write_bytes(b"page" * 5000))
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual([], errors)
            self.assertEqual(b"page" * 5000, target.read_bytes())
            self.assertEqual([target], list(Path(folder).iterdir()), "a temp file was left")


if __name__ == "__main__":
    unittest.main()
