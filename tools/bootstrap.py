"""First-run setup for the Windows source edition. Invoked by tools/ensure.cmd."""
from contextlib import contextmanager
from pathlib import Path
import ctypes
import hashlib
import importlib.metadata as metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(ROOT / "app"))
from cuda_profile import choose, detect

WORK = ROOT / ".bootstrap"
VENV = ROOT / ".venv"
BIN = ROOT / "bin"
DLL = ROOT / "app/build/windows"
CACHE = Path(os.environ.get("MF6_DOWNLOADS", str(WORK / "downloads"))).absolute()
LOCK = json.loads((TOOLS / "downloads.json").read_text("ascii"))
EXES = {Path(member).name: sha for item in LOCK.values()
        for member, sha in item.get("files", {}).items()}
REF = json.loads((TOOLS / "reference-sha256.json").read_text("ascii"))
PAIR = ("pest_hp.exe", "agent_hp.exe")
LIBS = ("libmf6.dll", "aggregate.dll")
PY = [sys.executable, "-I", "-B", "-X", "utf8"]
LOG = WORK / "install.log"
STATE = WORK / "ready.json"
OFFLINE = os.getenv("MF6_OFFLINE") == "1"
REPAIR = os.getenv("MF6_REPAIR") == "1"
PROFILE = None
DEVICE = None
WHEELS = []


def select_profile():
    global PROFILE, DEVICE, WHEELS, LOCK
    try:
        DEVICE = detect()
    except (OSError, RuntimeError) as exc:
        DEVICE = {"sm": 0}
        record(f"CUDA недоступна. Проверьте драйвер NVIDIA. Для RTX 50 используйте Start.cmd --cu128. {exc}")
    try:
        installed = metadata.version("torch")
    except metadata.PackageNotFoundError:
        installed = None
    PROFILE = choose(os.environ.get("MF6_CUDA", "auto").lower(), DEVICE["sm"], installed)
    if PROFILE == "cu128":
        override = json.loads((TOOLS / "cu128.json").read_text("ascii"))
        LOCK = {k: v for k, v in LOCK.items() if not k.startswith(("torch-", "sympy-"))}
        LOCK.update(override)
    WHEELS = [name for name in LOCK if name.endswith(".whl")]



GIB = 1024 ** 3


def record(line, echo=True):
    with LOG.open("a", encoding="utf8") as output:
        output.write(line.rstrip() + "\n")
    if echo:
        print(line, flush=True)


def checked(command, env=None):
    with LOG.open("ab") as output:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        print("\n".join(LOG.read_text("utf8", errors="replace").splitlines()[-12:]))
        raise RuntimeError(f"Код завершения {result.returncode}. Подробности в {LOG}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid(path, spec):
    return path.is_file() and path.stat().st_size == spec["size"] and digest(path) == spec["sha256"]


def space(path, needed):
    free = shutil.disk_usage(path).free
    if free < needed + 256 * 1024**2:
        raise RuntimeError(f"На диске {path.drive} мало места. Свободно {free / GIB:.1f} ГиБ, нужно {(needed / GIB + .25):.1f} ГиБ.")


@contextmanager
def cache_lock(path):
    import msvcrt
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Другой установщик уже скачивает файлы. Повторите попытку позже.") from exc
        yield


def fetch(name):
    spec = LOCK[name]
    path = CACHE / name
    if valid(path, spec):
        record(f"SHA-256 OK   {name}", False)
        return path
    if OFFLINE:
        raise RuntimeError(f"В локальном кэше отсутствует или повреждён файл {path}")
    CACHE.mkdir(exist_ok=True, parents=True)
    with cache_lock(CACHE / (name + ".lock")):
        part = path.with_name(name + ".part")
        expected = spec["size"]
        if part.exists() and part.stat().st_size >= expected:
            if valid(part, spec):
                part.replace(path)
                return path
            part.unlink()
        space(CACHE, expected - (part.stat().st_size if part.exists() else 0))
        record(f"  {name}   {expected / 1e6:.1f} MB")
        curl = Path(os.environ["SystemRoot"]) / "System32/curl.exe"
        args = [curl, "--disable", "--fail", "--location", "--proto", "=https", "--proto-redir",
                "=https", "--connect-timeout", "25", "--speed-limit", "512", "--speed-time", "180",
                "--retry", "2", "--progress-bar", "--output", part, spec["url"]]
        if part.exists() and part.stat().st_size:
            result = subprocess.run([*args[:2], "--continue-at", "-", *args[2:]])
            if result.returncode in (33, 36):
                part.unlink(missing_ok=True)
                result = subprocess.run(args)
        else:
            result = subprocess.run(args)
        if result.returncode:
            raise RuntimeError(f"Не удалось скачать файл. Код ошибки {result.returncode}. {spec['url']}")
        if not valid(part, spec):
            part.unlink(missing_ok=True)
            raise RuntimeError(f"Контрольная сумма SHA-256 не совпала. Отклонён файл {name}")
        part.replace(path)
        return path


def missing_wheels():
    missing = []
    for filename in WHEELS:
        name, version = filename.split("-")[:2]
        try:
            if metadata.version(name) == version:
                continue
        except metadata.PackageNotFoundError:
            pass
        missing.append(filename)
    return missing


def python_packages():
    record("[2/5] Установка пакетов Python и PyTorch с CUDA...")
    damaged = damaged_packages()
    wanted = set(missing_wheels())
    wanted.update(n for n in WHEELS if n.split("-")[0] in damaged)
    wanted = WHEELS if REPAIR else sorted(wanted)
    if wanted:
        if not (VENV / "Lib/site-packages/pip").is_dir():
            checked([*PY, "-m", "ensurepip"])
        files = [fetch(name) for name in wanted]
        unpacked = 0
        for path in files:
            with zipfile.ZipFile(path) as z:
                unpacked += sum(entry.file_size for entry in z.infolist())
        space(VENV, unpacked)
        record("Устанавливаю проверенные пакеты. Это может занять несколько минут.")
        args = [*PY, "-m", "pip", "--isolated", "--disable-pip-version-check"]
        checked([*args, "install", "--no-index", "--no-deps", "--no-cache-dir", "--no-compile",
                 "--only-binary=:all:", "--force-reinstall", *files])
        checked([*args, "check"])
    checked([*PY, "-c", "import tkinter, numpy, scipy.sparse.linalg, win32api, win32job, win32event; "
             "w=tkinter.Tk(); w.withdraw(); w.update_idletasks(); w.destroy()"])


def verify_external():
    # Never silently combine different PEST_HP releases.
    versions = set()
    for name, expected in EXES.items():
        target = BIN / name
        if not target.exists():
            continue
        found = digest(target)
        if found not in (expected, REF[name]):
            raise RuntimeError(f"Неизвестный файл {target} оставлен без изменений. Проверьте его или используйте Start.cmd --manual.")
        if name in PAIR:
            versions.add(found == expected)
    if len(versions) > 1 or (False in versions and not all((BIN / n).exists() for n in PAIR)):
        raise RuntimeError("Нужны менеджер и агент PEST_HP из одного выпуска. Проверьте оба файла.")


def external_programs():
    record("[3/5] Проверка MODFLOW 6, PEST_HP, PEST и PLPROC...")
    BIN.mkdir(exist_ok=True)
    verify_external()
    for name, spec in LOCK.items():
        required = {m: sig for m, sig in spec.get("files", {}).items()
                    if not (BIN / Path(m).name).exists()}
        if not required:
            continue
        with zipfile.ZipFile(fetch(name)) as z, tempfile.TemporaryDirectory(dir=WORK) as tmp:
            for member, sha in required.items():
                temp = Path(tmp) / Path(member).name
                with z.open(member) as source, temp.open("xb") as dest:
                    shutil.copyfileobj(source, dest)
                if digest(temp) != sha:
                    raise RuntimeError(f"Контрольная сумма SHA-256 не совпала. Отклонён файл {member}")
            for member in required:
                leaf = Path(member).name
                (Path(tmp) / leaf).rename(BIN / leaf)
    verify_external()


def native():
    record("[4/5] Проверка расчётных библиотек...")
    missing = [name for name in LIBS if not (DLL / name).is_file()]
    # Probe in a child so the existing DLL is unlocked before replacement.
    if LIBS[0] not in missing:
        probe = subprocess.run([*PY, "-c",
            "import ctypes,sys; ctypes.CDLL(sys.argv[1]).register_newton_assembly",
            str(DLL / LIBS[0])], capture_output=True)
        if probe.returncode:
            missing.append(LIBS[0])
    if missing:
        src, compiler = fetch("modflow6-6.8.2.zip"), fetch("winlibs.zip")
        record("Сборка MODFLOW 6 с GCC и GFortran. Ход сборки в .bootstrap/install.log.")
        space(Path(tempfile.gettempdir()), int(1.6 * GIB))
        with tempfile.TemporaryDirectory(prefix="mf6-toolchain-") as temp:
            with zipfile.ZipFile(compiler) as z:
                z.extractall(temp)
            tools = Path(temp) / "mingw64/bin"
            paths = os.pathsep.join(map(str, (VENV / "Scripts", tools, os.environ["PATH"])))
            env = dict(os.environ, PATH=paths, CC="gcc", FC="gfortran", PYTHONNOUSERSITE="1")
            with tempfile.TemporaryDirectory(dir=WORK) as stage:
                checked([*PY, ROOT / "native/build.py", src, "--output", stage,
                         "--jobs", str(min(8, os.cpu_count() or 2))], env)
                DLL.mkdir(exist_ok=True, parents=True)
                for name in missing:
                    (Path(stage) / name).replace(DLL / name)
    mf = ctypes.CDLL(str(DLL / LIBS[0]))
    _ = mf.register_solver, mf.register_assembly, mf.register_wet, mf.register_newton_assembly, mf.register_disv_reader, mf.register_polygon_probe
    _ = ctypes.CDLL(str(DLL / LIBS[1])).aggregate


def fingerprint():
    files = [TOOLS / "cu128.json", ROOT / "app/cuda_profile.py", TOOLS / "downloads.json", TOOLS / "reference-sha256.json", Path(__file__),
             VENV / "Scripts/pythonw.exe", *(DLL / name for name in LIBS), *(BIN / name for name in EXES)]
    result = {p.relative_to(ROOT).as_posix(): digest(p) for p in files}
    result.update(profile=PROFILE, device=DEVICE)
    # Detect missing packages and truncated large binaries without reading 4 GiB on every launch.
    site = VENV / "Lib/site-packages"
    for name in ("torch/__init__.py", "torch/lib/torch_cuda.dll", "torch/lib/nvrtc64_120_0.dll",
                 f"torch/lib/nvrtc-builtins64_{PROFILE[2:]}.dll", "numpy/__init__.py",
                 "scipy/__init__.py", "win32/win32api.pyd"):
        p = site / name
        if p.exists():
            result[name] = p.stat().st_size
    return result


def ready():
    if REPAIR or not STATE.exists():
        return False
    try:
        state = json.loads(STATE.read_text("utf8"))
        ok = state.pop("cuda_ok", None)
        if ok is None or state != fingerprint() or missing_wheels():
            return False
        if not ok:
            print("Проверка CUDA не пройдена. Доступен CPU. Запустите Check.cmd.")
        return True
    except (AttributeError, OSError, ValueError):
        return False


def damaged_packages():
    if REPAIR or not STATE.exists():
        return set()
    try:
        old = json.loads(STATE.read_text("utf8"))
    except ValueError:
        return set()
    if not isinstance(old, dict):
        return set()
    packages = set()
    for name, size in old.items():
        if isinstance(size, int) and name.startswith(("torch/", "scipy/", "numpy/", "win32/")):
            p = VENV / "Lib/site-packages" / name
            if not p.is_file() or p.stat().st_size != size:
                key = name.split("/")[0]
                packages.add("pywin32" if key == "win32" else key)
    return packages


def install():
    if os.name != "nt" or sys.version_info[:2] != (3, 11) or sys.maxsize <= 2**32:
        raise RuntimeError("Требуется Python 3.11 x64.")
    if Path(sys.prefix).resolve() != VENV.resolve() or sys.prefix == sys.base_prefix:
        raise RuntimeError("Откройте Start.cmd в этой папке.")
    select_profile()
    if "--packages-only" in sys.argv:
        record(f"PyTorch {PROFILE}   {DEVICE}")
        python_packages()
        return
    if ready():
        return
    record(time.strftime("\n%Y-%m-%d %H:%M:%S") + "   MODFLOW 6 CUDA")
    record(f"PyTorch {PROFILE}   {DEVICE}")
    verify_external()
    python_packages()
    external_programs()
    native()
    record("[5/5] Проверка CUDA и установленных файлов...")
    # A computer without an NVIDIA driver can still run stock CPU simulations.
    probe = subprocess.run([*PY, ROOT / "app/cuda_profile.py", PROFILE], capture_output=True)
    record((probe.stdout + probe.stderr).decode("utf8", errors="replace"), False)
    if probe.returncode:
        record((probe.stdout + probe.stderr).decode("utf8", errors="replace").strip().split("\n")[-1])
        record("CUDA недоступна. Можно использовать CPU. Проверьте драйвер NVIDIA и библиотеки Visual C++ с помощью Check.cmd.")
    else:
        record("Проверка CUDA FP64 пройдена")
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(fingerprint(), cuda_ok=not probe.returncode), indent=2), encoding="utf8")
    temp.replace(STATE)
    if not probe.returncode:
        record("Установка завершена.")


if __name__ == "__main__":
    WORK.mkdir(exist_ok=True)
    try:
        install()
    except Exception as error:
        record(traceback.format_exc(), False)
        record(str(error))
        sys.exit(1)
