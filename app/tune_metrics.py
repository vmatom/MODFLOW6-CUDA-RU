"""Low-overhead Windows and NVML counters. Values are whole-system samples."""
import ctypes as ct
import os, platform, time, winreg, win32process
from pathlib import Path
from calibration import require

MIB=2**20
K=ct.WinDLL('kernel32',use_last_error=True)
class SystemMemory(ct.Structure):
    _fields_=[('size',ct.c_uint),('percent',ct.c_uint)]+[(s,ct.c_uint64) for s in
              'total available page free virtual remaining extended'.split()]

def memory():
    s=SystemMemory()
    s.size=ct.sizeof(s)
    if not K.GlobalMemoryStatusEx(ct.byref(s)):raise ct.WinError(ct.get_last_error())
    return s.total//MIB,s.available//MIB,s.free//MIB

def times():
    i,k,u=ct.c_uint64(),ct.c_uint64(),ct.c_uint64()
    if not K.GetSystemTimes(ct.byref(i),ct.byref(k),ct.byref(u)):raise ct.WinError()
    return i.value,k.value+u.value

def competing():
    K.OpenProcess.restype=ct.c_void_p
    for pid in win32process.EnumProcesses():
        h=ct.c_void_p(K.OpenProcess(0x1000,False,pid))
        if not h:continue
        try:
            buf=ct.create_unicode_buffer(4096)
            if K.QueryFullProcessImageNameW(h,0,buf,ct.byref(ct.c_uint(len(buf)))):
                if Path(buf.value).name.lower() in ('pest_hp.exe','agent_hp.exe','pest.exe','pestpp-glm.exe'):
                    return pid
        finally:K.CloseHandle(h)

class Meter:
    def call(self,name,*args):
        rc=getattr(self.nv,'nvml'+name)(*args)
        require(rc==0,f'Недоступна телеметрия NVIDIA ({name}, код {rc})')

    def __init__(self):
        self.nv=ct.WinDLL(str(Path(os.environ['SystemRoot'])/'System32/nvml.dll'))
        self.call('Init_v2')
        self.gpu=ct.c_void_p()
        count=ct.c_uint()
        self.call('DeviceGetCount_v2',ct.byref(count))
        require(count.value==1 and os.getenv('CUDA_VISIBLE_DEVICES','0')=='0',
                'Для автотеста нужна одна видимая карта NVIDIA с индексом 0')
        self.call('DeviceGetHandleByIndex_v2',0,ct.byref(self.gpu))
        self.last=times()
        def label(name,*args):
            buf=ct.create_string_buffer(128)
            self.call(name,*args,buf,len(buf))
            return buf.value.decode()
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
            cpu=winreg.QueryValueEx(key,'ProcessorNameString')[0].strip()
        total,free,_=self.video()
        self.spec=dict(cpu=cpu,threads=os.cpu_count(),ram=memory()[0],gpu=label('DeviceGetName',self.gpu),
                       uuid=label('DeviceGetUUID',self.gpu),vram=total,driver=label('SystemGetDriverVersion'),
                       os=platform.version())

    def video(self):
        info=(ct.c_uint64*3)()
        self.call('DeviceGetMemoryInfo',self.gpu,ct.byref(info))
        return [v//MIB for v in info]

    def sample(self):
        total,free,commit=memory()
        _,vfree,used=self.video()
        util=(ct.c_uint*2)()
        self.call('DeviceGetUtilizationRates',self.gpu,ct.byref(util))
        i,t=times()
        idle,busy=self.last
        self.last=i,t
        return dict(at=time.time(),cpu=round(max(0,min(100,100*(1-(i-idle)/max(1,t-busy)))),2),
                    gpu=util[0],ram=total-free,vram=used,free=free,vfree=vfree,commit=commit)
