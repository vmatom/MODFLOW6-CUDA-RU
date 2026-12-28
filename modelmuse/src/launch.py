"""ModelMuse adapter for the NVIDIA CUDA and AMD OpenCL forward solvers."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[1]
sys.path.insert(0, str(ENGINE / "app"))
sys.path.insert(0, str(HERE))

from forward import brief_error, verify
from forward_inputs import local, simulation, stage, tokens
from gpu_control import save, token
from gpu_devices import inventory, resolve

REPORT = ".mf6-gpu"
NORMAL = "Normal termination of simulation"
PROJECT_FILES = {".gpt", ".gpb", ".mmzlib", ".mmtext", ".axml", ".archive"}


def english_error(error):
    """Translate the shared controller's messages at the ModelMonitor boundary."""
    text = str(error)
    if not re.search(r"[А-Яа-яЁё]", text):
        return text
    messages = {
        "В выбранной папке нужен mfsim.nam": "The simulation folder must contain mfsim.nam.",
        "Выберите mfsim.nam": "Select mfsim.nam or its containing folder.",
        "Ссылка на mfsim.nam": "Links to mfsim.nam are not supported.",
        "Нужны TDIS6": "Use one TDIS6 and one GWF6, optionally followed by one GWT6.",
        "Нужен TDIS6": "The simulation requires a TDIS6 entry.",
        "Поддерживается только обмен": "Only GWF6-GWT6 exchanges are supported.",
        "Нужен отдельный IMS6": "Each model requires a separate IMS6 solution.",
        "Проверьте последовательность": "Check the order of IMS6 entries and the GWF6-GWT6 exchange.",
        "Прямой расчёт поддерживает": "Use a DIS6 or DISV6 grid.",
        "Для связанной GPU": "Coupled GPU simulations require DIS6 without BUY, VSC or FMI.",
        "Для этих пакетов GWT": "This GWT package configuration requires a CPU run.",
        "Недостаточно места": "Insufficient disk space for the simulation copy.",
        "Внешняя ссылка": "External references are not supported. Use local relative paths.",
        "Требуется безопасный": "Use a relative path inside the simulation folder.",
        "Ссылки и точки": "Links and junctions are not supported in simulation inputs.",
        "Не найден локальный файл": "Missing input file: " + text.partition("файл ")[2],
        "Повтор имени": "Each model must have a unique name.",
        "Укажите имя модели": "Use up to 16 letters, digits, periods, hyphens or underscores for the model name.",
        "Одинаковые имена": "Output files must have unique names.",
        "Вход совпадает": "An input and an output refer to the same file.",
        "Выход перезапишет": "An output would overwrite an input file.",
        "Нет штатного": "MODFLOW did not terminate normally. See .mf6-gpu/failed.lst.",
        "Нет отчёта GPU": "Missing GPU verification report. See .mf6-gpu/console.log.",
        "worker exited": text.split(").", 1)[0] + "). Check .mf6-gpu/console.log and the MODFLOW listing.",
        "нет подтверждённых решений GPU": "No GPU solves were verified. Check the initial conditions and .mf6-gpu/linear.jsonl.",
        "не записан файл": "A requested result is missing. Check output control and the MODFLOW listing.",
        "без FILEOUT": "A SAVE option has no corresponding FILEOUT entry.",
    }
    for key, message in messages.items():
        if key in text:
            return message
    return "The GPU run failed. Check the model inputs and .mf6-gpu/error.log."


def english_result(info):
    warnings = []
    for warning in info["warnings"]:
        name, _, issue = warning.partition(" — ")
        if issue.startswith(("budget printing", "discrepancy")):
            warnings.append(warning)
        elif issue.startswith("нет печати"):
            warnings.append(f"{name}: budget printing is disabled in output control.")
        elif issue.startswith("расхождение "):
            warnings.append(f"{name}: budget discrepancy of {issue.split(' ', 1)[1]}.")
        else:
            warnings.append("Check the model budget in the MODFLOW listing.")
    info.update(warnings=warnings, message="Completed with warnings. " + " ".join(warnings)
                if warnings else "Normal termination. Model budgets verified.")


def options(argv):
    parser = argparse.ArgumentParser(
        prog="mf6.exe", allow_abbrev=False,
        description="ModelMuse launcher for MODFLOW 6 / NVIDIA CUDA and AMD OpenCL FP64")
    parser.add_argument("--list-devices", action="store_true", help="List compatible GPUs as JSON and exit")
    parser.add_argument("--device", help="Choose an ID from --list-devices or an index such as cuda:0 or opencl:0")
    parser.add_argument("-v", "--version", action="store_true")
    parser.add_argument("-s", "--silent", action="store_true", help="Keep output in mfsim.stdout")
    parser.add_argument("-n", "--namefile", help="Path to mfsim.nam")
    parser.add_argument("path", nargs="?", help="Simulation folder or mfsim.nam (default: current folder)")
    args = parser.parse_args(["-h" if x == "-?" else x for x in argv])
    if args.path and args.namefile:
        parser.error("Specify the simulation only once")
    return args


@contextmanager
def exclusive(base):
    import win32api
    import win32event
    mutex = win32event.CreateMutex(None, False, "Local\\MF6_ModelMuse_" + token(base))
    try:
        if win32event.WaitForSingleObject(mutex, 0) not in (0, 128):
            raise RuntimeError("Another GPU run is already using this simulation")
        try:
            yield
        finally:
            win32event.ReleaseMutex(mutex)
    finally:
        win32api.CloseHandle(mutex)


def prepare(source, work):
    manifest = stage(source, work, "gpu", lambda: None)
    # The generic GPU controller removes both IMS CSV options. The native
    # outer iteration table is valid with the hook. Inner IMS arrays are not.
    reserved = set(map(Path, manifest["inputs"] + manifest["outputs"]))
    skipped = []
    for row in (work / "mfsim.nam").read_bytes().splitlines():
        fields = tokens(row.strip())
        if not fields or fields[0].upper() != "IMS6":
            continue
        ims = local(fields[1])
        target = work / ims
        data = target.read_bytes()
        if str(ims) in manifest["ims_csv_disabled"]:
            original = (source.parent / ims).read_bytes()
            stripped = re.sub(rb"(?im)^[ \t]*CSV_(?:INNER|OUTER)_OUTPUT\b[^\n]*\n?", b"", original)
            if stripped != data:
                raise ValueError(f"IMS file changed during staging: {ims}")
            for line in original.splitlines():
                words = tokens(line.strip())
                if not words or words[0].upper() not in ("CSV_INNER_OUTPUT", "CSV_OUTER_OUTPUT"):
                    continue
                if len(words) != 3 or words[1].upper() != "FILEOUT":
                    raise ValueError(f"Invalid IMS output in {ims}")
                rel = local(words[2])
                if rel in reserved:
                    raise ValueError(f"Conflicting IMS output: {rel}")
                reserved.add(rel)
                if words[0].upper() == "CSV_OUTER_OUTPUT":
                    (work / rel).parent.mkdir(parents=True, exist_ok=True)
                    manifest["outputs"].append(str(rel))
                else:
                    skipped.append(str(rel))
            data = re.sub(rb"(?im)^[ \t]*CSV_INNER_OUTPUT\b[^\n]*\n?", b"", original)
        data = re.sub(rb"(?im)^([ \t]*PRINT_OPTION[ \t]+)ALL\b", rb"\1SUMMARY", data)
        target.write_bytes(data)
    manifest.pop("ims_csv_disabled")
    manifest["skipped_inner_csv"] = skipped
    return manifest


def check_destination(base, rel):
    dest = base / rel
    if (rel.parts[0].lower() == REPORT or rel.suffix.lower() in PROJECT_FILES
            or dest.resolve() != dest or (dest.exists() and not dest.is_file())):
        raise ValueError(f"Unsafe output location: {rel}")


def update_listings(work, base, offsets):
    """Copy only the appended part of each native listing for ModelMonitor."""
    for rel, pos in offsets.items():
        src, dst = work / rel, base / rel
        if not src.is_file():
            continue
        if pos is None:
            check_destination(base, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            # Replace an old listing rather than truncating a linked file.
            with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as empty:
                tmp = Path(empty.name)
            try:
                tmp.replace(dst)
            finally:
                tmp.unlink(missing_ok=True)
            pos = 0
        with src.open("rb") as data, dst.open("ab") as out:
            data.seek(pos)
            shutil.copyfileobj(data, out, length=1024 * 1024)
            offsets[rel] = data.tell()


def run_worker(run, base, manifest, quiet):
    """BMI writes its console to mfsim.stdout. Relay native progress to ModelMonitor."""
    work = run / "model"
    stdout = work / "mfsim.stdout"
    offsets = {Path("mfsim.lst"): None}
    offsets.update((local(m["listing"]), None) for m in manifest["models"])
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", GFORTRAN_UNBUFFERED_ALL="y")
    selected = manifest["device"]
    if selected["backend"] == "cuda":
        # Isolate the chosen GPU even for kernels that assume CUDA device zero.
        env["CUDA_VISIBLE_DEVICES"] = selected["id"].split(":", 1)[1]
    cmd = [sys.executable, "-I", "-B", "-u", "-X", "utf8", HERE / "worker.py"]
    offset = 0
    with (run / "console.log").open("wb") as console:
        with subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=console, stderr=subprocess.STDOUT) as child:
            while True:
                code = child.poll()
                update_listings(work, base, offsets)
                if not quiet and stdout.is_file():
                    with stdout.open("rb") as stream:
                        stream.seek(offset)
                        for line in stream:
                            if not line.endswith(b"\n") and code is None:
                                break
                            offset += len(line)
                            text = line.decode("utf-8", "replace").rstrip()
                            if NORMAL not in text:
                                print(text, flush=True)
                if code is not None:
                    break
                time.sleep(.15)
    if code:
        raise RuntimeError(f"GPU worker exited with {code} (0x{code:08X}). {brief_error(run)}")
    return offsets


def publish(base, work, manifest, files, listings):
    """Validate the whole set first. Roll back replaced files on a locked output."""
    allowed = set(map(Path, manifest["outputs"]))
    inputs = set(map(Path, manifest["inputs"]))
    allowed.update(Path(str(p) + ".grb") for p in inputs)
    paths = sorted(set(map(local, files)) - listings.keys())
    sizes = {Path(name): n for name, n in files.items()}
    for rel, size in listings.items():
        if size is None or size != sizes.get(rel) or (base / rel).stat().st_size != size:
            raise ValueError(f"Incomplete listing: {rel}")
    for rel in paths:
        check_destination(base, rel)
        if rel not in allowed or rel in inputs:
            raise ValueError(f"Refusing to replace an unexpected output: {rel}")
    backup = Path(tempfile.mkdtemp(prefix="publish-", dir=base / REPORT))
    completed = []
    try:
        for rel in paths:
            dst = base / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            old = None
            if dst.exists():
                old = backup / rel
                old.parent.mkdir(parents=True, exist_ok=True)
                dst.replace(old)
            completed.append((dst, old))
            shutil.move(work / rel, dst)
    except BaseException:
        for dst, old in reversed(completed):
            if old:
                old.replace(dst)
            else:
                dst.unlink(missing_ok=True)
        # Leave the backup directory in place if a rollback itself failed.
        shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def calculate(source, quiet, choice=None):
    base = source.parent
    log = base / REPORT
    if log.resolve() != log:
        raise ValueError(f"Invalid report directory: {log}")
    log.mkdir(exist_ok=True)
    info = dict(status="running", mode="gpu", requested_device=choice,
                started=datetime.now().astimezone().isoformat(),
                source=str(source))
    save(log / "result.json", info)
    # Do not mix evidence or diagnostics from different devices or invocations.
    diagnostics = ("manifest.json", "console.log", "cuda.json", "opencl.json", "linear.jsonl")
    start = time.monotonic()
    try:
        for name in (*diagnostics, "failed.lst", "error.log"):
            (log / name).unlink(missing_ok=True)
        device, _ = resolve(choice)
        backend = device["backend"]
        label = "OpenCL FP64" if backend == "opencl" else "CUDA"
        info.update(mode="opencl" if backend == "opencl" else "gpu", device=device)
        save(log / "result.json", info)
        if not quiet:
            print(f"{label}: {device['name']} ({device['id']})", flush=True)
        # Keep large output moves on the same volume when possible.
        try:
            temp = tempfile.TemporaryDirectory(prefix="mf6-gpu-", dir=base.parent)
        except PermissionError:
            temp = tempfile.TemporaryDirectory(prefix="mf6-gpu-")
        with temp as folder:
            run = Path(folder)
            work = run / "model"
            try:
                manifest = prepare(source, work)
                manifest["device"] = device
                for output in manifest["outputs"]:
                    check_destination(base, local(output))
                save(run / "manifest.json", manifest)
                info["skipped_inner_csv"] = manifest["skipped_inner_csv"]
                listings = run_worker(run, base, manifest, quiet)
                verify(run, manifest, info)
                if info[backend]["device"] != device["name"]:
                    raise RuntimeError("The solver reported a different GPU. Results were not published.")
                english_result(info)
                publish(base, work, manifest, info["files"], listings)
            except BaseException:
                if (work / "mfsim.lst").is_file():
                    shutil.copyfile(work / "mfsim.lst", log / "failed.lst")
                raise
            finally:
                for name in diagnostics:
                    if (run / name).is_file():
                        shutil.copyfile(run / name, log / name)
    except BaseException as error:
        info.update(status="failed", message=english_error(error))
        with (log / "error.log").open("w", encoding="utf-8") as out:
            traceback.print_exc(file=out)
        raise
    finally:
        info["elapsed_s"] = round(time.monotonic() - start, 3)
        save(log / "result.json", info)
    if not quiet:
        for name, system in info[backend]["systems"].items():
            print(f"{name}: {system['solves']} GPU solves, max residual {system['max_residual']:.4g}")
        if info["skipped_inner_csv"]:
            print("GPU inner solver log: .mf6-gpu/linear.jsonl (IMS inner CSV skipped)")
        for message in info["warnings"]:
            print("WARNING:", message)
        print(f" {NORMAL}.", flush=True)


def main(argv):
    args = options(argv)
    if args.list_devices:
        print(json.dumps(inventory()))
        return 0
    if args.version:
        return subprocess.call([ENGINE / "bin/mf6.exe", "-v"])
    source = simulation(Path(args.path or args.namefile or ".").absolute())
    with exclusive(source.parent):
        calculate(source, args.silent, args.device or os.environ.get("MODELMUSE_GPU_DEVICE"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        print(f"ERROR REPORT:\n  MF6 GPU: {english_error(exc)}", file=sys.stderr, flush=True)
        sys.exit(1)
