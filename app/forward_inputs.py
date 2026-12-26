"""Collect only local MF6 inputs, preserving paths relative to mfsim.nam."""
from pathlib import Path
import os, re, shutil, stat
from calibration import require

UNSAFE={'.exe','.dll','.com','.ps1','.bat','.cmd','.js','.vbs','.wsf','.lnk','.scr',
        '.pyd','.py','.pyw','.msi','.hta','.url','.sys','.reg','.sh'}
WORD=re.compile(r'''("[^"]*"|'[^']*'|[^\s,'"]+)''')
LINK=re.compile(rb'(?i)\b(?:FILEIN|FILEOUT|OPEN/CLOSE|LIST|EXTERNAL|INCLUDE|CSV_INNER_OUTPUT|CSV_OUTER_OUTPUT)\b')
BAD=re.compile(rb'(?i)(?:^|[\s,"\x27])(?:[a-z]:|[\\/])|\.\.[\\/]|(?:^|[\s,"\x27])\.\.(?=$|[\s,"\x27])')


def local(name):
    p=Path(name)
    require(name and p.parts and not p.anchor and '..' not in p.parts
            and not re.search(r'[:*?<>|"\x00-\x1f]',name)
            and not any(x.endswith((' ','.')) or Path(x).is_reserved() for x in p.parts)
            and p.suffix.lower() not in UNSAFE and len(str(p))<240,
            'Требуется безопасный относительный путь внутри симуляции — '+name[:240])
    return p


def simulation(path):
    path=Path(path)
    require(str(path).strip() not in ('','.'),'Выберите mfsim.nam или папку симуляции')
    if path.is_dir():path=path/'mfsim.nam'
    require(path.name.lower()=='mfsim.nam' and path.is_file(),'В выбранной папке нужен mfsim.nam')
    require(not path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,'Ссылка на mfsim.nam не поддерживается')
    return path.resolve()


def tokens(line):
    text=line.decode('utf-8','strict')
    parts=[]
    for m in WORD.finditer(text):
        token=m.group()
        if token.startswith(('#','!','//')):break
        parts.append(token[1:-1] if token.startswith(('"',"'")) else token)
    return parts


def stage(source,work,mode,tick,*,overrides=None):
    """Parse private copies so the files inspected and consumed are identical."""
    base=simulation(source).parent
    require(not work.resolve().is_relative_to(base),'Выберите результаты вне исходной папки')
    work.mkdir()
    todo=[]
    inputs,outputs=set(),set()
    models=[]
    solutions=[]
    exchanges=[]
    packages={}
    timing=[]
    edits=[]
    def add(name,role='data',owner=None,binary=False):
        rel=local(name)
        require(rel not in outputs,'Вход совпадает с выходом — '+name)
        if rel in inputs:
            require(role=='data' and all(r[0]!=rel or r[1]=='data' for r in todo),
                    'Повторное объявление структурного файла — '+name)
            return
        inputs.add(rel)
        todo.append((rel,role,owner,binary))
    def output(name):
        rel=local(name)
        require(rel not in inputs,'Выход перезапишет вход — '+name)
        require(rel not in outputs,'Одинаковые имена выходных файлов — '+name)
        outputs.add(rel)
        (work/rel).parent.mkdir(parents=True,exist_ok=True)
        return str(rel)
    add('mfsim.nam','sim')
    output('mfsim.lst')
    output('mfsim.stdout')
    for rel,role,owner,binary in todo:
        tick()
        origin=overrides[rel] if overrides and rel in overrides else base
        src=origin/rel
        require(src.is_file() and src.resolve().is_relative_to(origin),f'Не найден локальный файл {rel}')
        for p in (src,*src.parents):
            if p==origin:break
            require(not p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    f'Ссылки и точки подключения не поддерживаются — {rel}')
        target=work/rel
        require(target.resolve().is_relative_to(work.resolve()),'Выход за рабочую папку')
        require(src.stat().st_size+512*2**20<shutil.disk_usage(work).free,'Недостаточно места для рабочей копии')
        target.parent.mkdir(parents=True,exist_ok=True)
        with src.open('rb') as inp,target.open('xb') as dst:
            while block:=inp.read(4*2**20):
                tick()
                dst.write(block)
        if binary:continue
        section=''
        continuous_output=None
        trim=False
        with target.open('rb') as f:
            for number,line in enumerate(f,1):
                if number%8192==0:tick()
                line=line.strip()
                if not line or line.startswith((b'#',b'!',b'//')):continue
                require(b'\x00' not in line,f'Необъявленный двоичный файл {rel}')
                if (role not in ('sim','nam','OC6','ims') and not LINK.search(line) and not BAD.search(line)
                        and not (continuous_output is not None and line[:3].upper()==b'END')):
                    continue
                row=tokens(line)
                if not row:continue
                a=[t.upper() for t in row]
                key=a[0]
                require(not any('..\\' in x or '../' in x or re.match(r'^[A-Za-z]:|^[\\/]',x) for x in row),
                        f'Внешняя ссылка в {rel}, строка {number}. Нужны локальные относительные пути')
                require(key not in ('EXTERNAL','INCLUDE','EXECUTE','SYSTEM','RUN','SHELL'),
                        f'Недопустимая директива {key} в {rel}')
                if key=='BEGIN':
                    section=a[1]
                    continuous_output=None
                if key=='END':
                    section=''
                    # FloPy may echo the OBS output on the closing line. It is
                    # a label for this block, not another writer for the file.
                    if a[1:3]==['CONTINUOUS','FILEOUT']:
                        require((len(row)==4 or (len(row)==5 and a[4] in ('BINARY','(BINARY)')))
                                and continuous_output==local(row[3]),
                                f'Несовпадение FILEOUT в END CONTINUOUS — {rel}, строка {number}')
                        continuous_output=None
                        continue
                    continuous_output=None
                if role=='sim' and key not in ('BEGIN','END'):
                    require('OPEN/CLOSE' not in a,'Разместите разделы mfsim.nam в самом файле')
                    if section=='TIMING':
                        require(key=='TDIS6','Нужен TDIS6')
                        timing.append(row[1])
                        add(row[1],'tdis')
                    elif section=='MODELS':
                        require(key in ('GWF6','GWT6'),f'{key} не поддерживается в прямом режиме. PRT не является GWT')
                        require(len(row)==3 and re.fullmatch(r'[A-Za-z0-9_.-]{1,16}',row[2]),
                                'Укажите имя модели длиной до 16 символов из латинских букв, цифр, точки, дефиса или _')
                        name=a[2]
                        require(name not in packages,'Повтор имени модели')
                        model=dict(name=name,kind=key,file=row[1],listing=None,budgetcsv=None,oc={},save=[])
                        models.append(model)
                        packages[name]=[]
                        add(row[1],'nam',model)
                    elif section=='EXCHANGES':
                        require(key=='GWF6-GWT6' and len(row)==4,'Поддерживается только обмен GWF6-GWT6')
                        exchanges.append(a[2:])
                        add(row[1],'exchange')
                    elif section=='SOLUTIONGROUP':
                        if key=='MXITER':continue
                        require(key=='IMS6' and len(row)==3,'Нужен отдельный IMS6 на каждую модель')
                        solutions.append(a[2])
                        add(row[1],'ims')
                    elif section!='OPTIONS':raise ValueError(f'Раздел симуляции {section} не поддерживается')
                if role=='nam':
                    require('OPEN/CLOSE' not in a,'Разместите список пакетов непосредственно в NAM')
                    if section=='PACKAGES' and key not in ('BEGIN','END'):
                        require(key.endswith('6') and len(row)>=2,f'Некорректный пакет в {rel}')
                        packages[owner['name']].append(key)
                        add(row[1],key,owner)
                    if key=='LIST':owner['listing']=output(row[1])
                if role=='OC6' and key=='SAVE':owner['save'].append(a[1])
                if role=='ims' and mode=='gpu' and key in ('CSV_INNER_OUTPUT','CSV_OUTER_OUTPUT'):
                    trim=True
                    continue
                for i,word in enumerate(a):
                    if word not in ('FILEIN','FILEOUT','OPEN/CLOSE'):continue
                    require(i+1<len(row),f'Пустая ссылка в {rel} на строке {number}')
                    name=row[i+1]
                    if word=='FILEOUT':
                        value=output(name)
                        if i==2 and a[:2]==['BEGIN','CONTINUOUS']:
                            continuous_output=Path(value)
                        if role=='OC6':
                            owner['oc'][key]=value
                            if key=='BUDGETCSV':owner['budgetcsv']=value
                    else:
                        flags={s.strip('()') for s in a[i+2:]}
                        add(name,'data',owner,'BINARY' in flags)
        if role=='nam' and not owner['listing']:
            owner['listing']=output(str(rel.with_suffix('.lst')))
        if trim:
            raw=target.read_bytes()
            fixed=re.sub(rb'(?im)^[ \t]*CSV_(?:INNER|OUTER)_OUTPUT\b[^\n]*\n?',b'',raw)
            require(raw!=fixed,'Отключите CSV внутренних итераций IMS в '+str(rel))
            target.write_bytes(fixed)
            edits.append(str(rel))
    require(len(timing)==1 and models and models[0]['kind']=='GWF6' and
            all(m['kind']=='GWT6' for m in models[1:]) and (mode=='export' or len(models)<=2),
            'Нужны TDIS6, одна модель GWF6 и при необходимости следующая за ней GWT6')
    ids=[m['name'] for m in models]
    require(ids==solutions and exchanges==[[ids[0],n] for n in ids[1:]],
            'Проверьте последовательность IMS6 и связь GWF6-GWT6')
    for m in models:
        pk=packages[m['name']]
        grids=[k for k in pk if k in ('DIS6','DISV6','DISU6')]
        require(len(grids)==1 and grids[0]!='DISU6','Прямой расчёт поддерживает DIS6 и DISV6')
        m['grid']=grids[0]
        if mode=='gpu' and len(models)>1:
            require(m['grid']=='DIS6' and not {'BUY6','VSC6','FMI6'} & set(pk),
                    'Для связанной GPU-симуляции нужны DIS6 без BUY, VSC и FMI')
            if m['kind']=='GWT6':
                other=set(pk)-{'DIS6','IC6','MST6','ADV6','DSP6','SSM6','OC6','OBS6','CNC6','SRC6'}
                require(not other,'Для этих пакетов GWT используйте CPU — '+', '.join(sorted(other)))
    return dict(models=models,packages=packages,inputs=sorted(map(str,inputs)),outputs=sorted(map(str,outputs)),
                ims_csv_disabled=edits)
