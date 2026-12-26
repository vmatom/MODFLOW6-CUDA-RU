'Windows hardware counters for the first AMD adapter, all processes.'
import ctypes as c
from collections import defaultdict
from tune_metrics import memory, times
import os
P=c.c_void_p
U=c.c_uint
def check(rc):
    if rc: raise OSError(hex(rc & 0xffffffff))
def adapter():
    guid=c.create_string_buffer(bytes.fromhex('ec66717bc721ae44b21ac9ae321ae369'))
    factory=P()
    check(c.WinDLL('dxgi').CreateDXGIFactory(guid,c.byref(factory)))
    def method(obj,index,*args):
        vt=c.cast(obj,c.POINTER(c.POINTER(P)))[0]
        return c.WINFUNCTYPE(c.c_long,P,*args)(vt[index])
    found=[]
    try:
        for i in range(16):
            a=P()
            rc=method(factory,7,U,P)(factory,i,c.byref(a))
            if rc & 0xffffffff == 0x887a0002:break
            check(rc)
            try:
                desc=c.create_string_buffer(512)
                check(method(a,8,P)(a,desc))
                if U.from_buffer(desc,256).value==0x1002:
                    name=c.wstring_at(desc)
                    low,high=U.from_buffer(desc,296).value,U.from_buffer(desc,300).value
                    luid='luid_0x%08x_0x%08x_phys_0'%(high,low)
                    found.append((name,luid,c.c_size_t.from_buffer(desc,272).value/2**20,i))
            finally:
                method(a,2)(a)
    finally:
        method(factory,2)(factory)
    if len(found)!=1:
        raise RuntimeError('AMD monitoring requires exactly one AMD adapter')
    return found[0]


class Item(c.Structure):
    _fields_=[('name',c.c_wchar_p),('status',U),('value',c.c_double)]
class Counters:
    def __init__(self):
        self.name,self.luid,self.total,self.index=adapter()

        self.p=c.WinDLL('pdh')
        self.q=P()
        check(self.p.PdhOpenQueryW(None,0,c.byref(self.q)))
        self.handles=[]
        for path in (r'\GPU Adapter Memory(*)\Dedicated Usage',r'\GPU Adapter Memory(*)\Shared Usage',r'\GPU Engine(*)\Utilization Percentage'):
            h=P()
            check(self.p.PdhAddEnglishCounterW(self.q,path,0,c.byref(h)))
            self.handles.append(h)
        check(self.p.PdhCollectQueryData(self.q))
    def read(self,h):
        size,n=U(),U()
        self.p.PdhGetFormattedCounterArrayW(h,512,c.byref(size),c.byref(n),None)
        buf=c.create_string_buffer(size.value+65536)
        size.value=len(buf)
        check(self.p.PdhGetFormattedCounterArrayW(h,512,c.byref(size),c.byref(n),buf))
        return [(x.name,x.value) for x in (Item*n.value).from_buffer(buf) if x.status<=1 and self.luid in x.name.lower()]
    def counters(self):
        check(self.p.PdhCollectQueryData(self.q))
        dedicated,shared,engines=map(self.read,self.handles)
        if not dedicated or not shared or not engines:raise ValueError('Missing AMD counters')
        sums=defaultdict(float)
        for name,v in engines:sums[name.split('_eng_')[-1]]+=v
        return min(100,max(sums.values())),dedicated[0][1]/2**20

    def __del__(self):
        if getattr(self,'q',None):
            self.p.PdhCloseQuery(self.q)


class AMDMeter(Counters):
    def __init__(self):
        super().__init__()
        self.last=times()
        self.spec=dict(gpu=self.name,vram=self.total,threads=os.cpu_count(),ram=memory()[0],
                       scope='Whole system, busiest AMD engine and dedicated memory')

    def sample(self):
        gpu,vram=self.counters()
        idle,total=self.last
        i,t=self.last=times()
        ram,free,_=memory()
        return dict(cpu=max(0,min(100,100*(1-(i-idle)/max(1,t-total)))),
                    ram=ram-free,gpu=gpu,vram=vram)
