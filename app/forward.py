"""Direct, non-PEST MODFLOW 6 controller. Its working directory is a fresh run."""
import csv
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import traceback

from calibration import APP, BIN, PY, require
from forward_inputs import stage
from gpu_control import save
from tune_metrics import Meter, memory, times, MIB


class Interrupted(Exception):pass


def own_process_tree():
    # This controller runs in its own interpreter. Only descendants inherit the job.
    import win32api, win32job
    job=win32job.CreateJobObject(None,'PESTGPU_Forward_'+os.urandom(12).hex())
    typ=win32job.JobObjectExtendedLimitInformation
    info=win32job.QueryInformationJobObject(job,typ)
    info['BasicLimitInformation']['LimitFlags']|=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job,typ,info)
    win32job.AssignProcessToJobObject(job,win32api.GetCurrentProcess())
    job.Detach()


def tail(path,limit=8192):
    try:
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-limit))
            return f.read().decode('utf-8','replace')
    except OSError:return ''


def brief_error(d):
    listing=tail(d/'model/mfsim.lst')
    console=tail(d/'console.log')
    for text in (listing,console):
        if 'ERROR REPORT:' in text:return text.split('ERROR REPORT:',1)[1].strip()[:550]
    return (console.strip()[-500:] or listing.strip()[-500:] or 'См. console.log')


class Samples:
    def __init__(self,d,opencl=False):
        self.d=d
        self.meter=None
        self.hw=dict(threads=os.cpu_count(),ram=memory()[0])
        try:
            if opencl:
                from opencl_meter import AMDMeter
                self.meter=AMDMeter()
            else:
                self.meter=Meter()
            self.hw=self.meter.spec.copy()
        except Exception as exc:self.hw['monitor_note']=str(exc)
        self.previous=times()
        self.values=[]
        self.started=time.monotonic()

    def add(self):
        s=None
        if self.meter:
            try:s=self.meter.sample()
            except Exception as exc:
                self.meter=None
                self.hw['monitor_note']=str(exc)
        i,t=times()
        idle,total=self.previous
        self.previous=i,t
        if s is None:
            ram,free,_=memory()
            s=dict(cpu=max(0,min(100,100*(1-(i-idle)/max(1,t-total)))),ram=ram-free,gpu=None,vram=None)
        sample={k:s[k] for k in ('cpu','gpu','ram','vram')}
        sample['seconds']=time.monotonic()-self.started
        self.values.append(sample)
        with (self.d/'resources.csv').open('a',newline='') as f:
            w=csv.writer(f)
            if len(self.values)==1:w.writerow(['elapsed_s','system_cpu_pct','gpu_pct','system_ram_mib','vram_mib'])
            w.writerow([sample[k] for k in ('seconds','cpu','gpu','ram','vram')])
        return sample

    def summary(self):
        def mean(k):
            rows=[(r[k],r['seconds']-l['seconds']) for l,r in zip(self.values,self.values[1:]) if r[k] is not None]
            if rows:return sum(v*t for v,t in rows)/sum(t for v,t in rows)
        def peak(k):return max((v[k] for v in self.values if v[k] is not None),default=None)
        return dict(cpu=mean('cpu'),gpu=mean('gpu'),ram=peak('ram'),vram=peak('vram'),samples=len(self.values))


def balance(work,m):
    path=work/m['listing']
    require(path.is_file() and path.stat().st_size,'Нет листинга '+str(path.name))
    values=[]
    if m['budgetcsv']:
        path=work/m['budgetcsv']
        require(path.is_file(),'Нет запрошенного CSV баланса '+str(path.name))
        with path.open(encoding='utf-8-sig') as f:
            for row in csv.DictReader(f):
                value=row.get('PERCENT_DIFFERENCE')
                require(value is not None,'Не распознан CSV баланса '+str(path.name))
                values.append(float(value.replace('D','E')))
    else:
        with path.open(errors='replace') as f:
            for line in f:
                for v in re.findall(r'PERCENT DISCREPANCY\s*=\s*([^\s]+)',line,re.I):
                    values.append(float(v.replace('D','E')))
    require(all(map(math.isfinite,values)),'Некорректный баланс '+m['name'])
    return dict(kind=m['kind'],source=str(path.relative_to(work)),values=len(values),
                max_abs_pct=max(map(abs,values),default=None),last_pct=values[-1] if values else None)


def cuda_check(d,models,key='cuda'):
    report=d/(key+'.json')
    require(report.is_file() and (d/'linear.jsonl').is_file(),'Нет отчёта GPU')
    summary=json.loads(report.read_text())
    stats={m['name']:dict(kind=m['kind'],solves=0,skipped=0,methods={},max_residual=0.) for m in models}
    with (d/'linear.jsonl').open() as f:
        for line in f:
            r=json.loads(line)
            name=r['model']
            s=stats[name]
            require(r['pointer_match'] and r['bmi']==name+'/X' and s['kind']==r['kind'] and
                    0<=r['residual_inf']<=1e-5,'Не подтверждена система IMS '+name)
            s['max_residual']=max(s['max_residual'],r['residual_inf'])
            if not r.get(key):
                require(r['iterations']==0 and r['initial_norm']<=summary['tolerance'],'Пропущено решение '+name)
                s['skipped']+=1
                continue
            require(r['types'][0]==('opencl' if key=='opencl' else 'torch.cuda') and r['types'][-1]==summary['device'] and r['iterations']>0,
                    'Нет доказательства решения GPU для '+name)
            s['solves']+=1
            alg=r['solver']
            s['methods'][alg]=s['methods'].get(alg,0)+1
    summary['systems']=stats
    return summary


def verify(d,manifest,info):
    work=d/'model'
    listing=tail(work/'mfsim.lst',65536)
    require('Normal termination of simulation' in listing and
            not re.search('failed to converge|convergence failure|error report:',listing,re.I),
            'Нет штатного завершения MODFLOW. '+brief_error(d))
    info['normal_termination']=True
    info['balances']={}
    warnings=[]
    for m in manifest['models']:
        name=m['name']
        for key in set(m['save']) & {'HEAD','BUDGET','CONCENTRATION'}:
            require(key in m['oc'],f'{name} — указан SAVE {key} без FILEOUT')
            p=work/m['oc'][key]
            require(p.is_file() and p.stat().st_size,f'{name} — не записан файл {p.name}')
        b=balance(work,m)
        info['balances'][name]=b
        if b['max_abs_pct'] is None:warnings.append(name+' — нет печати баланса в OC')
        elif b['max_abs_pct']>.1:warnings.append(f"{name} — расхождение {b['max_abs_pct']:.4g} %")
    if info['mode'] in ('gpu','opencl'):
        key='opencl' if info['mode']=='opencl' else 'cuda'
        info[key]=cuda_check(d,manifest['models'],key)
        for name,s in info[key]['systems'].items():
            require(s['solves']>0,f'{name} — нет подтверждённых решений GPU. Проверьте начальные условия и linear.jsonl')
    info['files']={str(p.relative_to(work)):p.stat().st_size for p in work.rglob('*')
                   if p.is_file() and str(p.relative_to(work)) not in manifest['inputs']}
    info['warnings']=warnings
    if not warnings and all(k in manifest['models'][0]['oc'] for k in ('HEAD','BUDGET')):
        from particle_data import binding
        info['tracking_inputs']=binding(work,manifest)
    info['status']='warning' if warnings else 'done'
    info['message']='Завершено. '+' / '.join(warnings) if warnings else 'Штатное завершение. Балансы проверены.'


def main(d):
    start=time.monotonic()
    info=dict(status='running',message='Проверка файлов',started=datetime.now().isoformat(timespec='seconds'))
    def publish():
        info['elapsed']=time.monotonic()-start
        save(d/'state.json',info)
    def tick():
        if (d/'stop.request').exists():raise Interrupted()
    try:
        own_process_tree()
        cfg=json.loads((d/'request.json').read_text())
        mode=cfg['mode']
        require(mode in ('cpu','gpu','opencl'),'Неизвестный режим')
        info.update(mode=mode,source=cfg['source'])
        publish()
        work=d/'model'
        manifest=stage(cfg['source'],work,'gpu' if mode=='opencl' else mode,tick)
        save(d/'manifest.json',manifest)
        info.update(message='Запуск MODFLOW 6',models=manifest['models'],
                    ims_csv_disabled=manifest['ims_csv_disabled'])
        publish()
        monitor=Samples(d,mode=='opencl')
        info['hardware']=monitor.hw
        cmd=[BIN/'mf6.exe'] if mode=='cpu' else [PY,'-E','-s',APP/'forward_cuda.py']
        if mode=='opencl':cmd.append('--opencl')
        require(cmd[0].is_file(),'Не найден '+str(cmd[0]))
        tick()
        monitor.add()
        t=time.perf_counter()
        with (d/'console.log').open('wb') as log:
            p=subprocess.Popen(cmd,cwd=work,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW,
                              env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1'))
            info.update(pid=p.pid,message='Выполняется прямой расчёт')
            try:
                publish()
                while p.poll() is None:
                    tick()
                    try:p.wait(timeout=.2)
                    except subprocess.TimeoutExpired:pass
                    if p.poll() is not None:break
                    info['sample']=monitor.add()
                    require(shutil.disk_usage(d).free>256*MIB,'На диске осталось меньше 256 МиБ')
                    if mode in ('gpu','opencl'):
                        try:info['step']=json.loads((d/'step.json').read_text())
                        except (ValueError,OSError):pass
                    else:
                        m=re.findall(r'Stress period:\s*(\d+)\s+Time step:\s*(\d+)',tail(d/'console.log'),re.I)
                        if m:info['step']=dict(period=int(m[-1][0]),step=int(m[-1][1]))
                    publish()
            finally:
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=10)
                info['wall_seconds']=time.perf_counter()-t
                info['returncode']=p.returncode
                monitor.add()
                info['resources']=monitor.summary()
        tick()
        require(p.returncode==0,brief_error(d))
        info['message']='Проверка выходных данных'
        publish()
        verify(d,manifest,info)
    except Interrupted:
        info.update(status='stopped',message='Остановлено. Частичные результаты не проверены.')
    except Exception as exc:
        traceback.print_exc()
        info.update(status='failed',message=str(exc)[:800])
    info['elapsed']=time.monotonic()-start
    save(d/'result.json',info)
    publish()
    return int(info['status']=='failed')


if __name__=='__main__':
    sys.stderr.reconfigure(encoding='utf-8')
    sys.exit(main(Path.cwd().resolve()))
