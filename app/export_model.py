"""Materialise a classic PEST parameter snapshot in a new, verified directory."""
from datetime import datetime
import json, os, shutil, sys, tempfile, traceback
from pathlib import Path
from calibration import require
from export_pest import Pest, render, replace, sha, TOOLS
from export_plproc import scripts, prepare
from forward_inputs import simulation, stage


def run_fields(folder):
    d=Path(folder).resolve()
    if d.name.lower()=='manager':d=d.parent
    cfg=json.loads((d/'settings.json').read_text())
    require((d/'result.json').is_file() and not (d/'failure.txt').exists() and
            not (d/'stop.request').exists() and not cfg.get('check'),
            'Нет подтверждения завершения расчёта. Для отдельного PAR выберите ручной режим.')
    require((d/'manager/fit.par').is_file() and (d/'manager/fit.pst').is_file(),'В manager нужны fit.par и fit.pst')
    return dict(run=str(d),model=str(Path(cfg['model']).parent),pst=cfg['pst'],par=str(d/'manager/fit.par'))


def export(c,notify=lambda s:None):
    notify('Проверка PST и соответствия параметров')
    base=simulation(c['model']).parent
    pst=Path(c['pst']).resolve(strict=True)
    par=Path(c['par']).resolve(strict=True)
    require(pst.suffix.lower()=='.pst' and par.suffix.lower()=='.par','Укажите PST и PAR')
    require(c['dest'].strip(),'Укажите новый каталог')
    dest=Path(c['dest']).resolve()
    require(not os.path.lexists(dest),'Папка уже существует. Выберите новое имя экспорта.')
    require(not dest.is_relative_to(base),'Экспорт должен находиться вне исходной модели')
    original=Pest(pst)
    effective=original
    manager=None
    if c.get('run'):
        expected=run_fields(c['run'])
        manager=Path(expected['run'])/'manager'
        require(par==manager/'fit.par','Для завершённого запуска используется только manager/fit.par')
        require(not dest.is_relative_to(manager.parent),'Экспортируйте за пределы исходного запуска')
        effective=Pest(manager/'fit.pst')
        require(original.rows.keys()==effective.rows.keys() and original.tpl==effective.tpl and
                original.ins==effective.ins and original.ties==effective.ties,'Оригинальный PST не соответствует запуску')
        for k,r in original.rows.items():
            e=effective.rows[k]
            require((r['scale'],r['offset'])==(e['scale'],e['offset']),'Масштаб изменён — '+k)
        result=json.loads((manager.parent/'result.json').read_text())
        if result.get('parameters'):
            require(result['parameters'].splitlines()==par.read_text().splitlines(),'fit.par изменён после расчёта')
    notices=[]
    if effective.nopt<=0 or original.nopt<0:
        notices.append('NOPTMAX = −1 означает только Якобиан. При NOPTMAX ≤ 0 оптимизация не выполнялась. Экспортирован снимок параметров.')
    if not manager:notices.append('Отдельный PAR. Завершение и оптимальность калибровки не подтверждены.')
    dest.parent.mkdir(exist_ok=True,parents=True)
    logs=[]
    origins={}
    def record(p):
        p=p.resolve(strict=True)
        origins[str(p)]=sha(p)
        return p
    for p in {pst,par,effective.path}:record(p)

    def locate(rel):
        for root in dict.fromkeys([pst.parent,base]):
            p=root/rel
            if p.is_file():
                require(p.resolve().is_relative_to(root),'Ссылка за пределы исходных файлов — '+str(rel))
                if manager and (manager/rel).is_file():
                    require(sha(manager/rel)==sha(p),'Файл отличается от сохранённого в manager — '+str(rel))
                return record(p)
        raise ValueError('Отсутствует необходимый вход — '+str(rel))

    with tempfile.TemporaryDirectory(prefix='.pest_export_',dir=dest.parent) as tmp:
        w=Path(tmp)
        generated=w/'generated'
        generated.mkdir()
        final=w/'ready'
        plan=scripts(original.command,locate)
        updated=replace(effective,par,w,logs)
        if manager:
            obj=Pest(updated)
            obj.raw[obj.command_line]=original.command
            updated.write_text('\n'.join(obj.raw)+'\n',encoding='utf-8')
        mapped={}
        seen=set()
        fields={}
        for i,(tpl,rel) in enumerate(effective.tpl,1):
            notify(f'Шаблон {i} из {len(effective.tpl)} — {tpl}')
            keys=render(effective,locate(tpl),generated/rel,w,logs)
            seen.update(keys)
            fields[str(rel)]=sorted(keys)
            mapped[rel]=generated
        require(seen==effective.rows.keys(),'Не все параметры найдены в шаблонах')
        metadata=[]
        consumed=set()
        arrays=set()
        def resolve(rel):
            if rel in mapped:
                consumed.add(rel)
                return mapped[rel]/rel
            return locate(rel)
        for i,name in enumerate(plan,1):
            notify('Подготовка массивов PLPROC — '+str(name))
            pl=w/f'pl{i}'
            read,write,sizes=prepare(resolve(name),pl,resolve,logs)
            require(not write & mapped.keys(),'Совпадают имена выходов PLPROC')
            arrays.update(write)
            mapped.update({k:pl for k in write})
            metadata.append(dict(script=str(name),inputs=sorted(map(str,read)),array_rows=sizes))
        notify('Проверка всех ссылок MODFLOW 6')
        mf=stage(base,final,'export',lambda:None,overrides=mapped)
        inputs=set(map(Path,mf['inputs']))
        require(arrays<=inputs,'Массивы PLPROC не используются в модели — '+str(arrays-inputs))
        data_keys=set()
        for _,rel in effective.tpl:
            if rel in inputs or rel in consumed:data_keys.update(fields[str(rel)])
            else:require(rel.suffix.lower()=='.pval','Не подтверждена связь шаблона с моделью — '+str(rel))
        require(data_keys==seen,'Некоторые параметры есть только в PVAL, связь с моделью не подтверждена')
        for rel in inputs-mapped.keys():
            p=record(base/rel)
            require(sha(final/rel)==origins[str(p)],'Изменился вход во время экспорта — '+str(rel))
            if manager and (manager/rel).is_file() and rel.suffix.lower()!='.ims':
                require(sha(manager/rel)==origins[str(p)],'Исходная модель отличается от расчёта — '+str(rel))
        for rel,root in mapped.items():
            if rel not in inputs:
                require(str(rel).lower() not in {s.lower() for s in mf['outputs']},'Совпадение с выходным файлом')
                (final/rel).parent.mkdir(exist_ok=True,parents=True)
                with (final/rel).open('xb') as f:f.write((root/rel).read_bytes())
            require(sha(final/rel)==sha(root/rel),'Ошибка переноса массива '+str(rel))
        for rel,_ in effective.tpl+effective.ins:
            target=final/rel
            src=locate(rel)
            if target.exists():require(sha(target)==sha(src),'Конфликт имён шаблонов')
            else:
                target.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(src,target)
        for src,name in ((updated,'calibrated.pst'),(w/'values.par','calibrated.par'),(par,'source.par')):
            with (final/name).open('xb') as dst:dst.write(src.read_bytes())
        if plan:notices.append('Применён PLPROC. Сохранены готовые входы MF6. BAT, EXE и вспомогательные файлы повторной калибровки не включены.')
        manifest=dict(created=datetime.now().isoformat(timespec='seconds'),source=str(base),run=c.get('run'),
                      pst=str(pst),par=str(par),effective_pst=str(effective.path),noptmax=effective.nopt,
                      parameters=effective.rows,tied=effective.ties,templates=fields,plproc=metadata,
                      source_sha256=origins,tool_sha256=TOOLS,checks=logs,model=mf,notices=notices,
                      verification='PARREP + TEMPCHEK, current MF6 input references, output hashes. No simulation.',
                      sha256={str(f.relative_to(final)):sha(f) for f in final.rglob('*') if f.is_file()})
        for p,h in origins.items():require(sha(Path(p))==h,'Исходный файл изменился — '+p)
        with (final/'manifest.json').open('x',encoding='utf-8') as f:
            json.dump(manifest,f,ensure_ascii=False,indent=2,allow_nan=False)
        require(not os.path.lexists(dest),'Каталог назначения уже занят')
        final.rename(dest)  # Windows rename is atomic and refuses an existing directory.
        return dict(dest=str(dest),parameters=len(seen),arrays=len(arrays),notices=notices)


if __name__=='__main__':
    from gpu_control import save
    state=Path('state.json')
    try:
        r=export(json.loads(Path('request.json').read_text()),lambda msg:save(state,dict(status='running',message=msg)))
        save(state,dict(status='done',**r))
    except Exception as exc:
        save(state,dict(status='failed',message=str(exc)))
        traceback.print_exc()
        sys.exit(1)
