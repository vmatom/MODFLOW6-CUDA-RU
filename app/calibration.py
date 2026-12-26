import json,os,re,shutil,socket,subprocess,sys,time,math,shlex
from pathlib import Path
APP=Path(__file__).resolve().parent
ROOT=APP.parent
PY=Path(sys.executable).with_name('python.exe')
BIN=ROOT/'bin'
def require(ok,msg):
    if not ok: raise ValueError(msg)

def relative(s):
    p=Path(s)
    require(s and not p.anchor and '..' not in p.parts and ':' not in s,'Нужен локальный относительный путь: '+s)
    return p

class Control:
    def __init__(self,path):
        self.file=Path(path)
        raw=self.file.read_text(encoding='utf-8-sig').splitlines()
        self.lines=s=[v for line in raw if (v:=line.partition('#')[0].strip())]
        require(len(s)>10 and s[0].lower()=='pcf','Нужен текстовый PST с заголовком pcf')
        self.sections={' '.join(l.lower().split()):i for i,l in enumerate(s) if l.startswith('*')}
        require(self.sections.get('* control data')==1 and len(s[2].split())>=2,'Проверьте секцию control data')
        self.mode=s[2].split()[1].lower()
        require(self.mode in ('estimation','regularisation','regularization'),'Неизвестный режим PEST: '+self.mode)
        n,obs=map(int,s[3].split()[:2])
        nt,ni=map(int,s[4].split()[:2])
        self.iterations=int(s[8].split()[0])
        self.start=self.sections['* parameter data']+1
        self.params=[l.split() for l in s[self.start:self.start+n]]
        require(n and len(self.params)==n and all(len(v)>=9 and v[1].lower() in ('none','log','fixed') for v in self.params),'Поддерживаются параметры none, log и fixed')
        self.cmd=self.sections['* model command line']+1
        require(self.sections['* model input/output']==self.cmd+1,'Поддерживается одна команда модели')
        pairs=[l.split() for l in s[self.cmd+2:self.cmd+2+nt+ni]]
        require(len(pairs)==nt+ni and all(len(v)==2 for v in pairs),'Проверьте секцию model input/output')
        self.pairs=[(relative(a),relative(b)) for a,b in pairs]
        self.generated={b for a,b in self.pairs[:nt]}
        self.outputs=[str(v[1]) for v in self.pairs[nt:]]
        self.command=s[self.cmd].strip()
        self.script=not is_mf6(self.command)
    def render(self,c):
        lines=self.lines.copy()
        require(c['iterations']>=1,'Укажите хотя бы одну итерацию')
        require(1<=c['slots']<=c['agents'],'Число процессов GPU должно быть от 1 до числа агентов PEST')
        require(len(c['params'])==len(self.params),'PST изменён. Загрузите его заново.')
        free=0
        for i,(row,edit) in enumerate(zip(self.params,c['params'])):
            p=row.copy()
            name,active,x,lo,hi=edit
            require(name==p[0],'PST изменён. Загрузите его заново.')
            x,lo,hi=map(float,(x,lo,hi))
            require(all(map(math.isfinite,(x,lo,hi))) and lo<=x<=hi and (not active or lo<hi) and (p[1].lower()!='log' or lo>0),f'{name}: проверьте начальное значение и границы')
            if not active:p[1]='fixed'
            elif p[1].lower()=='fixed':p[1]='none'
            free+=active
            p[3:6]=[str(x),str(lo),str(hi)]
            lines[self.start+i]=' '.join(p)
        require(free,'Выберите хотя бы один параметр')
        lines[8]=' '.join([str(c['iterations']),*lines[8].split()[1:]])
        lines[5]=re.sub(r'\s+UPTEST(?:LIM|MIN)\s*=\s*\d+','',lines[5],flags=re.I)
        if c['trials']:
            require(3<=c['trials']<=16,'Число вариантов от 3 до 16 или 0 для автоматического выбора')
            lines[5]+=f" UPTESTMIN={c['trials']} UPTESTLIM={c['trials']}"
        lines[self.cmd]='gpu_start.cmd'
        return '\n'.join(lines)+'\n'


def is_mf6(line):
    line=re.sub(r'^\s*@?(?:call\s+)?','',line.strip(),flags=re.I)
    line=re.split(r'\s*>',line)[0].strip().strip('"')
    return Path(line).name.lower() in ('mf6','mf6.exe')

def pipeline(ctl,base):
    name=re.sub(r'^@?(?:call\s+)?','',ctl.command,flags=re.I).strip('"')
    rel=relative(name)
    require(rel.suffix.lower() in ('.bat','.cmd'),'В PST требуется mf6.exe или локальный BAT/CMD с отдельной строкой mf6.exe')
    script=next((d/rel for d in [ctl.file.parent,base] if (d/rel).is_file()),None)
    require(script is not None,'Не найден сценарий '+name)
    lines=script.read_bytes().splitlines()
    indices=[i for i,l in enumerate(lines) if is_mf6(l.decode('latin1'))]
    require(len(indices)==1,'В сценарии нужна одна отдельная строка запуска mf6.exe')
    lines[indices[0]]=b'"%PESTGPU_PY%" -E -s "%PESTGPU_APP%\\worker.py" solve\r\nif errorlevel 1 exit /b 1'
    for i,line in enumerate(lines):
        match=re.fullmatch(rb'\s*"?Mf6ObsExtractor\.exe"?\s+"?([\w.-]+\.Mf6ExtractValues)"?\s*',line,re.I)
        if match:
            lines[i]=b'"%PESTGPU_PY%" -E -s "%PESTGPU_APP%\\extract.py" "'+match[1]+b'"\r\nif errorlevel 1 exit /b 1'
    return b'\r\n'.join(lines)+b'\r\n'

def package_paths(path,block):
    inside=False
    for raw in path.read_text(encoding='utf-8-sig',errors='replace').splitlines():
        line=raw.partition('#')[0].strip()
        if not line:continue
        a=shlex.split(line,posix=False)
        if len(a)<2:continue
        key=a[0].upper()
        if key=='BEGIN':inside=a[1].upper()==block
        elif key=='END':inside=False
        elif inside:yield key,relative(a[1].strip('"\''))

def grid_engine(model):
    names=[p for key,p in package_paths(model,'MODELS') if key=='GWF6']
    require(names,'В mfsim.nam нет модели GWF6 в секции MODELS')
    grids=set()
    for name in names:
        found=[key for key,_ in package_paths(model.parent/name,'PACKAGES') if key in ('DIS6','DISV6','DISU6')]
        require(len(found)==1 and found[0]!='DISU6',f'{name}: ожидается одна сетка DIS6 или DISV6, найдено {found}')
        grids.update(found)
    require(len(grids)==1,'В одной симуляции выбраны GWF с разными типами сеток')
    return 'torch-disv' if 'DISV6' in grids else 'torch-graph'

def model_files(model,generated):
    base=model.parent
    require(model.name.lower()=='mfsim.nam','Выберите mfsim.nam')
    names={p for key,p in package_paths(model,'MODELS') if key=='GWF6'}
    todo=[Path('mfsim.nam')]
    seen=set()
    while todo:
        rel=todo.pop()
        if rel in seen:continue
        src=base/rel
        if not src.is_file() and rel in generated:continue
        seen.add(rel)
        require(src.is_file(),f'Нет входного файла {src}')
        if src.suffix.lower() in ('.bin','.dat','.txt','.csv'):continue
        for l in src.read_text(errors='replace').splitlines():
            l=l.split('#')[0].strip()
            if not l:continue
            is_name=rel in names or rel.suffix.lower()=='.nam'
            if not is_name and not any(k in l.upper() for k in ('FILEIN','FILEOUT','OPEN/CLOSE')):continue
            a=shlex.split(l,posix=False)
            for k,v in enumerate(a[:-1]):
                if v.upper()=='FILEOUT':relative(a[k+1].strip('"\''))
                if v.upper() in ('FILEIN','OPEN/CLOSE') or (k==0 and is_name and v.upper().endswith('6')):
                    todo.append(relative(a[k+1].strip('"\'')))
    return seen

def inputs(c,d,ctl,model):
    files=model_files(model,ctl.generated)
    script=pipeline(ctl,model.parent) if ctl.script else None
    if script:
        require(c.get('trusted'),'Разрешите выполнение доверенного BAT/CMD')
        require(not ROOT.is_relative_to(model.parent) and not d.is_relative_to(model.parent),'Модель должна находиться в отдельной папке')
        # Include supporting folders referenced by the script, not unrelated project trees.
        refs=script.decode('latin1').replace('/','\\').lower()
        for src in model.parent.iterdir():
            if src.is_dir():
                if src.name.lower()+'\\' in refs:
                    files.update(p.relative_to(model.parent) for p in src.rglob('*') if p.is_file())
            elif src.is_file() and src.suffix.lower() not in ('.bhd','.hds','.cbc','.lst','.rec','.rst','.jco','.log','.jsonl','.par','.rei','.res','.ofr','.dao','.dap','.bak','.flag','.lock','.gpt','.stp'):
                files.add(Path(src.name))
        for source in files:
            if source.suffix.lower()!='.script':continue
            body=(model.parent/source).read_text(errors='replace')
            for name in re.findall(r"""(?im)^[^#\n]*?\bread_mf6_grid_specs\s*\(\s*file\s*=\s*['"]([^'"]+\.grb)['"]""",body):
                require(relative(name) in files,f'PLPROC: для {source} нужен файл сетки {name}. Добавьте его в папку модели.')
    return files,script

def streams(c):
    n=c.get('batch_lanes',2 if c.get('async_batches') else 1)
    require(type(n) is int and 1<=n<=10,'Число потоков CUDA от 1 до 10')
    return n

def prepare(c,d,probe=None):
    ctl=Control(c['pst'])
    model=Path(c['model'])
    text=ctl.render(c)
    engine=grid_engine(model)
    if c.get('backend')=='opencl':
        require(not c.get('batch'),'OpenCL не поддерживает пакетный режим')
        engine='opencl'
    if c.get('batch'):
        require(engine=='torch-graph','Пакетный режим доступен для DIS6')
        width=c.get('batch_size',5)
        require(type(width) is int and width>=1,'Размер пакета должен быть целым числом от 1')
        streams(c)
        engine='batch'
    files,script=inputs(c,d,ctl,model)
    m=d/'manager'
    m.mkdir()
    def copy(src,dest):
        dest.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(src,dest)
    for f in files:copy(model.parent/f,m/f)
    # An external linear solver does not populate IMS inner-iteration statistics.
    ims_files=re.findall(r'(?im)^\s*IMS6\s+("[^"]+"|\'[^\']+\'|\S+)',model.read_text(errors='replace'))
    for name in ims_files:
        ims=m/relative(name.strip('"\''))
        data=ims.read_bytes()
        fixed=re.sub(rb'(?im)^[ \t]*CSV_(?:INNER|OUTER)_OUTPUT\b[^\n]*\n?',b'',data)
        fixed=re.sub(rb'(?i)\bPRINT_OPTION[ \t]+ALL\b',b'PRINT_OPTION SUMMARY',fixed)
        if fixed!=data:
            require(ims.relative_to(m) not in ctl.generated,'Шаблон IMS перезапишет настройки диагностики. Отключите CSV решателя в TPL.')
            ims.write_bytes(fixed)
            print('IMS summary only, no solver CSV:',name,flush=True)
    for line in ctl.lines[ctl.sections['* observation groups']+1:]:
        if line.startswith('*'):break
        if len(line.split())>1:
            cov=relative(line.split()[1])
            require((ctl.file.parent/cov).is_file(),'Нет матрицы ковариации '+str(cov))
            copy(ctl.file.parent/cov,m/cov)
    for f in ctl.generated:
        (m/f).parent.mkdir(exist_ok=True,parents=True)
    for a,b in ctl.pairs:
        copy(ctl.file.parent/a,m/a)
        (m/b).parent.mkdir(exist_ok=True,parents=True)
    if probe:text=probe(ctl,text,c)
    (m/'fit.pst').write_text(text,encoding='utf-8')
    require(Control(m/'fit.pst').command=='gpu_start.cmd','Неверная команда модели')
    if script:(m/'gpu_pipeline.cmd').write_bytes(script)
    if c.get('compact_listing') and c.get('batch'):
        from listing import plan
        print('Compact listing:',plan(d,ctl.outputs,ctl.generated),flush=True)
    (m/'gpu_start.cmd').write_text('@echo off\n"%PESTGPU_PY%" -E -s "%PESTGPU_APP%\\worker.py"\nexit /b %errorlevel%\n')
    profile=dict(engine=engine,script=bool(script),outputs=ctl.outputs,slots=c['slots'])
    if probe:profile['probe']=True
    (m/'profile.json').write_text(json.dumps(profile))
    r=subprocess.run([BIN/'pestchek.exe','fit'],cwd=m,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (m/'check.log').write_bytes(r.stdout)
    require(b'No errors encountered' in r.stdout,r.stdout.decode(errors='replace')[:900])
    if engine=='opencl':
        subprocess.run([PY,'-E','-s',APP/'opencl_amd.py'],check=True)
        import ctypes
        ctypes.CDLL(str(APP/'build/windows/libmf6.dll')).register_solver
    elif not probe:
        test=subprocess.run([PY,'-I','-B','-X','utf8',APP/'cuda_profile.py','--pest'],
                            capture_output=True,encoding='utf8',errors='replace')
        require(test.returncode==0,(test.stderr or test.stdout or 'CUDA / Check.cmd')[-1200:])
        print(test.stdout.strip(),flush=True)
    print('PESTCHEK OK',flush=True)

def failure(d):
    for folder in [*sorted(d.glob('agent_*')),d/'manager']:
        for name in ('console.log','cuda_worker.log','mfsim.lst','error.log'):
            path=folder/name
            if not path.exists():continue
            with path.open('rb') as f:
                f.seek(max(0,path.stat().st_size-32768))
                lines=f.read().decode(errors='replace').splitlines()
            for line in lines:
                if re.search(r'(?i)cannot open|unable to open|failed to open|out of memory|^.*(?:RuntimeError|OSError|FileNotFoundError):|^Failed attempt',line.strip()):
                    return f'{path.relative_to(d)} — {line.strip()[:400]}'
    return 'Проверьте manager/console.log, fit.rmr и журналы агентов.'

def run(c,d,resume=False,probe=False):
    import win32api,win32job
    job=win32job.CreateJobObject(None,f'PESTGPU_{os.getpid()}')
    typ=win32job.JobObjectExtendedLimitInformation
    info=win32job.QueryInformationJobObject(job,typ)
    info['BasicLimitInformation']['LimitFlags']|=win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job,typ,info)
    win32job.AssignProcessToJobObject(job,win32api.GetCurrentProcess())
    job.Detach()
    m=d/'manager'
    agents=[d/f'agent_{i+1:02}' for i in range(c['agents'])]
    for a in agents:
        shutil.copytree(m,a,ignore=shutil.ignore_patterns('pest####.*','fit.rst','fit.rmr','fit.rec','fit.rei','fit.par','console.log'))
    with socket.socket() as sock:
        sock.bind(('',0))
        port=sock.getsockname()[1]
    env=dict(os.environ,PESTGPU_PY=str(PY),PESTGPU_APP=str(APP),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
    env.pop('MF6_PEST_CHANNEL',None)
    if probe:env['PESTGPU_TUNE_FRACTION']=str(c['memory_fraction'])
    if c.get('batch') and c.get('long_batch'):
        env['PESTGPU_BATCH_TIMEOUT']='3600'
    server=None
    if c.get('batch'):
        (d/'batch.json').unlink(missing_ok=True)
        with (d/'batch.log').open('ab') as log:
            width=c.get('batch_size',5)
            wait=c.get('batch_wait',3.0 if width==c['slots'] and width>1 else .15)
            require(math.isfinite(wait) and wait>=0,'Некорректное время ожидания пакета')
            lanes=streams(c)
            (d/'batch_config.json').write_text(json.dumps(dict(batch_size=width,batch_wait=wait,lanes=lanes)))
            server=subprocess.Popen([PY,'-E','-s',APP/'batch_server.py',str(width),str(wait),str(lanes)],cwd=d,env=env,
                                    stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(600):
            if (d/'batch.json').exists():break
            require(server.poll() is None,'Ошибка сервера CUDA. См. batch.log')
            time.sleep(.1)
        else:raise RuntimeError('Истекло время запуска сервера CUDA')
    def launch(folder,exe,host):
        with (folder/'console.log').open('wb') as log:
            return subprocess.Popen([BIN/exe,'fit',*(['/s'] if resume and not host else []),'/h',f'{host}:{port}'],cwd=folder,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    t=time.time()
    workers=[launch(a,'agent_hp.exe','127.0.0.1') for a in agents]
    manager=launch(m,'pest_hp.exe','')
    from gpu_control import save,service
    save(d/'endpoint.json',dict(owner=os.getpid(),manager=manager.pid,port=port))
    while manager.poll() is None:
        require(server is None or server.poll() is None,'Остановлен сервер CUDA. См. batch.log')
        service(d)

        if any(w.poll() is not None for w in workers):manager.wait(timeout=30)
        time.sleep(.025 if probe else .5)
    if (d/'stop.request').exists():
        for w in workers:w.wait()
        return
    codes=[w.wait(timeout=30) for w in workers]
    if manager.returncode or any(codes) or (not probe and not (m/'fit.par').exists()) or not list(d.glob('*/history.jsonl')) or 'Error condition prevents' in (m/'console.log').read_text(errors='replace'):
        raise RuntimeError(failure(d))
    logs=[json.loads(line) for f in d.glob('*/forward_runs.jsonl') for line in f.read_text().splitlines()]
    require(logs and all(x['solves']>0 and x['device'] for x in logs),'Нет подтверждения работы GPU')
    from gpu_control import pause_seconds
    wall=time.time()-t
    paused=pause_seconds(d)
    save(d/'result.json',dict(seconds=max(0.,wall-paused),wall_seconds=wall,paused_seconds=paused,
                               **({'opencl_runs':len(logs),'backend':'OpenCL'} if c.get('backend')=='opencl' else {'cuda_runs':len(logs)}),device=logs[0]['device'],parameters='' if probe else (m/'fit.par').read_text()))
    if probe:return
    try:
        from results import refresh
        refresh()
    except Exception as exc:
        print('Не удалось обновить Excel.',exc,flush=True)
        (d/'excel_error.txt').write_text(str(exc),encoding='utf-8')

def open_monitor(d):
    # Start before run() creates the kill-on-close job for the solver tree.
    try:
        with (d/'monitor.log').open('ab') as log:
            subprocess.Popen([PY.with_name('pythonw.exe'),'-E','-s',APP/'live.py',d,str(os.getpid())],
                             cwd=d,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
    except OSError as exc:
        print('Не удалось открыть монитор:',exc,flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    d=Path.cwd()
    c=json.loads((d/'settings.json').read_text())
    if not c['check']:open_monitor(d)
    try:
        resume='--resume' in sys.argv
        if not resume:prepare(c,d)
        if not c['check']:run(c,d,resume)
    except Exception as exc:
        (d/'failure.txt').write_text(str(exc),encoding='utf-8')
        raise
