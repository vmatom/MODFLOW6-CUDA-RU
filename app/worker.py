"""PEST model command and isolated GPU forward solve."""
from pathlib import Path
import time,json,sys,traceback,win32event,subprocess,os
from calibration import APP,PY,require

def solve(c):
    from gpu_control import acquire,service
    d=Path.cwd().parent
    Path('state.txt').write_text('queued')
    service(d)
    slot=acquire(d,c['slots'])
    try:
        if c.get('engine')=='batch':Path('batch_phase.txt').write_text('preparing')
        Path('state.txt').write_text('running')
        if c.get('engine')=='batch' and (d/'compact_listing.json').exists():
            from listing import apply_listing
            apply_listing(Path.cwd())
        for attempt in range(2):
            with open('cuda_worker.log','w') as log:
                proc=subprocess.Popen([PY,'-E','-s',APP/'pest_cuda.py'],stdout=log,stderr=subprocess.STDOUT)
                while proc.poll() is None:
                    try:proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:service(d)
            if not proc.returncode:break
            if attempt or proc.returncode!=0xC0000409:
                raise subprocess.CalledProcessError(proc.returncode,proc.args)
            with open('retry.log','a') as f:print(time.time(),proc.returncode,file=f)
    finally:
        win32event.ReleaseMutex(slot)
        Path('state.txt').write_text('idle')

def main():
    c=json.loads(Path('profile.json').read_text())
    if 'solve' in sys.argv:
        solve(c)
        return
    if Path('error.log').exists():
        Path('error.log').replace('previous_error.log')
    for f in c['outputs']:Path(f).unlink(missing_ok=True)
    runs=Path('forward_runs.jsonl')
    prev=runs.stat().st_size if runs.exists() else 0
    t=time.time()
    if c['script']:
        subprocess.run([os.environ['COMSPEC'],'/d','/c','gpu_pipeline.cmd'],check=True)
    else:solve(c)
    require(all(Path(f).stat().st_size for f in c['outputs']),'Нет выходных файлов для INS')
    require(runs.exists() and runs.stat().st_size>prev,'Нет нового расчёта CUDA')
    info=json.loads(runs.read_text().splitlines()[-1])
    require(info['solves']>0,'Нет расчётов CUDA')
    with open('history.jsonl','a') as log:print(json.dumps(dict(seconds=time.time()-t)),file=log)

try:main()
except Exception:
    Path('error.log').write_text(traceback.format_exc(),encoding='utf-8')
    raise
