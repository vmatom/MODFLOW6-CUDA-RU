"""Bulk import of inline DISV geometry, with native parser fallback."""
import ctypes as c
from pathlib import Path
import re
import traceback
import numpy as np

from gpu_assembly import I, read_mesh, view


def parse_blocks(path, nv, nc):
    text = path.read_bytes()
    # Only plain inline numeric tables at the end of the file. Leave OPEN/CLOSE,
    # comments inside tables, includes and other syntax to MODFLOW.
    markers = list(re.finditer(rb"(?im)^[ \t]*(begin|end)[ \t]+(vertices|cell2d)[ \t]*\r?$", text))
    if [(m[1].lower(), m[2].lower()) for m in markers] != [
            (b"begin", b"vertices"), (b"end", b"vertices"),
            (b"begin", b"cell2d"), (b"end", b"cell2d")]:
        return None
    a,b,d,e = markers
    if text[b.end():d.start()].strip() or text[e.end():].strip():
        return None
    vertices = text[a.end():b.start()].strip().splitlines()
    cells = text[d.end():e.start()].strip().splitlines()
    if len(vertices) != nv or len(cells) != nc:
        return None
    def table(lines):
        cols = np.asarray([line.split() for line in lines], dtype=np.float64)
        if not np.isfinite(cols).all():
            raise ValueError("nonfinite geometry")
        return cols
    v = table(vertices)
    if v.shape != (nv, 3) or not np.array_equal(v[:, 0], np.arange(1, nv+1)):
        return None
    ids = []
    header = []
    for row in cells:
        fields = row.split()
        if len(fields) < 7 or int(fields[3]) != len(fields)-4:
            return None
        header.append(fields[:4])
        ids.extend(fields[4:])
    h = np.asarray(header, dtype=np.float64)
    if not np.isfinite(h).all() or not np.array_equal(h[:,0],np.arange(1,nc+1)):
        return None
    idx = np.asarray(ids, dtype=np.int64)
    if idx.size > np.iinfo(np.int32).max or idx.min() < 1 or idx.max() > nv:
        return None
    return v, h, idx


class PolygonReader:
    def __init__(self, lib):
        self.loads = 0
        self.native = 0
        self.probe = c.CFUNCTYPE(I, c.c_void_p, I, I, I)(self.inspect)
        self.callback = type(read_mesh)(self.fill)
        for register, hook in [(lib.register_polygon_probe, self.probe),
                               (lib.register_disv_reader, self.callback)]:
            register.argtypes = [type(hook)]
            register.restype = None
            register(hook)

    def inspect(self, name, length, nv, nc):
        self.tables = None
        try:
            path = Path(c.string_at(name,length).decode("ascii"))
            self.tables = parse_blocks(path, nv, nc)
        except (OSError, ValueError, OverflowError):
            pass
        except BaseException:
            traceback.print_exc()
        if self.tables is None:
            self.native += 1
            return 0
        return self.tables[2].size

    def fill(self, nv, nc, iv, xv, yv, ic, xc, yc, ncv, cv):
        try:
            vertices, cells, indices = self.tables
            for ptr, col in zip((iv,xv,yv),vertices.T):
                view(ptr,nv)[:] = col
            for ptr, col in zip((ic,xc,yc,ncv),cells.T):
                view(ptr,nc)[:] = col
            view(cv,indices.size)[:] = indices
            self.tables = None
            self.loads += 1
            return 0
        except BaseException:
            traceback.print_exc()
            return -1
