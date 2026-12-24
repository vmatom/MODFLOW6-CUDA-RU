"""Generate a 3 x 40 DIS6 flow and transport case and compare every saved value."""
import csv
import json
import os
from pathlib import Path
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"app"))
from smoke import check, snapshot


def create(src):
    src.mkdir()
    def blocks(file, **items):
        text = "".join(f"BEGIN {k.replace('_',' ')}\n{v}\nEND {k.replace('_',' ')}\n"
                       for k, v in items.items())
        (src/file).write_text(text, encoding="ascii")
    def grid(**items):
        return "\n".join(f"{k}\n CONSTANT {v}" for k, v in items.items())
    blocks("mfsim.nam", options="", timing="TDIS6 test.tdis",
           models="GWF6 flow.nam flow\nGWT6 tracer.nam tracer",
           exchanges="GWF6-GWT6 pair.exg flow tracer",
           solutiongroup_1="IMS6 flow.ims flow\nIMS6 tracer.ims tracer")
    blocks("pair.exg", options="")
    blocks("test.tdis", options="TIME_UNITS DAYS", dimensions="NPER 1", perioddata="12 12 1")
    for name, solver, start, save, ext, extra in [
            ("flow", "CG", 11, "HEAD", "hds", "NPF6 flow.npf npf\nCHD6 flow.chd bounds"),
            ("tracer", "BICGSTAB", 0, "CONCENTRATION", "ucn",
             "MST6 tracer.mst mst\nADV6 tracer.adv adv\nDSP6 tracer.dsp dsp\nSSM6 tracer.ssm ssm")]:
        blocks(name+".nam", options="SAVE_FLOWS",
               packages=f"DIS6 {name}.dis dis\nIC6 {name}.ic ic\n{extra}\nOC6 {name}.oc oc")
        blocks(name+".dis", options="", dimensions="NLAY 1\nNROW 3\nNCOL 40",
               griddata=grid(delr=1, delc=1, top=8, botm=0))
        blocks(name+".ic", options="", griddata=grid(strt=start))
        blocks(name+".ims", options="PRINT_OPTION SUMMARY",
               nonlinear="OUTER_DVCLOSE 1e-9\nOUTER_MAXIMUM 100",
               linear="INNER_MAXIMUM 500\nINNER_DVCLOSE 1e-11\nINNER_RCLOSE 1e-10\nLINEAR_ACCELERATION "+solver)
        blocks(name+".oc", options=f"BUDGET FILEOUT {name}.cbc\nBUDGETCSV FILEOUT {name}.csv\n{save} FILEOUT {name}.{ext}",
               period_1=f"SAVE {save} ALL\nSAVE BUDGET ALL\nPRINT BUDGET ALL")
    blocks("flow.chd", options="AUXILIARY CONCENTRATION", dimensions="MAXBOUND 6",
           period_1="\n".join(f"1 {row} 1 12 1\n1 {row} 40 10 0" for row in (1,2,3)))
    blocks("flow.npf", options="SAVE_SPECIFIC_DISCHARGE", griddata=grid(icelltype=0,k=5))
    blocks("tracer.mst", options="", griddata=grid(porosity=.25))
    blocks("tracer.adv", options="SCHEME UPSTREAM")
    blocks("tracer.dsp", options="XT3D_OFF", griddata=grid(diffc=1e-4,alh=.25,ath1=.025))
    blocks("tracer.ssm", options="", sources="bounds AUX CONCENTRATION")


def field(file):
    dtype = np.dtype([("step","<i4"),("period","<i4"),("pertim","<f8"),("time","<f8"),
                      ("label","S16"),("shape","<i4",3),("data","<f8",120)])
    check(file.stat().st_size == 12*dtype.itemsize, file)
    rows = np.fromfile(file, dtype=dtype)
    np.testing.assert_array_equal(rows["time"], np.arange(1,13))
    np.testing.assert_array_equal(rows["shape"], np.tile([40,3,1], (12,1)))
    values = rows["data"]
    check(np.isfinite(values).all() and np.max(np.abs(values)) < 100, file)
    return values


def main():
    os.environ["PATH"] = str(ROOT/"bin") + os.pathsep + os.environ["PATH"]
    from forward_gui import launch
    from tune_metrics import competing
    check(not competing(), "PEST active")
    base = ROOT/".test-runs"
    base.mkdir(exist_ok=True)
    case = Path(tempfile.mkdtemp(dir=base))
    print(case, flush=True)
    src = case/"input"
    create(src)
    before = snapshot(src)
    paths = []
    for mode in ("cpu","gpu"):
        run, proc = launch(str(src), str(case/"forward"), mode)
        check(proc.wait(timeout=120) == 0, run/"launcher.log")
        result = json.loads((run/"result.json").read_text("utf8"))
        check(result["status"] == "done" and result["normal_termination"], result)
        print(mode, result["balances"])
        paths.append(run/"model")
    check(snapshot(src) == before, src)
    log = [json.loads(s) for s in (run/"linear.jsonl").read_text().splitlines()]
    rows = [row for row in log if row["cuda"] and row["pointer_match"] and row["stream_interval_ms"] > 0]
    check(any(row["model"] == "FLOW" for row in rows), "GWF CUDA")
    check({row["step"] for row in rows if row["model"] == "TRACER" and row["solver"] == "bicgstab"}
          == set(range(1,13)), "GWT CUDA BiCGSTAB")
    for file in ("flow.hds","tracer.ucn"):
        a, b = [field(path/file) for path in paths]
        if file == "tracer.ucn":
            check(b.max() > .5 and b.min() < .01, "GWT")
        np.testing.assert_allclose(a,b,rtol=0,atol=1e-6)
        print(file, a.size, "max |CPU-GPU|", np.abs(a-b).max())
    for file in ("flow.csv","tracer.csv"):
        a, b = [list(csv.DictReader((path/file).read_text("ascii").splitlines())) for path in paths]
        for data in (a,b):
            check([float(r["time"]) for r in data] == list(range(1,13)), file)
        for col in ("TOTAL_IN","TOTAL_OUT"):
            err = max(abs(float(x[col])-float(y[col])) for x,y in zip(a,b,strict=True))
            check(err < 1e-5, file)
            print(file, col, err)
    print("GWF + GWT CUDA 12/12 OK")


if __name__ == "__main__":
    main()
