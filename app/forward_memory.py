"""Advisory direct-solve VRAM budget. No torch import, device allocation or model execution."""
from functools import lru_cache
from pathlib import Path
import stat
from forward_inputs import local, simulation, tokens

MIB = 1024**2


def _block(path, name):
    # Avoid loading arrays or scanning long vertex tables in the Tk dialog.
    with path.open('rb') as f:
        head = f.read(262144)
    inside = False
    for line in head.removeprefix(b'\xef\xbb\xbf').splitlines():
        row = tokens(line)
        if not row:
            continue
        if inside:
            if row[0].upper() == 'END':
                return
            yield row
        elif len(row)>1 and row[0].upper()=='BEGIN' and row[1].upper()==name:
            inside = True
    raise ValueError('Block missing or larger than preview limit')


def _input(base, name):
    path = base
    for part in local(name).parts:
        path = path/part
        if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Linked input')
    if not path.is_file() or not path.resolve().is_relative_to(base):
        raise ValueError('Nonlocal input')
    return path


def geometry(source):
    """Full declared cells. Estimate DISV edges from a planar grid, before IDOMAIN."""
    sim = simulation(source)
    cells = nz = 0
    disv = False
    for row in _block(sim, 'MODELS'):
        if row[0].upper() not in ('GWF6','GWT6'):
            raise ValueError('Unsupported model')
        model = _input(sim.parent,row[1])
        grids = [r for r in _block(model,'PACKAGES') if r[0].upper() in ('DIS6','DISV6')]
        if len(grids)!=1:
            raise ValueError('Unknown grid')
        grid = _input(sim.parent,grids[0][1])
        dims = {r[0].upper():int(r[1]) for r in _block(grid,'DIMENSIONS')
                if r[0].upper() in ('NLAY','NCPL','NROW','NCOL')}
        layers = dims['NLAY']
        if not all(0<v<=2**31-1 for v in dims.values()):
            raise ValueError('Invalid dimensions')
        if grids[0][0].upper()=='DISV6':
            disv = True
            plane = dims['NCPL']
            horizontal = min(6,plane-1)*plane
        else:
            rows,cols = dims['NROW'],dims['NCOL']
            plane = rows*cols
            horizontal = 2*((rows-1)*cols+(cols-1)*rows)
        cells += plane*layers
        nz += layers*(plane+horizontal) + 2*(layers-1)*plane
    if cells<=0:
        raise ValueError('Empty model')
    return cells,nz,disv


def budget(cells, nz, disv, backend):
    """Approximate extra MiB for one job, excluding other processes.

    CSR has int32 row offsets and indices and FP64 values. Vector counts and
    context allowances are planning heuristics, not hard memory limits.
    """
    matrix = 4*(cells+1) + 12*nz
    vec = 8*cells
    if backend=='opencl':
        # Hybrid SpMV or device PCG, plus driver and compiler overhead.
        low,high = 64+(matrix+2*vec)/MIB, 256+(1.5*matrix+7*vec)/MIB
    else:
        # Krylov work, multiple grid levels, refresh maps, CUDA graph pool,
        # temporary buffers and allocator slack. No per-time-step multiplier.
        low = 192+(2*matrix+16*vec)/MIB
        high = 640+(4*matrix+48*vec)/MIB
        if disv:
            low += (4*nz+4*vec)/MIB
            high += (12*nz+16*vec)/MIB
    return low,high


@lru_cache(maxsize=2)
def _meter(amd):
    if amd:
        from opencl_meter import Counters
        return Counters()
    from tune_metrics import Meter
    return Meter()


def available(backend):
    if backend=='opencl':
        meter = _meter(True)
        # Dedicated counters alone cannot predict shared memory on an iGPU.
        if meter.total<=512:
            return None
        return meter.total,max(0.,meter.total-meter.counters()[1])
    total,free,_ = _meter(False).video()
    return total,free


def preview(source, mode):
    """Return one short UI line and a warning flag. Never gate a launch."""
    if mode=='cpu':
        return 'CPU · для решения в IMS видеопамять не требуется.',False
    if not source:
        return 'Выберите модель для предварительной оценки VRAM.',False
    try:
        cells,nz,disv = geometry(source)
        low,high = budget(cells,nz,disv,mode)
    except (ValueError,OSError,KeyError,IndexError,OverflowError):
        return 'Оценка VRAM недоступна. Проверьте путь к модели и размеры сетки.',False
    def gib(mib):
        return f'{mib/1024:.2f}'.replace('.',',')
    count = f'{cells:,}'.replace(',',' ')
    line = f'VRAM ≈ {gib(low)}–{gib(high)} ГиБ   ·   {count} ячеек'
    try:
        memory = available(mode)
    except Exception:
        memory = None
    if not memory:
        return line+'   ·   свободная память неизвестна',False
    total,free = memory
    line += f'   ·   свободно {gib(free)} из {gib(total)} ГиБ'
    if free<low:
        return line+'   ·   возможна нехватка VRAM',True
    if free<high+max(512,total*.10):
        return line+'   ·   запас VRAM мал',True
    return line,False
