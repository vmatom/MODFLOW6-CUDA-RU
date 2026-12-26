"""Persist completed calibrations independently of the large working directories."""
import csv, json, subprocess, tempfile, shutil, sys
from pathlib import Path
from run_folders import calibration_start
import win32event
from gpu_control import token

APP = Path(__file__).resolve().parent
ROOT = APP.parent
OUT = ROOT / 'outputs'
BOOK = OUT / 'Результаты.xlsx'
HEAD = ['Запуск', 'Модель', 'Агенты PEST', 'Лимит заданий GPU', 'Время расчёта',
        'Прогоны GPU', 'Агенты в конце', 'Лимит GPU в конце', 'Папка запуска',
        'Режим GPU', 'Лимит процессов GPU', 'Лимит матриц в пакете',
        'Ожидание пакета, с', 'Матриц в среднем']

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def collect():
    ledger = OUT / 'history.json'
    rows = read(ledger) if ledger.exists() else {}
    for row in rows.values():
        if len(row)==9:
            row.extend(['Обычный', row[3]])
        if len(row)==11:
            row.append(5 if row[9]=='Пакетный' else None)
    for result in (ROOT / 'runs').glob('*/result.json'):
        d = result.parent
        if d.name in rows:
            continue
        try:
            c, r = read(d/'settings.json'), read(result)
            if c.get('check') or (d/'failure.txt').exists() or (d/'stop.request').exists():
                continue
            limits = read(d/'gpu_limit.json') if (d/'gpu_limit.json').exists() else c
            start = calibration_start(d)
            model = Path(c['pst']).name
            if model.startswith(('=', '+', '-', '@')):
                model = "'" + model
            # Older launchers (including jobs paused during upgrade) log wall time.
            seconds=r['seconds'] if 'paused_seconds' in r else max(0.,r['seconds']-limits.get('paused_seconds',0.))
            rows[d.name] = [start.isoformat(), model, c['agents'], c['slots'], seconds,
                            r.get('opencl_runs',r.get('cuda_runs')), limits['agents'], limits['slots'], d.name,
                            'Radeon OpenCL' if c.get('backend')=='opencl' else f"Асинхронный ×{c.get('batch_lanes',2)}" if c.get('async_batches') else 'Пакетный' if c.get('batch') else 'Обычный',
                            1 if c.get('batch') else c['slots'],
                            c.get('batch_size',5) if c.get('batch') else None]
        except (OSError, KeyError, ValueError, TypeError) as exc:
            print(d.name, exc)
    for row in rows.values():
        if len(row)!=12:continue
        wait=mean=None
        if row[9]=='Пакетный' or row[9].startswith('Асинхронный ×'):
            folder=ROOT/'runs'/row[8]
            config=folder/'batch_config.json'
            wait=read(config)['batch_wait'] if config.exists() else .15
            log=folder/'batch.log'
            if log.exists():
                counts=[int(fields[0]) for line in log.read_text(errors='ignore').splitlines()
                        if len(fields:=line.split())==4 and fields[0].isdigit() and fields[1] in ('0','1')]
                if counts:mean=sum(counts)/len(counts)
        row.extend([wait,mean])
    tmp = ledger.with_suffix('.tmp')
    tmp.write_text(json.dumps(rows), encoding='utf-8')
    tmp.replace(ledger)
    return sorted(rows.values(), key=lambda row: row[0])

def export(rows, preview=False):
    """Write a local Excel workbook using the Python standard library."""
    from zipfile import ZipFile, ZIP_DEFLATED
    from xml.sax.saxutils import escape
    import re, math
    base='http://schemas.openxmlformats.org/'
    doc=base+'officeDocument/2006/relationships'
    ns=base+'spreadsheetml/2006/main'
    types='application/vnd.openxmlformats-officedocument.spreadsheetml.'
    def rel(*items):
        return '<Relationships xmlns="'+base+'package/2006/relationships">'+''.join(
            f'<Relationship Id="rId{i}" Type="{doc}/{kind}" Target="{path}"/>' for i,(kind,path) in enumerate(items,1))+'</Relationships>'
    def cell(k,r,value):
        pos=chr(65+k)+str(r)
        if value is None:return ''
        if isinstance(value,(float,int)) and math.isfinite(value):
            n=value/86400 if k==4 else value
            return f'<c r="{pos}" s="{2 if k==4 else 0}"><v>{n}</v></c>'
        clean=escape(re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value)))
        return f'<c r="{pos}" s="{int(r==1)}" t="inlineStr"><is><t xml:space="preserve">{clean}</t></is></c>'
    widths=(24,32,18,26,20,18,19,23,36,23,26,28,23,24)
    cols=''.join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i,w in enumerate(widths,1))
    body=''.join(f'<row r="{r}" ht="{26 if r==1 else 19}" customHeight="1">'+''.join(cell(k,r,v) for k,v in enumerate(row))+'</row>' for r,row in enumerate([HEAD,*rows],1))
    temp=BOOK.with_suffix('.xlsx.tmp')
    try:
        with ZipFile(temp,'w',compression=ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml', f'<Types xmlns="{base}package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{types}sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="{types}worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="{types}styles+xml"/></Types>')
            z.writestr('_rels/.rels',rel(('officeDocument','xl/workbook.xml')))
            z.writestr('xl/workbook.xml', f'<workbook xmlns="{ns}" xmlns:r="{doc}"><sheets><sheet name="{BOOK.stem}" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels',rel(('worksheet','worksheets/sheet1.xml'),('styles','styles.xml')))
            z.writestr('xl/styles.xml',f'''<styleSheet xmlns="{ns}">
<numFmts count="1"><numFmt numFmtId="164" formatCode="[h]:mm:ss"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF134E5E"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>''')
            z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{ns}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>{cols}</cols><sheetData>{body}</sheetData><autoFilter ref="A1:N{1+len(rows)}"/></worksheet>')
        temp.replace(BOOK)
    finally:
        temp.unlink(missing_ok=True)


def refresh(preview=False):
    gate = win32event.CreateMutex(None,False,'PEST_results_'+token(ROOT))
    if win32event.WaitForSingleObject(gate,120000) not in (0,128):
        raise TimeoutError('Журнал занят')
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        rows = collect()
        try:
            with BOOK.with_suffix('.csv').open('w',encoding='utf-8-sig',newline='') as f:
                writer = csv.writer(f,delimiter=';')
                writer.writerow(HEAD)
                for row in rows:
                    h, rest = divmod(round(row[4]),3600)
                    writer.writerow([*row[:4], f'{h:02}:{rest//60:02}:{rest%60:02}', *row[5:]])
        except PermissionError:
            print('CSV занят')
        export(rows,preview)
    finally:
        win32event.ReleaseMutex(gate)

if __name__ == '__main__':
    refresh('--preview' in sys.argv)
    if '--open' in sys.argv:
        import os
        try:os.startfile(BOOK)
        except OSError:os.startfile(OUT)
