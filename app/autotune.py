"""Isolated PEST_HP timing controller. No settings in the main GUI are modified."""
import json, sys, time, traceback, tempfile
from datetime import datetime
from pathlib import Path
from calibration import require
from gpu_control import save
from tune_metrics import Meter, competing
from tune_check import validate
from tune_workload import synthetic, subset
from tune_guard import Stop, execute, discard, budget, single_session
from tune_plan import HOME, identify, schedule, summarize, choose


def label(c):
    suffix=f"{c['batch_lanes']} × {c['batch_size']}" if c['batch'] else f"GPU {c['slots']}"
    return f"{c['agents']} аг.  /  {suffix}"


def measure(folder,work,deadline,meter,case,ref,plan,report):
    d=Path(tempfile.mkdtemp(dir=work,prefix='probe_'))
    try:
        current=budget(folder,deadline,meter)
        v=current['vfree']
        total=meter.spec['vram']
        processes=1 if plan['batch'] else plan['slots']
        fraction=(v-max(768,total*.12)-450*processes)/total/processes
        require(fraction>.025,'Недостаточно свободной VRAM с резервом')
        c=dict(case,**plan,memory_fraction=fraction,long_batch=True)
        save(d/'settings.json',c)
        perf=execute(folder,work,d,deadline,meter,report)
        check,reference=validate(d,c,ref)
        return dict(**check,**perf),reference
    finally:
        discard(d,work)


def main(folder):
    require(folder.parent==HOME.resolve() and folder.name.startswith('test_'),'Неверная папка теста')
    state=dict(status='running',message='Проверка системы',results=[],started=time.time())
    def update(msg,**values):
        state.update(message=msg,**values)
        save(folder/'state.json',state)
    work=None
    try:
        update('Проверка оборудования и файлов')
        lock=single_session()
        req=json.loads((folder/'request.json').read_text())
        (folder/'request.json').unlink()
        require(req['mode'] in ('system','model') and 2<=req['count']<=48,'Неверные настройки теста')
        require(15<=req['limit']<=3600,'Лимит времени от 15 до 3600 секунд')
        deadline=time.monotonic()+req['limit']
        meter=Meter()
        state.update(hardware=meter.spec,mode=req['mode'])
        def check():
            if (folder/'cancel.request').exists():raise Stop('Отменено пользователем')
            if time.monotonic()>=deadline:raise Stop('Достигнут лимит времени')
        key,meta=identify(req,folder,meter.spec,check)
        profile=HOME/f'profile_{key}.json'
        state.update(key=key,meta=meta)
        if req.get('load'):
            require(profile.exists(),'Для текущего оборудования, версии и нагрузки ещё нет профиля')
            old=json.loads(profile.read_text())
            require(old['key']==key and old['status']=='done' and old['winner']==choose(old['results']),
                    'Файл профиля не прошёл проверку')
            update('Сохранённый профиль от '+old['date'],status='done',results=old['results'],
                   winner=old['winner'],source=old['source'])
            return
        require(not competing(),'Идёт другой расчёт PEST. Завершите его перед тестом')
        free=budget(folder,deadline,meter)
        plans=schedule(meta,free,folder)
        require(len(plans)>1,'Нет двух допустимых конфигураций. Нужны хотя бы два активных параметра и запас памяти')
        state.update(initial=free,plans=plans,total=len(plans)+2)
        work=Path(tempfile.mkdtemp(dir=folder,prefix='probe_'))
        n=meta['count']
        if req['mode']=='system':
            cases=[dict(subset(synthetic(work/f'grid_{side}',side,n),n),system=True) for side in meta['sides']]
        else:
            cases=[subset(req['model'],n)]
        refs=[None]*len(cases)
        results=state['results']
        def trial(i):
            check()
            cfg=plans[i]
            number=len(results)+1
            title=f"{number}/{state['total']}   ·   {label(cfg)}"
            run=dict(id=i+1,config=cfg,tests=[])
            print(datetime.now().isoformat(),title,flush=True)
            for j,case in enumerate(cases):
                now=budget(folder,deadline,meter)
                safe=schedule(meta,now,folder)
                if (max(p['agents'] for p in safe)<cfg['agents'] or
                    max(p['batch_lanes']*p['batch_size'] if p['batch'] else p['slots'] for p in safe)
                    < (cfg['batch_lanes']*cfg['batch_size'] if cfg['batch'] else cfg['slots'])):
                    raise Stop('Снизился объём свободных ресурсов для следующей конфигурации')
                part=f'{title}   ·   {j+1}/{len(cases)}'
                def progress(done,sample):
                    update(f'{part}   ·   вызовов {done}/{n+1}',sample=sample,
                           fraction=(number-1+(j+min(done/(n+1),1))/len(cases))/state['total'])
                update(part+'   ·   запуск PEST',fraction=(number-1+j/len(cases))/state['total'])
                try:
                    sub,reference=measure(folder,work,deadline,meter,case,refs[j],cfg,progress)
                    run['tests'].append(sub)
                    if refs[j] is None:refs[j]=reference
                except Stop:raise
                except Exception as exc:
                    traceback.print_exc()
                    run['error']=str(exc)[:500]
                    results.append(run)
                    update(f'{part}   ·   отклонено')
                    if i==0 and number==1:raise ValueError('Не пройден контроль. '+str(exc)) from exc
                    if 'out of memory' in str(exc).lower():raise Stop('Недостаточно памяти для безопасного подбора')
                    return
            subs=run['tests']
            for name in ('seconds','elapsed','calls','jac_seconds'):
                run[name]=sum(t[name] for t in subs)
            for name in ('cpu','gpu'):
                run[name]=sum(t['seconds']*t[name] for t in subs)/run['seconds']
            for name in ('ram','vram'):
                run[name]=max(t[name] for t in subs)
            run['rate']=run['calls']/run['seconds']
            results.append(run)
            print(json.dumps(run),flush=True)
            update(title+'   ·   проверено',fraction=number/state['total'])
        for i in range(len(plans)):trial(i)
        top=summarize(results)[:2]
        require(len(top)==2,'Нужно минимум два проверенных варианта. См. журнал теста')
        for row in reversed(top):trial(row['id']-1)
        check()
        require(identify(req,folder,meter.spec,check)[0]==key,'Файлы модели или движка изменились во время теста')
        winner=choose(results)
        require(winner,'Лучшие варианты не прошли повторную проверку')
        discard(work,folder)
        work=None
        check()
        state.update(status='done',winner=winner,fraction=1,date=datetime.now().isoformat(timespec='seconds'),
                     source=str(folder),message='Рекомендация   ·   '+label(winner['config']))
        save(profile,state)
        save(folder/'state.json',state)
    except Stop as exc:
        update(str(exc),status='stopped')
    except Exception as exc:
        traceback.print_exc()
        update(str(exc)[:620],status='failed')
    finally:
        if work is not None:
            try:discard(work,folder)
            except Exception as exc:
                traceback.print_exc()
                update(state['message']+f'  Ошибка очистки {work} — {exc}',status='failed')


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    main(Path.cwd().resolve())
