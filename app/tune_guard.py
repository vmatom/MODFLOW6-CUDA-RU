"""Budget and child-process ownership for a single tuning session."""
import json, os, shutil, stat, subprocess, time
from pathlib import Path
import win32event, win32job, win32process, win32api
from calibration import PY, APP, require
from tune_metrics import MIB, competing

LIMIT=2048 # MiB per private workspace
RESERVE=2048


class Stop(Exception):pass


def usage(path):
    total=0
    for item in path.iterdir():
        try:
            s=item.lstat()
            if s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:continue
            total+=usage(item) if stat.S_ISDIR(s.st_mode) else s.st_size
        except FileNotFoundError:pass
    return total


def discard(path,root):
    # Python 3.11 on Windows does not recurse into junctions. Never follow a
    # changed root or a directory supplied in settings, even after cancellation.
    require(path.parent==root and path.resolve()==path and root.resolve()==root and
            path.name.startswith('probe_'),'Неожиданный путь очистки')
    for i in range(20):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            if not path.exists():return
        except PermissionError:pass
        except OSError:
            if i==19:raise
        time.sleep(.1)
    raise RuntimeError(f'Не удалось удалить временную папку {path}')


def single_session():
    mutex=win32event.CreateMutex(None,False,'Local\\PESTGPU_Autotune_v1')
    require(win32event.WaitForSingleObject(mutex,0) in (0,128),'Другой автотест уже выполняется')
    return mutex


def budget(folder,deadline,meter):
    if (folder/'cancel.request').exists():raise Stop('Отменено пользователем')
    if time.monotonic()>=deadline:raise Stop('Достигнут лимит времени')
    sample=meter.sample()
    if sample['free']<max(1536,meter.spec['ram']*.06) or sample['commit']<1536:
        raise Stop('Остановлено для сохранения запаса RAM')
    if sample['vfree']<max(512,meter.spec['vram']*.08):
        raise Stop('Остановлено для сохранения запаса VRAM')
    if shutil.disk_usage(folder).free<RESERVE*MIB:raise Stop('Мало места на диске')
    return sample


def execute(folder,work,d,deadline,meter,progress):
    """Attach a suspended child to our own private, non-inherited Windows job."""
    require(not competing(),'Обнаружен другой процесс PEST. Одновременные замеры отключены')
    budget(folder,deadline,meter)
    job=win32job.CreateJobObject(None,'PESTGPU_Tune_'+os.urandom(16).hex())
    typ=win32job.JobObjectExtendedLimitInformation
    info=win32job.QueryInformationJobObject(job,typ)
    info['BasicLimitInformation']['LimitFlags']|=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job,typ,info)
    cmd=subprocess.list2cmdline([PY,'-E','-s',APP/'tune_workload.py'])
    proc,thread,pid,_=win32process.CreateProcess(str(PY),cmd,None,None,False,subprocess.CREATE_NO_WINDOW|4,
                                              None,str(d),win32process.STARTUPINFO())
    samples=[]
    all_samples=[]
    started=time.monotonic()
    next_disk=started
    try:
        try:win32job.AssignProcessToJobObject(job,proc)
        except Exception:
            win32api.TerminateProcess(proc,2)
            raise
        win32process.ResumeThread(thread)
        thread.Close()
        while win32event.WaitForSingleObject(proc,125)==win32event.WAIT_TIMEOUT:
            sample=budget(folder,deadline,meter)
            all_samples.append(sample)
            if (d/'endpoint.json').exists():samples.append(sample)
            if time.monotonic()>=next_disk:
                if usage(work)>LIMIT*MIB:raise Stop('Достигнут лимит временных файлов 2 ГиБ')
                next_disk=time.monotonic()+.45
                done=sum(len(f.read_bytes().splitlines()) for f in d.glob('agent_*/history.jsonl'))
                progress(done,sample)
        rc=win32process.GetExitCodeProcess(proc)
    finally:
        job.Close()
        win32event.WaitForSingleObject(proc,5000)
        proc.Close()
    if rc:
        def tail(path):
            with path.open('rb') as f:
                f.seek(max(0,path.stat().st_size-1800))
                return f.read().decode('utf-8','replace')
        paths=[d/'trial.log',d/'batch.log',d/'manager/console.log',*d.glob('agent_*/error.log'),
               *d.glob('agent_*/cuda_worker.log')]
        parts=[tail(f) for f in paths if f.is_file() and f.stat().st_size][:5]
        print('\n'.join(parts),flush=True)
        raise RuntimeError((parts[0].strip()[-480:] if parts else f'Процесс завершился с кодом {rc}'))
    require(samples,'Нет телеметрии во время расчёта PEST')
    return dict(elapsed=time.monotonic()-started,
                cpu=sum(r['cpu'] for r in samples)/len(samples),
                gpu=sum(r['gpu'] for r in samples)/len(samples),
                vram=max(r['vram'] for r in all_samples),ram=max(r['ram'] for r in all_samples),
                samples=len(samples))
