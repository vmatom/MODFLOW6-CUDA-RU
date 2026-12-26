"""Run one native reference or CUDA experiment in an empty output directory."""
import time
START=time.perf_counter()
import os, sys, json, shutil, traceback
from pathlib import Path
from calibration import require
from gpu_control import save
from forward import own_process_tree


def run(d):
    import numpy as np
    from particle_data import load,digest
    cfg=json.loads((d/'request.json').read_text())
    mode=cfg['mode']
    require(mode in ('cpu','gpu','opencl'),'Неизвестный режим трассировки')
    info=dict(status='running',mode=mode)
    def update(s):
        info['message']=s
        info['elapsed']=time.perf_counter()-START
        save(d/'state.json',info)
    update('Проверка GRB, напоров, бюджета и точек выпуска')
    t=time.perf_counter()
    shutil.copyfile(cfg['seeds'],d/'release.csv')
    c=load(cfg['flow'],d/'release.csv',float(cfg['porosity']))
    metrics=dict(prepare_s=time.perf_counter()-t)
    n=len(c.points)
    info.update(metrics=metrics,particles=n,grid=[c.g[k] for k in ('NLAY','NROW','NCOL')],
                time_unit=c.time_unit,length_unit=c.length_unit,porosity=c.porosity,
                max_cell_imbalance=c.max_balance,inputs=c.link,release_sha256=digest(d/'release.csv'))
    est=n*min(4096,2*sum(info['grid'])+10)*(120 if mode in ('gpu','opencl') else 280)
    require(shutil.disk_usage(d).free>est+512*2**20,'Недостаточно диска с запасом на траектории')
    if mode in ('gpu','opencl'):
        if mode=='opencl':
            from opencl_amd import compute
        else:
            from particle_cuda import compute
        stream=compute(c,metrics)
        info['kernel_sha256']=digest(Path(__file__).with_name('opencl_track.cl' if mode=='opencl' else 'particle_track.cu'))
        update('Компиляция и интегрирование на GPU')
    else:
        from particle_prt import compute
        stream=compute(c,metrics,d)
        update('Расчёт эталона в MODFLOW 6 PRT')
    count=0
    released=np.zeros(n,dtype='i4')
    terminated=np.zeros(n,dtype='i4')
    csv_s=0.
    partial=d/'pathlines.partial'
    with partial.open('w',encoding='ascii',newline='') as f:
        f.write('particle,x,y,z,time,cell,status\n')
        for b in stream:
            t=time.perf_counter()
            idx=b[:,0].astype('i8')-1
            cell=b[:,5].astype('i8')
            require(np.isfinite(b).all() and (idx>=0).all() and (idx<n).all() and
                    (cell>=0).all() and (cell<len(c.sink)).all(),'Некорректное событие траектории')
            emit=b[:,6]==0
            end=b[:,6]==5
            np.add.at(released,idx[emit],1)
            np.add.at(terminated,idx[end],1)
            require(np.all(c.sink[cell[end]]) and np.allclose(b[emit,1:6],c.points[idx[emit]],atol=1e-10,rtol=1e-12),
                    'Не подтверждён выпуск или завершение в стоке')
            b[:,5]+=1
            np.savetxt(f,b,fmt='%d,%.16g,%.16g,%.16g,%.16g,%d,%d')
            count+=len(b)
            csv_s+=time.perf_counter()-t
            update(f'Событий {count}   ·   завершено {int(terminated.sum())} из {n}')
    require(np.all(released==1) and np.all(terminated==1),'Не все частицы дошли до сильного стока')
    if mode in ('gpu','opencl'):
        require(metrics['particles_on_gpu']==n and metrics['kernel_s']>0,'Нет подтверждения запуска GPU')
    for key,name in c.link['paths'].items():
        require(digest(c.paths[key])==c.link['sha256'][name],'Данные потока изменились во время расчёта')
    partial.rename(d/'pathlines.csv')
    metrics.update(csv_validation_s=csv_s,total_s=time.perf_counter()-START)
    info.update(status='done',events=count,terminated=int(terminated.sum()),
                status_codes={'0':'release','1':'face exit','5':'strong sink'})
    update(f'Завершено {n} из {n}   ·   событий {count}')
    save(d/'result.json',info)


if __name__=='__main__':
    sys.stderr.reconfigure(encoding='utf-8')
    own_process_tree()
    try:run(Path.cwd().resolve())
    except Exception as exc:
        error=dict(status='failed',message=str(exc) or type(exc).__name__,elapsed=time.perf_counter()-START)
        save(Path('result.json'),error)
        save(Path('state.json'),error)
        traceback.print_exc()
        sys.exit(1)
