"""Run without a GPU, PEST, MF6 binaries or third-party Python packages."""
from pathlib import Path
import ast
import subprocess
import sys
import hashlib
import json
import re
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def main():
    license_text = (ROOT / "LICENSE").read_text(encoding="ascii").encode("ascii")
    if hashlib.sha256(license_text).hexdigest() != "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903":
        raise ValueError("Требуется исходный текст GNU GPL v3")
    for name in ("README.md", "LICENSING.md"):
        if "GPL-3.0-only" not in (ROOT / name).read_text("utf8"):
            raise ValueError(f"Нет уведомления о лицензии в {name}")
    for folder in ("app", "tools", "native", "tests", "modelmuse-gpu"):
        for source in (ROOT / folder).rglob("*.py"):
            compile(source.read_text("utf-8"), source.name, "exec")
    refs = json.loads((ROOT / "tools/reference-sha256.json").read_text("ascii"))
    icon = (ROOT / "app/msgeo.ico").read_bytes()
    if hashlib.sha256(icon).hexdigest() != "0703cf618651faa8b26960a2b19ce0e386df09ce5e24f9041d0afb3d97884de9":
        raise ValueError("MS GEO icon SHA-256")
    help_source = ast.parse((ROOT / "app/ui_help.py").read_text("utf8"))
    tips = next(ast.literal_eval(n.value) for n in help_source.body if isinstance(n, ast.Assign)
                and getattr(n.targets[0], "id", "") == "HELP")
    topics = set("model pst output iterations agents processes slots trials trust batch lanes width wait "
                 "standby compact adjust start min max system model_test count minutes".split())
    if set(tips) != topics or any(not title or not body for title, body in tips.values()):
        raise ValueError("app/ui_help.py")
    if len(refs) != 8 or not all(re.fullmatch("[a-f0-9]{64}", value) for value in refs.values()):
        raise ValueError("Проверьте список внешних программ")
    downloads = json.loads((ROOT / "tools/downloads.json").read_text("ascii"))
    hosts = {"files.pythonhosted.org", "github.com", "download-r2.pytorch.org", "s3.amazonaws.com"}
    executables, packages = {}, set()
    for file, item in downloads.items():
        url = urlsplit(item["url"])
        if (url.scheme != "https" or url.netloc not in hosts or Path(file).name != file
                or not re.fullmatch("[a-f0-9]{64}", item["sha256"]) or item["size"] <= 0):
            raise ValueError(file)
        if file.endswith(".whl"):
            packages.add("==".join(file.split("-")[:2]).lower())
        for member, sha in item.get("files", {}).items():
            name = Path(member).name
            if name in executables or not re.fullmatch("[a-f0-9]{64}", sha):
                raise ValueError(member)
            executables[name] = sha
    if set(executables) != set(refs) or any(executables[n] != h for n, h in refs.items()
                                           if n not in ("pest_hp.exe", "agent_hp.exe")):
        raise ValueError("Проверьте список внешних программ")
    wanted = {line.strip().lower() for src in ROOT.glob("requirements*.txt")
              for line in src.read_text("utf8").splitlines() if "==" in line and not line.startswith("#")}
    if packages != wanted | {"torch==2.5.1+cu121"}:
        raise ValueError(packages ^ wanted)
    overrides = json.loads((ROOT / "tools/cu128.json").read_text("ascii"))
    for name, item in overrides.items():
        url = urlsplit(item["url"])
        if (url.scheme != "https" or url.netloc not in hosts or Path(name).name != name
                or not name.endswith(".whl") or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
                or item["size"] <= 0 or "files" in item):
            raise ValueError(name)
    if {n.split("-")[0]: n.split("-")[1] for n in overrides} != {
            "torch": "2.11.0+cu128", "sympy": "1.14.0", "setuptools": "80.10.2"} or len(overrides) != 3:
        raise ValueError("tools/cu128.json")
    runtime = (ROOT / "tools/ensure.cmd").read_text("utf8").replace("%%", "%")
    if downloads["python.tar.gz"]["url"] not in runtime:
        raise ValueError("python.tar.gz")
    if downloads["modflow6-6.8.2.zip"]["sha256"] not in (ROOT / "native/build.py").read_text("utf8"):
        raise ValueError("modflow6-6.8.2.zip")
    module = ast.parse((ROOT / "app/export_pest.py").read_text("utf-8"))
    tools = next(ast.literal_eval(n.value) for n in module.body if isinstance(n, ast.Assign)
                 and getattr(n.targets[0], "id", "") == "TOOLS")
    if set(tools) != {"parrep", "tempchek", "plproc"}:
        raise ValueError("Проверьте список утилит экспорта")
    for name, digest in tools.items():
        if refs[name + ".exe"] != digest.lower():
            raise ValueError(f"Отличается контрольная сумма утилиты {name}")
    for path in ("app/cuda_profile.py", "app/cuda_nvrtc.py", "Verify-RTX50.cmd", "docs/RTX50.md",
                 "tests/test_gpu.py", "tests/verify_rtx50.py", "tests/test_profiles.py",
                 "app/ies_gui.py", "app/ies_case.py", "app/ies_run.py", "app/ies_report.py",
                 "app/ies_bridge.py", "app/ies_worker.py", "tests/make_ies_examples.py", "docs/IES.md",
                 "app/transient_pcg.cu", "app/wet_assembly.cu", "native/patch_wet.py",
                 "native/patch_newton.py", "app/newton_assembly.cu", "app/newton_assembly.py",
                 "app/newton_cycle.py", "app/opencl_amd.py", "app/opencl_newton.py",
                 "app/opencl_newton.cl", "app/opencl_solver.cl", "app/opencl_track.cl",
                 "app/opencl_meter.py", "app/run_folders.py", "app/forward_memory.py",
                 "Start-Newton-CUDA.cmd", "tests/test_newton_assembly.py",
                 "app/transient_pcg.py", "app/wet_assembly.py", "CHANGELOG.md",
                 "native/aggregate.c", "app/particle_track.cu", "Start.cmd", "Results.cmd",
                 "licenses/DAGLIB.txt", "licenses/MODFLOW6-LICENSE.md",
                 "licenses/MODFLOW6-DISCLAIMER.md", "licenses/LGPL-2.1.txt"):
        if not (ROOT / path).stat().st_size:
            raise ValueError(f"Пустой файл {path}")
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "modelmuse-gpu/tests/test_selection.py")], check=True)
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "tests/test_profiles.py")], check=True)
    print("Синтаксис, исходники, уведомления и контрольные суммы утилит проверены.")


if __name__ == "__main__":
    main()
