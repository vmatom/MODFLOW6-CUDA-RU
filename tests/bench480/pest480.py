"""20 log parameters, variable recharge, 60 daily steps. Reproducible balanced prior."""
from make480 import *
import csv, subprocess, hashlib
from ies_case import prepare,find_exe, settings
from calibration import PY

N=24
NITER=2
SEED=61224
MODES=('cpu','gpu')

def read(f): return json.loads(f.read_text())
def make_pst(root):
    p=root/'source'
    design=read(root/'design.json')
    obsref=read(HERE/'reference.json')
    params=design['params']
    obs=[]
    ih=['pif ~']
    iq=['pif ~']
    prev=-1
    for day in DAYS:
        skip='l'+str(day-prev)
        prev=day
        row=skip
        for j,v in enumerate(obsref[str(day)]['heads'],1):
            key=f'h{day:02}_{j:02}'
            obs.append(f'{key} {v:.16g} {100 if day!=60 else 0} heads')
            row+=f' ~,~ !{key}!'
        ih.append(row)
        iq.append(skip+' ~,~'*8+f' !q{day}!')
        obs.append(f'q{day} {obsref[str(day)]["drn"]:.16g} {0.04 if day!=60 else 0} drain')
    lines=['pcf','* control data','restart estimation',f'{len(params)} {len(obs)} 1 0 2','2 2 single point 1',
           '20.0 -3.0 0.3 0.01 -7','10.0 10.0 0.001','0.1',f'{NITER} 0.01 3 3 0.01 3','0 0 0',
           '* singular value decomposition','1','10000000 1.0E-06','1','* parameter groups',
           'pargp relative 0.01 0.0 switch 2.0 parabolic','* parameter data']
    lines.extend(f"{k} log factor {v['initial']} {v['lo']} {v['hi']} pargp 1.0 0.0 1" for k,v in params.items())
    lines+=['* observation groups','heads','drain','* observation data',*obs,'* model command line',
        'mf6.exe','* model input/output','flow.npf.tpl flow.npf','flow.drn.tpl flow.drn','head.ins heads.csv',
        'water.ins water.csv',f'++ies_num_reals({N})',f'++ies_subset_size({N})','++ies_lambda_mults(1.0)',
        '++ies_save_binary(False)','++ies_include_base(True)',f'++random_seed({SEED})']
    for name,rows in [('flow.pst',lines),('head.ins',ih),('water.ins',iq)]:
        (p/name).write_text('\n'.join(rows)+'\n')
    # Calibrate from OBS6 and the water budget. Keep full fields only in the controls.
    (p/'flow.oc').write_text('BEGIN OPTIONS\n BUDGETCSV FILEOUT water.csv\nEND OPTIONS\nBEGIN PERIOD 1\nEND PERIOD\n')
    cfg=dict(action='compare',source=str(p/'mfsim.nam'),pst=str(p/'flow.pst'),exe=find_exe(),
             persistent=False,settings=settings(N,NITER,SEED,N))
    save(root/'request.json',cfg)
    return cfg

def prior(path,pars):
    # Orthogonal contrasts with a zero-mean log prior. Does not use reference parameters.
    k=len(pars)
    phases=np.arange(1,k+1)*np.pi/(N-1)
    contrasts=np.cos((np.arange(N-1)[:,None]+.5)*phases)*.205
    contrasts=contrasts[np.random.default_rng(SEED).permutation(N-1)]
    dx=np.vstack([contrasts,np.zeros(k)])
    x=np.exp(dx)*[v['initial'] for v in pars.values()]
    assert np.linalg.matrix_rank(dx-dx.mean(axis=0))==k
    with path.open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(['real_name',*pars])
        for i,v in enumerate(x):
            w.writerow([str(i) if i<N-1 else 'base',*v])

def setup(root,folder,mode):
    cfg=read(root/'request.json')
    case=prepare(folder,cfg,mode)
    pst=folder/'pest/fit.pst'
    prior(folder/'pest/start.csv',case['params'])
    extra='++ies_initial_lambda(1.0)\n++lambda_scale_fac(1.0)\n++ies_par_en(start.csv)\n++ies_no_noise(True)\n'
    with pst.open('a') as f: f.write(extra)
    case['input_hash']=hashlib.sha256(case['input_hash'].encode()+extra.encode()+(folder/'pest/start.csv').read_bytes()).hexdigest()
    save(folder/'case.json',case)
    return case
