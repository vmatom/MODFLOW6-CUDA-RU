"""Standalone research test. PEST++ agents launch a fresh MF6 process per realization."""
from pest480 import *
import time, socket, traceback
from forward import own_process_tree, tail
from ies_report import analyse, comparison
from ies_case import export_best
from datetime import datetime

AGENTS=4

def worker(folder):
    import ies_worker
    try:
        mode=read(folder/'case.json')['mode']
        if mode=='gpu':
            # One process per MF6 simulation. Each exits with its own CUDA and BMI state.
            def isolated(d,device,persistent):
                assert device=='gpu' and Path.cwd()==d/'model'
                with (d/'solver.log').open('ab') as log:
                    subprocess.run([PY,'-B','-E','-s',HERE/'run480.py','single'],cwd=d/'model',
                                   stdout=log,stderr=subprocess.STDOUT,check=True)
            ies_worker.solve=isolated
        evaluate=ies_worker.evaluate
        def logged(d,case,manifest,persistent):
            record=evaluate(d,case,manifest,persistent)
            require(not record['warnings'] and record['max_balance_pct']<.001,'balance warning')
            if mode=='gpu':
                hist=[json.loads(s) for s in (d/'linear.jsonl').read_text().splitlines()]
                asm=read(d/'cuda.json')['assembly']
                require(record['steps']==60 and {x['step'] for x in hist if x['cuda']}==set(range(1,61)),
                        'Incomplete CUDA run')
                record.update(pcg=sum('transient-graph-jacobi' in x.get('types',[]) for x in hist),
                              native_assembly=asm['native_calls'],gpu_npf=asm['gpu_npf_calls'])
            for name in ['heads','water']:
                arr=np.loadtxt(d/'model'/(name+'.csv'),delimiter=',',skiprows=1)
                require(np.array_equal(arr[:,0],np.arange(1,61)) and np.isfinite(arr).all(),'Incomplete CSV')
                if name=='water': record['q60']=float(arr[-1,8])
            record['completed_at']=time.time()
            return record
        ies_worker.evaluate=logged
        ies_worker.serve(folder)
    except BaseException:
        (folder/'failed.txt').write_text(traceback.format_exc())
        raise

def launch(cmd,cwd,log):
    with log.open('wb') as stream:
        return subprocess.Popen(cmd,cwd=cwd,stdout=stream,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)

def summarize(d,agents,elapsed,case):
    require('analysis complete' in tail(d/'pest/fit.rec').lower(),'incomplete IES')
    report=analyse(d/'pest',case)
    rows=[]
    for a in agents:
        rows.extend(dict(json.loads(s),agent=a.name) for s in (a/'evaluations.jsonl').read_text().splitlines())
    rows.sort(key=lambda x:x['completed_at'])
    (d/'evaluations.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))
    require(len(rows)==report['runs'] and len(report['history'])==NITER+1,'Run count mismatch')
    report.update(input_hash=case['input_hash'],mode=case['mode'],seconds=elapsed,evaluations=len(rows),
                  agents=len(agents),runs_per_min=len(rows)*60/elapsed,max_balance_pct=max(r['max_balance_pct'] for r in rows),
                  warnings=sorted({w for r in rows for w in r['warnings']}))
    if case['mode']=='gpu':
        report.update(device=rows[0]['device'],persistent=False,max_residual=max(r['max_residual'] for r in rows))
        for key in ('cuda_solves','pcg','native_assembly','gpu_npf','wet_assembly_calls'):
            report[key]=sum(r[key] for r in rows)
    export_best(d,case,report['best'])
    save(d/'summary.json',report)
    print(d.name,elapsed,len(rows),report['best']['phi'],report['forecasts']['q60'],flush=True)
    return report

def execute(root,d,case,count):
    exe=read(root/'request.json')['exe']
    agents=[d/f'agent_{i:02}' for i in range(1,count+1)]
    save(d/'request.json',dict(read(root/'request.json'),persistent=False))
    for a in agents:
        for name in ['model','pest']:
            shutil.copytree(d/name,a/name)
        for name in ['case.json','manifest.json']:
            shutil.copyfile(d/name,a/name)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    start=time.perf_counter()
    save(d/'launch.json',dict(started=datetime.now().isoformat(),port=port,agents=[a.name for a in agents]))
    services=[launch([PY,'-E','-s','-B',HERE/'run480.py','worker'],a,a/'worker.log') for a in agents]
    manager=launch([exe,'fit.pst','/h',f':{port}'],d/'pest',d/'manager.log')
    time.sleep(.65)
    jobs=[launch([exe,'fit.pst','/h',f'127.0.0.1:{port}'],a/'pest',a/'agent.log') for a in agents]
    previous=None
    while manager.poll() is None:
        require(not (root/'stop.request').exists(),'Stopped')
        for a,s,j in zip(agents,services,jobs):
            if s.poll() is not None: raise RuntimeError(a.name+' '+(tail(a/'failed.txt') or tail(a/'worker.log'))[-900:])
            if j.poll() is not None and manager.poll() is None:
                manager.wait(timeout=25)
        now=sum(len((a/'evaluations.jsonl').read_text().splitlines()) for a in agents if (a/'evaluations.jsonl').exists())
        if now!=previous:
            save(d/'progress.json',dict(count=now,elapsed=time.perf_counter()-start))
            previous=now
        time.sleep(.3)
    elapsed=time.perf_counter()-start
    save(d/'elapsed.json',dict(seconds=elapsed,exitcode=manager.returncode))
    require(manager.returncode==0,tail(d/'manager.log')[-800:])
    for a in agents: (a/'finish.request').touch()
    for proc in jobs+services: require(proc.wait(timeout=50)==0,'Worker failure')
    return summarize(d,agents,elapsed,case)

def main(root,session,modes):
    own_process_tree()
    session.mkdir(exist_ok=True)
    try:
        for mode in modes:
            assert mode in MODES
            save(session/'state.json',dict(mode=mode,status='prepare'))
            d=session/mode
            c=setup(root,d,mode)
            if mode=='gpu':
                cpu=session/'cpu'
                if cpu.is_dir(): require(c['input_hash']==read(cpu/'case.json')['input_hash'],'input mismatch')
            save(session/'state.json',dict(mode=mode,status='running'))
            execute(root,d,c,AGENTS)
        if all((session/m/'summary.json').exists() for m in MODES):
            comparison(session,**{m:read(session/m/'summary.json') for m in MODES})
        save(session/'state.json',dict(status='done'))
    except BaseException:
        save(session/'state.json',dict(status='error',detail=traceback.format_exc()))
        raise

if __name__=='__main__':
    if sys.argv[1]=='single':
        from pcg480 import install
        install()
        import forward_cuda
        forward_cuda.main()
    elif sys.argv[1]=='worker':
        worker(Path.cwd())
    else:
        from argparse import ArgumentParser
        parser=ArgumentParser(description=__doc__)
        parser.add_argument('folder',type=Path)
        root=parser.parse_args().folder.resolve(strict=True)
        # Refresh the local paths when the generated workspace has moved.
        cfg=read(root/'request.json')
        require(find_exe(),'Install pestpp-ies.exe in bin or add it to PATH')
        cfg.update(exe=find_exe(),source=str(root/'source/mfsim.nam'),pst=str(root/'source/flow.pst'))
        save(root/'request.json',cfg)
        session=root/('comparison_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        main(root,session,MODES)
        print(session)
