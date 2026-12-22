"""The FLUX.2 [klein] weights: which commit, which files, which checksums (review item S7).

Every other download in Rhapsode is pinned to a fixed revision and checked by SHA-256
(`semantic.py`, `detectors.py`, `localmt.py`, `bootstrap.py`). The stills engine fetches
through the Hugging Face hub instead of `download.fetch`, so its pins live here: one
commit per repository and, for every file the engine loads, its size and SHA-256 (the
LFS object id for weights; hashed by hand from the pinned commit for the small text
files). A file that does not match is refused: never loaded, and deleted when this module
just downloaded it.

This file must stay standalone - standard library only at import time, no package
imports - because it runs where `murmur` does not exist:

* the setup scripts run it with the image interpreter:
  ``python -I fluxweights.py fetch gguf pipeline`` (a packaged install ships it beside
  ``fluxgen.py``; a source checkout runs ``murmur/fluxweights.py`` or
  ``python -m murmur.fluxweights``);
* ``fluxgen.py`` loads it from its own folder, since the app starts the painter with
  ``-I`` (no script directory on ``sys.path``).

Hashing the 8 GB text encoder takes tens of seconds, so a file is hashed once and a
marker (``rhapsode-verified.json`` beside the hub cache) records its path, size, mtime and
checksum. A launch only stats the files; a file whose size or mtime changed is hashed
again. The marker is a cache of work done, not a trust anchor: someone who can rewrite
the weights can rewrite it too, and that is outside what a checksum can defend.

Moving a pin: take the new commit from ``https://huggingface.co/api/models/<repo>`` and
the sizes and LFS ``oid`` values from ``.../api/models/<repo>/tree/<commit>?recursive=1``;
non-LFS files carry a git blob id there, so download those few at the new commit and hash
them. Change everything in one commit and run the setup once to see it load.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Mapping

#: The diffusers repository: text encoder, tokenizer, VAE, scheduler, transformer config.
DIFFUSERS_REPO = "black-forest-labs/FLUX.2-klein-4B"
#: The q4 transformer that lets an 8 GB card paint.
GGUF_REPO = "unsloth/FLUX.2-klein-4B-GGUF"
GGUF_FILE = "flux-2-klein-4b-Q4_K_M.gguf"
#: The MLX build mflux paints with on Apple Silicon.
MFLUX_REPO = "mflux-community/flux2-klein-4b-mflux-q4"

#: Fixed commits, never `main`: a repository can move, these trees cannot.
REVISIONS = {
    DIFFUSERS_REPO: "e7b7dc27f91deacad38e78976d1f2b499d76a294",
    GGUF_REPO: "a09d5bb51ac4000ccd9643d10e9db3ed14200508",
    MFLUX_REPO: "794cd159538149ad9830848508c31f0ea7088e58",
}

#: name -> (repository, {path in the repository: (bytes, SHA-256)}).
#: "pipeline" is every file of the diffusers folders the pipeline loads except the
#: transformer weights (the q4 GGUF replaces them); "transformer" is those weights, which
#: only the bf16 path reads. The repository's single-file checkpoint, README, licence and
#: sample images are not fetched.
SETS: dict[str, tuple[str, dict[str, tuple[int, str]]]] = {
    "gguf": (GGUF_REPO, {
        GGUF_FILE: (2_604_311_104, "0b25d143c8469b342bc5af3bce92b783bf6b0636d285f7b2f75e38af63af9a15"),
    }),
    "pipeline": (DIFFUSERS_REPO, {
        "model_index.json": (446, "51a76cb1cf3ed37423a1128c79c22faee8e6fbe7f5aaeb737f0a258930dbaac0"),
        "scheduler/scheduler_config.json":
            (486, "067afb012cef64553a763447d1efd93daeffcc0123ca7e25b09f8de20b90762e"),
        "text_encoder/config.json":
            (1_536, "214b4c29a0d975e9fddf9994a5673f22cb2c4c5750352f9227c2c3251ebeab40"),
        "text_encoder/generation_config.json":
            (214, "4347b1aeed2b2b78bc059920a0b7f5fec71482e1344952b76d7665d638d71f13"),
        "text_encoder/model.safetensors.index.json":
            (32_855, "06b3d5319b6d76d1a4a2433419180016cfd54ed62d086a5e6567a809f8c82634"),
        "text_encoder/model-00001-of-00002.safetensors":
            (4_967_215_360, "8c0506e7f4936fa7e26183a4fd8da4e2bdbc5990ba64ae441f965d51228f36ea"),
        "text_encoder/model-00002-of-00002.safetensors":
            (3_077_766_632, "82f2bd839378541b0557bfabaf37c7d3d637071fdcb73302dedd7cf61162ce07"),
        "tokenizer/added_tokens.json":
            (707, "c0284b582e14987fbd3d5a2cb2bd139084371ed9acbae488829a1c900833c680"),
        "tokenizer/chat_template.jinja":
            (4_168, "a55ee1b1660128b7098723e0abcd92caa0788061051c62d51cbe87d9cf1974d8"),
        "tokenizer/merges.txt":
            (1_671_853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
        "tokenizer/special_tokens_map.json":
            (613, "76862e765266b85aa9459767e33cbaf13970f327a0e88d1c65846c2ddd3a1ecd"),
        "tokenizer/tokenizer.json":
            (11_422_654, "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4"),
        "tokenizer/tokenizer_config.json":
            (5_404, "443bfa629eb16387a12edbf92a76f6a6f10b2af3b53d87ba1550adfcf45f7fa0"),
        "tokenizer/vocab.json":
            (2_776_833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
        "transformer/config.json":
            (541, "09733c74a3da6d17dd0a0472a091a8950c7c6935889c32c16cc800ede05029de"),
        "vae/config.json": (821, "0d6dfb69ae95a5e2ac9836284bbb63d8b38ce67b25ba2dff380752b2a10ab948"),
        "vae/diffusion_pytorch_model.safetensors":
            (168_120_878, "ca70d2202afe6415bdbcb8793ba8cd99fd159cfe6192381504d6c4d3036e0f04"),
    }),
    "transformer": (DIFFUSERS_REPO, {
        "transformer/diffusion_pytorch_model.safetensors":
            (7_751_109_744, "9f29f9edcfdae452a653ffb51a534ca4decd389952c225724ff3b94042612a6e"),
    }),
    "mflux": (MFLUX_REPO, {
        "text_encoder/0.safetensors":
            (2_135_435_237, "e59ed2b6825cb8ae3d0ba1e8a43575a565d465ce4518b7d79d28020b19b639cd"),
        "text_encoder/1.safetensors":
            (127_582_075, "edbdea3187bc4a0ad0e1ecb7152da8e6b344669413d9e45be5e7a2244f398ee3"),
        "text_encoder/model.safetensors.index.json":
            (51_332, "7dc8598806b8bbdb0b87b9dc445ac7cf49d7acc42ae333bd0bc0252e46081ed9"),
        "tokenizer/chat_template.jinja":
            (4_168, "a55ee1b1660128b7098723e0abcd92caa0788061051c62d51cbe87d9cf1974d8"),
        "tokenizer/tokenizer.json":
            (11_422_650, "be75606093db2094d7cd20f3c2f385c212750648bd6ea4fb2bf507a6a4c55506"),
        "tokenizer/tokenizer_config.json":
            (376, "779410a34a98fb2c6c925a1be6f24d632f1723473161b037f6676eb6c04886c6"),
        "transformer/0.safetensors":
            (2_145_323_769, "36796395e3946496f3e118f26fe22594b1d7d871342a59dd7824349d91c08266"),
        "transformer/1.safetensors":
            (34_727_728, "9730ae148ca4f5ffc62860748b849a70987f0b7301588248bd98a2af9bc15070"),
        "transformer/model.safetensors.index.json":
            (26_908, "dbdecbf3a957b37d15bd943b956dbb25aa648a01df363e7dd5ebbe5ce941358d"),
        "vae/0.safetensors":
            (165_107_888, "688ae0c3d2e93573ce8a6d3561d793cf6de5a4207b2e128cad6cd0d71e43b10f"),
        "vae/model.safetensors.index.json":
            (17_547, "e13e551dabf8c088c8b3c6f52fca3f9e64ead5c42dd592586c7a1f868607afa4"),
    }),
}

MARKER_NAME = "rhapsode-verified.json"
_CHUNK = 8 * 1024 * 1024


class WeightsError(Exception):
    """A weight file that is missing, or is not the file that was pinned."""


def revision(repo_id: str) -> str | None:
    """The pinned commit for one of our repositories; None for anything else."""
    return REVISIONS.get(repo_id)


def _say(message: str) -> None:
    # stdout belongs to the caller: the resident painter answers JSON there, and the
    # setup scripts read the fetched paths from it.
    print(f"fluxweights: {message}", file=sys.stderr, flush=True)


def hub_cache(environ: Mapping[str, str] | None = None) -> Path:
    """Where huggingface_hub keeps repositories, by the same rules it uses."""
    env = os.environ if environ is None else environ
    if env.get("HF_HUB_CACHE"):
        return Path(env["HF_HUB_CACHE"]).expanduser()
    if env.get("HF_HOME"):
        return Path(env["HF_HOME"]).expanduser() / "hub"
    base = Path(env["XDG_CACHE_HOME"]) if env.get("XDG_CACHE_HOME") else Path.home() / ".cache"
    return base / "huggingface" / "hub"


def snapshot_dir(name: str, hub: Path | None = None) -> Path:
    """The pinned commit's folder in the hub cache (it may not exist yet)."""
    repo, _files = SETS[name]
    hub = hub_cache() if hub is None else hub
    return hub / ("models--" + repo.replace("/", "--")) / "snapshots" / REVISIONS[repo]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(_CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


# ---- the marker: files already hashed ------------------------------------------------

def _marker(hub: Path) -> Path:
    return hub.parent / MARKER_NAME


def _load_marks(hub: Path) -> dict:
    try:
        data = json.loads(_marker(hub).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_marks(hub: Path, marks: dict) -> None:
    # Only an optimisation: losing it costs a re-hash, never a wrong answer.
    target = _marker(hub)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(marks, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def _key(path: Path) -> str:
    # The hub hands back "a/b" and "a\\b" spellings of one file on Windows; one key for both.
    return os.path.normcase(os.path.abspath(path))


def _stamp(path: Path) -> tuple[int, int]:
    st = path.stat()  # follows the hub's symlink to the blob
    return st.st_size, st.st_mtime_ns


def _check(path: Path, size: int, sha256: str, marks: dict) -> None:
    """Raise WeightsError unless `path` is the pinned file. Records a pass in `marks`."""
    try:
        actual_size, mtime = _stamp(path)
    except OSError as exc:
        raise WeightsError(f"{path} is missing ({exc})") from exc
    if actual_size != size:
        raise WeightsError(f"{path.name} is {actual_size} bytes, the pinned file is {size}")
    key = _key(path)
    mark = marks.get(key)
    if (isinstance(mark, dict) and mark.get("sha256") == sha256
            and mark.get("size") == size and mark.get("mtime_ns") == mtime):
        return
    if size > 256 * 1024 * 1024:
        _say(f"checking {path.name} ({size / 1024 ** 3:.1f} GB)")
    actual = sha256_file(path)
    if actual != sha256:
        marks.pop(key, None)
        raise WeightsError(
            f"{path.name} does not match its pinned SHA-256 ({actual[:12]}... instead of "
            f"{sha256[:12]}...): the download is damaged or the file was changed"
        )
    marks[key] = {"sha256": sha256, "size": size, "mtime_ns": mtime}


def _remove(path: Path) -> None:
    """Delete a refused download: the snapshot entry and, under symlinks, its blob."""
    try:
        target = Path(os.path.realpath(path))
        path.unlink(missing_ok=True)
        if target != path:
            target.unlink(missing_ok=True)
    except OSError:
        pass


def verify_file(name: str, filename: str, path: Path, hub: Path | None = None) -> Path:
    """Check one file wherever it lies (the painter may find the GGUF by a search)."""
    _repo, files = SETS[name]
    size, sha = files[filename]
    hub = hub_cache() if hub is None else hub
    marks = _load_marks(hub)
    try:
        _check(Path(path), size, sha, marks)
    finally:
        _save_marks(hub, marks)
    return Path(path)


def verified_snapshot(name: str, hub: Path | None = None) -> Path:
    """The pinned snapshot folder when every file is present and matches; no download."""
    _repo, files = SETS[name]
    hub = hub_cache() if hub is None else hub
    folder = snapshot_dir(name, hub)
    marks = _load_marks(hub)
    try:
        for filename, (size, sha) in files.items():
            _check(folder / filename, size, sha, marks)
    finally:
        _save_marks(hub, marks)
    return folder


# ---- fetching ----------------------------------------------------------------------

def _hub_download(repo_id: str, filename: str, *, revision: str, cache_dir: Path,
                  force_download: bool) -> str:
    """The one place this module touches the network (and the seam tests patch)."""
    from huggingface_hub import hf_hub_download

    return hf_hub_download(repo_id, filename, revision=revision, cache_dir=str(cache_dir),
                           force_download=force_download)


def _adopt(repo: str, filename: str, size: int, sha: str, hub: Path, dest: Path,
           marks: dict) -> bool:
    """Reuse an identical file from another snapshot of the repo instead of downloading.

    Installs from before the pin fetched whatever `main` was then. Where that file is
    byte-for-byte the pinned one (checked by hash, not by name), link it into the pinned
    snapshot rather than spend gigabytes fetching it again.
    """
    snapshots = hub / ("models--" + repo.replace("/", "--")) / "snapshots"
    try:
        others = [p for p in snapshots.iterdir() if p.name != REVISIONS[repo]]
    except OSError:
        return False
    for other in others:
        candidate = other / filename
        try:
            if not candidate.is_file() or candidate.stat().st_size != size:
                continue
            _check(candidate, size, sha, marks)
        except (OSError, WeightsError):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(os.path.realpath(candidate), dest)
            linked = True
        except OSError:
            shutil.copyfile(candidate, dest)
            linked = False
        if linked:
            # Same bytes on disk as the file just hashed: record it, do not hash it twice.
            dest_size, dest_mtime = _stamp(dest)
            marks[_key(dest)] = {"sha256": sha, "size": dest_size, "mtime_ns": dest_mtime}
        else:
            try:
                _check(dest, size, sha, marks)
            except WeightsError:
                _remove(dest)
                continue
        _say(f"reused {filename} from snapshot {other.name[:12]}")
        return True
    return False


def fetch(name: str, hub: Path | None = None) -> Path:
    """Make every file of a set present at the pinned commit and verified; return the folder.

    Files already verified cost a stat. A present file that does not match is downloaded
    again; a download that does not match is deleted and the fetch fails - there is no
    path on which an unchecked file is left looking complete.
    """
    repo, files = SETS[name]
    rev = REVISIONS[repo]
    hub = hub_cache() if hub is None else hub
    folder = snapshot_dir(name, hub)
    marks = _load_marks(hub)
    try:
        for filename, (size, sha) in files.items():
            dest = folder / filename
            force = False
            if dest.exists():
                try:
                    _check(dest, size, sha, marks)
                    continue
                except WeightsError as exc:
                    # The hub would hand the bad file straight back (a pinned commit that is
                    # on disk short-circuits, and force_download does not replace a pointer
                    # that is a plain file): take it out first, then fetch blob and pointer anew.
                    _say(f"{exc}; downloading it again")
                    _remove(dest)
                    force = True
            elif _adopt(repo, filename, size, sha, hub, dest, marks):
                continue
            if size > 256 * 1024 * 1024:
                _say(f"downloading {repo}/{filename} at {rev[:12]} ({size / 1024 ** 3:.1f} GB)")
            got = Path(_hub_download(repo, filename, revision=rev, cache_dir=hub,
                                     force_download=force))
            try:
                _check(got, size, sha, marks)
            except WeightsError:
                _remove(got)
                raise
            _save_marks(hub, marks)
    finally:
        _save_marks(hub, marks)
    return folder


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="fluxweights",
        description="Fetch or check the pinned FLUX.2 [klein] weights. Prints one folder "
                    "per set on stdout.")
    parser.add_argument("action", choices=["fetch", "verify"])
    parser.add_argument("sets", nargs="+", choices=sorted(SETS))
    args = parser.parse_args(argv)
    try:
        for name in args.sets:
            folder = fetch(name) if args.action == "fetch" else verified_snapshot(name)
            print(folder, flush=True)
    except WeightsError as exc:
        _say(f"refused: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - a network or disk error, said plainly
        _say(f"failed: {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
