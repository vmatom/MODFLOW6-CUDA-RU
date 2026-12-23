"""Live CUDA concurrency limits and local PEST_HP agent expansion."""
import json,os,time,shutil,subprocess,sys,tempfile,hashlib
from pathlib import Path
import win32event as event
import win32api

APP=Path(__file__).resolve().parent
ROOT=APP.parent

def save(path,data):
    tmp=path.with_suffix(f'.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(data))
    for _ in range(30):
        try:
            tmp.replace(path)
            return
        except PermissionError:time.sleep(.03)
    tmp.replace(path)

def control(d,default):
    try:return json.loads((d/'gpu_limit.json').read_text())
    except (OSError,ValueError):return default

def token(d):
    return hashlib.sha256(str(d.resolve()).lower().encode()).hexdigest()[:20]

def acquire(d,default):
    # Existing agents can still hold the original mutexes during migration.
    prefix='MF6_CUDA_5y' if (d/'legacy_slots').exists() else 'PESTGPU_'+token(d)
    gate=event.CreateMutex(None,False,prefix+'_gate')
    slots=[]
    initial={'agents':default,'slots':default}
    while True:
        event.WaitForSingleObject(gate,event.INFINITE)
        free=[]
        try:
            cfg=control(d,initial)
            initial=cfg
            limit=cfg['slots']
            if limit:
                # Keep tracking all previously available slots while a decrease drains.
                while len(slots)<cfg['agents']:
                    slots.append(event.CreateMutex(None,False,f'{prefix}_{len(slots)}'))
                for slot in slots:
                    if event.WaitForSingleObject(slot,0) in (0,128):
                        free.append(slot)
                if free and len(slots)-len(free)<limit:
                    return free.pop(0)
            elif (d/'stop.request').exists():
                raise SystemExit(1)
        finally:
            for slot in free:event.ReleaseMutex(slot)
            event.ReleaseMutex(gate)
        service(d)
        time.sleep(.35)

def attach(d):
    endpoint=json.loads((d/'endpoint.json').read_text())
    if any((d/f).exists() for f in ('failure.txt','result.json')):
        raise RuntimeError('Расчёт уже завершён')
    manager=win32api.OpenProcess(0x100000,False,endpoint['manager'])
    if event.WaitForSingleObject(manager,0)!=event.WAIT_TIMEOUT:
        raise RuntimeError('Диспетчер остановлен')
    return endpoint

def expand(d,endpoint,n):
    dest=d/f'agent_{n:02}'
    if dest.exists():raise RuntimeError(f'Папка {dest.name} уже существует')
    tmp=Path(tempfile.mkdtemp(dir=d,prefix='.new_agent_'))
    def ignore(path,names):
        if Path(path)!=d/'manager':return []
        return [name for name in names if (name.lower().startswith('pest####') or name.lower() in {'fit.rmr','fit.rme','fit.par','fit.rec','fit.ofr','fit.rst','fit.per','fit.sen','fit.prf','fit.rei','fit.jco','fit.svd'}) or name.lower()=='console.log']
    try:
        shutil.copytree(d/'manager',tmp,dirs_exist_ok=True,ignore=ignore)
        tmp.rename(dest)
    finally:
        if tmp.exists():shutil.rmtree(tmp)
    env=dict(os.environ,PESTGPU_PY=str(Path(sys.executable).with_name('python.exe')),PESTGPU_APP=str(APP),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
    env.pop('MF6_PEST_CHANNEL',None)
    with (dest/'console.log').open('wb') as log:
        p=subprocess.Popen([ROOT/'bin/agent_hp.exe','fit','/h',f"127.0.0.1:{endpoint['port']}"],cwd=dest,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(120):
        if p.poll() is not None:raise RuntimeError(f'{dest.name}: проверьте console.log')
        if dest.name in (d/'manager/fit.rmr').read_text(errors='ignore'):return
        time.sleep(.25)
    raise RuntimeError(f'Нет подтверждения подключения {dest.name}. Проверьте fit.rmr.')

def set_paused(d,pause):
    attach(d)
    if any((d/name).exists() for name in ('expand.json','expanding.json','stop.request')):
        raise RuntimeError('Идёт подключение агентов или остановка')
    path=d/'gpu_limit.json'
    if path.exists():
        cfg=json.loads(path.read_text())
    else:
        settings=json.loads((d/'settings.json').read_text())
        cfg=dict(agents=settings['agents'],slots=settings['slots'])
    if pause and cfg['slots']:
        cfg.update(resume_slots=cfg['slots'],slots=0,pause_requested=time.time())
    elif not pause and cfg['slots']==0:
        elapsed=pause_seconds(d,cfg)
        cfg.update(slots=cfg.pop('resume_slots'),paused_seconds=elapsed)
        cfg.pop('pause_requested',None)
    else:
        return
    save(path,cfg)

def pause_seconds(d,cfg=None):
    """Only charge idle time once the in-flight model runs have drained."""
    if cfg is None:cfg=control(d,{})
    total=cfg.get('paused_seconds',0.)
    if cfg.get('pause_requested') and cfg.get('slots')==0:
        start=cfg['pause_requested']
        for state in d.glob('agent_*/state.txt'):
            try:
                if state.read_text().strip()=='running':return total
                start=max(start,state.stat().st_mtime)
            except OSError:return total
        total+=max(0.,time.time()-start)
    return total

def request(d,target):
    if type(target) is not int or target<1:raise ValueError('Укажите целое число процессов от 1')
    if (d/'expand.json').exists() or (d/'expanding.json').exists():
        raise RuntimeError('Дождитесь подключения агентов')
    (d/'limit_error.txt').unlink(missing_ok=True)
    cfg=control(d,json.loads((d/'settings.json').read_text()))
    if not cfg['slots']:raise RuntimeError('Сначала возобновите расчёт')
    if target<=cfg['agents']:
        save(d/'gpu_limit.json',dict(agents=cfg['agents'],slots=target,paused_seconds=cfg.get('paused_seconds',0)))
    else:
        save(d/'expand.json',target)

def service(d):
    # Called by a worker already inside the launcher's kill-on-close Windows job.
    pending=d/'expand.json'
    if not pending.exists():return
    claim=d/'expanding.json'
    try:pending.rename(claim)
    except OSError:return
    try:
        subprocess.Popen([Path(sys.executable).with_name('python.exe'),'-E','-s',APP/'gpu_control.py'],cwd=d,
                         stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as exc:
        claim.unlink(missing_ok=True)
        (d/'limit_error.txt').write_text(str(exc),encoding='utf-8')

def change(d):
    claim=d/'expanding.json'
    try:
        target=json.loads(claim.read_text())
        if type(target) is not int or target<1:raise ValueError(target)
        endpoint=attach(d)
        cfg=control(d,json.loads((d/'settings.json').read_text()))
        for i in range(cfg['agents']+1,target+1):
            expand(d,endpoint,i)
            save(d/'gpu_limit.json',dict(agents=i,slots=i,paused_seconds=cfg.get('paused_seconds',0)))
    except Exception as exc:
        (d/'limit_error.txt').write_text(str(exc),encoding='utf-8')
    finally:claim.unlink(missing_ok=True)

if __name__=='__main__':change(Path.cwd())
