"""One private Windows mapping per active MF6 simulation."""
import json, mmap, os, secrets, socket
from pathlib import Path
import numpy as np
from batch_matrix import OrderedMatrix


def buffers(mem,n,m):
    return (np.ndarray(m,'d',mem),np.ndarray(n,'d',mem,8*m),
            np.ndarray(m,'i',mem,8*(m+n)),np.ndarray(n+1,'i',mem,8*(m+n)+4*m))


class Client:
    def __init__(self):
        self.sock = None
        self.stats = {}
        self.matrix = OrderedMatrix()
        self.phase = Path('batch_phase.txt')

    def solve(self,a,r,tol):
        self.matrix.prepare(a)
        return self.solve_prepared(r,tol)

    def solve_prepared(self,r,tol):
        a = self.matrix.raw
        n,m = len(r),a.nnz
        if self.sock is None:
            ep=json.loads(Path('../batch.json').read_text())
            name='PEST_'+secrets.token_hex(16)
            self.mem=mmap.mmap(-1,12*(n+m)+4,tagname=name)
            self.data,self.rhs,self.ja,self.ia=buffers(self.mem,n,m)
            self.sock=socket.create_connection(('127.0.0.1',ep['port']),timeout=float(os.environ.get('PESTGPU_BATCH_TIMEOUT','300')))
            self.f=self.sock.makefile('rb')
            self.sock.sendall(f"{ep['key']} {name} {n} {m}\n".encode())
        elif len(self.rhs)!=n or len(self.data)!=m:
            raise ValueError('MF6 matrix dimensions changed within a simulation')
        same=self.matrix.diagonal_only(r)
        if same:
            self.data[:n]=self.matrix.diag
        else:
            self.data[:]=a.data
            self.ja[:]=a.indices
            self.ia[:]=a.indptr
        self.rhs[:]=r
        self.sock.sendall(b'D\n' if same else b'A\n')
        first = not self.stats
        if first:self.phase.write_text('ready')
        ans=json.loads(self.f.readline(4096))
        self.stats=ans['stats']
        if first:self.phase.write_text('active')
        self.matrix.sent=True
        self.stats['csr_reused']=bool(self.matrix.reused)
        return self.rhs.copy(),ans['it'],ans['types']

    def close(self):
        if self.sock:
            self.sock.sendall(b'Q\n')
            self.f.close()
            self.sock.close()
