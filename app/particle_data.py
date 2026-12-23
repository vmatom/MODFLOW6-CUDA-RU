"""Inputs for the restricted saturated DIS tracking mode. SI conversions are not implied."""
from pathlib import Path
from types import SimpleNamespace
import csv,hashlib,json,math,re,struct
import numpy as np
from calibration import require
from forward_inputs import local,tokens


def digest(file):
    with file.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def binding(work,manifest):
    """Bind native outputs to their producing simulation at successful completion."""
    if len(manifest['models'])!=1:return None
    model=manifest['models'][0]
    oc=model['oc']
    if (model['grid']!='DIS6' or not {'HEAD','BUDGET'}<=oc.keys() or
        set(manifest['packages'][model['name']])-{'DIS6','IC6','NPF6','OC6','CHD6','OBS6'}):return None
    grids=[p for p in work.rglob('*') if p.suffix.lower()=='.grb']
    if len(grids)!=1:return None
    paths=dict(grid=str(grids[0].relative_to(work)),head=oc['HEAD'],budget=oc['BUDGET'])
    names=set(paths.values())|set(manifest['inputs'])
    if not all((work/p).is_file() for p in names):return None
    return dict(paths=paths,sha256={p:digest(work/p) for p in sorted(names)})


def raw(f,n):
    data=f.read(n)
    require(len(data)==n,'Оборванный бинарный файл '+Path(f.name).name)
    return data


def grid(path):
    d={}
    with path.open('rb') as f:
        h=[raw(f,50).decode().split() for _ in range(4)]
        require(h[0]==['GRID','DIS'] and h[1]==['VERSION','1'],'Требуется бинарная сетка DIS версии 1')
        n,l=int(h[2][1]),int(h[3][1])
        require(0<n<128 and 1<=l<=4096,'Некорректный заголовок GRB')
        lines=[raw(f,l).decode().split('#')[0].split() for _ in range(n)]
        for a in lines:
            kind={'INTEGER':'<i4','DOUBLE':'<f8'}[a[1]]
            count=math.prod(int(v) for v in a[4:])
            require(0<count<=100000000,'Неподдерживаемый размер массива GRB')
            buf=np.fromfile(f,dtype=kind,count=count)
            require(len(buf)==count and np.isfinite(buf).all(),'Ошибка в GRB '+a[0])
            d[a[0]]=buf if int(a[3]) else buf[0].item()
        require(not f.read(1),'Лишние данные GRB')
    return d


def heads(path,nl,nr,nc):
    with path.open('rb') as f:
        result=[]
        for k in range(nl):
            it,ip,dt,t,label,x,y,z=struct.unpack('<iidd16siii',raw(f,52))
            require((it,ip,x,y,z)==(1,1,nc,nr,k+1) and label.strip()==b'HEAD' and dt==t and t>0,
                    'Нужны напоры HEAD двойной точности для одного шага DIS')
            if k:require(t==end,'Время слоёв не совпадает')
            end=t
            result.append(np.frombuffer(raw(f,8*nr*nc),'<f8'))
        require(not f.read(1),'Несколько временных шагов HDS не поддерживаются')
    return np.concatenate(result),end


def budget(path,g,end):
    values={}
    n=g['NCELLS']
    with path.open('rb') as f:
        while True:
            h=f.read(36)
            if not h:break
            it,ip,tag,x,y,z=struct.unpack('<ii16siii',h)
            name=tag.decode().strip()
            method,dt,pt,t=struct.unpack('<iddd',raw(f,28))
            require((it,ip)==(1,1) and dt==pt==t==end,'Время CBC отличается от HDS или поток нестационарен')
            require(name not in values and name in ('FLOW-JA-FACE','DATA-SPDIS','DATA-SAT','CHD'),
                    'Не поддерживается член бюджета или его повтор — '+name)
            if name=='FLOW-JA-FACE':
                require(method==1 and (x,y,z)==(g['NJA'],1,-1),'Неверная структура FLOW-JA-FACE')
                values[name]=np.frombuffer(raw(f,8*x),'<f8')
                continue
            require(method==6 and (x,y,-z)==(g['NCOL'],g['NROW'],g['NLAY']),'Неверная структура '+name)
            raw(f,64)
            m=struct.unpack('<i',raw(f,4))[0]
            require(1<=m<=32,'Неизвестный формат CBC')
            aux=[raw(f,16).decode().strip().upper() for _ in range(m-1)]
            length=struct.unpack('<i',raw(f,4))[0]
            require(0<length<=n,'Некорректный размер '+name)
            rec=np.fromfile(f,dtype=[('i','<i4'),('j','<i4'),('fields','<f8',(m,))],count=length)
            require(len(rec)==length and np.isfinite(rec['fields']).all(),'Некорректные данные '+name)
            idx=rec['i']-1
            require(len(np.unique(idx))==length and np.all((idx>=0)&(idx<n)),'Некорректные номера ячеек '+name)
            if name=='CHD':
                q=np.zeros(n)
                q[idx]=rec['fields'][:,0]
                values[name]=q
            else:
                require(length==n,'Нет данных для всех ячеек '+name)
                values[name]=dict(zip(aux,rec['fields'][np.argsort(idx),1:].T))
    require({'FLOW-JA-FACE','CHD','DATA-SAT','DATA-SPDIS'}<=values.keys(),
            'В CBC нужны FLOW-JA-FACE, CHD, DATA-SAT и DATA-SPDIS. В NPF задайте SAVE_FLOWS, SAVE_SATURATION и SAVE_SPECIFIC_DISCHARGE.')
    require(np.allclose(values['DATA-SAT']['SAT'],1.,atol=1e-10,rtol=0),'Есть ненасыщенные ячейки')
    return values


def release(path,edges,end,nr,nc):
    rows=[]
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        require(reader.fieldnames==['x','y','z','time'],'Заголовок CSV должен быть x,y,z,time')
        for r in reader:
            x,y,z,t=(float(r[k]) for k in reader.fieldnames)
            require(0<=t<end,'Время выпуска должно находиться в пределах шага GWF, не включая конец')
            rows.append((x,y,z,t))
    require(rows,'Нет точек выпуска')
    points=np.array(rows,dtype=np.float64)
    require(np.isfinite(points).all() and len(np.unique(points[:,3]))<=32,'Нужны конечные координаты и до 32 моментов выпуска')
    indices=[]
    for a,v in zip(edges,points.T[:3]):
        k=np.searchsorted(a,v)-1
        require(np.all((k>=0)&(k<len(a)-1)),'Точка вне расчётной сетки')
        margin=1.e-9*(a[k+1]-a[k])
        require(np.all((v>a[k]+margin)&(v<a[k+1]-margin)),'Точки выпуска должны быть строго внутри ячеек')
        indices.append(k)
    col,iy,iz=indices
    cell=((len(edges[2])-2-iz)*nr+(nr-1-iy))*nc+col
    return np.column_stack((points,cell))


def load(folder,source,porosity):
    require(math.isfinite(porosity) and 0<porosity<=1,'Пористость должна быть больше 0 и не выше 1')
    d=Path(folder).resolve()
    work=d/'model'
    require((d/'result.json').is_file(),'Выберите папку прямого расчёта, содержащую result.json')
    report=json.loads((d/'result.json').read_text())
    link=report.get('tracking_inputs')
    require(report['status']=='done' and report.get('normal_termination') and link,
            'Нужен новый успешный прямой расчёт GWF с DIS6, CHD, GRB, HDS и CBC без STO, GNC, BUY и дополнительных пакетов.')
    def file(name):
        p=(work/local(name)).resolve()
        require(p.is_relative_to(work.resolve()) and name in link['sha256'] and p.is_file(),'Нет входа '+name)
        return p
    for name,h in link['sha256'].items():require(digest(file(name))==h,'Файл изменён после расчёта — '+name)
    paths={k:file(s) for k,s in link['paths'].items()}
    def find(path,key):
        for row in path.read_bytes().splitlines():
            a=tokens(row)
            if a and a[0].upper()==key:return file(str(local(a[1])))
        raise ValueError('Нет '+key)
    def text(p):
        return '\n'.join(row.split('#')[0] for row in p.read_text(encoding='utf-8-sig').splitlines()).upper()
    nam=find(file('mfsim.nam'),'GWF6')
    td=text(find(file('mfsim.nam'),'TDIS6'))
    dis=text(find(nam,'DIS6'))
    npf=text(find(nam,'NPF6'))
    require(not re.search(r'\b(NEWTON|XT3D|REWET|TVK6|TIMEARRAYSERIES|VARIABLECV|DEV_\w+)\b',text(nam)+npf),
            'Непроверенная опция GWF/NPF')
    require(re.search(r'(?m)^\s*NPER\s+1\s*$',td),'Нужен один период')
    per=re.search(r'BEGIN\s+PERIODDATA\s+(\S+)\s+1\s+(\S+)\s+END\s+PERIODDATA',td)
    require(per is not None and 'ATS6' not in td,'Нужен один шаг времени без ATS')
    units=re.search(r'\bTIME_UNITS\s+(\w+)',td)
    length=re.search(r'\bLENGTH_UNITS\s+(\w+)',dis)
    require(units and length and units[1] in ('SECONDS','MINUTES','HOURS','DAYS','YEARS') and
            length[1] in ('METERS','FEET','CENTIMETERS'),'Задайте TIME_UNITS и LENGTH_UNITS в модели')
    g=grid(paths['grid'])
    nl,nr,nc,n=[g[s] for s in ('NLAY','NROW','NCOL','NCELLS')]
    require(n==nl*nr*nc and n>0 and g['ANGROT']==0 and np.all(g['IDOMAIN']==1)
            and not g['ICELLTYPE'].any(),'Только неповёрнутая активная напорная DIS6 без масок')
    h,end=heads(paths['head'],nl,nr,nc)
    require(math.isclose(float(per[1].replace('D','E')),end,rel_tol=1e-10),'Время TDIS не совпадает с HDS')
    b=budget(paths['budget'],g,end)
    levels=np.vstack((g['TOP'],g['BOTM'].reshape(nl,-1)))
    require(np.all(levels==levels[:,:1]) and np.all(np.diff(levels[:,0])<0),'Требуются горизонтальные слои конечной толщины')
    require(np.isfinite(h).all() and np.all((h>=levels[:-1].ravel())&(h<1.e20)),'Обнаружены сухие или неполные ячейки')
    edges=(g['XORIGIN']+np.r_[0.,np.cumsum(g['DELR'])],
           g['YORIGIN']+np.r_[0.,np.cumsum(g['DELC'][::-1])],levels[::-1,0])
    require(all(np.all(np.diff(a)>0) for a in edges),'Неверный размер ячейки')
    pts=release(source,edges,end,nr,nc)
    ia,ja=g['IA']-1,g['JA']-1
    q=b['FLOW-JA-FACE']
    require(ia[0]==0 and ia[-1]==len(ja)==len(q) and len(ia)==n+1 and np.all(np.diff(ia)>0)
            and np.all((ja>=0)&(ja<n))
            and np.isfinite(q).all() and np.array_equal(ja[ia[:-1]],np.arange(n)),'Не согласованы IA, JA и FLOW-JA-FACE')
    ids=np.arange(n).reshape(nl,nr,nc)
    nb=np.full((n,6),-1,dtype=np.int32)
    faces=np.zeros((n,6))
    for axis,low,high in [(2,0,1),(1,3,2),(0,5,4)]:
        seq=np.moveaxis(ids,axis,0)
        nb[seq[:-1],high]=seq[1:]
        nb[seq[1:],low]=seq[:-1]
    require(np.array_equal((nb>=0).sum(axis=1)+1,np.diff(ia)),'Неподдерживаемая связность DIS6')
    # Budget entry (i,j) is positive into i. Match actual JA, not an assumed order.
    assigned=np.zeros(nb.shape,dtype=bool)
    for slot in range(1,7):
        ii=np.flatnonzero(np.diff(ia)>slot)
        ix=ia[ii]+slot
        eq=nb[ii,:]==ja[ix,None]
        require(np.all(eq.sum(axis=1)==1),'Не найдена общая грань DIS6')
        faces[ii,np.argmax(eq,axis=1)]=q[ix]
        assigned[ii,np.argmax(eq,axis=1)]=True
    require(np.array_equal(assigned,nb>=0),'Повтор или пропуск грани в JA')
    scale=float(np.abs(faces).max())
    require(scale>0,'Поток отсутствует')
    tol=scale*1e-9
    for j in range(6):
        ii=np.flatnonzero(nb[:,j]>=0)
        require(np.all(np.abs(faces[ii,j]+faces[nb[ii,j],j^1])<=tol),'Нарушена парность расходов FLOW-JA-FACE')
    residual=np.max(np.abs(faces.sum(axis=1)+b['CHD']))
    require(residual<=scale*1e-6,'Локальный водный баланс не прошёл проверку')
    faces[np.abs(faces)<scale*1e-12]=0
    sinks=b['CHD'] < -tol
    require(sinks.any() and not (faces[sinks]<-tol).any() and not (faces[b['CHD']>tol]>tol).any(),
            'Нет сильного стока либо обнаружен слабый сток/источник')
    require(not np.any(abs(b['CHD'][pts[:,4].astype(int)])>tol),'Не выпускайте частицы в CHD')
    indices=(ids.ravel()%nc,nr-1-ids.ravel()//nc%nr,nl-1-ids.ravel()//(nc*nr))
    geom=np.column_stack([v for a,k in zip(edges,indices) for v in (a[k],a[k+1])])
    dx,dy,dz=(geom[:,1::2]-geom[:,::2]).T
    area=np.column_stack((dy*dz,dx*dz,dx*dy))
    speed=faces*np.array([1,-1,1,-1,1,-1])/(np.repeat(area,2,axis=1)*porosity)
    require(np.isfinite(speed).all(),'Нечисловые скорости')
    return SimpleNamespace(g=g,paths=paths,points=pts,porosity=porosity,end=end,time_unit=units[1],
        length_unit=length[1],geometry=np.column_stack((geom,speed)),nb=nb,sink=sinks.astype('i4'),
        max_balance=float(residual),link=link,levels=levels[:,0])
