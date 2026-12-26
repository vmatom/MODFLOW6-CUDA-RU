import json, runpy, sys, time
from pathlib import Path
engine=Path(__file__).with_name('engine.py')
mode=json.loads(Path('profile.json').read_text())['engine']
sys.argv=[str(engine),mode]
start=time.time()
log=Path('linear.jsonl')
offset=log.stat().st_size if log.exists() else 0
runpy.run_path(str(engine),run_name='__main__')
if 'Normal termination of simulation' not in Path('mfsim.lst').read_text(errors='replace'):
    raise RuntimeError('Abnormal MODFLOW termination')
with log.open('rb') as stream:
    stream.seek(offset)
    rows=[json.loads(line) for line in stream]
gpu=[r for r in rows if ('opencl' if mode=='opencl' else 'torch.cuda') in r['types']]
if not gpu:raise RuntimeError('No GPU solves')
info=dict(seconds=time.time()-start,device=gpu[0]['types'][-1],solves=len(gpu),
          max_residual=max(r['residual_inf'] for r in rows),assembly=json.loads(Path('assembly.json').read_text()) if mode=='torch-disv' else ('MF6 CPU' if mode=='opencl' else 'MF6 DIS6'))
if mode=='opencl':info['backend']='OpenCL'
if json.loads(Path('profile.json').read_text()).get('probe'):
    import re, math
    balances=[]
    for f in Path('.').rglob('*.lst'):
        for line in f.open(errors='ignore'):
            for token in re.findall(r'PERCENT DISCREPANCY\s*=\s*(\S+)',line,re.I):
                value=float(token.replace('D','E'))
                if not math.isfinite(value):raise ValueError('Non-finite budget')
                balances.append(abs(value))
    info.update(balance=max(balances,default=None),cells=max(r['rows'] for r in rows))
with open('forward_runs.jsonl','a') as out:print(json.dumps(info),file=out)
