"""Build local Windows DLLs from the pinned, unmodified upstream source archive."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ARCHIVE_HASH = "564600bc170a24484e6431ded75db4b4c9f0f736e6584801dd3b23d51cf8a169"
PATCHES = ("patch", "patch_assembly", "patch_disv_assembly", "patch_grid", "patch_reader", "patch_polygons", "patch_wet", "patch_newton")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path, help="MODFLOW-ORG/modflow6 source ZIP, tag 6.8.2")
    cli.add_argument("--jobs", type=int, default=8)
    cli.add_argument("--output", type=Path, default=HERE.parent / "app/build/windows")
    cli.add_argument("--modelmuse", action="store_true", help="Isolate numeric locale for the ModelMuse worker")
    args = cli.parse_args()
    if os.name != "nt" or sys.maxsize <= 2**32 or args.jobs < 1:
        cli.error("Use Windows x64, a 64-bit Python and a positive job count.")
    with args.archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ARCHIVE_HASH:
            cli.error("Unexpected archive. Check the source tag and SHA-256 in the build instructions.")
        env = dict(os.environ, FC="gfortran", LDFLAGS="-static -Wl,--export-all-symbols", PYTHONUTF8="1")
        for program in ("gcc", "gfortran", "ninja", "meson", "python"):
            if not shutil.which(program):
                cli.error(f"{program} missing from PATH")
        with tempfile.TemporaryDirectory(prefix="mf6-") as work:
            base = Path(work)
            src, build = base / "modflow6-6.8.2", base / "build"
            with zipfile.ZipFile(stream) as archive:
                archive.extractall(base)

            def run(*cmd):
                subprocess.run(cmd, cwd=base, env=env, check=True)

            for patch in PATCHES:
                run(sys.executable, "-X", "utf8", HERE / (patch + ".py"), src)
                if patch == "patch":
                    meson = src / "meson.build"
                    text = meson.read_text("utf8").replace("'python3'", "'python'")
                    meson.write_text(text, encoding="utf8", newline="\n")
            if args.modelmuse:
                # Only this private DLL needs the UCRT locale lifetime workaround.
                run("gcc", "-std=c11", "-O2", "-c", HERE.parent / "solver/src/numeric_locale.c",
                    "-o", "numeric_locale.o")
                env["LDFLAGS"] += ' -Wl,--wrap=__imp_setlocale "' + (base / "numeric_locale.o").as_posix() + '"'
            run("meson", "setup", build, src, "--buildtype=release")
            run("ninja", "-C", build, "-j", str(args.jobs), "srcbmi/libmf6.dll")
            lib, agg = build / "srcbmi/libmf6.dll", base / "aggregate.dll"
            run("gcc", "-O3", "-Wall", "-Wextra", "-shared", "-static", HERE / "aggregate.c", "-o", agg)
            # Check the callback ABI in a subprocess so Windows releases both DLLs.
            run(sys.executable, "-c", "import ctypes,sys; a=ctypes.CDLL(sys.argv[1]); "
                "a.register_solver, a.register_assembly, a.register_wet, a.register_newton_assembly, a.register_disv_reader, a.register_polygon_probe; "
                "ctypes.CDLL(sys.argv[2]).aggregate", lib, agg)
            args.output.mkdir(parents=True, exist_ok=True)
            for dll in lib, agg:
                print("Installing", dll.name, "in", args.output)
                shutil.copy2(dll, args.output)


if __name__ == "__main__":
    main()
