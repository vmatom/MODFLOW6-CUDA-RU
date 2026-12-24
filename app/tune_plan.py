"""Reproducible workloads, resource estimates and measured candidate selection."""
import sys, importlib.util
import hashlib, json, re, math, shutil, statistics
from pathlib import Path
from calibration import APP, BIN, ROOT, Control, inputs, grid_engine, package_paths, relative, require
from tune_guard import LIMIT, RESERVE, MIB

HOME=ROOT/'tuning'


def digest(files,check):
    h=hashlib.sha256()
    for path in sorted(files):
        h.update(str(path).lower().encode()+b'\0')
        size=path.stat().st_size
        h.update(str(size).encode()+b'\0')
        with path.open('rb') as stream:
            while block:=stream.read(4*MIB):
                check()
                h.update(block)
    return h.hexdigest()


def model_info(c,folder,check):
    model=Path(c['model']).resolve()
    ctl=Control(c['pst'])
    require(not ctl.script or c['trusted'],'Подтвердите доверие к локальному BAT/CMD в основном окне')
    require(not folder.is_relative_to(model.parent) and not folder.is_relative_to(ctl.file.parent),
            'Папка автотеста должна быть вне исходной модели и PST')
    ctl.render(dict(c,iterations=1,trials=0,slots=1,agents=1))
    files,script=inputs(c,folder,ctl,model)
    paths={model.parent/f for f in files}|{ctl.file}|{ctl.file.parent/a for a,_ in ctl.pairs}
    for l in ctl.lines[ctl.sections['* observation groups']+1:]:
        if l.startswith('*'):break
        if len(l.split())>1:paths.add(ctl.file.parent/relative(l.split()[1]))
    nodes=0
    for key,name in package_paths(model,'MODELS'):
        if key!='GWF6':continue
        for kind,grid in package_paths(model.parent/name,'PACKAGES'):
            if kind not in ('DIS6','DISV6'):continue
            with (model.parent/grid).open('rb') as file:
                text=file.read(262144).decode('utf-8','replace')
            dims={k.upper():int(v) for k,v in re.findall(r'(?im)^\s*(NLAY|NROW|NCOL|NCPL)\s+(\d+)',text)}
            layers=dims.get('NLAY',0)
            nodes+=layers*(dims.get('NCPL',0) if kind=='DISV6' else dims.get('NROW',0)*dims.get('NCOL',0))
    require(nodes>0,'Не удалось определить размер сетки для безопасной оценки памяти')
    size=sum(f.stat().st_size for f in paths)
    require(size<=(LIMIT//4)*MIB,'Набор входных файлов превышает лимит для временных копий (512 МиБ)')
    return dict(source=digest(paths,check),script=hashlib.sha256(script or b'').hexdigest(),
                size=size,cells=nodes,batch=grid_engine(model)=='torch-graph',config=c)


def identify(req,folder,spec,check):
    modules={'calibration','worker','engine','pest_cuda','batch_server','batch_solver','batch_client',
             'cuda_profile','cuda_nvrtc','batch_matrix','graph_solver','gpu_control','gpu_assembly','listing','multigrid','torch_solver',
             'polygon_reader','extract','autotune','tune_check','tune_workload','tune_plan','tune_guard','tune_metrics'}
    engine=digest({*(APP/(m+'.py') for m in modules),*(APP.parent/'app').glob('build/windows/*.dll'),*BIN.glob('*hp.exe'),
                   BIN/'pestchek.exe',Path(sys.base_prefix)/'python311.dll',
                   Path(importlib.util.find_spec('torch').origin).with_name('version.py')},check)
    data=dict(hardware=spec,engine=engine,mode=req['mode'],count=req['count'])
    if req['mode']=='system':
        large=spec['ram']>=16000 and spec['vram']>=6000 and spec['threads']>=8
        data.update(sides=[64,192] if large else [56,96],batch=True,size=0)
        data['cells']=max(data['sides'])**2
    else:
        data.update(model_info(req['model'],folder,check))
        data['count']=min(data['count'],sum(r[1] for r in req['model']['params']))
    key=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    data.pop('config',None)
    return key,data


def schedule(meta,free,folder):
    hw=meta['hardware']
    n=meta['count']
    cells=meta['cells']
    disk=min(LIMIT,shutil.disk_usage(folder).free//MIB-RESERVE)
    copies=max(0,int(disk*.65//(max(4,meta['size']/MIB)+16+cells*24/MIB))-1)
    ram=min(free['free']-max(2048,hw['ram']*.12),free['commit']-2048)
    vram=free['vfree']-max(900,hw['vram']*.15)
    batch=meta['batch']
    agent_ram=240+cells*1400/MIB if batch else 1150+cells*1800/MIB
    max_agents=min(n,hw['threads']*2,48,copies,int((ram-800)//agent_ram))
    per_gpu=(100 if batch else 1050)+cells*1400/MIB
    capacity=min(max_agents,int((vram-(600 if batch else 0))//per_gpu))
    require(max_agents>=1 and capacity>=1,
            f'Недостаточно свободных ресурсов с резервом. RAM {free["free"]} МиБ, VRAM {free["vfree"]} МиБ, диск теста {disk:.0f} МиБ')
    available=min(10,capacity,hw['threads'])
    plans=[]
    def add(a,lanes,width):
        a=min(max_agents,a)
        lanes=min(available,a,lanes)
        width=min(width,min(a,capacity)//lanes) if batch else 1
        cfg=dict(agents=a,slots=a if batch else lanes,batch=batch,batch_lanes=lanes if batch else 1,
                 batch_size=width,batch_wait=.15,async_batches=batch and lanes>1)
        if cfg not in plans:plans.append(cfg)
    # First establish the serial solver as the numerical control.
    add(min(2,max_agents),1,1)
    half=max(1,max_agents//2)
    if batch:
        add(max_agents,min(2,available),3)
        add(half,min(2,available),3)
        add(max_agents,1,min(8,max_agents))
        add(max_agents,min(available,max(2,max_agents//3)),2)
        add(max_agents,min(available,max(2,max_agents//2)),1)
        if max_agents>12:add(max_agents, min(10,available),3)
        if max_agents<=2:add(1,1,1)
    else:
        add(1,1,1)
        for k in sorted({2,min(3,available),available}):
            add(k,k,1)
            add(min(k*2,max_agents),k,1)
    return plans


def summarize(results):
    by={}
    failed=set()
    for row in results:
        k=row['id']
        if row.get('error'):failed.add(k)
        else:by.setdefault(k,[]).append(row)
    rows=[]
    for k,group in by.items():
        if k in failed:continue
        times=[r['seconds'] for r in group]
        mean=statistics.mean(times)
        rows.append(dict(id=k,config=group[0]['config'],repeats=len(group),seconds=mean,
                         spread=statistics.pstdev(times),rate=group[0]['calls']/mean,
                         ram=max(r['ram'] for r in group),vram=max(r['vram'] for r in group)))
    return sorted(rows,key=lambda r:r['seconds'])


def choose(results):
    ranked=[r for r in summarize(results) if r['repeats']>=2]
    if not ranked:return None
    best=ranked[0]
    # Practical noise band (not an assertion of statistical significance).
    def near(r):
        band=max(.03*best['seconds'],math.hypot(best['spread'],r['spread']))
        return r['seconds']-best['seconds']<=min(.07*best['seconds'],band)
    return min(filter(near,ranked),key=lambda r:(round(r['vram']/128),round(r['ram']/256),
                  r['config']['agents'],r['config']['slots'],r['seconds']))
