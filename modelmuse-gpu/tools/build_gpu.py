"""Build an independent x64 forward solver and private, relocatable Python runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / "gpu"
SOLVER = GPU / "solver"
RUNTIME = GPU / "runtime"
CACHE = ROOT / ".build" / "downloads"


def pins(profile):
    files = json.loads((GPU / "downloads.json").read_text("ascii"))
    if profile == "cu128":
        files = {k: v for k, v in files.items() if not k.startswith(("torch-", "sympy-"))}
        files.update(json.loads((GPU / "cu128.json").read_text("ascii")))
    return files


def check_file(path, spec):
    if path.is_file() and path.stat().st_size == spec["size"]:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == spec["sha256"]
    return False


def fetch(name, files, existing=None):
    spec = files[name]
    target = existing or (CACHE / name)
    if check_file(target, spec):
        return target
    if existing or os.getenv("MF6_OFFLINE") == "1":
        raise SystemExit(f"Missing file or SHA-256 mismatch: {target}")
    part = target.with_suffix(target.suffix + ".part")
    print("Downloading", name, flush=True)
    subprocess.run(["curl.exe", "--disable", "--fail", "--location", "--proto", "=https",
                    "--proto-redir", "=https", "--retry", "2", "--silent", "--show-error",
                    "--output", part, spec["url"]], check=True)
    if not check_file(part, spec):
        raise SystemExit(f"SHA-256 mismatch: {name}")
    part.replace(target)
    return target


def build(args):
    if os.name != "nt" or sys.version_info < (3, 11) or sys.maxsize < 2**32:
        raise SystemExit("Use Python 3.11 or later on 64-bit Windows.")
    CACHE.mkdir(parents=True, exist_ok=True)
    files = pins(args.profile)
    archive = fetch("modflow6-6.8.2.zip", files, args.archive)
    with tempfile.TemporaryDirectory(dir=CACHE.parent) as work:
        stage = Path(work)
        if args.mingw:
            cc = args.mingw
        else:
            with zipfile.ZipFile(fetch("winlibs.zip", files)) as z:
                z.extractall(stage)
            cc = stage / "mingw64/bin"
        if not all((cc / name).is_file() for name in ("gcc.exe", "gfortran.exe")):
            raise SystemExit("Point --mingw at the x64 MinGW-w64 UCRT bin folder.")
        if args.portable_python:
            python = args.portable_python / "python.exe"
            build_python = Path(sys.executable)
        else:
            if RUNTIME.exists():
                raise SystemExit("Use --portable-python gpu/runtime to reuse a prepared runtime or build in a fresh tree.")
            subprocess.run(["tar.exe", "-xzf", fetch("python.tar.gz", files), "-C", stage], check=True)
            python = stage / "python/python.exe"
            wheels = [fetch(name, files) for name in files if name.endswith(".whl")]
            subprocess.run([python, "-I", "-B", "-m", "pip", "install", "--no-index", "--no-deps",
                            "--no-compile", *wheels], check=True)
            build_python = python
        probe = ("import sys,numpy,scipy,win32api,torch;"
                 "assert sys.version_info[:2]==(3,11) and sys.maxsize>2**32;"
                 "assert torch.__version__.endswith('+" + args.profile + "'), torch.__version__")
        subprocess.run([python, "-I", "-B", "-c", probe], check=True)
        env = dict(os.environ, CC="gcc", FC="gfortran", PYTHONNOUSERSITE="1")
        env["PATH"] = os.pathsep.join(map(str, (cc, build_python.parent,
                          build_python.parent / "Scripts", env["PATH"])))
        print("Building the x64 GPU solver and MODFLOW 6.8.2 library...", flush=True)
        subprocess.run([cc / "gcc.exe", "-std=c11", "-municode", "-Wall", "-Wextra", "-Werror",
                        "-O2", "-static", "-s", SOLVER / "src/mf6.c", "-o", stage / "mf6.exe"],
                       env=env, check=True)
        subprocess.run([build_python, "-B", "-X", "utf8", GPU / "native/build.py", archive,
                        "--modelmuse", "--jobs", str(args.jobs), "--output", stage], env=env, check=True)
        if python.parent.resolve() != RUNTIME.resolve():
            if RUNTIME.exists():
                raise SystemExit("The target runtime already exists. Reuse it with --portable-python gpu/runtime.")
            print("Staging the private runtime...", flush=True)
            if args.portable_python:
                shutil.copytree(python.parent, stage / "python",
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pdb"))
            (stage / "python").replace(RUNTIME)
        for name in ("mf6.exe", "libmf6.dll"):
            (stage / name).replace(SOLVER / name)
    print("GPU solver ready for local testing.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("cu121", "cu128"), default="cu121")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 2, 8))
    parser.add_argument("--archive", type=lambda p: Path(p).resolve(), help="Local pinned MODFLOW source ZIP")
    parser.add_argument("--mingw", type=lambda p: Path(p).resolve(), help="Existing MinGW-w64 UCRT bin directory")
    parser.add_argument("--portable-python", type=lambda p: Path(p).resolve(),
                        help="Use a prepared standalone CPython 3.11 x64 with dependencies. Run this script with Meson and Ninja available.")
    build(parser.parse_args())
