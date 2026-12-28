"""Build the ModelMuse add-on locally with the repository's verified Windows toolchain."""
from pathlib import Path
import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = HERE / "src"
sys.path.insert(0, str(ROOT / "tools"))
import bootstrap as setup


def build():
    if Path(sys.prefix).resolve() != setup.VENV.resolve():
        raise RuntimeError("Run Start-ModelMuse-GPU.cmd from the repository root.")
    stamp = setup.WORK / "modelmuse.sha256"
    outputs = ("ModelMuse-GPU.exe", "mf6.exe", "libmf6.dll")
    sources = [Path(__file__), ROOT / "tools/downloads.json", *sorted((ROOT / "native").glob("*.py")),
               *sorted(SRC.glob("*.c")), *sorted(SRC.glob("*.cs"))]
    key = hashlib.sha256("".join(map(setup.digest, sources)).encode()).hexdigest()
    if (stamp.exists() and stamp.read_text() == key and
            all((HERE / name).is_file() for name in outputs)):
        return

    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.is_file():
        raise RuntimeError("Install Microsoft .NET Framework 4.8 for Windows x64.")
    archive, tools = setup.fetch("modflow6-6.8.2.zip"), setup.fetch("winlibs.zip")
    print("Building the ModelMuse GPU button and its private MODFLOW library. See .bootstrap/install.log.",
          flush=True)
    with tempfile.TemporaryDirectory(dir=setup.WORK) as folder:
        stage = Path(folder)
        with zipfile.ZipFile(tools) as compiler:
            compiler.extractall(stage)
        paths = os.pathsep.join(map(str, (setup.VENV / "Scripts", stage / "mingw64/bin", os.environ["PATH"])))
        env = dict(os.environ, PATH=paths, CC="gcc", FC="gfortran", PYTHONNOUSERSITE="1")
        setup.checked([csc, "/nologo", "/codepage:65001", "/optimize+", "/target:winexe", "/platform:x64",
                       "/out:" + str(stage / outputs[0]), "/r:System.Windows.Forms.dll",
                       "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll", *sorted(SRC.glob("*.cs"))])
        setup.checked([stage / "mingw64/bin/gcc.exe", "-std=c11", "-municode", "-O2", "-static", "-s",
                       SRC / "mf6.c", "-o", stage / "mf6.exe"], env)
        setup.checked([*setup.PY, ROOT / "native/build.py", archive, "--modelmuse",
                       "--output", stage, "--jobs", str(min(8, os.cpu_count() or 2))], env)
        for name in outputs:
            (stage / name).replace(HERE / name)
        stamp.write_text(key, encoding="ascii")
    print("ModelMuse GPU is ready.", flush=True)


if __name__ == "__main__":
    try:
        build()
    except PermissionError as exc:
        raise SystemExit("Close the GPU button and any running solvers before rebuilding. " + str(exc))
