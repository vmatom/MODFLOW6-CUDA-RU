"""Compare two completed DISV_480k_5years runs. Requires Python 3 and NumPy."""
import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np

N = 60_000
ACTIVE = 475_056
RECORD = np.dtype([
    ("step", "<i4"), ("period", "<i4"), ("pertim", "<f8"), ("totim", "<f8"),
    ("text", "S16"), ("cols", "<i4"), ("rows", "<i4"), ("layer", "<i4"),
    ("head", "<f8", N)
])


def read_run(folder):
    listing = (folder / "mfsim.lst").read_text(errors="replace")
    if "Normal termination of simulation" not in listing:
        raise ValueError(f"{folder}: missing normal termination")
    flow = (folder / "flow.lst").read_text(errors="replace")
    values = re.findall(r"PERCENT DISCREPANCY\s*=\s*([+\-0-9.eE]+)", flow)
    budgets = np.asarray(values, dtype=float)
    if len(values) != 122 or not np.isfinite(budgets).all():
        raise ValueError(f"{folder}: expected 61 cumulative and 61 rate discrepancies")
    data = np.memmap(folder / "flow.hds", dtype=RECORD, mode="r").reshape(61, 8)
    if not (np.all(data["step"] == 1)
            and np.all(data["period"] == np.arange(1, 62)[:, None])
            and np.all(data["totim"] == (1 + 30 * np.arange(61))[:, None])
            and np.all(data["layer"] == np.arange(1, 9))
            and np.all(data["cols"] * data["rows"] == N)
            and np.all(np.char.strip(data["text"]) == b"HEAD")):
        raise ValueError(f"{folder}: unexpected head record headers")
    changed = []
    for line in Path(__file__).with_name("SHA256SUMS.txt").read_text().splitlines():
        digest, filename = line.split()
        if filename.endswith(".zip"):
            continue
        path = folder / filename
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            changed.append(filename)
    return data["head"], dict(max_abs_printed_discrepancy_pct=float(np.abs(budgets).max()),
                              missing_or_changed_inputs=changed)


def compare(reference, candidate):
    left, summary_a = read_run(reference)
    right, summary_b = read_run(candidate)
    maximum, squared, count = 0., 0., 0
    for period, (a, b) in enumerate(zip(left, right), 1):
        active = np.abs(a) < 1e10
        if (not np.isfinite(a).all() or not np.isfinite(b).all()
                or active.sum() != ACTIVE or not np.array_equal(active, np.abs(b) < 1e10)
                or not np.array_equal(a[~active], b[~active])):
            raise ValueError(f"Period {period}: invalid heads or mismatched inactive cells")
        diff = a[active] - b[active]
        maximum = max(maximum, float(np.abs(diff).max()))
        squared += float(np.sum(diff * diff))
        count += diff.size
    return dict(reference=summary_a, candidate=summary_b, active_head_values=count,
                max_abs_head_difference_m=maximum, head_rmse_m=(squared / count) ** .5)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("reference", type=Path)
    cli.add_argument("candidate", type=Path)
    args = cli.parse_args()
    print(json.dumps(compare(args.reference, args.candidate), indent=2, allow_nan=False))
