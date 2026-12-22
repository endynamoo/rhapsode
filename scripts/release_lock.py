"""Lock the release build environment, and keep the licence notice in step with it.

A release build installs requirements*.txt with the exact versions in constraints/ (one
file per platform the release is built on). licenses/SOURCES.md names those versions: its
copyleft rows are checked against the locks, and its last table is generated from them.
CI holds the real build to the same files after PyInstaller has run.

    python scripts/release_lock.py lock               # follow requirement changes, keep other pins
    python scripts/release_lock.py lock --upgrade     # move every pin to the newest allowed version
    python scripts/release_lock.py inventory          # rewrite the generated table in SOURCES.md
    python scripts/release_lock.py inventory --check  # fail if the notice disagrees with the locks
    python scripts/release_lock.py check-build --target windows --bundle dist/Rhapsode

`lock` needs uv (it resolves for each platform without installing anything) and rewrites
the inventory afterwards. `check-build` uses the standard library only, so it runs in the
build environment it is checking.
"""
import argparse
import email.parser
import importlib.metadata
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "licenses" / "SOURCES.md"
NOTICE = ROOT / "licenses" / "NOTICE.txt"

# What the installers bundle: the runtime, both optional extras (the installers ship
# Japanese/Chinese and the Librarian) and the packaging tools.
REQUIREMENTS = ("requirements.txt", "requirements-lang.txt", "requirements-agents.txt",
                "requirements-build.txt")


@dataclass(frozen=True)
class Target:
    name: str
    label: str
    platform: str          # uv --python-platform
    python: str            # the interpreter the release workflow builds with
    macos: str | None      # MACOSX_DEPLOYMENT_TARGET: the oldest macOS the bundle claims
    markers: tuple         # PEP 508 environment, for checking the lock against requirements

    @property
    def lock_path(self) -> Path:
        return ROOT / "constraints" / f"release-{self.name}.txt"


def _markers(sys_platform, system, os_name, machine, python):
    return (("sys_platform", sys_platform), ("platform_system", system), ("os_name", os_name),
            ("platform_machine", machine), ("python_version", python),
            ("python_full_version", python + ".0"), ("implementation_name", "cpython"),
            ("platform_python_implementation", "CPython"), ("platform_release", ""),
            ("platform_version", ""), ("implementation_version", python + ".0"))


def macos_minimum() -> str:
    """LSMinimumSystemVersion from the macOS spec: wheels must load on that macOS."""
    spec = (ROOT / "packaging" / "Rhapsode.spec").read_text(encoding="utf-8")
    found = re.search(r'"LSMinimumSystemVersion":\s*"([\d.]+)"', spec)
    if not found:
        raise SystemExit("packaging/Rhapsode.spec has no LSMinimumSystemVersion")
    return found.group(1)


# Python versions: installer.yml (setup-python) and build_app.sh (uv venv -p); the tests
# fail if either moves without this.
TARGETS = {
    "windows": Target("windows", "Windows x64, Python 3.12", "x86_64-pc-windows-msvc", "3.12",
                      None, _markers("win32", "Windows", "nt", "AMD64", "3.12")),
    "macos-arm64": Target("macos-arm64", "macOS arm64, Python 3.13", "aarch64-apple-darwin",
                          "3.13", macos_minimum(),
                          _markers("darwin", "Darwin", "posix", "arm64", "3.13")),
    "macos-x86_64": Target("macos-x86_64", "macOS x86_64, Python 3.13", "x86_64-apple-darwin",
                           "3.13", macos_minimum(),
                           _markers("darwin", "Darwin", "posix", "x86_64", "3.13")),
}

# Copyleft rows whose version is a Python distribution's own version.
WHEEL_ROWS = {"`phonemizer`": "phonemizer", "`espeakng-loader`": "espeakng-loader"}

# Copyleft libraries that ride inside a wheel: the wheel's version does not say which
# library build it carries, so each wheel version maps to the library version read from
# the wheel's own binary. A lock that moves one of these wheels fails the check until
# somebody looks inside the new wheel and adds it here.
#   espeakng-loader 0.2.4: espeak-ng.dll / libespeak-ng.1.52.0.dylib report 1.52.0
#   soundfile 0.14.0: libsndfile_x64.dll, _arm64 and _x86_64.dylib report libsndfile-1.2.2
#   pillow-heif 1.9.0 (win_amd64): libheif-*.dll reports 1.23.7 (1.8.1 carried 1.23.6)
EMBEDDED_ROWS = {
    "eSpeak NG": ("espeakng-loader", {"0.2.4": "1.52.0"}),
    "`libsndfile`": ("soundfile", {"0.14.0": "1.2.2"}),
    "`libheif`": ("pillow-heif", {"1.9.0": "1.23.7"}),
}
# NOTICE.txt repeats a subset of the rows (it has no espeakng-loader row).
NOTICE_ROWS = ("`phonemizer`", "eSpeak NG", "`libsndfile`", "`libheif`")

# Installers that may come with the runner's interpreter, outside the lock. Exempt in the
# build environment only: a bundle that carries them still fails.
TOOLING = frozenset({"pip", "wheel"})

BEGIN = "<!-- BEGIN release-lock: generated by `python scripts/release_lock.py inventory`; do not edit by hand -->"
END = "<!-- END release-lock -->"

PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;#]+)\s*$")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# ---- the lock files ----------------------------------------------------------------

def header_line(target: Target) -> str:
    extra = f", macOS {target.macos} or later" if target.macos else ""
    return f"# Release lock for {target.platform}, Python {target.python}{extra}."


def header(target: Target) -> str:
    return "\n".join((
        header_line(target),
        "# Generated by scripts/release_lock.py from " + ", ".join(REQUIREMENTS) + ".",
        "# Do not edit by hand. To refresh:",
        "#     python scripts/release_lock.py lock            (follow requirement changes)",
        "#     python scripts/release_lock.py lock --upgrade  (newest allowed versions)",
        "",
    ))


def parse_lock(text: str) -> tuple[dict[str, str], list[str]]:
    """The pins in a lock, and every line that is not a plain `name==version`."""
    pins, problems = {}, []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = PIN.match(line)
        if not match:
            problems.append(f"line {number} is not an exact pin: {line}")
            continue
        name = normalize(match.group(1))
        if name in pins:
            problems.append(f"line {number} pins {name} a second time")
        pins[name] = match.group(2)
    return pins, problems


def read_lock(target: Target) -> dict[str, str]:
    pins, problems = parse_lock(target.lock_path.read_text(encoding="utf-8"))
    if problems:
        raise ValueError(f"{target.lock_path.name}: " + "; ".join(problems))
    return pins


def lock(upgrade: bool) -> None:
    uv = os.environ.get("UV") or shutil.which("uv")  # UV=path/to/uv if it is not on PATH
    if uv is None:
        raise SystemExit("uv is required to resolve the locks: https://docs.astral.sh/uv/")
    for target in TARGETS.values():
        target.lock_path.parent.mkdir(exist_ok=True)
        cmd = [uv, "pip", "compile", "--no-config", "--quiet", *REQUIREMENTS,
               "--python-platform", target.platform, "--python-version", target.python,
               "--custom-compile-command", "python scripts/release_lock.py lock",
               "--output-file", str(target.lock_path.relative_to(ROOT).as_posix())]
        if upgrade:
            cmd.append("--upgrade")
        env = dict(os.environ)
        if target.macos:
            env["MACOSX_DEPLOYMENT_TARGET"] = target.macos
        print(f"resolving {target.name}: {target.platform}, Python {target.python}"
              + (f", macOS {target.macos}" if target.macos else ""))
        subprocess.run(cmd, cwd=ROOT, env=env, check=True)
        body = target.lock_path.read_text(encoding="utf-8")
        target.lock_path.write_text(header(target) + body, encoding="utf-8", newline="\n")
        pins, problems = parse_lock(body)
        if problems:
            raise SystemExit(f"{target.lock_path.name}: " + "; ".join(problems))
        print(f"  {len(pins)} pins -> {target.lock_path.relative_to(ROOT).as_posix()}")


def unsatisfied_requirements(target: Target) -> list[str]:
    """Requirement lines the lock does not satisfy (needs `packaging`)."""
    from packaging.requirements import Requirement

    pins = read_lock(target)
    environment = dict(target.markers, extra="")
    problems = []
    for name in REQUIREMENTS:
        for raw in (ROOT / name).read_text(encoding="utf-8").splitlines():
            line = re.sub(r"(^|\s)#.*$", "", raw).strip()
            if not line or line.startswith("-"):
                continue
            requirement = Requirement(line)
            if requirement.marker and not requirement.marker.evaluate(environment):
                continue
            pinned = pins.get(normalize(requirement.name))
            if pinned is None:
                problems.append(f"{name}: {line} is not in {target.lock_path.name}")
            elif not requirement.specifier.contains(pinned, prereleases=True):
                problems.append(f"{name}: {line} does not allow the pinned {pinned}")
    return problems


# ---- the licence inventory -----------------------------------------------------------

def render_inventory(locks: dict[str, dict[str, str]]) -> str:
    names = sorted(set().union(*locks.values()))
    rows = [BEGIN,
            "| Package | " + " | ".join(TARGETS[t].label for t in locks) + " |",
            "| --- |" + " --- |" * len(locks)]
    for name in names:
        cells = [locks[t].get(name, "-") for t in locks]
        rows.append(f"| `{name}` | " + " | ".join(cells) + " |")
    rows.append(END)
    return "\n".join(rows)


def split_generated(text: str) -> tuple[str, str | None]:
    """The hand-written part of SOURCES.md, and the generated block (None if absent)."""
    start, end = text.find(BEGIN), text.find(END)
    if start < 0 or end < start:
        return text, None
    end += len(END)
    return text[:start] + text[end:], text[start:end]


def inventory_from_notice(text: str, target: str) -> dict[str, str]:
    """The versions the generated table in SOURCES.md lists for one target."""
    _, block = split_generated(text)
    if block is None:
        return {}
    lines = [line for line in block.splitlines() if line.startswith("|")]
    columns = [cell.strip() for cell in lines[0].strip("|").split("|")]
    try:
        index = columns.index(TARGETS[target].label)
    except ValueError:
        return {}
    found = {}
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[index] != "-":
            found[normalize(cells[0].strip("`"))] = cells[index]
    return found


def table_rows(text: str, key: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        if line.startswith("| "):
            cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
            if cells[0].startswith(key):
                rows.append(cells)
    return rows


def expected_versions(locks: dict[str, dict[str, str]]) -> tuple[dict[str, str], list[str]]:
    """What each copyleft row must say, from the locks; and why some cannot be said."""
    expected, problems = {}, []
    for key, dist in WHEEL_ROWS.items():
        versions = {pins[dist] for pins in locks.values() if dist in pins}
        if len(versions) != 1:
            problems.append(f"{dist} is locked at {sorted(versions) or 'nothing'} across the "
                            "platforms; the notice names one version")
            continue
        expected[key] = versions.pop()
    for key, (dist, known) in EMBEDDED_ROWS.items():
        library = key.strip("`")
        versions = set()
        for target, pins in locks.items():
            if dist not in pins:
                continue
            if pins[dist] not in known:
                problems.append(
                    f"{target} locks {dist} {pins[dist]}, and nobody has recorded which "
                    f"{library} it carries: read the version out of that wheel's binary, add "
                    "it to EMBEDDED_ROWS in scripts/release_lock.py, and update SOURCES.md and "
                    "NOTICE.txt")
                continue
            versions.add(known[pins[dist]])
        if len(versions) > 1:
            problems.append(f"{library} differs across platforms ({sorted(versions)}); the "
                            "notice names one version")
        elif versions:
            expected[key] = versions.pop()
    return expected, problems


def inventory_problems(sources: str | None = None, notice: str | None = None,
                       locks: dict[str, dict[str, str]] | None = None) -> list[str]:
    """Every way SOURCES.md and NOTICE.txt disagree with the locks."""
    if sources is None:
        sources = SOURCES.read_text(encoding="utf-8")
    if notice is None:
        notice = NOTICE.read_text(encoding="utf-8")
    if locks is None:
        locks = {name: read_lock(target) for name, target in TARGETS.items()}

    problems = []
    written, block = split_generated(sources)
    if block is None:
        problems.append("licenses/SOURCES.md has no generated package table: run "
                        "python scripts/release_lock.py inventory")
    elif block != render_inventory(locks):
        problems.append("the package table in licenses/SOURCES.md does not match constraints/: "
                        "run python scripts/release_lock.py inventory")

    expected, why = expected_versions(locks)
    problems += why
    for document, text, keys in (("SOURCES.md", written, list(WHEEL_ROWS) + list(EMBEDDED_ROWS)),
                                 ("NOTICE.txt", notice, NOTICE_ROWS)):
        for key in keys:
            if key not in expected:
                continue
            rows = table_rows(text, key)
            if len(rows) != 1:
                problems.append(f"{document} has {len(rows)} rows for {key}, expected one")
                continue
            row = rows[0]
            if row[1] != expected[key]:
                problems.append(f"{document} names {key} {row[1]}, but the release builds "
                                f"ship {expected[key]}")
            elif document == "SOURCES.md" and expected[key] not in row[2]:
                problems.append(f"SOURCES.md points {key} at source that does not name "
                                f"{expected[key]}: {row[2]}")
    return problems


def write_inventory() -> None:
    locks = {name: read_lock(target) for name, target in TARGETS.items()}
    text = SOURCES.read_text(encoding="utf-8")
    table = render_inventory(locks)
    _, block = split_generated(text)
    if block is None:
        raise SystemExit("licenses/SOURCES.md has no " + BEGIN + " marker; add the section "
                         "by hand once, then rerun")
    SOURCES.write_text(text.replace(block, table), encoding="utf-8", newline="\n")
    print(f"licenses/SOURCES.md: {len(set().union(*locks.values()))} packages")


# ---- the build check -------------------------------------------------------------------

def installed_distributions() -> dict[str, str]:
    found = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"]
        if name:
            found.setdefault(normalize(name), dist.version)
    return found


def bundle_distributions(root: Path) -> dict[str, set[str]]:
    """Name -> versions for every *.dist-info / *.egg-info folder in a frozen app."""
    found: dict[str, set[str]] = {}
    for folder, metadata in (("*.dist-info", "METADATA"), ("*.egg-info", "PKG-INFO")):
        for info in root.rglob(folder):
            if _vendoring_parent(info, root):
                continue  # a copy inside another package: see vendored_distributions
            path = info / metadata
            if not path.is_file():
                continue
            headers = email.parser.Parser().parsestr(
                path.read_text(encoding="utf-8", errors="replace"), headersonly=True)
            if headers["Name"] and headers["Version"]:
                found.setdefault(normalize(headers["Name"]), set()).add(headers["Version"])
    return found


def _vendoring_parent(info: Path, root: Path) -> str | None:
    """The package a metadata folder is vendored inside (`setuptools/_vendor/...`), or None."""
    parts = info.relative_to(root).parts
    for index, part in enumerate(parts[:-1]):
        if part == "_vendor" and index > 0:
            return normalize(parts[index - 1])
    return None


def vendored_distributions(root: Path) -> dict[str, set[tuple[str, str]]]:
    """Name -> (version, parent) for metadata folders vendored inside another package.

    setuptools keeps copies of importlib-metadata and others in `setuptools/_vendor`,
    each with its own licence file beside it; PyInstaller carries that folder. They are
    part of their parent's release, not separate installs, so the lock cannot name them;
    what the check requires is that the parent is locked.
    """
    found: dict[str, set[tuple[str, str]]] = {}
    for info in root.rglob("*.dist-info"):
        parent = _vendoring_parent(info, root)
        path = info / "METADATA"
        if not parent or not path.is_file():
            continue
        headers = email.parser.Parser().parsestr(
            path.read_text(encoding="utf-8", errors="replace"), headersonly=True)
        if headers["Name"] and headers["Version"]:
            found.setdefault(normalize(headers["Name"]), set()).add((headers["Version"], parent))
    return found


def compare_vendored(vendored: dict[str, set[tuple[str, str]]],
                     lock: dict[str, str]) -> list[str]:
    return [f"the bundle carries {name} {version} vendored inside {parent}, "
            f"which is not in the lock"
            for name, copies in sorted(vendored.items())
            for version, parent in sorted(copies) if parent not in lock]


def compare_environment(installed: dict[str, str], lock: dict[str, str],
                        tooling=TOOLING) -> list[str]:
    problems = []
    for name, version in sorted(installed.items()):
        if name not in lock:
            if name not in tooling:
                problems.append(f"{name} {version} is installed but not in the lock")
        elif lock[name] != version:
            problems.append(f"{name} {version} is installed; the lock says {lock[name]}")
    for name in sorted(set(lock) - set(installed)):
        problems.append(f"{name} {lock[name]} is in the lock but was not installed")
    return problems


def compare_bundle(found: dict[str, set[str]], lock: dict[str, str],
                   notice: dict[str, str]) -> list[str]:
    problems = []
    for name, versions in sorted(found.items()):
        for version in sorted(versions):
            if name not in lock:
                problems.append(f"the bundle carries {name} {version}, which is not in the lock")
            elif lock[name] != version:
                problems.append(f"the bundle carries {name} {version}; the lock says {lock[name]}")
            if notice.get(name) != version:
                problems.append(f"the bundle carries {name} {version}, and licenses/SOURCES.md "
                                f"lists {notice.get(name, 'no version of it')}")
    return problems


def check_build(target_name: str, bundle: Path | None) -> list[str]:
    target = TARGETS[target_name]
    lock_pins = read_lock(target)
    problems = []
    running = f"{sys.version_info[0]}.{sys.version_info[1]}"
    if running != target.python:
        problems.append(f"the build ran on Python {running}; the lock is for {target.python}")
    installed = installed_distributions()
    problems += compare_environment(installed, lock_pins)
    problems += inventory_problems()
    if bundle is not None:
        if not bundle.exists():
            problems.append(f"no bundle at {bundle}")
        else:
            found = bundle_distributions(bundle)
            notice = inventory_from_notice(SOURCES.read_text(encoding="utf-8"), target_name)
            problems += compare_bundle(found, lock_pins, notice)
            vendored = vendored_distributions(bundle)
            problems += compare_vendored(vendored, lock_pins)
            for name, copies in sorted(vendored.items()):
                for version, parent in sorted(copies):
                    print(f"vendored: {name} {version} inside {parent}")
            print(f"{bundle}: {len(found)} packages carry metadata in the bundle")
    print(f"{target.lock_path.relative_to(ROOT).as_posix()}: {len(lock_pins)} pins, "
          f"{len(installed)} distributions installed")
    return problems



def _annotate(problems: list[str]) -> None:
    """Report problems as GitHub annotations: they show on the pull request and can be
    read without signing in, unlike the job log. GitHub keeps ten per step, so the last
    one carries the full list."""
    def clean(text: str) -> str:
        return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    for problem in problems[:9]:
        print(f"::error title=release lock::{clean(problem)}")
    print(f"::error title=release lock ({len(problems)} problems)::"
          + clean("\n".join(problems)))

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    locking = commands.add_parser("lock", help="resolve constraints/ with uv")
    locking.add_argument("--upgrade", action="store_true")
    inventory = commands.add_parser("inventory", help="write or check licenses/SOURCES.md")
    inventory.add_argument("--check", action="store_true")
    build = commands.add_parser("check-build", help="hold a release build to its lock")
    build.add_argument("--target", required=True, choices=sorted(TARGETS))
    build.add_argument("--bundle", type=Path)
    args = parser.parse_args(argv)

    if args.command == "lock":
        lock(args.upgrade)
        write_inventory()
        problems = inventory_problems()
    elif args.command == "inventory":
        if not args.check:
            write_inventory()
        problems = inventory_problems()
    else:
        problems = check_build(args.target, args.bundle)

    for problem in problems:
        print(f"!! {problem}", file=sys.stderr)
    if problems and os.environ.get("GITHUB_ACTIONS") == "true":
        _annotate(problems)
    if problems:
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
