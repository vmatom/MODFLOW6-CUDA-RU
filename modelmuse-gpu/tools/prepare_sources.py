"""Assemble the modified Delphi tree from two pinned USGS source releases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://water.usgs.gov/water-resources/software/ModelMuse/"
SHA55 = "3c2d0c80ef2969866a1248f66b0dfe3ed05f587551ea48aaa39ec3f6a9c8881d"
SHA54 = "4edbce4b3f604c8ac2ae3f358561c4eb2a15c6d26b9c888d1f7811e24bf1feb1"
MONITOR = "e199c2c156f639c127c7a6593825353fe8390d784d0c4eebb1d1ecee83518b32"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive(folder, name, expected):
    target = folder / name
    if not target.exists():
        part = target.with_suffix(".part")
        subprocess.run(["curl.exe", "--disable", "--fail", "--location", "--proto", "=https",
                        "--proto-redir", "=https", "--retry", "2", "--output", part,
                        ORIGIN + name], check=True)
        if digest(part) != expected:
            raise SystemExit("Unexpected USGS download. Check the published version before continuing.")
        part.replace(target)
    if digest(target) != expected:
        raise SystemExit("USGS archive SHA-256 mismatch: " + name)
    return zipfile.ZipFile(target)


def stage_bin(source):
    if digest(source / "ModelMonitor.exe") != MONITOR:
        raise SystemExit("Use the ModelMonitor.exe supplied with ModelMuse 5.5 x64.")
    if not (source / "Help/ModelMuse.chm").is_file():
        raise SystemExit("The supplied bin folder is missing Help/ModelMuse.chm.")
    target = ROOT / "bin"
    target.mkdir(exist_ok=True)
    for name in ("ModelMonitor", "EnhancedTemplateProcessor", "GetValuesFromArrayFiles",
                 "MF2005_Importer", "Mf2005ObsExtractor", "Mf6ObsExtractor",
                 "SutraObsExtractor", "SwiObsExtractor"):
        path = source / (name + ".exe")
        if path.is_file() and path.resolve() != (target / path.name).resolve():
            shutil.copy2(path, target)
    if (source / "Help").resolve() != (target / "Help").resolve():
        shutil.copytree(source / "Help", target / "Help", dirs_exist_ok=True)


def assemble(cache, usgs_bin):
    cache.mkdir(parents=True, exist_ok=True)
    project = ROOT / "src/ModelMuse/ModelMuse_GPU.dproj"
    if project.is_file():
        print("Keeping the existing Delphi tree.")
    else:
        provenance = json.loads((ROOT / "doc/components-5.4.json").read_text("utf-8"))
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            temp = Path(tmp)
            with archive(cache, "ModelMuseSource5_5.zip", SHA55) as z:
                z.extractall(temp)
            (temp / "ModelMuseSource").rename(temp / "src")
            with archive(cache, "ModelMuseSource5_4.zip", SHA54) as z:
                for rel, sha in provenance["added_files_sha256"].items():
                    if not rel.startswith("src/Components/") or ".." in Path(rel).parts:
                        raise ValueError(rel)
                    target = temp / rel
                    if target.exists():
                        raise ValueError("Unexpected component collision: " + rel)
                    data = z.read("ModelMuseSource5_4/" + rel[4:])
                    if hashlib.sha256(data).hexdigest() != sha:
                        raise ValueError("Unexpected component: " + rel)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            units = temp / "src/ModelMuse"
            for ext in (".dpr", ".dproj", ".res", ".mes"):
                shutil.copyfile(units / ("ModelMuse" + ext), units / ("ModelMuse_GPU" + ext))
            # Normalize to LF for git apply. Restore Windows line endings in the IDE project below.
            for name in ("frmTreeUnit.pas", "RbwStringTreeCombo.pas"):
                path = temp / "src/Components/ButtonEdit" / name
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
            for name in ("ModelMuse_GPU.dpr", "ModelMuse_GPU.dproj", "frmGoPhastUnit.pas",
                         "frmGoPhastUnit.dfm", "frmProgramLocationsUnit.pas", "PhastModelUnit.pas",
                         "frmErrorsAndWarningsUnit.pas", "MF_Interface.groupproj"):
                path = units / name
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
            env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(temp.parent.resolve()))
            subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn",
                            ROOT / "modelmuse-5.5.patch"], cwd=temp, env=env, check=True)
            for name in ("ModelMuse_GPU.dpr", "ModelMuse_GPU.dproj"):
                path = units / name
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            for file in (temp / "src").rglob("*"):
                if file.is_file():
                    dest = ROOT / file.relative_to(temp)
                    if dest.exists() and dest.read_bytes().replace(b"\r\n", b"\n") != file.read_bytes().replace(b"\r\n", b"\n"):
                        raise SystemExit("Refusing to overwrite a local edit: " + str(dest))
            shutil.copytree(temp / "src", ROOT / "src", dirs_exist_ok=True)
    if usgs_bin:
        stage_bin(usgs_bin)
    print("Delphi project:", project)
    if not (ROOT / "bin/ModelMonitor.exe").exists():
        print("Before testing, run this tool with --usgs-bin pointing at the official 5.5 x64 bin folder.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".build/usgs")
    parser.add_argument("--usgs-bin", type=Path, help="Official ModelMuse 5.5 x64 bin directory")
    args = parser.parse_args()
    assemble(args.cache.resolve(), args.usgs_bin)
