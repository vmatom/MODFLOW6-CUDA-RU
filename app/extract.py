"""Run ModelMuse extractor; support TEXT / rectangular INTERPOLATE on Windows error 623."""
import csv,subprocess,sys,math
from pathlib import Path

def interpolate(config):
    lines=[s.split() for row in config.read_text().splitlines() if (s:=row.partition('#')[0].strip())]
    def block(name):
        start=lines.index(['BEGIN',name])+1
        return lines[start:lines.index(['END',name])]
    opts=dict(block('OPTIONS'))
    (file,)=block('OBSERVATION_FILES')
    if file[0]!='FILENAME' or file[2]!='TEXT':raise ValueError(file)
    with Path(file[1].strip('"')).open() as f:
        rows={float(row['time']):{k.lower():float(v) for k,v in row.items()} for row in csv.DictReader(f)}
    points={}
    ids=block('IDENTIFIERS')
    for i in range(0,len(ids),3):
        key,loc,obs=ids[i:i+3]
        if (key[0],loc[0],obs[0])!=('ID','LOCATION','OBSNAME'):raise ValueError(key)
        points[obs[1].lower()]=(float(loc[1]),float(loc[2]),rows[float(obs[2])][key[1].lower()])
    result={}
    derived=block('DERIVED_OBSERVATIONS')
    for i in range(0,len(derived),2):
        name,rule=derived[i:i+2]
        if name!=['OBSNAME',name[1],'PRINT'] or rule[0]!='INTERPOLATE' or len(rule)!=7:raise ValueError(rule)
        grid={(x,y):z for x,y,z in (points[k.lower()] for k in rule[3:])}
        x1,x2=sorted({x for x,y in grid})
        y1,y2=sorted({y for x,y in grid})
        x,y=map(float,rule[1:3])
        if not (x1<=x<=x2 and y1<=y<=y2 and all(math.isfinite(z) and abs(z)<1e10 for z in grid.values())):raise ValueError(name)
        u,v=(x-x1)/(x2-x1),(y-y1)/(y2-y1)
        result[name[1]]=sum(grid[a,b]*w*h for a,w in [(x1,1-u),(x2,u)] for b,h in [(y1,1-v),(y2,v)])
    return Path(opts['VALUES']),result

if __name__=='__main__':
    try:
        sys.exit(subprocess.run([Path.cwd()/'Mf6ObsExtractor.exe',sys.argv[1]]).returncode)
    except OSError as exc:
        if exc.winerror!=623:raise
    out,values=interpolate(Path(sys.argv[1]))
    if out.anchor or '..' in out.parts:raise ValueError(out)
    print('WinError 623: using rectangular interpolation',flush=True)
    out.write_text(''.join(f'{key} {value:.15g}\n' for key,value in values.items()))
