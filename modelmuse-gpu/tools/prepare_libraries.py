"""Restore the local Delphi 13 runtime sources for the Windows x64 project."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN_FILE = ROOT / "doc/dependencies-win64.json"
FOLDERS = {
    "jedi": ("",),
    "jcl": ("source/include", "source/common", "source/windows", "source/vcl"),
    "jvcl": ("common", "run", "resources"),
    "gl": ("Source", "Resources"),
    "gr": ("Source",),
    "ab": ("source",),
    "vt": ("Source", "Resources"),
}


def extract(name, spec, cache, dest):
    archive = cache / (name + ".zip")
    if not archive.exists():
        subprocess.run(["curl.exe", "--disable", "--fail", "--location", "--retry", "2",
                        "--proto", "=https", "--proto-redir", "=https", "--silent",
                        "--show-error", "--output", archive, spec["url"]], check=True)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError("Archive checksum failed for " + name)
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            parts = item.filename.split("/")[1:]
            if not parts or item.is_dir():
                continue
            if name in ("jcl", "jvcl") and parts[0] == name:
                parts = parts[1:]
            rel = Path(*parts)
            if "/".join(parts[:-1]) not in FOLDERS[name] and not (
                    len(parts) == 1 and rel.name.lower().startswith(("license", "readme", "copying"))):
                continue
            if rel.suffix.lower() in (".exe", ".dll", ".dcu", ".bpl", ".dcp"):
                continue
            path = dest / name / rel
            if not path.resolve().is_relative_to(dest / name):
                raise ValueError("Unexpected archive member")
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(z.read(item))


def configure(lib):
    def change(path, old, new, count=1):
        p = lib / path
        data = p.read_bytes()
        if data.count(old) != count:
            raise ValueError("Check upstream version of " + path)
        p.write_bytes(data.replace(old, new))

    for path in ("jcl/source/include/jedi", "jvcl/common/jedi"):
        (lib / path).mkdir(exist_ok=True)
        for inc in (lib / "jedi").glob("*.inc"):
            shutil.copyfile(inc, lib / path / inc.name)
    jcl = lib / "jcl/source/include"
    shutil.copyfile(jcl / "jcl.template.inc", jcl / "jcld37win64.inc")
    change("ab/source/AbDefine.inc", b"{$DEFINE UnzipZipxSupport}", b"{.$DEFINE UnzipZipxSupport}")
    change("gl/Source/GLScene.inc", b"{.$DEFINE USE_GRAPHICS32}", b"{$DEFINE USE_GRAPHICS32}")
    change("gl/Source/GLContext.pas", b"  FGL.Close;", b"  if Assigned(FGL) then FGL.Close;")
    change("gr/Source/GR32_Image.pas", b"  MouseUp(mbLeft, [], 0, 0);", b"  // MouseUp(mbLeft, [], 0, 0);")
    change("gr/Source/GR32.pas", b"if n > 0 then", b"if (n > 0) and (hyp <> 0) then", 4)
    notes = (ROOT / "doc/readme.txt").read_bytes().replace(b"\r\n", b"\n")
    fix = notes.split(b"Add the following lines to GR32_Compiler.inc near the beginning.")[1]
    fix = fix.split(b"Changes to GR32.pas")[0].strip()
    path = lib / "gr/Source/GR32_Compiler.inc"
    path.write_bytes(fix + b"\r\n" + path.read_bytes())


def prepare(cache):
    cache.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        lib = Path(temp).resolve() / "lib"
        for name, pin in json.loads(PIN_FILE.read_text("utf-8")).items():
            print("Preparing", name, pin["commit"])
            extract(name, pin, cache, lib)
        configure(lib)
        for p in lib.rglob("*"):
            if p.is_file():
                target = ROOT / "lib" / p.relative_to(lib)
                if target.exists() and target.read_bytes() != p.read_bytes():
                    raise ValueError("Refusing to overwrite " + str(target))
        shutil.copytree(lib, ROOT / "lib", dirs_exist_ok=True)
    print("Delphi 13 x64 libraries ready.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".build/delphi")
    prepare(parser.parse_args().cache.resolve())
