"""Небольшой тест для Windows. Создаёт исходные данные и сохраняет диагностику."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def check(ok, message):
    if not ok:
        raise RuntimeError(str(message))


def snapshot(folder):
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in folder.iterdir() if f.is_file()}


def as_disv(src, side):
    """Convert only the generated forward case to a nonuniform quadrilateral grid."""
    xs = [0]
    for i in range(side):
        xs.append(xs[-1] + (9 if i % 2 else 11))
    vertices = []
    cells = []
    for row in range(side + 1):
        y = (side - row) * 10
        for col, x in enumerate(xs):
            vid = len(vertices) + 1
            vertices.append(f"  {vid} {x} {y}")
            if row < side and col < side:
                center = (x + xs[col+1]) / 2
                cells.append(f"  {len(cells)+1} {center} {y-5} 4 {vid} {vid+1} {vid+side+2} {vid+side+1}")
    def put(name, text):
        (src / name).write_text(text, encoding="ascii")
    put("flow.nam", (src / "flow.nam").read_text("ascii").replace("DIS6 flow.dis", "DISV6 flow.disv"))
    put("flow.disv", "\n".join([
        "BEGIN OPTIONS", "  NOGRB", "END OPTIONS", "BEGIN DIMENSIONS",
        "  NLAY 1", f"  NCPL {len(cells)}", f"  NVERT {len(vertices)}", "END DIMENSIONS",
        "BEGIN GRIDDATA", "  TOP", "    CONSTANT 50", "  BOTM", "    CONSTANT 0", "END GRIDDATA",
        "BEGIN VERTICES", *vertices, "END VERTICES", "BEGIN CELL2D", *cells, "END CELL2D", ""
    ]))
    for name in ("flow.chd", "flow.wel", "flow.obs"):
        lines = []
        for line in (src / name).read_text("ascii").splitlines():
            parts = line.split()
            if parts and (parts[0] == "1" or parts[1:2] == ["HEAD"]):
                i = 1 if parts[0] == "1" else 3
                row, col = map(int, parts[i:i+2])
                parts[i:i+2] = [str((row-1)*side + col)]
                line = "  " + " ".join(parts)
            lines.append(line)
        put(name, "\n".join(lines) + "\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument("--pest", action="store_true", help="также проверить калибровку с двумя агентами и экспорт по шаблону")
    modes.add_argument("--disv", action="store_true", help="проверить прямой расчёт DISV")
    modes.add_argument("--single", action="store_true", help="PEST с отдельными процессами CUDA")
    modes.add_argument("--wet", action="store_true", help="Проверить сборку нестационарной DISV")
    args = cli.parse_args()
    app = ROOT / "app"
    sys.path.insert(0, str(app))
    os.environ["PATH"] = str(ROOT / "bin") + os.pathsep + os.environ["PATH"]
    from tune_metrics import competing
    from tune_workload import synthetic
    from forward_gui import launch
    check(not competing(), "Сначала завершите другие расчёты PEST.")
    base = ROOT / ".test-runs"
    base.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=base))
    print("Журналы:", folder, flush=True)
    src = folder / "input"
    side = 50 if args.wet else 40
    config = synthetic(src, side, 2)
    text = (src / "wells.tpl").read_text("ascii").split("\n", 1)[1]
    for i in (1, 2):
        text = text.replace(f"~w{i:<14}~", str(5 + i))
    (src / "flow.wel").write_text(text, encoding="ascii")
    if args.disv or args.wet:
        as_disv(src, side)
    if args.wet:
        def edit(name, old, new):
            f = src/name
            text = f.read_text("ascii")
            check(old in text, f)
            f.write_text(text.replace(old, new), encoding="ascii")
        edit("flow.ic", "CONSTANT 60", "CONSTANT 30")
        edit("flow.chd", " 61\n", " 31\n")
        edit("flow.chd", " 59\n", " 29\n")
        edit("flow.npf", "CONSTANT 0", "CONSTANT 1")
        edit("flow.nam", "END PACKAGES", "  STO6 flow.sto\nEND PACKAGES")
        (src/"flow.sto").write_text("BEGIN GRIDDATA\n ICONVERT\n  CONSTANT 1\n SS\n  CONSTANT 1e-5\n"
                                    " SY\n  CONSTANT 0.18\nEND GRIDDATA\nBEGIN PERIOD 1\n"
                                    " TRANSIENT\nEND PERIOD\n", encoding="ascii")
        os.environ.update(MF6_AUDIT_WET="1", MF6_WET_ASSEMBLY="1", MF6_TRANSIENT_PCG="1")
    before = snapshot(src)
    heads = {}
    for mode in ("cpu", "gpu"):
        run, proc = launch(str(src), str(folder / "forward"), mode)
        check(proc.wait(timeout=120) == 0, run / "launcher.log")
        data = json.loads((run / "result.json").read_text("utf8"))
        check(data["status"] == "done" and data["normal_termination"], data)
        if mode == "gpu":
            check(data["cuda"]["systems"]["FLOW"]["solves"] > 0, data["cuda"])
            if args.wet:
                wet = data["cuda"]["assembly"]["unconfined"]
                pcg = data["cuda"]["transient_pcg"]
                check(wet["calls"] > 0 and wet["calls"] == wet["checks"] and not wet["fallback"], wet)
                check(pcg["solves"] > 0, pcg)
                print("DISV CUDA", wet, pcg)
        with (run / "model/heads.csv").open(encoding="ascii") as stream:
            rows = list(csv.reader(stream))
            check(len(rows) == 2 and len(rows[1]) == 3, rows)
            heads[mode] = [float(x) for x in rows[1][1:]]
        print(mode, data["wall_seconds"], data["balances"], heads[mode], flush=True)
    for cpu, gpu in zip(heads["cpu"], heads["gpu"], strict=True):
        check(math.isfinite(cpu) and math.isfinite(gpu) and abs(cpu - gpu) <= 1e-5, heads)
    if args.pest or args.single:
        import gui as g
        from export_model import run_fields, export
        def fail(exc):
            raise exc
        g.error = fail
        try:
            g.root.withdraw()
            g.model.set(config["model"])
            g.load(config["pst"])
            g.dest.set(str(folder / "calibration"))
            g.batch.set(not args.single)
            g.batch_size.set("2")
            g.batch_lanes.set("2")
            g.batch_wait.set("0.05")
            for var, value in zip(g.vars_, (1, 2, 2, 0)):
                var.set(str(value))
            g.start()
            job = g.folder
            check(g.proc.wait(timeout=180) == 0, job / "launcher.log")
            result = json.loads((job / "result.json").read_text("utf8"))
            check(result["cuda_runs"] > 2 and (job / "manager/fit.par").is_file(), job)
            dest = folder / "export"
            export(dict(run_fields(job), dest=str(dest)))
            check((dest / "mfsim.nam").is_file() and (dest / "flow.wel").is_file(), dest)
            print("Вызовы PEST_HP через CUDA:", result["cuda_runs"], "Экспорт проверен", flush=True)
        finally:
            g.root.destroy()
    check(snapshot(src) == before, "Исходные файлы изменились")
    print("OK")


if __name__ == "__main__":
    main()
