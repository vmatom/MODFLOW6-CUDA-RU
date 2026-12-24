"""One serial worker per IES process. Reuse the CUDA context, never a hydraulic state."""
import gc
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import traceback

from calibration import APP, BIN, PY, require
from forward import verify
from gpu_control import save
from ies_case import extract_drn


def solve(folder, mode, persistent):
    if mode == 'gpu' and persistent:
        import _ctypes
        import forward_cuda
        # forward_cuda creates fresh matrix assemblers, graph buffers and callbacks.
        lib = forward_cuda.main()
        handle = lib._handle
        del lib
        gc.collect()
        _ctypes.FreeLibrary(handle)
    else:
        cmd = [BIN / 'mf6.exe'] if mode == 'cpu' else [PY, '-E', '-s', APP / 'forward_cuda.py']
        with (folder / 'console.log').open('wb') as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)


def evaluate(folder, case, manifest, persistent):
    started = time.perf_counter()
    work, pest = folder / 'model', folder / 'pest'
    for name in manifest['outputs']:
        (work / name).unlink(missing_ok=True)
    for name in ('cuda.json', 'linear.jsonl', 'step.json'):
        (folder / name).unlink(missing_ok=True)
    for i, name in enumerate(case['inputs']):
        source = pest / f'in{i}.dat'
        require(source.is_file() and source.stat().st_size, 'PEST++ не создал ' + str(source))
        shutil.copyfile(source, work / name)
    for i in range(len(case['outputs'])):
        (pest / f'out{i}.dat').unlink(missing_ok=True)
    info = dict(mode=case['mode'])
    solve(folder, case['mode'], persistent)
    verify(folder, manifest, info)
    for i, name in enumerate(case['outputs']):
        target = pest / f'out{i}.dat'
        if case['drn']:
            extract_drn(work, target, case['drn'])
        else:
            require((work / name).stat().st_size, 'Пустой файл MF6 — ' + name)
            shutil.copyfile(work / name, target)
    balances = [v['max_abs_pct'] for v in info['balances'].values() if v['max_abs_pct'] is not None]
    record = dict(seconds=time.perf_counter()-started, max_balance_pct=max(balances, default=None),
                  warnings=info['warnings'])
    if 'cuda' in info:
        c = info['cuda']
        wet = (c.get('assembly') or {}).get('unconfined') or {}
        record.update(device=c['device'], steps=c['steps'], wet_assembly_calls=wet.get('calls', 0),
                      cuda_solves=sum(v['solves'] for v in c['systems'].values()),
                      max_residual=max(v['max_residual'] for v in c['systems'].values()))
    return record


def serve(folder):
    os.chdir(folder / 'model')
    manifest = json.loads((folder / 'manifest.json').read_text())
    case = json.loads((folder / 'case.json').read_text())
    cfg = json.loads((folder.parent / 'request.json').read_text())
    request = folder / 'solve.request'
    count = 0
    while not (folder / 'finish.request').exists():
        if not request.exists():
            time.sleep(.01)
            continue
        token = request.read_text()
        require(re.fullmatch('[0-9a-f]{32}', token), 'Неверная метка реализации')
        request.unlink()
        count += 1
        save(folder / 'progress.json', dict(current=count, completed=count-1))
        record = evaluate(folder, case, manifest, cfg['persistent'])
        with (folder / 'evaluations.jsonl').open('a') as stream:
            print(json.dumps(dict(index=count, **record), allow_nan=False), file=stream)
        save(folder / 'progress.json', dict(current=count, completed=count, last=record))
        (folder / (token + '.done')).touch()


if __name__ == '__main__':
    here = Path.cwd()
    try:
        serve(here)
    except Exception:
        (here / 'failed.txt').write_text(traceback.format_exc(), encoding='utf-8')
        raise
