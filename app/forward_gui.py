"""Direct simulation dialog. No PEST settings are read or written here."""
import json, os, subprocess, time
from run_folders import new_run
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from calibration import APP, PY, ROOT, require
from forward_inputs import simulation
from forward_memory import preview
from gpu_control import save


def launch(source,dest,mode):
    src=simulation(source)
    require(dest.strip(),'Выберите каталог результатов')
    out=Path(dest).resolve()
    require(not out.is_relative_to(src.parent),'Выберите каталог результатов вне исходной модели')
    require(mode in ('cpu','gpu','opencl'),'Выберите CPU или GPU')
    folder=new_run(out,src,mode=mode,forward=True)
    save(folder/'request.json',dict(source=str(src),mode=mode))
    with (folder/'launcher.log').open('wb') as log:
        p=subprocess.Popen([PY,'-E','-s',APP/'forward.py'],cwd=folder,stdin=subprocess.DEVNULL,
                           stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    return folder,p


class Direct(tk.Toplevel):
    def __init__(self,parent,model='',default='gpu'):
        super().__init__(parent)
        self.title('MODFLOW 6   •   Прямой расчёт')
        self.transient(parent)
        from ui_help import window_icon
        window_icon(self)
        self.geometry('870x'+str(min(590,self.winfo_screenheight()-95)))
        self.minsize(745,510)
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.proc=self.folder=None
        self.source=tk.StringVar(value=model)
        self.dest=tk.StringVar(value=str(ROOT/'forward_runs'))
        self.mode=tk.StringVar(value=default)
        self.status=tk.StringVar(value='Выберите файл mfsim.nam или папку готовой симуляции.')
        self.note=tk.StringVar()
        self.metrics=tk.StringVar(value='Здесь появятся время и загрузка системы.')
        self.path=tk.StringVar()
        self.locked=[]
        frame=ttk.Frame(self,padding=(20,14))
        frame.pack(fill='both',expand=True)
        frame.columnconfigure(1,weight=1)
        frame.rowconfigure(9,weight=1)
        def line(row,var,**extra):
            w=ttk.Label(frame,textvariable=var,wraplength=790,anchor='w',justify='left',**extra)
            w.grid(row=row,column=0,columnspan=4,sticky='ew',pady=4)
            w.bind('<Configure>',lambda e:w.configure(wraplength=max(240,e.width-5)))
        ttk.Label(frame,text='Прямой расчёт MODFLOW 6',font=('Segoe UI',15,'bold')).grid(row=0,column=0,columnspan=4,sticky='w',pady=(0,10))
        for row,(title,var) in enumerate((('Симуляция',self.source),('Результаты',self.dest)),1):
            ttk.Label(frame,text=title).grid(row=row,column=0,sticky='w',padx=(0,10))
            entry=ttk.Entry(frame,textvariable=var)
            entry.grid(row=row,column=1,sticky='ew',pady=4)
            self.locked.append(entry)
        for row,col,title,how in [(1,2,'Файл…','nam'),(1,3,'Папка…','dir'),(2,2,'Выбрать…','out')]:
            button=ttk.Button(frame,text=title,command=lambda h=how:self.pick(h))
            button.grid(row=row,column=col,columnspan=2 if row==2 else 1,sticky='ew',padx=(6,0))
            self.locked.append(button)
        choice=ttk.Frame(frame)
        choice.grid(row=3,column=0,columnspan=4,sticky='ew',pady=(5,1))
        choice.columnconfigure(0,weight=1)
        modes=ttk.Frame(choice)
        modes.grid(row=0,column=0,sticky='ew')
        for key,name in [('cpu','CPU · IMS'),('gpu','NVIDIA · CUDA'),
                         ('opencl','Radeon · OpenCL') ]:
            w=ttk.Radiobutton(modes,text=name,value=key,variable=self.mode,command=self.explain)
            w.pack(side='left',padx=(0,24))
            self.locked.append(w)
        self.memory_button=ttk.Button(modes,text='Обновить VRAM',command=self.refresh_memory)
        self.memory_button.pack(side='right')
        self.locked.append(self.memory_button)
        self.memory_label=ttk.Label(choice,anchor='w',wraplength=710,justify='left')
        self.memory_label.grid(row=1,column=0,sticky='ew',pady=(3,0))
        self.memory_label.bind('<Configure>',lambda e:self.memory_label.configure(wraplength=max(240,e.width-5)))
        self.memory_timer=None
        self.source.trace_add('write',self.queue_memory)
        self.mode.trace_add('write',self.queue_memory)
        self.queue_memory()
        line(4,self.note)
        self.explain()
        line(5,self.status,style='Title.TLabel')
        self.bar=ttk.Progressbar(frame,maximum=100)
        self.bar.grid(row=6,column=0,columnspan=4,sticky='ew',pady=4)
        line(7,self.metrics)
        line(8,self.path)
        panel=ttk.Frame(frame)
        panel.grid(row=9,column=0,columnspan=4,sticky='nsew',pady=5)
        self.details=tk.Text(panel,wrap='word',height=5,width=52,relief='flat',padx=10,pady=8,
                             font=('Segoe UI',10),foreground='#192f48',state='disabled')
        sc=ttk.Scrollbar(panel,command=self.details.yview)
        sc.pack(side='right',fill='y')
        self.details.configure(yscrollcommand=sc.set)
        self.details.pack(fill='both',expand=True)
        self.show('Каждый запуск создаёт отдельную папку. Напоры, концентрации и бюджеты записываются по настройкам OC. Исходные файлы остаются на месте.')
        controls=ttk.Frame(frame)
        controls.grid(row=10,column=0,columnspan=4,sticky='ew',pady=(8,0))
        self.run=ttk.Button(controls,text='Запустить расчёт',style='Run.TButton',command=self.start)
        self.locked.append(self.run)
        self.cancel=ttk.Button(controls,text='Остановить',state='disabled',command=self.stop)
        self.openbtn=ttk.Button(controls,text='Открыть результаты',state='disabled',command=self.open_folder)
        self.tracking=ttk.Button(controls,text='Трассировка',state='disabled',command=self.track)
        for w in (self.run,self.cancel,self.openbtn,self.tracking):w.pack(side='left',padx=(0,7))
        ttk.Button(controls,text='Закрыть',command=self.close).pack(side='right')
        self.grab_set()
        self.focus_set()

    def queue_memory(self,*args):
        if self.memory_timer is not None:
            self.after_cancel(self.memory_timer)
        self.memory_label.configure(text='Оценка видеопамяти…',foreground='#526579')
        self.memory_timer=self.after(250,self.refresh_memory)

    def refresh_memory(self):
        if self.memory_timer is not None:
            self.after_cancel(self.memory_timer)
            self.memory_timer=None
        if self.proc:return
        mode=self.mode.get()
        self.memory_button.configure(state='disabled' if mode=='cpu' else 'normal')
        text,warn=preview(self.source.get().strip().strip('"'),mode)
        self.memory_label.configure(text=text,foreground='#a93324' if warn else '#195480')

    def destroy(self):
        if getattr(self,'memory_timer',None) is not None:
            self.after_cancel(self.memory_timer)
            self.memory_timer=None
        super().destroy()

    def explain(self):
        if self.mode.get()=='opencl':
            self.note.set('Radeon FP64 · PCG на GPU, для несимметричных систем — BiCGSTAB на CPU с умножением матрицы на GPU.')
            return
        self.note.set('GWF с DIS6 или DISV. Для GWF + GWT на DIS6 проверяем решение каждой модели на CUDA. PRT не поддерживается.'
                      if self.mode.get()=='gpu' else 'Штатный mf6.exe 6.8.2. Одна модель GWF или пара GWF + GWT с отдельными IMS6. Поддерживаются DIS6 и DISV6.')

    def pick(self,how):
        if how=='nam':
            path=filedialog.askopenfilename(parent=self,filetypes=[('MODFLOW 6','mfsim.nam')])
        else:path=filedialog.askdirectory(parent=self)
        if path:(self.dest if how=='out' else self.source).set(path)

    def show(self,text):
        self.details.configure(state='normal')
        self.details.delete('1.0','end')
        self.details.insert('1.0',text)
        self.details.configure(state='disabled')

    def start(self):
        if self.proc:return
        try:self.folder,self.proc=launch(self.source.get().strip().strip('"'),self.dest.get(),self.mode.get())
        except Exception as exc:
            messagebox.showerror('Прямой расчёт',str(exc),parent=self)
            return
        self.started=time.monotonic()
        self.tracking.configure(state='disabled')
        self.memory_label.grid_remove()
        self.path.set(str(self.folder))
        for w in self.locked:w.configure(state='disabled')
        for w in (self.cancel,self.openbtn):w.configure(state='normal')
        self.status.set('Подготовка симуляции')
        self.metrics.set('')
        self.show('Проверяем структуру модели и локальные ссылки.')
        self.bar.configure(mode='indeterminate')
        self.bar.start(20)
        self.poll()

    def poll(self):
        rc=self.proc.poll()
        try:s=json.loads((self.folder/('state.json' if rc is None else 'result.json')).read_text())
        except (OSError,ValueError):s={}
        v=s.get('resources',s.get('sample',{}))
        def pct(k):return '—' if v.get(k) is None else f'{v[k]:.1f}%'
        def gb(k):return '—' if v.get(k) is None else f'{v[k]/1024:.2f} ГиБ'
        t=s.get('wall_seconds',time.monotonic()-self.started)
        self.metrics.set(f"{t:.3f} с    ·    CPU {pct('cpu')}    ·    GPU {pct('gpu')}    ·    RAM {gb('ram')}    ·    VRAM {gb('vram')}")
        if rc is None:
            tag=''
            step=s.get('step')
            if step:
                tag=f"   ·   шаг {step['step']}"
                if 'period' in step:tag+=f"   ·   период {step['period']}"
                if step.get('end',0)>0:
                    self.bar.stop()
                    self.bar.configure(mode='determinate',value=min(100,100*step['time']/step['end']))
            if self.cancel.instate(['!disabled']):self.status.set(s.get('message','Подготовка')+tag)
            if s.get('models'):
                self.show('\n'.join(f"{m['name']}   ·   {m['kind']}   ·   {m['grid']}" for m in s['models']))
            self.after(200,self.poll)
            return
        self.proc=None
        self.bar.stop()
        ok=s.get('status') in ('done','warning')
        if s.get('tracking_inputs'):self.tracking.configure(state='normal')
        self.bar.configure(mode='determinate',value=100 if ok else 0)
        for w in self.locked:w.configure(state='normal')
        self.memory_label.grid()
        self.queue_memory()
        self.cancel.configure(state='disabled')
        msg=s.get('message','Не удалось запустить контроллер. См. launcher.log.')
        self.status.set(msg if len(msg)<146 else 'Расчёт требует проверки. Подробности ниже.')
        lines=[] if ok else [msg]
        for name,b in s.get('balances',{}).items():
            value=b['max_abs_pct']
            title='Водный баланс' if b['kind']=='GWF6' else 'Баланс вещества'
            lines.append(f"{title} {name}   ·   "+(f"макс. расхождение {value:.5g} %" if value is not None else 'нет данных OC'))
        report=s.get('opencl') or s.get('cuda',{})
        if report:lines.append(report.get('device',''))
        for name,g in report.get('systems',{}).items():
            methods=', '.join(f'{k.upper()} × {n}' for k,n in g['methods'].items())
            lines.append(f"{report.get('backend','CUDA')} {name}   ·   решений {g['solves']}   ·   {methods}   ·   макс. невязка {g['max_residual']:.3g}")
        if s.get('ims_csv_disabled'):lines.append('CSV итераций IMS отключены только в рабочей копии GPU.')
        if s.get('hardware',{}).get('monitor_note'):lines.append('Телеметрия GPU недоступна. Подробности в result.json.')
        if ok:lines.append('Файлы симуляции находятся в model. Показаны средняя загрузка системы и пики памяти по замерам.')
        self.show('\n'.join(lines))

    def track(self):
        from particle_gui import Tracking
        self.tracker=Tracking(self,self.folder,default='opencl' if self.mode.get()=='opencl' else 'gpu')

    def stop(self):
        if self.proc and self.proc.poll() is None:
            (self.folder/'stop.request').touch()
            self.status.set('Останавливается текущий прямой расчёт…')
            self.cancel.configure(state='disabled')

    def close(self):
        if self.proc:messagebox.showinfo('MODFLOW 6','Дождитесь завершения или нажмите «Остановить».',parent=self)
        else:self.destroy()

    def open_folder(self):
        if self.folder and self.folder.is_dir():os.startfile(self.folder)
