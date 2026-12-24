"""Build a 60-day DRN variant from the project's DISV_480k_5years mesh, in a new test folder."""
from pathlib import Path
import os, sys, json, re, shutil
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
APP=ROOT/'app'

sys.path.insert(0,str(APP))
for k in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']:
    os.environ[k]='1'
import numpy as np
from calibration import require
from gpu_control import save
from forward_gui import launch
from ies_case import template
DAYS=[1,3,7,14,21,30,45,60]

def build(root, SRC):
    p=root/'source'
    p.mkdir()
    for f in ['mfsim.nam','flow.disv']:
        shutil.copyfile(SRC/f,p/f)
    (p/'flow.nam').write_text((SRC/'flow.nam').read_text().replace('END packages',
        '  DRN6  flow.drn  drn_0\n  OBS6  flow.obs  obs_0\nEND packages'))
    (p/'flow.ic').write_text((SRC/'flow.ic').read_text().replace('96.00000000','56.00000000'))
    chd=(SRC/'flow.chd').read_text().replace('1.00000000E+02','57.0').replace('9.20000000E+01','55.0')
    assert chd.count(' 57.0')==chd.count(' 55.0')==1600
    (p/'flow.chd').write_text(chd)
    (p/'irregular.tdis').write_text('BEGIN OPTIONS\n TIME_UNITS DAYS\nEND OPTIONS\nBEGIN DIMENSIONS\n NPER 60\nEND DIMENSIONS\nBEGIN PERIODDATA\n'+' 1 1 1.0\n'*60+'END PERIODDATA\n')
    rainfall(p,60)
    (p/'irregular.ims').write_text('BEGIN options\nEND options\n\nBEGIN nonlinear\n  OUTER_DVCLOSE  1.00000000E-04\n  OUTER_MAXIMUM  100\nEND nonlinear\n\nBEGIN linear\n  INNER_MAXIMUM  300\n  INNER_DVCLOSE  1.00000000E-10\n  inner_rclose  1.00000000E-08\n  LINEAR_ACCELERATION  cg\nEND linear\n\n')
    (p/'flow.oc').write_text('BEGIN OPTIONS\n BUDGETCSV FILEOUT water.csv\n HEAD FILEOUT flow.hds\nEND OPTIONS\nBEGIN PERIOD 1\n SAVE HEAD ALL\nEND PERIOD\n')
    convertible=' CONSTANT 1\n'+' CONSTANT 0\n'*7
    (p/'flow.sto').write_text('BEGIN OPTIONS\nEND OPTIONS\nBEGIN GRIDDATA\n ICONVERT LAYERED\n'+convertible+
        ' SS\n CONSTANT 3e-4\n SY\n CONSTANT 0.15\nEND GRIDDATA\nBEGIN PERIOD 1\n TRANSIENT\nEND PERIOD\n')
    pars={}
    for i,v in enumerate([1.14,.87,1.09,.84,1.16,.94,1.11,.89],1):
        pars[f'k{i:02}']=dict(initial=1.,truth=v,lo=.6,hi=1.65,scale=1.,offset=0.)
    for i,v in enumerate([2.62,3.42,2.81,3.54,2.51,3.24,2.67,3.36,3.15,2.73,3.48,2.58],1):
        pars[f'c{i:02}']=dict(initial=3.,truth=v,lo=1.8,hi=5.,scale=1.,offset=0.)
    def write_tpl(name,content):
        text='ptf ~\n'+content
        (p/(name+'.tpl')).write_text(text)
        (p/name).write_text(template(text,None,pars,{})[1])
    src=(SRC/'flow.npf').read_text()
    arrays=re.split(r'(?im)^\s*INTERNAL\s+FACTOR\s+1.0\s*$',src)
    assert len(arrays)==17
    npf='BEGIN OPTIONS\nEND OPTIONS\nBEGIN GRIDDATA\n ICELLTYPE LAYERED\n'+convertible+' K LAYERED\n'
    for i,a in enumerate(arrays[1:],1):
        if i==9: npf+=' K33 LAYERED\n'
        data=a.split('k33')[0].split('END griddata')[0].strip()
        assert np.fromstring(data,sep=' ').size==60000
        (p/f'field{i:02}.dat').write_text(data+'\n')
        scale=f'~       k{i:02}          ~' if i<=8 else '1.0'
        npf+=f' OPEN/CLOSE field{i:02}.dat FACTOR {scale}\n'
    write_tpl('flow.npf',npf+'END GRIDDATA\n')
    dis=(p/'flow.disv').read_text()
    cells=dis.split('BEGIN cell2d')[1].split('END cell2d')[0].strip().splitlines()
    x,y=np.array([row.split()[1:3] for row in cells],float).T
    array=dis.split('idomain  LAYERED')[1].split('END griddata')[0]
    active=np.fromstring(re.sub(r'INTERNAL\s+FACTOR\s+1','',array),sep=' ',dtype=int).reshape(8,60000)
    assert np.all(active==active[0])
    np.save(root/'active.npy',active[0].astype(bool))
    def near(X,Y,n=1):
        dist=(x-X)**2+(y-Y)**2
        dist[active[0]==0]=np.inf
        return np.argsort(dist)[:n]+1
    groups={}
    sites=[]
    drains=[]
    for Y in [900,2450,4050]:
        for X in [1000,2950,4650,6500]:
            group=f'c{len(groups)+1:02}'
            ids=near(X,Y,100)
            groups[group]=ids.tolist()
            drains.extend(f' 1 {i} 53.5 ~       {group}          ~\n' for i in ids)
            sites.extend([(1,int(ids[0])),(1,int(near(X+155,Y)[0]))])
    assert len(set(sum(groups.values(),[])))==1200
    for X in [45,7455]:
        for Y in [500,1750,3050,4450]:
            sites.extend((l,int(near(X,Y)[0])) for l in range(1,9))
    assert len(set(sites))==88
    write_tpl('flow.drn','BEGIN OPTIONS\nEND OPTIONS\nBEGIN DIMENSIONS\n MAXBOUND 1200\nEND DIMENSIONS\nBEGIN PERIOD 1\n'+''.join(drains)+'END PERIOD\n')
    (p/'flow.obs').write_text('BEGIN OPTIONS\n DIGITS 15\nEND OPTIONS\nBEGIN CONTINUOUS FILEOUT heads.csv\n'+
        ''.join(f' s{j:02} HEAD {l} {cell}\n' for j,(l,cell) in enumerate(sites,1))+'END CONTINUOUS\n')
    save(root/'design.json',dict(params=pars,days=DAYS,sites=sites,groups=groups,active=int(active.sum())))
    truth=root/'truth'
    shutil.copytree(p,truth,ignore=shutil.ignore_patterns('*.tpl'))
    for f in ('flow.npf','flow.drn'):
        (truth/f).write_text(template((p/(f+'.tpl')).read_text(),None,pars,
                              {k:v['truth'] for k,v in pars.items()})[1])
    print('Model ready, active cells',active.sum(),flush=True)


def rainfall(p,n):
    rng=np.random.default_rng(61224)
    q=(.0001+.0008*rng.random(n)**2)*(1+.65*np.sin(2*np.pi*np.arange(n)/365.25))
    (p/'flow.rcha').write_text('BEGIN OPTIONS\n READASARRAYS\nEND OPTIONS\n'+''.join(
        f'BEGIN PERIOD {i}\n RECHARGE\n CONSTANT {r:.12f}\nEND PERIOD\n' for i,r in enumerate(q,1)))
