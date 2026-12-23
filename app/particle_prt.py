"""Native MF6 PRT reference for exactly the same release CSV and FMI files."""
import csv, subprocess, time
import numpy as np
from calibration import BIN, require


def compute(c,metrics,d):
    t=time.perf_counter()
    ref=d/'native'
    ref.mkdir()
    def write(name,s):
        (ref/name).write_text(s.strip()+'\n',encoding='ascii')
    write('tracks.ems','')
    g=c.g
    nl,nr,nc=[g[s] for s in ('NLAY','NROW','NCOL')]
    write('mfsim.nam','''BEGIN OPTIONS
END OPTIONS
BEGIN TIMING
 TDIS6 flow.tdis
END TIMING
BEGIN MODELS
 PRT6 tracks.nam tracks
END MODELS
BEGIN EXCHANGES
END EXCHANGES
BEGIN SOLUTIONGROUP 1
 EMS6 tracks.ems tracks
END SOLUTIONGROUP''')
    write('flow.tdis',f'''BEGIN OPTIONS
 TIME_UNITS {c.time_unit}
END OPTIONS
BEGIN DIMENSIONS
 NPER 1
END DIMENSIONS
BEGIN PERIODDATA
 {c.end:.17g} 1 1
END PERIODDATA''')
    def array(a):
        return '\n'.join(' '.join(format(v,'.17g') for v in a[i:i+8]) for i in range(0,len(a),8))
    bot='\n'.join(f' CONSTANT {value:.17g}' for value in c.levels[1:])
    write('tracks.dis',f'''BEGIN OPTIONS
 NOGRB
 LENGTH_UNITS {c.length_unit}
END OPTIONS
BEGIN DIMENSIONS
 NLAY {nl}
 NROW {nr}
 NCOL {nc}
END DIMENSIONS
BEGIN GRIDDATA
 DELR
 INTERNAL FACTOR 1
{array(g['DELR'])}
 DELC
 INTERNAL FACTOR 1
{array(g['DELC'])}
 TOP
 CONSTANT {c.levels[0]:.17g}
 BOTM LAYERED
{bot}
END GRIDDATA''')
    write('tracks.mip',f'BEGIN GRIDDATA\n POROSITY\n CONSTANT {c.porosity:.17g}\nEND GRIDDATA')
    write('tracks.oc','''BEGIN OPTIONS
 TRACKCSV FILEOUT native.csv
 TRACK_RELEASE
 TRACK_EXIT
 TRACK_TERMINATE
END OPTIONS''')
    # Only read binary files proven to belong to this forward simulation.
    fmi=['BEGIN PACKAGEDATA']
    for key in ('grid','head','budget'):
        name=str(c.paths[key])
        require(name.isascii() and '"' not in name and len(name)<240,'Для PRT нужен короткий путь латиницей к файлам GWF')
        fmi.append(f' GWF{key.upper()} FILEIN "{name}"')
    write('tracks.fmi','\n'.join(fmi+['END PACKAGEDATA']))
    names=[]
    groups=[]
    for ix,rt in enumerate(np.unique(c.points[:,3]),1):
        group=np.flatnonzero(c.points[:,3]==rt)
        groups.append(group)
        names.append(f' PRP6 seed{ix}.prp seed{ix}')
        with (ref/f'seed{ix}.prp').open('w') as f:
            print('BEGIN OPTIONS\n EXTEND_TRACKING\nEND OPTIONS\nBEGIN DIMENSIONS',file=f)
            print(f' NRELEASEPTS {len(group)}\n NRELEASETIMES 1\nEND DIMENSIONS\nBEGIN PACKAGEDATA',file=f)
            for j,index in enumerate(group,1):
                x,y,z,_,cell=c.points[index]
                k,rc=divmod(int(cell),nr*nc)
                r,col=divmod(rc,nc)
                print(f' {j} {k+1} {r+1} {col+1} {x-g["XORIGIN"]:.17g} {y-g["YORIGIN"]:.17g} {z:.17g}',file=f)
            print(f'END PACKAGEDATA\nBEGIN RELEASETIMES\n {rt:.17g}\nEND RELEASETIMES',file=f)
    write('tracks.nam','BEGIN OPTIONS\nEND OPTIONS\nBEGIN PACKAGES\n DIS6 tracks.dis\n MIP6 tracks.mip\n'+
          '\n'.join(names)+'\n OC6 tracks.oc\n FMI6 tracks.fmi\nEND PACKAGES')
    metrics.update(backend='MODFLOW 6.8.2 PRT (CPU)',setup_s=time.perf_counter()-t)
    t=time.perf_counter()
    with (ref/'console.log').open('wb') as f:
        p=subprocess.run([BIN/'mf6.exe'],cwd=ref,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    metrics['native_s']=time.perf_counter()-t
    text=(ref/'console.log').read_text(errors='replace')
    require(p.returncode==0 and 'Normal termination of simulation' in text,'PRT — '+text[-600:])
    with (ref/'native.csv').open() as f:
        reader=csv.DictReader(f)
        block=[]
        for r in reader:
            reason=int(r['ireason'])
            code=int(r['istatus'])
            require((reason,code) in ((0,1),(1,1),(3,5)),f'Неподдерживаемое событие PRT {reason}, статус {code}')
            index=groups[int(r['iprp'])-1][int(r['irpt'])-1]
            block.append((index+1,float(r['x'])+g['XORIGIN'],float(r['y'])+g['YORIGIN'],
                          float(r['z']),float(r['t']),int(r['icell'])-1,5 if reason==3 else reason))
            if len(block)>=32768:
                yield np.asarray(block)
                block=[]
        if block:yield np.asarray(block)
