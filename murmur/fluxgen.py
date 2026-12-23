"""FLUX.2 [klein] stills, painted by diffusers in a separate interpreter.

The app never imports torch: this module runs in the image virtual environment
(`image-venv`, or any interpreter with torch + diffusers) and writes one PNG.

Two ways in:

* one shot — ``python fluxgen.py --prompt ... --out still.png``
* resident — ``python fluxgen.py --serve`` keeps the pipeline loaded and reads
  JSON jobs from stdin, one per line, answering ``{"id": ..., "ok": true}``. This
  is what the app uses: the 15 GiB transfer and the ROCm warm-up happen once per
  session instead of once per still.

A second process would not make one image faster — denoising is a chain of steps
for a single sample, so two painters only time-slice the same card (and the
weights leave no headroom for a batch of two).
"""
from __future__ import annotations

import os
import sys

if __name__ == "__main__" and not __package__:
    # `python murmur/fluxgen.py` puts murmur/ first on sys.path, where profile.py shadows the
    # stdlib module and torch's cProfile import dies ("module 'profile' has no attribute
    # 'run'"). The app runs this file with -I, which never adds the folder; a hand-run gets
    # the same treatment here, before anything else is imported.
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [entry for entry in sys.path
                   if os.path.abspath(entry or os.getcwd()) != _here]

import argparse  # noqa: E402
import json  # noqa: E402
import queue  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

DEFAULT_MODEL_ID = "black-forest-labs/FLUX.2-klein-4B"
#: MURMUR_FLUX_MODEL is a deliberate escape hatch for someone who wants other weights: those
#: load as the hub serves them. Only the default is pinned and checked (fluxweights.py).
MODEL_ID = os.environ.get("MURMUR_FLUX_MODEL", DEFAULT_MODEL_ID)

#: Seconds between looks at the parent. The cost of being wrong is a short-lived orphan,
#: the cost of looking often is nothing.
PARENT_POLL_SECONDS = 0.5


def parent_is_gone(expected: int) -> bool:
    """Has the process that spawned us stopped being our parent?

    getppid() changes when the parent dies (the child is re-parented), which is the
    signal available on both Linux and macOS without ctypes or a kernel-specific call.
    """
    try:
        return os.getppid() != expected
    except OSError:
        return True


def watch_parent() -> bool:
    """Die with the app that spawned this painter. POSIX only; Windows has the job object.

    The app sets `MURMUR_PARENT_PID` when it spawns us. A painter started by hand has no
    such variable and keeps the behaviour it always had - quitting the terminal does not
    silently kill a measurement run.
    """
    raw = os.environ.get("MURMUR_PARENT_PID")
    if not raw or sys.platform == "win32":
        return False
    try:
        expected = int(raw)
    except ValueError:
        return False
    if parent_is_gone(expected):
        # The app went away between fork and this line: nothing is waiting for us.
        _exit_now()

    def watch() -> None:
        while True:
            time.sleep(PARENT_POLL_SECONDS)
            if parent_is_gone(expected):
                _exit_now()

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()
    return True


def _requested() -> str:
    """The precision the engine profile asked for (MURMUR_FLUX_PRECISION)."""
    return (os.environ.get("MURMUR_FLUX_PRECISION") or "").strip().lower()


def cpu_chosen() -> bool:
    """Is painting on the CPU a decision someone made?

    The CPU profile says so (Settings, or a machine with no usable GPU); so does
    MURMUR_ALLOW_CPU_FILM, the hand-run switch. Without either, a painter that finds no
    GPU is a broken GPU install, and a 1080p still on the CPU would take an hour.
    """
    return _requested() == "cpu" or bool(os.environ.get("MURMUR_ALLOW_CPU_FILM"))


def _cpu_refusal() -> str:
    return ("no GPU is visible to torch; refusing to paint on the CPU at this profile's "
            "size. Choose the CPU profile in Settings to paint small stills on the CPU.")


def _device(torch) -> str:
    if _requested() == "cpu":
        # Chosen, not detected: a machine whose card is too small for the model still has
        # torch.cuda available, and the CPU profile must not paint on it anyway.
        return "cpu"
    if torch.cuda.is_available():
        return "cuda"
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps"
    return "cpu"


def _ram() -> tuple[float, float]:
    """(available MiB, total MiB) of physical memory.

    Loading 15.5 GiB of bf16 weights, or moving an 8 GiB encoder, needs system RAM as
    well as VRAM. This box has 32 GiB and a 36 GiB page file, and a chapter render
    that pushed both to the floor hard-locked it three times in one day (Kernel-Power
    41, no bugcheck dump, no Resource-Exhaustion event).
    """
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return 0.0, 0.0
        return status.ullAvailPhys / 2**20, status.ullTotalPhys / 2**20
    except Exception:
        return 0.0, 0.0


#: Free RAM a GPU load needs: the weights pass through system memory on their way to the
#: card, then mostly leave it.
GPU_RAM_FLOOR_MIB = 6000.0

#: Peak resident memory of a CPU paint at 512x288, measured (issue #81): the q4
#: transformer plus the bf16 text encoder and VAE peaked at 11.9 GiB; the bf16
#: transformer instead of q4 at 15.8 GiB. On the CPU the weights never leave system
#: memory, so the floor is that peak plus 1.5 GiB for the reader and the OS.
CPU_PEAK_GIB = {"q4": 11.9, "bf16": 15.8}
CPU_HEADROOM_GIB = 1.5


def _cpu_floor_mib(precision: str) -> float:
    return (CPU_PEAK_GIB.get(precision, CPU_PEAK_GIB["bf16"]) + CPU_HEADROOM_GIB) * 1024


def _ram_floor_mib(device: str = "cuda", precision: str = "q4") -> float:
    default = _cpu_floor_mib(precision) if device == "cpu" else GPU_RAM_FLOOR_MIB
    try:
        return float(os.environ.get("MURMUR_FLUX_RAM_FLOOR_MB", default))
    except ValueError:
        return default


def _vram(torch) -> tuple[float, float]:
    """(free MiB, total MiB) on this device; (0, 0) when the backend cannot say."""
    try:
        free, total = torch.cuda.mem_get_info()
        return free / 2**20, total / 2**20
    except Exception:
        return 0.0, 0.0


def _reserve_mib(torch) -> float:
    """Headroom left for the desktop, the remote-desktop encoder and the browser.

    This machine's card is 16 GB and undeclared overcommit does not degrade
    gracefully: Windows starts paging the GPU, the whole session stalls, and a
    remote session (Sunshine) loses the desktop with it. Reserve generously.
    """
    try:
        return float(os.environ.get("MURMUR_FLUX_RESERVE_MB", "2500"))
    except ValueError:
        return 2500.0


def _cast_inputs(forward, dtype):
    """Wrap a forward so floating tensors arrive in the quantized model's dtype."""

    def wrapped(*args, **kwargs):
        args = tuple(
            value.to(dtype) if hasattr(value, "to") and getattr(value, "is_floating_point", lambda: False)() else value
            for value in args
        )
        kwargs = {
            key: (
                value.to(dtype)
                if hasattr(value, "to") and getattr(value, "is_floating_point", lambda: False)()
                else value
            )
            for key, value in kwargs.items()
        }
        return forward(*args, **kwargs)

    return wrapped


def _weights():
    """fluxweights.py, the pins and the checksum check.

    The app starts this file with -I, so a sibling is not importable by name: load it from
    this file's own folder (a packaged build ships the two side by side).
    """
    if __package__:
        from . import fluxweights

        return fluxweights
    cached = sys.modules.get("rhapsode_fluxweights")
    if cached is not None:
        return cached
    import importlib.util

    path = Path(__file__).with_name("fluxweights.py")
    if not path.is_file():
        raise SystemExit(f"refusing to load FLUX: {path} is missing, so the weights cannot be checked")
    spec = importlib.util.spec_from_file_location("rhapsode_fluxweights", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["rhapsode_fluxweights"] = module
    spec.loader.exec_module(module)
    return module


def _gguf_path() -> Path | None:
    """The q4 transformer, if the machine has one downloaded."""
    explicit = os.environ.get("MURMUR_FLUX_GGUF")
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    try:
        weights = _weights()
        pinned = weights.snapshot_dir("gguf") / weights.GGUF_FILE
        if pinned.is_file():
            return pinned
    except SystemExit:
        pass
    roots = [Path(os.environ.get("HF_HOME", ""))] if os.environ.get("HF_HOME") else []
    roots += [Path.home() / ".cache" / "huggingface"]
    for root in roots:
        hub = root / "hub"
        if not hub.exists():
            continue
        for path in hub.rglob("*klein*Q4_K_M*.gguf"):
            return path
        for path in hub.rglob("*klein*Q4*.gguf"):
            return path
    return None


def _plan(torch, device: str) -> dict:
    """Choose precision and where the text encoder lives, from free VRAM.

    8 GB cards are the target (5060/4060/9060 class): the q4 transformer is 2.6 GiB
    and the VAE 0.3 GiB, so the card keeps its headroom — but the text encoder
    (Qwen3, ~8 GiB in bf16) only fits on bigger cards and stays on the CPU
    elsewhere. Encoding a prompt on the CPU costs seconds, once per prompt.
    """
    ram_free, ram_total = _ram()
    if device == "cpu":
        # Its own floor, which depends on which transformer is on disk.
        return _cpu_plan(ram_free, ram_total)
    reserve = _reserve_mib(torch)
    free, total = _vram(torch)
    floor = _ram_floor_mib(device)
    if ram_free and ram_free < floor:
        raise SystemExit(
            f"refusing to paint: only {ram_free:.0f} MiB of {ram_total:.0f} MiB system "
            f"memory is free (floor {floor:.0f} MiB). Close something first - loading "
            "the model needs RAM as well as VRAM."
        )
    requested = _requested()
    text_device = (os.environ.get("MURMUR_FLUX_TEXT_DEVICE") or "").strip().lower()
    gguf = _gguf_path()
    offload = os.environ.get("MURMUR_FLUX_OFFLOAD") == "1"

    if device != "cuda":
        return {"precision": "bf16", "offload": offload, "text_device": device, "why": "non-cuda device"}
    if free <= 0:
        return {"precision": "bf16", "offload": offload, "text_device": device, "why": "VRAM unknown"}

    def q4(with_text_on_gpu: bool) -> dict:
        return {
            "precision": "q4", "gguf": gguf, "offload": False,
            "text_device": "cuda" if with_text_on_gpu else "cpu",
            "why": (
                f"{free:.0f} MiB free of {total:.0f} ({reserve:.0f} reserved): q4 transformer"
                + (", text encoder on the GPU" if with_text_on_gpu else ", text encoder on the CPU")
            ),
        }

    if requested == "q4" or (requested != "bf16" and gguf and free < 18_500):
        if gguf is None:
            if free >= 9_000 + reserve:
                return {"precision": "bf16", "offload": True, "text_device": "cuda",
                        "why": "no q4 transformer available: bf16 with CPU offload"}
            raise SystemExit(
                f"only {free:.0f} MiB free and no q4 transformer on disk; "
                "run scripts\\setup_image.ps1 to fetch it."
            )
        if text_device == "cpu":
            if free >= 3_500 + reserve:
                return q4(False)
        elif free >= 11_500 + reserve:
            return q4(True)
        elif free >= 3_500 + reserve:
            return q4(False)
        raise SystemExit(
            f"refusing to paint: {free:.0f} MiB of {total:.0f} MiB free, "
            f"{reserve:.0f} MiB reserved for the desktop. Close the other GPU job."
        )

    if free >= 15_500 + reserve:
        return {"precision": "bf16", "offload": False, "text_device": "cuda",
                "why": f"{free:.0f} MiB free: full bf16 residency"}
    if free >= 9_000 + reserve:
        return {"precision": "bf16", "offload": True, "text_device": "cuda",
                "why": f"{free:.0f} MiB free: bf16 with CPU offload"}
    raise SystemExit(
        f"refusing to load: {free:.0f} MiB of {total:.0f} MiB is free and "
        f"{reserve:.0f} MiB is reserved for the desktop and the remote session."
    )


def _cpu_plan(ram_free: float, ram_total: float) -> dict:
    """Paint on the CPU: everything resident in system memory, in bfloat16.

    bf16, not float32. The 4B transformer and the Qwen3 text encoder are ~16 GB of
    float32 weights, more than a typical machine with no GPU has free. bf16 halves that,
    and oneDNN runs bf16 matmuls natively on any AVX-512 or AMX CPU (and through a
    conversion elsewhere). Measured on a torch built without MKL, a float32 Linear ran
    at 23 GFLOP/s against 822 for bf16. The q4 transformer is used when it is on disk:
    it is the same file the GPU profiles load, it peaked at 11.9 GiB against 15.8 for the
    bf16 transformer, and its steps were no slower (83 s against ~90 s, four cores).
    """
    gguf = _gguf_path()
    precision = "q4" if gguf else "bf16"
    floor = _ram_floor_mib("cpu", precision)
    if ram_free and ram_free < floor:
        raise SystemExit(
            f"refusing to paint on the CPU: {ram_free / 1024:.1f} of {ram_total / 1024:.1f} GiB "
            f"of memory is free, and the model needs about {floor / 1024:.1f} GiB for as long "
            "as it is loaded. Close other programs first."
        )
    return {
        "precision": precision,
        "gguf": gguf,
        "device": "cpu",
        "dtype": "bfloat16",
        "offload": False,
        "text_device": "cpu",
        "why": (
            "painting on the CPU in bfloat16"
            + (" with the q4 transformer" if gguf else "")
            + (f"; {ram_free / 1024:.1f} of {ram_total / 1024:.1f} GiB RAM free" if ram_free else "")
        ),
    }


def _dtype(torch, plan: dict, device: str):
    """The dtype the plan chose. GPU plans paint in bf16; the CPU plan names its own.

    This replaced a `dtype` that _load computed (float32 on the CPU) and then never
    passed on: both loads were hard-wired to bf16, so the CPU branch had never run.
    """
    return getattr(torch, plan.get("dtype") or "bfloat16")


def _pinned_revision() -> str | None:
    """The fixed commit for the default weights; None for a MURMUR_FLUX_MODEL override."""
    if MODEL_ID != DEFAULT_MODEL_ID:
        return None
    return _weights().revision(MODEL_ID)


def _verified_gguf(path: Path) -> Path:
    """Refuse a q4 transformer that is not the pinned file (MURMUR_FLUX_GGUF is the user's)."""
    if os.environ.get("MURMUR_FLUX_GGUF"):
        return path
    weights = _weights()
    try:
        return weights.verify_file("gguf", weights.GGUF_FILE, Path(path))
    except weights.WeightsError as exc:
        raise SystemExit(
            f"refusing to load the q4 transformer: {exc}. Run the stills engine setup again "
            "to fetch the pinned copy."
        ) from exc


def _ensure_weights(q4: bool) -> None:
    """Fetch what is missing at the pinned commit and check every file before loading.

    A file already checked costs a stat (see fluxweights). diffusers then finds them in
    the cache under the pinned commit and loads them without downloading.
    """
    if _pinned_revision() is None:
        return
    weights = _weights()
    try:
        weights.fetch("pipeline")
        if not q4:
            weights.fetch("transformer")
    except weights.WeightsError as exc:
        raise SystemExit(f"refusing to load FLUX: {exc}") from exc


def _load(torch, device: str, plan: dict):
    from diffusers import Flux2KleinPipeline

    dtype = _dtype(torch, plan, device)
    q4 = bool(plan.get("precision") == "q4" and plan.get("gguf"))
    _ensure_weights(q4)
    revision = _pinned_revision()
    if q4:
        from diffusers import Flux2Transformer2DModel, GGUFQuantizationConfig

        transformer = Flux2Transformer2DModel.from_single_file(
            str(_verified_gguf(plan["gguf"])),
            config=MODEL_ID,
            # diffusers reads the transformer config through config_revision; `revision`
            # would only apply to the checkpoint, which is a local file here.
            config_revision=revision,
            subfolder="transformer",
            quantization_config=GGUFQuantizationConfig(compute_dtype=dtype),
            torch_dtype=dtype,
        )
        pipe = Flux2KleinPipeline.from_pretrained(
            MODEL_ID, revision=revision, transformer=transformer, torch_dtype=dtype
        )
        # A quantized transformer cannot cast itself, and image conditioning hands
        # it float32 latents ("expected mat1 and mat2 to have the same dtype").
        # Cast floating inputs at the boundary instead.
        pipe.transformer.forward = _cast_inputs(pipe.transformer.forward, dtype)
    else:
        pipe = Flux2KleinPipeline.from_pretrained(
            MODEL_ID, revision=revision, torch_dtype=dtype
        )

    if plan.get("offload"):
        pipe.enable_model_cpu_offload()
        pipe.set_progress_bar_config(disable=True)
        return pipe

    pipe.transformer.to(device)
    pipe.vae.to(device)
    text_device = plan.get("text_device") or device
    if hasattr(pipe, "text_encoder") and pipe.text_encoder is not None:
        pipe.text_encoder.to(text_device)
    pipe.set_progress_bar_config(disable=True)
    return pipe


def _inpaint_pipeline(pipe, torch, device: str, cache: dict):
    """Share the text2img components instead of loading 15 GiB a second time."""
    if "inpaint" not in cache:
        from diffusers import Flux2KleinInpaintPipeline

        inpaint = Flux2KleinInpaintPipeline.from_pipe(pipe)
        inpaint.set_progress_bar_config(disable=True)
        cache["inpaint"] = inpaint
    return cache["inpaint"]


def _stats(torch, device: str, started: float, mode: str, width: int, height: int,
           steps: int) -> dict:
    """What one job cost: wall clock and the card it needed."""
    out = {
        "mode": mode,
        "seconds": round(time.time() - started, 2),
        "width": width,
        "height": height,
        "steps": steps,
    }
    ram_free, ram_total = _ram()
    if ram_free:
        out["ram_free_gib"] = round(ram_free / 1024, 2)
        out["ram_total_gib"] = round(ram_total / 1024, 2)
    if device == "cuda":
        try:
            out["peak_gib"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
            out["resident_gib"] = round(torch.cuda.memory_allocated() / 2**30, 2)
            free, _total = torch.cuda.mem_get_info()
            out["free_gib"] = round(free / 2**30, 2)
        except Exception:
            pass
    return out


def _step_callback(progress, steps: int) -> dict:
    """diffusers' per-step hook, turned into progress lines (stage, step, steps)."""
    if progress is None:
        return {}

    def on_step(_pipe, index, _timestep, callback_kwargs):
        progress(stage="step", step=index + 1, steps=steps)
        if index + 1 >= steps:
            progress(stage="decode")
        return callback_kwargs

    return {"callback_on_step_end": on_step}


def _paint(pipe, torch, device: str, job: dict, cache: dict | None = None, progress=None):
    """Paint one job. `progress(**fields)` hears the stages: prompt, step n/N, decode."""
    from PIL import Image

    cache = cache if cache is not None else {}
    started = time.time()
    if device == "cuda":
        try:
            torch.cuda.reset_peak_memory_stats()
        except Exception:
            pass
    width = max(256, int(round(int(job.get("width", 1280)) / 16)) * 16)
    height = max(256, int(round(int(job.get("height", 720)) / 16)) * 16)
    out_path = Path(job["out"])
    mask_path = job.get("mask")
    reference = job.get("reference")

    if mask_path and reference and Path(mask_path).exists() and Path(reference).exists():
        image = Image.open(reference).convert("RGB").resize((width, height))
        mask = Image.open(mask_path).convert("L").resize((width, height))
        kwargs = {
            "prompt": job["prompt"],
            "image": image,
            "mask_image": mask,
            "strength": float(job.get("strength") or 0.75),
            "num_inference_steps": int(job.get("steps", 2)),
            "guidance_scale": float(job.get("guidance", 1.0)),
            "generator": torch.Generator(device=device).manual_seed(int(job.get("seed", 1))),
            **_step_callback(progress, int(job.get("steps", 2))),
        }
        try:
            pipeline = _inpaint_pipeline(pipe, torch, device, cache)
            if progress is not None:
                progress(stage="prompt")
            try:
                result = pipeline(**kwargs).images[0]
            except TypeError:
                kwargs.pop("strength", None)
                result = pipeline(**kwargs).images[0]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            result.save(out_path, format="PNG")
            return out_path, _stats(torch, device, started, "inpaint", width, height,
                                    int(job.get("steps", 2)))
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            # A quantized transformer cannot be re-dtyped into the inpaint
            # pipeline. Edit mode plus the caller's masked blend does the same job:
            # the frame is re-drawn, then only the masked region is kept.
            print(f"fluxgen: inpaint unavailable ({exc}); using edit mode", file=sys.stderr, flush=True)

    kwargs = {
        "prompt": job["prompt"],
        "width": width,
        "height": height,
        "num_inference_steps": int(job.get("steps", 2)),
        "guidance_scale": float(job.get("guidance", 1.0)),
        "generator": torch.Generator(device=device).manual_seed(int(job.get("seed", 1))),
        **_step_callback(progress, int(job.get("steps", 2))),
    }
    if reference and Path(reference).exists():
        kwargs["image"] = Image.open(reference).convert("RGB").resize((width, height))
        if job.get("strength") is not None:
            # Only inpaint-style pipelines accept this; text2img ignores it.
            kwargs["strength"] = float(job["strength"])

    if progress is not None:
        # The prompt is encoded inside the call, before the first step: on the CPU that is
        # tens of seconds the reader would otherwise see as nothing happening.
        progress(stage="prompt")
    try:
        image = pipe(**kwargs).images[0]
    except TypeError:
        kwargs.pop("strength", None)
        image = pipe(**kwargs).images[0]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, format="PNG")
    return out_path, _stats(torch, device, started,
                             "edit" if kwargs.get("image") is not None else "text2img",
                             width, height, int(job.get("steps", 2)))


def generate(
    prompt: str,
    out_path: Path,
    width: int,
    height: int,
    seed: int,
    steps: int = 4,
    reference: Path | None = None,
    strength: float | None = None,
    guidance: float = 1.0,
    mask: Path | None = None,
) -> None:
    """One-shot paint: load, paint, exit."""
    import torch

    device = _device(torch)
    if device == "cpu" and not cpu_chosen():
        raise SystemExit(_cpu_refusal())

    plan = _plan(torch, device)
    if device == "cpu":
        _yield_to_the_reader()
    print(f"fluxgen: {plan['why']}", file=sys.stderr, flush=True)
    try:
        pipe = _load(torch, device, plan)
    except RuntimeError as exc:
        if "out of memory" not in str(exc).lower():
            raise
        torch.cuda.empty_cache()
        pipe = _load(torch, device, dict(plan, offload=True))

    _paint(
        pipe, torch, device,
        {
            "prompt": prompt, "out": str(out_path), "width": width, "height": height,
            "seed": seed, "steps": steps, "guidance": guidance,
            "reference": str(reference) if reference else None, "strength": strength,
            "mask": str(mask) if mask else None,
        },
    )


def _pid_alive_posix(pid: int) -> bool:
    """POSIX liveness probe. Never call this on Windows: there os.kill(pid, 0) does not
    probe, it terminates the process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, owned by someone else
    except OSError:
        return False
    return True


def _parent_alive(pid: int) -> bool:
    """True while the process that spawned us is still there."""
    if pid <= 0:
        return False
    if os.name != "nt":
        # ctypes.windll does not exist here; the old code fell into its except branch
        # and answered True for every pid, so a stale lock blocked painting for good.
        return _pid_alive_posix(pid)
    try:
        import ctypes

        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x00000102
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        try:
            return ctypes.windll.kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return True  # never take the painter down over a broken probe


def _watch_parent(parent: int) -> None:
    """Exit when the app dies: a 15 GiB orphan is what wedges this box."""
    import threading
    import time

    def watch() -> None:
        while True:
            time.sleep(5.0)
            if not _parent_alive(parent):
                _exit_now()

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


_LOCK: Path | None = None


def _release_lock() -> None:
    global _LOCK
    if _LOCK is not None:
        try:
            _LOCK.unlink()
        except OSError:
            pass
        _LOCK = None


def _exit_now() -> None:
    """os._exit skips `finally` blocks, so the lock is removed first: a lock left by a
    painter that exited with its app made the next session report "another painter
    is running"."""
    _release_lock()
    os._exit(0)


def _claim_lock() -> Path | None:
    """Only one painter per machine: two 15 GiB loads cannot share a 16 GB card.

    The lock records the painter's pid *and* its parent's, so a stale file left by a
    killed server is not mistaken for a live painter.
    """
    root = Path(os.environ.get("MURMUR_HOME", str(Path.home())))
    lock = root / "flux-painter.lock"
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        if lock.exists():
            entries = lock.read_text("utf-8", errors="replace").split()
            other = int(entries[0]) if entries and entries[0].isdigit() else 0
            parent = int(entries[1]) if len(entries) > 1 and entries[1].isdigit() else 0
            if other and _parent_alive(other) and (parent == 0 or _parent_alive(parent)):
                print(json.dumps({
                    "ready": False,
                    "error": f"another painter is running (pid {other})",
                }), flush=True)
                return None
        lock.write_text(f"{os.getpid()} {os.getppid()}", "utf-8")
        global _LOCK
        _LOCK = lock
        return lock
    except OSError:
        return None


def serve() -> int:
    """Resident mode: load once, then answer jobs on stdin."""
    import torch

    _watch_parent(os.getppid())
    device = _device(torch)
    if device == "cpu" and not cpu_chosen():
        print(json.dumps({"ready": False, "error": _cpu_refusal()}), flush=True)
        return 2

    lock = _claim_lock()
    if lock is None:
        return 2
    try:
        return _serve_loop(torch, device)
    finally:
        try:
            if lock.exists() and lock.read_text("utf-8", errors="replace").split()[:1] == [str(os.getpid())]:
                lock.unlink()
        except OSError:
            pass


class Cancelled(Exception):
    """The app asked for the job in hand to stop."""


class _Jobs:
    """stdin, read on its own thread so a cancel can arrive while a job is painting.

    Jobs used to be read between paints only, which was fine while a still took ten
    seconds. On the CPU one takes minutes, and Cancel has to reach the painter during it.
    A cancel names the job it is for: one that arrives after that job finished must not
    stop the next.
    """

    def __init__(self, stream) -> None:
        self.queue: queue.Queue = queue.Queue()
        self.cancelled: set[str] = set()
        threading.Thread(target=self._read, args=(stream,), name="jobs", daemon=True).start()

    def _read(self, stream) -> None:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                job = json.loads(line)
            except ValueError as exc:
                self.queue.put({"op": "bad", "error": f"bad job: {exc}"})
                continue
            if job.get("op") == "cancel":
                self.cancelled.add(str(job.get("id")))
                continue
            self.queue.put(job)
        self.queue.put({"op": "quit"})


def _cancel_hook(torch, jobs: "_Jobs", job_id: str):
    """Stop mid-step: every module checks for a cancel before it runs.

    diffusers' own interrupt flag is read once per step, and one CPU step takes minutes.
    A global forward pre-hook raises inside the step instead, within a block or two.
    """
    def check(_module, _args):
        if job_id in jobs.cancelled:
            raise Cancelled(job_id)

    return torch.nn.modules.module.register_module_forward_pre_hook(check)


def _yield_to_the_reader() -> None:
    """On the CPU, run below normal priority: the reader narrates on the same cores.

    Kokoro speaks on the CPU too. A painter at normal priority starved it, and a
    stutter in the voice is worse than a still that lands a little later.
    """
    try:
        if sys.platform == "win32":
            import ctypes

            IDLE_PRIORITY_CLASS = 0x00000040
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            kernel32 = ctypes.windll.kernel32
            current = kernel32.GetPriorityClass(kernel32.GetCurrentProcess())
            # Only ever lower it: a painter someone started at Idle stays at Idle.
            if current not in (IDLE_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS):
                kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - priority is a courtesy, never a reason to stop
        pass


def _say(payload: dict) -> None:
    print(json.dumps(payload), flush=True)


def _serve_loop(torch, device: str, stdin=None) -> int:
    try:
        plan = _plan(torch, device)
    except SystemExit as exc:
        _say({"ready": False, "error": str(exc)})
        return 2
    if device == "cpu":
        _yield_to_the_reader()
    try:
        pipe = _load(torch, device, plan)
    except RuntimeError as exc:
        # On the CPU there is nowhere to offload to: the error is the answer.
        if "out of memory" not in str(exc).lower() or device == "cpu":
            raise
        torch.cuda.empty_cache()
        pipe = _load(torch, device, dict(plan, offload=True))
        plan["why"] += "; retried with CPU offload after an OOM"
    _say({"ready": True, "model": MODEL_ID, "vram": plan["why"], "precision": plan.get("precision"),
          "device": device})

    jobs = _Jobs(stdin if stdin is not None else sys.stdin)
    cache: dict = {}
    while True:
        job = jobs.queue.get()
        if job.get("op") == "quit":
            break
        if job.get("op") == "bad":
            _say({"ok": False, "error": job.get("error")})
            continue
        job_id = str(job.get("id"))

        def progress(**fields) -> None:
            _say({"id": job.get("id"), "progress": fields})

        hook = _cancel_hook(torch, jobs, job_id)
        try:
            _path, stats = _paint(pipe, torch, device, job, cache, progress)
            _say({"id": job.get("id"), "ok": True, **stats})
        except Cancelled:
            _say({"id": job.get("id"), "ok": False, "cancelled": True, "error": "cancelled"})
        except Exception as exc:  # noqa: BLE001 - reported, never fatal
            # Running out of memory once should not kill the resident painter: move
            # the text encoder to the CPU and try the same job again. Losing the
            # worker costs a full reload, and the fallback leaves the GPU pinned.
            message = str(exc)
            if ("out of memory" in message.lower() and device != "cpu"
                    and getattr(pipe, "text_encoder", None) is not None):
                try:
                    pipe.text_encoder.to("cpu")
                    if device == "cuda":
                        torch.cuda.empty_cache()
                    print(json.dumps({"notice": "oom: text encoder moved to the CPU, retrying"}),
                          file=sys.stderr, flush=True)
                    _path, stats = _paint(pipe, torch, device, job, cache, progress)
                    _say({"id": job.get("id"), "ok": True, **stats})
                    continue
                except Cancelled:
                    _say({"id": job.get("id"), "ok": False, "cancelled": True, "error": "cancelled"})
                    continue
                except Exception as retry_exc:  # noqa: BLE001
                    message = f"OOM (retry with the encoder on the CPU failed: {retry_exc})"
            _say({"id": job.get("id"), "ok": False, "error": message[-500:]})
        finally:
            hook.remove()
            jobs.cancelled.discard(job_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    # Before anything expensive: if the app that started this painter is already gone,
    # or goes away mid-tile, the card has to come back.
    watch_parent()
    parser = argparse.ArgumentParser(prog="murmur.fluxgen")
    parser.add_argument("--serve", action="store_true", help="stay resident, read jobs on stdin")
    parser.add_argument("--prompt")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--steps", type=int, default=4)
    parser.add_argument("--guidance", type=float, default=1.0)
    parser.add_argument("--reference", type=Path, default=None)
    parser.add_argument("--strength", type=float, default=None)
    parser.add_argument("--mask", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.serve:
        return serve()
    if not args.prompt or not args.out:
        parser.error("--prompt and --out are required unless --serve is used")

    generate(
        args.prompt, args.out, args.width, args.height, args.seed,
        steps=args.steps, reference=args.reference, strength=args.strength,
        guidance=args.guidance, mask=args.mask,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
