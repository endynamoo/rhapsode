"""Painting stills on the CPU (issue #81): profile -> painter plumbing, the dtype the CPU
branch loads with, progress and cancel, and the trimmed pipeline around a CPU still.

None of this imports torch or diffusers - the suite never needs them. A fake torch
stands in where the painter asks for one. The one real paint is behind an explicit
flag (MURMUR_CPU_SMOKE=1) because it loads ~12 GB and takes minutes.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from murmur import activity as activity_state
from murmur import config, enginesetup, film, fluxgen, imaging, polish, profile

GIB = 1024.0


class FakeTorch:
    """Just enough of torch for the painter's decisions: dtypes, cuda, global hooks."""

    bfloat16 = "torch.bfloat16"
    float32 = "torch.float32"

    def __init__(self, cuda: bool = True) -> None:
        self.cuda = types.SimpleNamespace(is_available=lambda: cuda,
                                          empty_cache=lambda: None)
        self.backends = types.SimpleNamespace(mps=None)
        self.hooks: list = []
        torch = self

        class Handle:
            def __init__(self, hook):
                self.hook = hook

            def remove(self):
                torch.hooks.remove(self.hook)

        def register(hook):
            self.hooks.append(hook)
            return Handle(hook)

        self.nn = types.SimpleNamespace(modules=types.SimpleNamespace(
            module=types.SimpleNamespace(register_module_forward_pre_hook=register)))

    def Generator(self, device="cpu"):  # noqa: N802 - torch's own spelling
        return types.SimpleNamespace(manual_seed=lambda seed: ("generator", device, seed))


# ---------------------------------------------------------------- profile -> painter
class ProfileToPainterTests(unittest.TestCase):
    def test_the_cpu_profile_reaches_the_painter_as_a_device(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(profile, "_detect_vram", return_value=None):
            loaded = profile.load(Path(tmp))
            profile.apply_env(loaded)
            self.assertEqual("cpu", os.environ["MURMUR_FLUX_PRECISION"])
            # A card that torch can see does not matter: the profile chose the CPU.
            self.assertEqual("cpu", fluxgen._device(FakeTorch(cuda=True)))
            self.assertTrue(fluxgen.cpu_chosen())

    def test_a_gpu_profile_without_a_gpu_still_refuses(self) -> None:
        # A broken GPU install must not quietly paint 1080p stills on the CPU for an hour.
        with mock.patch.dict(os.environ, {"MURMUR_FLUX_PRECISION": "q4"}, clear=True):
            self.assertEqual("cpu", fluxgen._device(FakeTorch(cuda=False)))
            self.assertFalse(fluxgen.cpu_chosen())
            self.assertIn("CPU profile", fluxgen._cpu_refusal())

    def test_the_hand_run_switch_still_works(self) -> None:
        with mock.patch.dict(os.environ, {"MURMUR_ALLOW_CPU_FILM": "1"}, clear=True):
            self.assertTrue(fluxgen.cpu_chosen())

    def test_a_chosen_cpu_profile_survives_a_restart_on_a_gpu_machine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            profile.save(home, "cpu")
            with mock.patch.object(profile, "_detect_vram", return_value=16.3):
                loaded = profile.load(home)
            self.assertEqual("cpu", loaded["profile"])
            self.assertEqual({}, profile.RECONCILED)

    def test_choosing_cpu_turns_off_painting_ahead_and_both_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(profile, "_detect_vram", return_value=None), \
                mock.patch.object(profile, "_apple_silicon", return_value=False), \
                mock.patch("murmur.store.set_settings") as set_settings, \
                mock.patch.object(config, "PROFILE", {}):
            profile.activate(Path(tmp), "cpu")
        patch = set_settings.call_args.args[0]
        self.assertFalse(patch["autoScenes"])
        self.assertFalse(patch["polishStills"])
        self.assertFalse(patch["polishFaces"])

    def test_apple_silicon_is_never_treated_as_a_cpu_painter(self) -> None:
        # A Mac has no VRAM figure, so it always lands on `cpu`, yet mflux paints on its GPU.
        with mock.patch.object(profile, "_apple_silicon", return_value=True):
            self.assertFalse(profile.paints_on_cpu({"profile": "cpu"}))
        with mock.patch.object(profile, "_apple_silicon", return_value=False):
            self.assertTrue(profile.paints_on_cpu({"profile": "cpu"}))
            self.assertFalse(profile.paints_on_cpu({"profile": "lite"}))


# ---------------------------------------------------------------- the CPU plan
class CpuPlanTests(unittest.TestCase):
    def plan(self, gguf, ram=(20 * 1024.0, 32 * 1024.0), environ=None):
        env = {"MURMUR_FLUX_PRECISION": "cpu", **(environ or {})}
        with mock.patch.object(fluxgen, "_gguf_path", return_value=gguf), \
                mock.patch.object(fluxgen, "_ram", return_value=ram), \
                mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("MURMUR_FLUX_RAM_FLOOR_MB", None)
            return fluxgen._plan(FakeTorch(), "cpu")

    def test_it_paints_in_bf16_with_the_q4_transformer_when_it_is_there(self) -> None:
        plan = self.plan(Path("flux-2-klein-4b-Q4_K_M.gguf"))
        self.assertEqual("q4", plan["precision"])
        self.assertEqual("bfloat16", plan["dtype"])
        self.assertEqual("cpu", plan["device"])
        self.assertEqual("cpu", plan["text_device"])
        self.assertFalse(plan["offload"])

    def test_without_the_q4_file_it_paints_the_bf16_transformer(self) -> None:
        plan = self.plan(None)
        self.assertEqual("bf16", plan["precision"])
        self.assertEqual("bfloat16", plan["dtype"])

    def test_it_refuses_with_a_cpu_sized_floor(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            self.plan(Path("q4.gguf"), ram=(9 * 1024.0, 16 * 1024.0))
        message = str(caught.exception)
        self.assertIn("on the CPU", message)
        self.assertIn("13.4 GiB", message)  # 11.9 measured peak + 1.5 headroom

    def test_the_cpu_floor_is_above_the_gpu_one_and_follows_the_transformer(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MURMUR_FLUX_RAM_FLOOR_MB", None)
            self.assertGreater(fluxgen._ram_floor_mib("cpu", "q4"), fluxgen._ram_floor_mib("cuda"))
            self.assertGreater(fluxgen._ram_floor_mib("cpu", "bf16"),
                               fluxgen._ram_floor_mib("cpu", "q4"))


class LoadDtypeTests(unittest.TestCase):
    """The CPU branch reaches _load() and loads with the dtype the plan chose.

    The old _load computed `dtype = float32 if cpu` and then hard-wired bf16 into both
    from_pretrained calls: the variable was never used, i.e. the CPU branch never ran.
    """

    def load(self, plan):
        calls = {}

        class Module:
            def __init__(self, name):
                self.name = name

            def to(self, device):
                calls.setdefault("moved", {})[self.name] = device
                return self

        class Pipe:
            def __init__(self):
                self.transformer = Module("transformer")
                self.transformer.forward = lambda *a, **k: None
                self.vae = Module("vae")
                self.text_encoder = Module("text_encoder")

            def set_progress_bar_config(self, **_):
                pass

        class Flux2KleinPipeline:
            @staticmethod
            def from_pretrained(model, revision=None, transformer=None, torch_dtype=None):
                calls["pipeline_dtype"] = torch_dtype
                return Pipe()

        class Flux2Transformer2DModel:
            @staticmethod
            def from_single_file(path, **kwargs):
                calls["transformer_dtype"] = kwargs["torch_dtype"]
                calls["compute_dtype"] = kwargs["quantization_config"].compute_dtype
                return Module("q4")

        class GGUFQuantizationConfig:
            def __init__(self, compute_dtype):
                self.compute_dtype = compute_dtype

        diffusers = types.SimpleNamespace(
            Flux2KleinPipeline=Flux2KleinPipeline,
            Flux2Transformer2DModel=Flux2Transformer2DModel,
            GGUFQuantizationConfig=GGUFQuantizationConfig,
        )
        with mock.patch.dict(sys.modules, {"diffusers": diffusers}), \
                mock.patch.object(fluxgen, "_ensure_weights"), \
                mock.patch.object(fluxgen, "_pinned_revision", return_value="pinned"), \
                mock.patch.object(fluxgen, "_verified_gguf", side_effect=lambda p: p):
            fluxgen._load(FakeTorch(cuda=False), "cpu", plan)
        return calls

    def test_q4_on_the_cpu_loads_and_computes_in_the_plans_dtype(self) -> None:
        calls = self.load({"precision": "q4", "gguf": Path("q4.gguf"), "dtype": "bfloat16",
                           "text_device": "cpu", "offload": False})
        self.assertEqual(FakeTorch.bfloat16, calls["pipeline_dtype"])
        self.assertEqual(FakeTorch.bfloat16, calls["transformer_dtype"])
        self.assertEqual(FakeTorch.bfloat16, calls["compute_dtype"])
        self.assertEqual({"transformer": "cpu", "vae": "cpu", "text_encoder": "cpu"},
                         calls["moved"])

    def test_the_plan_dtype_is_what_reaches_from_pretrained(self) -> None:
        # Proves the dtype is read from the plan, not hard-wired: a float32 plan loads float32.
        calls = self.load({"precision": "bf16", "dtype": "float32", "text_device": "cpu",
                           "offload": False})
        self.assertEqual(FakeTorch.float32, calls["pipeline_dtype"])


# ---------------------------------------------------------------- progress and cancel
class FakePipe:
    """Two steps; every 'module' it runs goes through torch's global pre-hooks."""

    def __init__(self, torch):
        self.torch = torch
        self.text_encoder = None

    def __call__(self, **kwargs):
        on_step = kwargs.get("callback_on_step_end")
        steps = kwargs["num_inference_steps"]
        for index in range(steps):
            for _block in range(3):
                for hook in list(self.torch.hooks):
                    hook(None, ())
            if on_step:
                on_step(self, index, 0, {})

        class Image:
            def save(self, path, format=None):
                Path(path).write_bytes(b"png")

        return types.SimpleNamespace(images=[Image()])


class ServeLoopTests(unittest.TestCase):
    def serve(self, lines):
        torch = FakeTorch(cuda=False)
        out = io.StringIO()
        plan = {"precision": "q4", "dtype": "bfloat16", "why": "test plan"}
        pil = types.SimpleNamespace(Image=types.SimpleNamespace(open=None))
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(sys.modules, {"PIL": pil}), \
                mock.patch.object(fluxgen, "_plan", return_value=plan), \
                mock.patch.object(fluxgen, "_load", return_value=FakePipe(torch)), \
                mock.patch.object(fluxgen, "_yield_to_the_reader"), \
                mock.patch.object(fluxgen, "_ram", return_value=(0.0, 0.0)), \
                redirect_stdout(out):
            for line in lines:
                if "out" in line:
                    line["out"] = str(Path(tmp) / line["out"])
            stdin = io.StringIO("".join(json.dumps(line) + "\n" for line in lines))
            code = fluxgen._serve_loop(torch, "cpu", stdin=stdin)
        self.assertEqual(0, code)
        self.assertEqual([], torch.hooks, "the cancel hook outlived its job")
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_a_job_reports_prompt_each_step_and_decode_before_its_answer(self) -> None:
        said = self.serve([{"id": "1", "prompt": "a", "out": "a.png", "steps": 2,
                            "width": 512, "height": 288}])
        self.assertTrue(said[0]["ready"])
        self.assertEqual("cpu", said[0]["device"])
        stages = [line["progress"] for line in said if "progress" in line]
        self.assertEqual([{"stage": "prompt"},
                          {"stage": "step", "step": 1, "steps": 2},
                          {"stage": "step", "step": 2, "steps": 2},
                          {"stage": "decode"}], stages)
        self.assertTrue(said[-1]["ok"])
        self.assertEqual("1", said[-1]["id"])

    def test_a_cancel_stops_the_job_it_names_mid_step(self) -> None:
        # The cancel is read first so the test does not race the reader thread; the job
        # still starts, and the hook stops it inside its first step.
        said = self.serve([
            {"op": "cancel", "id": "2"},
            {"id": "2", "prompt": "a", "out": "b.png", "steps": 2, "width": 512, "height": 288},
        ])
        answer = said[-1]
        self.assertFalse(answer["ok"])
        self.assertTrue(answer["cancelled"])
        # Stopped inside the first step: no step ever completed.
        self.assertFalse([line for line in said if line.get("progress", {}).get("stage") == "step"])

    def test_a_late_cancel_does_not_stop_the_next_job(self) -> None:
        said = self.serve([
            {"op": "cancel", "id": "7"},
            {"id": "8", "prompt": "a", "out": "c.png", "steps": 2, "width": 512, "height": 288},
        ])
        self.assertTrue(said[-1]["ok"])


class FakeProcess:
    def __init__(self, answers):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO("".join(json.dumps(a) + "\n" for a in answers))

    def poll(self):
        return None


class WorkerTests(unittest.TestCase):
    def worker(self, answers):
        worker = imaging.FluxWorker(Path("python"), Path("fluxgen.py"))
        worker._proc = FakeProcess(answers)
        self.addCleanup(lambda: setattr(worker, "_proc", None))
        return worker

    def test_progress_lines_reach_the_caller_and_the_cost_is_kept(self) -> None:
        worker = self.worker([
            {"id": "1", "progress": {"stage": "prompt"}},
            {"id": "1", "progress": {"stage": "step", "step": 1, "steps": 2}},
            {"id": "1", "ok": True, "seconds": 201.5, "width": 512, "height": 288, "steps": 2},
        ])
        heard = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(config, "HOME", Path(tmp)), \
                mock.patch.object(imaging, "on_cpu", return_value=True):
            worker.run({"prompt": "a"}, timeout=5, on_progress=heard.append)
            recorded = json.loads((Path(tmp) / imaging.CPU_TIME_FILE).read_text("utf-8"))
        self.assertEqual(["prompt", "step"], [h["stage"] for h in heard])
        # painter_info() read last_job and nothing ever wrote it.
        self.assertEqual(201.5, worker.last_job["seconds"])
        self.assertEqual(201.5, recorded["seconds"])

    def test_a_cancelled_answer_is_not_an_error(self) -> None:
        worker = self.worker([{"id": "1", "ok": False, "cancelled": True, "error": "cancelled"}])
        with self.assertRaises(imaging.PaintCancelled):
            worker.run({"prompt": "a"}, timeout=5)

    def test_cancel_names_the_job_in_flight(self) -> None:
        worker = self.worker([])
        self.assertFalse(worker.cancel(), "nothing is painting, so nothing to cancel")
        worker._current = "4"
        self.assertTrue(worker.cancel())
        self.assertEqual({"op": "cancel", "id": "4"}, json.loads(worker._proc.stdin.getvalue()))

    def test_the_cpu_waits_longer_for_a_silent_painter(self) -> None:
        with mock.patch.object(imaging, "on_cpu", return_value=True):
            self.assertEqual(imaging.CPU_SILENCE_SECONDS, imaging.silence_timeout())
        with mock.patch.object(imaging, "on_cpu", return_value=False):
            self.assertEqual(imaging.GPU_SILENCE_SECONDS, imaging.silence_timeout())

    def test_the_estimate_is_this_machines_once_it_has_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "HOME", Path(tmp)):
            first = imaging.cpu_estimate()
            (Path(tmp) / imaging.CPU_TIME_FILE).write_text(json.dumps({"seconds": 420.4}), "utf-8")
            second = imaging.cpu_estimate()
        self.assertEqual(imaging.CPU_REFERENCE_SECONDS, first["seconds"])
        self.assertEqual(imaging.CPU_REFERENCE_MACHINE, first["source"])
        self.assertEqual((512, 288, 2), (first["width"], first["height"], first["steps"]))
        self.assertEqual(420, second["seconds"])
        self.assertEqual("this machine", second["source"])


class ActivityStageTests(unittest.TestCase):
    def test_stage_fields_belong_to_one_paint(self) -> None:
        record = activity_state.SceneActivity()
        record.begin("doc", 0, 1)
        record.phase("painting", "Painting", stage="step", step=1, steps=2)
        state = record.snapshot()
        self.assertTrue(state["determinate"])
        self.assertEqual((1, 2), (state["step"], state["steps"]))
        record.phase("polishing", "Polishing")
        state = record.snapshot()
        self.assertIsNone(state["step"], "a step count outlived the paint it described")
        self.assertFalse(state["determinate"])

    def test_cancelled_is_a_terminal_phase(self) -> None:
        record = activity_state.SceneActivity()
        record.finish("cancelled", "Scene 2 cancelled")
        self.assertFalse(record.snapshot()["busy"])


# ---------------------------------------------------------------- the trimmed pipeline
class LeanPipelineTests(unittest.TestCase):
    def test_the_cpu_paints_one_small_size_whatever_quality_says(self) -> None:
        with mock.patch.object(imaging, "on_cpu", return_value=True), \
                mock.patch("murmur.store.get_settings", return_value={"filmQuality": "high"}):
            self.assertEqual(("flux2-klein-4b-cpu", 512, 288), film.film_model())
        with mock.patch.object(imaging, "on_cpu", return_value=False), \
                mock.patch("murmur.store.get_settings", return_value={"filmQuality": "high"}):
            self.assertEqual(("flux2-klein-4b", 1920, 1080), film.film_model())

    def test_polish_and_face_repair_cannot_be_turned_on(self) -> None:
        on = {"polishStills": True, "polishFaces": True}
        with mock.patch.object(config, "PROFILE", {"profile": "cpu"}), \
                mock.patch.object(profile, "_apple_silicon", return_value=False), \
                mock.patch("murmur.store.get_settings", return_value=on), \
                mock.patch.dict(os.environ, {"MURMUR_POLISH_FACES": "1"}):
            self.assertFalse(polish.enabled())
            self.assertFalse(polish.faces_enabled())

    def test_setup_is_offered_for_the_cpu_and_told_so(self) -> None:
        script = Path("C:/apps/Rhapsode/scripts/setup_engine.ps1")
        with mock.patch.object(enginesetup.sys, "platform", "win32"), \
                mock.patch.object(config, "PROFILE", {"profile": "cpu"}), \
                mock.patch.object(profile, "_apple_silicon", return_value=False), \
                mock.patch.object(enginesetup, "script_path", return_value=script), \
                mock.patch.object(enginesetup, "installed", return_value=False):
            self.assertTrue(enginesetup.needed())
            self.assertTrue(enginesetup.status()["cpu"])
            command = enginesetup.command()
        self.assertEqual(["-Profile", "cpu"], command[-2:])


class SceneCancelTests(unittest.TestCase):
    def test_cancel_drops_this_books_queue_and_stops_only_its_still(self) -> None:
        painter = film.ScenePainter()
        mine = {"id": "mine"}
        other = {"id": "other"}
        scene = types.SimpleNamespace(index=0)
        for doc in (mine, mine, other):
            painter._queue.put((doc, 0, scene, None, "", "", False))
        painter._pending = {("mine", 0, 1), ("mine", 0, 2), ("other", 0, 3)}
        painter._active = {("mine", 0, 0)}
        with mock.patch.object(film.activity, "snapshot", return_value={"doc": "mine"}), \
                mock.patch.object(imaging, "cancel_paint", return_value=True) as stop:
            result = painter.cancel("mine")
        self.assertEqual({"dropped": 2, "stopped": True}, result)
        stop.assert_called_once()
        self.assertEqual(1, painter._queue.qsize())
        self.assertEqual({("other", 0, 3)}, painter._pending)

    def test_cancel_in_one_book_leaves_another_books_paint_alone(self) -> None:
        painter = film.ScenePainter()
        painter._active = {("other", 0, 0)}
        with mock.patch.object(film.activity, "snapshot", return_value={"doc": "other"}), \
                mock.patch.object(imaging, "cancel_paint") as stop:
            result = painter.cancel("mine")
        stop.assert_not_called()
        self.assertFalse(result["stopped"])


# ---------------------------------------------------------------- the hand-run path
class HandRunTests(unittest.TestCase):
    def test_fluxgen_runs_as_a_plain_script(self) -> None:
        # `python murmur/fluxgen.py` put murmur/ first on sys.path, where profile.py
        # shadowed the stdlib and torch's cProfile import died. --help imports argparse
        # and nothing heavy, so it runs without torch; the shadowing check is explicit.
        script = Path(fluxgen.__file__)
        probe = (
            "import runpy, sys; sys.argv = [sys.argv[0], '--help'];\n"
            # What `python murmur/fluxgen.py` does: the script's folder goes first.
            f"sys.path.insert(0, r'{script.parent}');\n"
            "try:\n"
            f"    runpy.run_path(r'{script}', run_name='__main__')\n"
            "except SystemExit:\n"
            "    pass\n"
            "import profile; print('stdlib' if hasattr(profile, 'run') else 'shadowed')"
        )
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                                cwd=str(script.parent.parent), timeout=60)
        self.assertIn("stdlib", result.stdout, result.stderr)


@unittest.skipUnless(os.environ.get("MURMUR_CPU_SMOKE") == "1",
                     "a real CPU paint loads ~12 GB and takes minutes: set MURMUR_CPU_SMOKE=1")
class RealCpuPaintSmoke(unittest.TestCase):
    """One real still on the CPU, through the resident painter, the way the app runs it.

    Needs the stills interpreter (config.IMAGE_PYTHON, or MURMUR_SMOKE_PYTHON) and the
    pinned weights under HF_HOME. Hide the GPU (CUDA_VISIBLE_DEVICES="" or
    HIP_VISIBLE_DEVICES=-1) to prove the machine-without-a-card case.
    """

    def test_a_256_tile_paints_on_the_cpu(self) -> None:
        python = Path(os.environ.get("MURMUR_SMOKE_PYTHON") or config.IMAGE_PYTHON)
        if not python.exists():
            self.skipTest(f"no stills interpreter at {python}")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "smoke.png"
            env = dict(os.environ, MURMUR_FLUX_PRECISION="cpu", MURMUR_HOME=tmp)
            child = subprocess.Popen(
                [str(python), "-I", str(Path(fluxgen.__file__)), "--serve"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
            )
            try:
                ready = json.loads(child.stdout.readline())
                self.assertTrue(ready.get("ready"), ready)
                self.assertEqual("cpu", ready["device"])
                child.stdin.write(json.dumps({
                    "id": "1", "prompt": "monochrome manga panel, a lighthouse, no text",
                    "out": str(out), "width": 256, "height": 256, "steps": 1,
                }) + "\n")
                child.stdin.flush()
                stages = []
                while True:
                    answer = json.loads(child.stdout.readline())
                    if "progress" not in answer:
                        break
                    stages.append(answer["progress"]["stage"])
                self.assertTrue(answer.get("ok"), answer)
                self.assertEqual(["prompt", "step", "decode"], stages)
                self.assertGreater(out.stat().st_size, 10_000)
            finally:
                child.stdin.write('{"op": "quit"}\n')
                child.stdin.flush()
                child.wait(timeout=60)


if __name__ == "__main__":
    unittest.main()
