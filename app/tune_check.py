"""Verify a completed derivative-only PEST_HP job before using its timing."""
import json, math, struct, re
from collections import Counter
from calibration import Control, require


def matrix(f,params,obs):
    data=f.read_bytes()
    p,o,n=struct.unpack_from('<iii',data)
    p,o=-p,-o
    require((p,o)==(len(params),len(obs)) and 0<=n<=p*o,'Неверный размер Якобиана')
    start=12+12*n
    def names(count,size,offset):
        return [data[i:i+size].decode().lower().strip() for i in range(offset,offset+count*size,size)]
    cols=names(p,12,start)
    rows=names(o,20,start+p*12)
    require(set(cols)==params and set(rows)==obs,'Не совпали имена в Якобиане')
    values={}
    for ix,v in struct.iter_unpack('<id',data[12:start]):
        require(1<=ix<=p*o and math.isfinite(v),'Некорректное значение производной')
        j,i=divmod(ix-1,o)
        key=(cols[j],rows[i])
        require(key not in values,'Повтор индекса в Якобиане')
        values[key]=v
    return values


def compare(values,ref,absolute,relative,what):
    delta=0.
    for k in values.keys()|ref.keys():
        v=values.get(k,0.)
        r=ref.get(k,0.)
        err=abs(v-r)
        require(math.isfinite(v) and err<=absolute+relative*abs(r),
                f'{what} {k} — расхождение {err:.3g} с контролем')
        delta=max(delta,err)
    return delta


def validate(d,c,ref):
    m=d/'manager'
    params={p[0].lower() for p in c['params'] if p[1]}
    expected=1+len(params)
    result=json.loads((d/'result.json').read_text())
    require(result['cuda_runs']==expected,'Неверное количество прогонов CUDA')
    require(not any(d.glob('agent_*/*error.log')) and not any(d.glob('agent_*/retry.log')),
            'Обнаружены ошибки или повторные запуски')
    rme=[row.split() for row in (m/'fit.rme').read_text(errors='replace').splitlines()[1:] if row.strip()]
    require(len(rme)==c['agents'] and sum(int(row[3]) for row in rme)==expected
            and all(int(row[2])==int(row[3]) and int(row[4])==int(row[5])==0 for row in rme),
            'PEST не подтвердил все вызовы или обнаружены сбои агентов')
    def rows(files):
        return [json.loads(line) for f in files for line in f.read_text().splitlines()]
    jobs=rows(d.glob('agent_*/forward_runs.jsonl'))
    require(len(rows(d.glob('agent_*/history.jsonl')))==len(jobs)==expected,'Неполный журнал прогонов')
    require(all(0<=r['max_residual']<=1e-5 and r['solves']>0 and r['device']==result['device']
                and r['cells']==jobs[0]['cells'] for r in jobs),'Ошибка CUDA, сетки или невязки')
    for f in d.glob('agent_*/cuda_worker.log'):
        log=f.read_text(errors='replace')
        require('Traceback' not in log and 'out of memory' not in log.lower(),'Ошибка CUDA в журнале исполнителя')
    balances=[r['balance'] for r in jobs if r['balance'] is not None]
    require(len(balances) in (0,expected),'Нет баланса для части прогонов')
    budget=max(balances,default=None)
    require(budget is None or budget<=.1,f'Расхождение водного баланса {budget} %')
    if c.get('system'):require(budget is not None,'Не найден баланс тестовой сетки')
    batches=Counter()
    lanes=set()
    if c['batch']:
        s=(d/'batch.log').read_text(errors='replace')
        require('Traceback' not in s and 'out of memory' not in s.lower(),'Ошибка пакетного решателя')
        steps=rows([d/'pipeline.jsonl'])
        require(steps and sum(r['size'] for r in steps)==sum(r['solves'] for r in jobs),'Неполный журнал матриц')
        for r in steps:
            require(not r['retries'] and (r['packed'] or r['size']==1) and 1<=r['size']<=c['batch_size'],
                    'Пакетный решатель перешёл на запасной алгоритм')
            lanes.add(r['lane'])
            if r['step']==1 and r['group']>1:batches[r['size']]+=1
        require(sum(n*k for k,n in batches.items())==expected-1,'Не подтверждены группы CUDA')
        require(c['batch_size']==1 or max(batches)>1,'Ни один пакет не заполнился')
    ctl=Control(m/'fit.pst')
    i=ctl.sections['* observation data']+1
    obs={l.split()[0].lower() for l in ctl.lines[i:i+int(ctl.lines[3].split()[1])]}
    base={}
    for row in (m/'fit.rei').read_text(errors='replace').splitlines():
        a=row.split()
        if len(a)>=6 and a[0].lower() in obs:
            base[a[0].lower()]=float(a[3])
    require(base.keys()==obs,'Не удалось проверить базовые наблюдения')
    jac=matrix(m/'fit.jco',params,obs)
    ref_base,ref_jac,ref_budget=ref if ref is not None else (base,jac,budget)
    require((budget is None)==(ref_budget is None),'Изменился вывод баланса')
    db=compare(base,ref_base,1e-6,2e-7,'Наблюдение')
    dj=compare(jac,ref_jac,2e-6,2e-5,'Производная')
    rmr=(m/'fit.rmr').read_text(errors='replace').split('Calculating Jacobian matrix:')[-1]
    stamps=[int(h)*3600+int(mi)*60+float(sec) for h,mi,sec in
            re.findall(r'(\d+):(\d+):(\d+\.\d+):- model run \d+ (?:initiated|completed)',rmr)]
    require(len(stamps)==2*len(params),'Не подтверждены времена вызовов PEST')
    return dict(seconds=result['wall_seconds'],jac_seconds=round((stamps[-1]-stamps[0])%86400,3),
                calls=expected,cells=jobs[0]['cells'],residual=max(r['max_residual'] for r in jobs),
                balance=budget,delta_obs=db,delta_jco=dj,derivatives=len(params)*len(obs),
                actual_lanes=len(lanes),packs=dict(batches)),(base,jac,budget)
