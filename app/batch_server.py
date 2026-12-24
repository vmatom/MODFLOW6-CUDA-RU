"""Persistent CUDA context shared by DIS6 simulations within a single PEST job."""
import json, mmap, secrets, socket, time, sys, traceback, threading, os
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from contextlib import ExitStack
from pathlib import Path
import numpy as np
import torch
from scipy.sparse import csr_matrix
from batch_client import buffers
from batch_solver import Batch
from graph_solver import GraphSolver
from torch_solver import solve_cuda
from gpu_control import save

TOL=1e-7

class Model:
    def __init__(self,conn,stack,key):
        self.conn=stack.enter_context(conn)
        conn.settimeout(60)
        self.stream=stack.enter_context(conn.makefile('rb'))
        auth,name,n,m=self.stream.readline(200).decode().split()
        if not secrets.compare_digest(auth,key):raise ValueError('Invalid job token')
        n,m=int(n),int(m)
        mem=stack.enter_context(mmap.mmap(-1,12*(n+m)+4,tagname=name))
        self.data,self.r,self.ja,self.ia=buffers(mem,n,m)
        self.single=GraphSolver()

    def receive(self):
        cmd=self.stream.readline(3)
        if cmd in (b'',b'Q\n'):return None
        if cmd==b'A\n':
            n=len(self.r)
            self.a=csr_matrix((self.data.copy(),self.ja.copy(),self.ia.copy()),shape=(n,n))
            self.a.sort_indices()
            self.pos=np.flatnonzero(self.a.indices==np.repeat(np.arange(n),np.diff(self.a.indptr)))
        elif cmd==b'D\n':
            self.a.data[self.pos]=self.data[:len(self.r)]
        else:raise ValueError('Invalid request')
        return cmd

def process(group,lane=0,seq=0):
    cycle=None
    step=0
    while group:
        waiting=time.perf_counter()
        pending=[]
        for model in group:
            cmd=model.receive()
            if cmd is not None:pending.append(model)
            if cmd!=b'D\n':cycle=None
        group=pending
        if not group:return
        start=time.perf_counter()
        step+=1
        rhs=[g.r for g in group]
        packed=False
        if len(group)>1:
            try:
                if cycle is None:cycle=Batch([g.a for g in group],rhs)
                cycle.update([g.a.data[g.pos] for g in group])
                x,steps=cycle.solve(rhs,TOL)
                # Roundoff in the recurrence may hide a larger true residual.
                # Refine against the original matrices before individual fallback.
                residuals=[g.r-g.a@v for g,v in zip(group,x)]
                bad=[i for i,r in enumerate(residuals) if np.max(np.abs(r))>TOL]
                if bad:
                    delta,extra=cycle.solve(residuals,TOL*.05)
                    for j in bad:
                        if extra[j]:
                            x[j]+=delta[j]
                            steps[j]+=extra[j]
                packed=True
            except (RuntimeError,ValueError):
                traceback.print_exc()
                cycle=None
        retries=0
        for i,g in enumerate(group):
            if not packed:
                dx,it,types=g.single.solve(g.a,g.r,TOL)
            elif steps[i] and np.max(np.abs(g.r-g.a@x[i]))<=TOL:
                dx,it,types=x[i],steps[i],['torch.cuda','pcg','batch-vcycle','torch.float64',torch.cuda.get_device_name()]
            else:
                retries+=1
                dx,it,types=solve_cuda(g.a,g.r,TOL)
            g.r[:]=dx
            g.conn.sendall((json.dumps(dict(it=it,types=types,stats=dict(batch=len(group),packed=packed,
                           lane=lane,group=seq,step=step)))+'\n').encode())
        finished=time.perf_counter()
        with log_lock:
            print(len(group),int(packed),retries,round(finished-start,4),flush=True)
            if lane or 'PESTGPU_TUNE_FRACTION' in os.environ:
                with open('pipeline.jsonl','a') as log:
                    print(json.dumps(dict(lane=lane,group=seq,step=step,size=len(group),
                                          start=start,end=finished,receive=start-waiting,packed=packed,retries=retries)),file=log)

log_lock=threading.Lock()

def serve(group,stack,free,lane,stream,seq):
    # The group keeps its mappings, matrix hierarchy and stream for its entire
    # simulation. Blocking socket reads in one group never block the other.
    try:
        with stack, torch.cuda.stream(stream):
            process(group,lane,seq)
    except Exception:
        traceback.print_exc()
    finally:
        free.put((lane,stream))

def main(width,wait=.15,lanes=1,baseline=True):
    if width<1 or not 1<=lanes<=10:raise ValueError('Invalid batch settings')
    torch.set_num_threads(1)
    from cuda_profile import require_cuda
    print(require_cuda(torch), flush=True)
    if 'PESTGPU_TUNE_FRACTION' in os.environ:
        torch.cuda.set_per_process_memory_fraction(float(os.environ['PESTGPU_TUNE_FRACTION']))
    free=Queue()
    for i in range(lanes):
        free.put((i+1,torch.cuda.Stream()) if lanes>1 else (0,None))
    key=secrets.token_hex(24)
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=lanes) as pool:
        listener.bind(('127.0.0.1',0))
        listener.listen(128)
        save(Path('batch.json'),dict(port=listener.getsockname()[1],key=key,lanes=lanes))
        seq=0
        while True:
            lane,stream=free.get()
            stack=ExitStack()
            try:
                listener.settimeout(None)
                group=[Model(listener.accept()[0],stack,key)]
                seq+=1
                # PEST sends a single baseline run before parallel derivatives.
                until=time.monotonic()+(.15 if baseline and seq==1 else wait)
                while len(group)<width:
                    listener.settimeout(max(.001,until-time.monotonic()))
                    try:conn=listener.accept()[0]
                    except socket.timeout:break
                    group.append(Model(conn,stack,key))
                if lanes==1:
                    serve(group,stack,free,lane,stream,seq)
                else:
                    pool.submit(serve,group,stack,free,lane,stream,seq)
            except Exception:
                stack.close()
                free.put((lane,stream))
                traceback.print_exc()

if __name__=='__main__':
    main(int(sys.argv[1]),float(sys.argv[2]) if len(sys.argv)>2 else .15,
         int(sys.argv[3]) if len(sys.argv)>3 else 1,'--no-baseline' not in sys.argv)
