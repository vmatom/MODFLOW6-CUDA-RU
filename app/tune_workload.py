"""Disposable, deterministic MODFLOW 6 workloads for PEST_HP."""
import json, sys
from pathlib import Path
from calibration import Control, prepare, run, require


def synthetic(base, side, count):
    """One confined aquifer, distributed wells, two fixed heads, one steady step."""
    base.mkdir()
    def put(name, text):
        (base/name).write_text(text.strip()+'\n', encoding='ascii')
    put('mfsim.nam', '''BEGIN OPTIONS
END OPTIONS
BEGIN TIMING
  TDIS6 run.tdis
END TIMING
BEGIN MODELS
  GWF6 flow.nam flow
END MODELS
BEGIN EXCHANGES
END EXCHANGES
BEGIN SOLUTIONGROUP 1
  IMS6 run.ims flow
END SOLUTIONGROUP''')
    put('run.tdis', '''BEGIN OPTIONS
  TIME_UNITS DAYS
END OPTIONS
BEGIN DIMENSIONS
  NPER 1
END DIMENSIONS
BEGIN PERIODDATA
  1 1 1
END PERIODDATA''')
    put('run.ims', '''BEGIN OPTIONS
  COMPLEXITY SIMPLE
END OPTIONS
BEGIN NONLINEAR
  OUTER_DVCLOSE 1e-6
  OUTER_MAXIMUM 50
END NONLINEAR
BEGIN LINEAR
  INNER_DVCLOSE 1e-7
  INNER_MAXIMUM 300
  LINEAR_ACCELERATION CG
END LINEAR''')
    put('flow.nam', '''BEGIN OPTIONS
END OPTIONS
BEGIN PACKAGES
  DIS6 flow.dis
  IC6 flow.ic
  NPF6 flow.npf
  CHD6 flow.chd
  WEL6 flow.wel
  OBS6 flow.obs
  OC6 flow.oc
END PACKAGES''')
    put('flow.dis', f'''BEGIN OPTIONS
  NOGRB
END OPTIONS
BEGIN DIMENSIONS
  NLAY 1
  NROW {side}
  NCOL {side}
END DIMENSIONS
BEGIN GRIDDATA
  DELR
    CONSTANT 10
  DELC
    CONSTANT 10
  TOP
    CONSTANT 50
  BOTM
    CONSTANT 0
END GRIDDATA''')
    put('flow.ic','BEGIN GRIDDATA\n  STRT\n    CONSTANT 60\nEND GRIDDATA')
    put('flow.npf','BEGIN GRIDDATA\n  ICELLTYPE\n    CONSTANT 0\n  K\n    CONSTANT 2\nEND GRIDDATA')
    put('flow.chd', f'''BEGIN DIMENSIONS
  MAXBOUND 2
END DIMENSIONS
BEGIN PERIOD 1
  1 1 1 61
  1 {side} {side} 59
END PERIOD''')
    put('flow.oc','BEGIN OPTIONS\nEND OPTIONS\nBEGIN PERIOD 1\n PRINT BUDGET ALL\nEND PERIOD')
    ids=range(1,count+1)
    cells=[f'1 {side*i//(count+1)} {side//4+(i*7)%(side//2)}' for i in ids]
    wells='\n'.join(f'  {p} ~w{i:<14}~' for i,p in enumerate(cells,1))
    put('wells.tpl', f'''ptf ~
BEGIN DIMENSIONS
  MAXBOUND {count}
END DIMENSIONS
BEGIN PERIOD 1
{wells}
END PERIOD''')
    obs='\n'.join(f'  h{i} HEAD {p}' for i,p in enumerate(cells,1))
    put('flow.obs', f'''BEGIN OPTIONS
  DIGITS 14
END OPTIONS
BEGIN CONTINUOUS FILEOUT heads.csv
{obs}
END CONTINUOUS''')
    put('heads.ins','pif ~\nl2 '+' '.join(f'~,~ !h{i}!' for i in ids))
    pars='\n'.join(f'w{i} none relative {i+5} 1 50 wells 1 0 1' for i in ids)
    data='\n'.join(f'h{i} 60 1 heads' for i in ids)
    put('system.pst',f'''pcf
* control data
restart estimation
{count} {count} 1 0 1
1 1 double point 1 0 0
0.1 2.0 0.3 0.03 1
3.0 3.0 0.001
0.1
1 0.005 2 2 0.005 2
1 1 1
* parameter groups
wells relative 0.01 0.0 always_2 2.0 parabolic
* parameter data
{pars}
* observation groups
heads
* observation data
{data}
* model command line
mf6.exe
* model input/output
wells.tpl flow.wel
heads.ins heads.csv''')
    pst=base/'system.pst'
    return dict(model=str(base/'mfsim.nam'),pst=str(pst),trusted=False,compact_listing=False,
                params=[[r[0],True,*r[3:6]] for r in Control(pst).params])


def subset(c, count):
    rows=c['params']
    active=[i for i,r in enumerate(rows) if r[1]]
    require(active,'Нет активных параметров')
    n=min(len(active),count)
    keep={active[i*(len(active)-1)//max(1,n-1)] for i in range(n)}
    return dict(c, params=[[r[0],i in keep,*r[2:]] for i,r in enumerate(rows)],
                iterations=1,trials=0,check=False)


def reduced(ctl, text, c):
    # Preserve scales, bounds, template/instruction files and observation data.
    # A derivative-only probe needs neither regularisation nor prior equations.
    s=text.splitlines()
    def section(name):
        start=ctl.sections['* '+name]+1
        return s[start:min((i for i in ctl.sections.values() if i>=start),default=len(s))]
    ng=int(s[3].split()[2])
    nobs=int(s[3].split()[1])
    groups=[]
    for row in section('parameter groups'):
        a=row.split()
        require(len(a)>=7,'Неподдерживаемая группа параметров')
        a[4]='always_2'
        groups.append(' '.join(a))
    observations=section('observation data')
    used={l.split()[3].lower() for l in observations}
    obs_groups=[l.split()[0] for l in section('observation groups') if l.split()[0].lower() in used]
    require(len(groups)==ng and len(observations)==nobs,'Для теста нужны встроенные группы и наблюдения PST')
    header=['pcf','* control data','restart estimation',f'{len(ctl.params)} {nobs} {ng} 0 {len(obs_groups)}',
            ' '.join(s[4].split()[:4])+' 1 0 0','0.1 2.0 0.3 0.03 1',
            '3.0 3.0 0.001','0.1','-1 0.005 2 2 0.005 2','1 1 1']
    return '\n'.join([*header,'* parameter groups',*groups,'* parameter data',*section('parameter data'),
                      '* observation groups',*obs_groups,'* observation data',*observations,
                      '* model command line','gpu_start.cmd','* model input/output',
                      *(f'{a} {b}' for a,b in ctl.pairs)])+'\n'


if __name__=='__main__':
    sys.stdout=sys.stderr=open('trial.log','w',encoding='utf-8',buffering=1)
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    d=Path.cwd()
    c=json.loads((d/'settings.json').read_text())
    prepare(c,d,probe=reduced)
    run(c,d,probe=True)
