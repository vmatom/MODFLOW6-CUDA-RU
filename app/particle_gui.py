"""Tracking launcher for the checked steady-state DIS subset."""
import json,math,os,subprocess,time
from run_folders import new_run
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog,messagebox
from calibration import APP,PY,ROOT,require
from gpu_control import save


def launch(flow,seeds,dest,mode,porosity):
    require(flow and seeds and dest,'Укажите расчёт, файл выпуска и папку результатов')
    flow=Path(flow).resolve()
    if flow.name.lower()=='model' and not (flow/'result.json').exists():flow=flow.parent
    require((flow/'result.json').is_file(),'Нужен каталог результатов прямого расчёта с result.json')
    seeds=Path(seeds).resolve()
    require(seeds.suffix.lower()=='.csv' and seeds.is_file(),'Выберите CSV с координатами x,y,z,time')
    require(math.isfinite(porosity) and 0<porosity<=1,'Введите эффективную пористость от 0 до 1, исключая 0')
    out=Path(dest).resolve()
    require(not out.is_relative_to(flow),'Выберите папку вне расчёта GWF')
    result=json.loads((flow/'result.json').read_text(encoding='utf-8'))
    d=new_run(out,result.get('source'),mode=mode)
    save(d/'request.json',dict(flow=str(flow),seeds=str(seeds),porosity=porosity,mode=mode))
    with (d/'launcher.log').open('wb') as log:
        p=subprocess.Popen([PY,'-E','-s',APP/'particle_run.py'],cwd=d,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    return d,p


class Tracking(tk.Toplevel):
    def __init__(self,parent,flow=None,default='gpu'):
        super().__init__(parent)
        self.title('MODFLOW 6   •   Трассировка частиц')
        self.transient(parent)
        from ui_help import window_icon
        window_icon(self)
        self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.flow=tk.StringVar(value=str(flow or ''))
        self.seeds=tk.StringVar()
        self.dest=tk.StringVar(value=str(ROOT/'track_runs'))
        self.mode=tk.StringVar(value=default)
        self.porosity=tk.StringVar(value='0,25')
        self.status=tk.StringVar(value='Выберите папку прямого расчёта с result.json и CSV точек выпуска.')
        self.info=tk.StringVar()
        self.proc=self.folder=None
        self.stopping=False
        body=ttk.Frame(self,padding=(20,16))
        body.pack(fill='both',expand=True)
        body.columnconfigure(1,weight=1)
        ttk.Label(body,text='Трассировка частиц',font=('Segoe UI',15,'bold')).grid(row=0,column=0,columnspan=3,sticky='w')
        ttk.Label(body,wraplength=725,text='Стационарная напорная DIS6, один шаг, без слабых стоков. Нужен новый прямой расчёт с GRB, HDS, CBC, SAVE_SATURATION, SAVE_FLOWS и SAVE_SPECIFIC_DISCHARGE.').grid(row=1,column=0,columnspan=3,sticky='w',pady=8)
        self.locked=[]
        for i,(title,v) in enumerate([('Расчёт GWF',self.flow),('Точки CSV',self.seeds),('Результаты',self.dest)],2):
            ttk.Label(body,text=title).grid(row=i,column=0,sticky='w',padx=(0,10))
            entry=ttk.Entry(body,textvariable=v,width=60)
            entry.grid(row=i,column=1,sticky='ew',pady=3)
            btn=ttk.Button(body,text='Выбрать…',command=lambda var=v:self.pick(var))
            btn.grid(row=i,column=2,padx=(8,0))
            self.locked.extend((entry,btn))
        ttk.Label(body,text='CSV с заголовком x,y,z,time. Используйте единицы длины и времени модели, десятичную точку и координаты внутри ячейки. Каждая строка задаёт одну частицу.',wraplength=725).grid(row=5,column=0,columnspan=3,sticky='w',pady=6)
        top=ttk.Frame(body)
        top.grid(row=6,column=0,columnspan=3,sticky='w',pady=6)
        ttk.Label(top,text='Эффективная пористость').pack(side='left')
        entry=ttk.Entry(top,width=7,textvariable=self.porosity)
        entry.pack(side='left',padx=(8,14))
        self.locked.append(entry)
        for text,mode in [('CPU · MF6 PRT','cpu'),('NVIDIA CUDA','gpu'),('Radeon OpenCL','opencl')]:
            b=ttk.Radiobutton(top,text=text,variable=self.mode,value=mode)
            b.pack(side='left',padx=6)
            self.locked.append(b)
        ttk.Label(body,textvariable=self.status,wraplength=725,style='Title.TLabel').grid(row=7,column=0,columnspan=3,sticky='w',pady=5)
        ttk.Label(body,textvariable=self.info,wraplength=725).grid(row=8,column=0,columnspan=3,sticky='w',pady=6)
        action=ttk.Frame(body)
        action.grid(row=9,column=0,columnspan=3,sticky='ew',pady=(10,0))
        self.run=ttk.Button(action,text='Запустить трассировку',command=self.start,style='Run.TButton')
        self.locked.append(self.run)
        self.stop=ttk.Button(action,text='Остановить',state='disabled',command=self.halt)
        self.open=ttk.Button(action,text='Открыть результаты',state='disabled',command=lambda:os.startfile(self.folder))
        for w in [self.run,self.stop,self.open]:w.pack(side='left',padx=(0,7))
        ttk.Button(action,text='Закрыть',command=self.close).pack(side='right')
        self.focus_set()

    def pick(self,var):
        if var is self.seeds:path=filedialog.askopenfilename(parent=self,filetypes=[('CSV','*.csv')])
        else:path=filedialog.askdirectory(parent=self)
        if path:var.set(path)

    def start(self):
        if self.proc:return
        try:
            self.started=time.perf_counter()
            self.folder,self.proc=launch(self.flow.get().strip(),self.seeds.get().strip(),self.dest.get().strip(),
                                         self.mode.get(),float(self.porosity.get().replace(',','.')))
        except Exception as exc:
            self.status.set(str(exc))
            return
        self.stopping=False
        self.info.set(str(self.folder))
        self.open.configure(state='normal')
        self.stop.configure(state='normal')
        for w in self.locked:w.configure(state='disabled')
        self.poll()

    def halt(self):
        if self.proc and self.proc.poll() is None:
            self.stopping=True
            self.proc.terminate()

    def poll(self):
        rc=self.proc.poll()
        try:s=json.loads((self.folder/('state.json' if rc is None else 'result.json')).read_text())
        except (ValueError,OSError):s={}
        if rc is None:
            self.status.set(f"{time.perf_counter()-self.started:.1f} с   ·   "+s.get('message','Подготовка'))
            self.after(150,self.poll)
            return
        self.proc=None
        for w in self.locked:w.configure(state='normal')
        self.stop.configure(state='disabled')
        if self.stopping and s.get('status')!='done':
            s=dict(status='stopped',message='Трассировка остановлена. Промежуточные файлы не проверены.')
            save(self.folder/'result.json',s)
            save(self.folder/'state.json',s)
        self.status.set(s.get('message','Ошибка процесса. См. launcher.log'))
        if s.get('status')=='done':
            v=s['metrics']
            extra=(f"Ядро GPU {v['kernel_s']*1000:.3f} мс   ·   обмен {(v['h2d_s']+v['d2h_s'])*1000:.2f} мс"
                   if 'kernel_s' in v else f"MF6 PRT {v['native_s']:.3f} с")
            self.info.set(f"Всего {v['total_s']:.3f} с   ·   {extra}\n{self.folder/'pathlines.csv'}")

    def close(self):
        if self.proc:messagebox.showinfo('Трассировка','Дождитесь завершения или остановите трассировку.',parent=self)
        else:
            self.destroy()
            if isinstance(self.master,tk.Toplevel):self.master.grab_set()
