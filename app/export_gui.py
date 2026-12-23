"""Choose a completed run or an independent PST/PAR pair."""
from datetime import datetime
from pathlib import Path
import json, os, subprocess, tempfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from calibration import APP,PY,ROOT
from export_model import run_fields
from gpu_control import save


class Export(tk.Toplevel):
    def __init__(self,root,folder,model,pst,forward):
        super().__init__(root)
        self.title('Экспорт откалиброванной модели')
        self.transient(root)
        from ui_help import window_icon
        window_icon(self)
        self.grab_set()
        self.proc=self.temp=self.ready=None
        self.forward=forward
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.v={k:tk.StringVar() for k in ['run','pst','par','model','dest']}
        self.v['model'].set(str(Path(model).parent) if model else '')
        self.v['pst'].set(pst)
        self.status=tk.StringVar(value='Выберите расчёт или укажите PAR и исходный PST вручную.')
        self.v['dest'].set(str(ROOT/'exports'/datetime.now().strftime('model_%Y%m%d_%H%M%S')))
        f=ttk.Frame(self,padding=(20,16))
        f.pack(fill='both',expand=True)
        f.columnconfigure(1,weight=1)
        ttk.Label(f,text='Экспорт откалиброванной модели',font=('Segoe UI',15,'bold')).grid(row=0,column=0,columnspan=3,sticky='w',pady=(0,8))
        self.locked=[]
        for i,(key,title) in enumerate(zip(self.v,['Расчёт PEST','Исходный PST','Параметры PAR','Папка модели','Новая папка']),1):
            ttk.Label(f,text=title).grid(row=i,column=0,sticky='w',padx=(0,10))
            e=ttk.Entry(f,width=62,textvariable=self.v[key],state='readonly' if key=='run' else 'normal')
            e.grid(row=i,column=1,sticky='ew',pady=3)
            w=ttk.Button(f,text='Родительская…' if key=='dest' else 'Выбрать…',command=lambda k=key:self.pick(k))
            w.grid(row=i,column=2,sticky='ew',padx=(7,0))
            self.locked.extend([e,w])
        ttk.Label(f,text='Выбор PAR вручную отключает привязку к расчёту. Укажите новое имя папки экспорта. Исходная модель останется без изменений. BAT и MODFLOW не запускаются.',wraplength=728).grid(row=6,column=0,columnspan=3,sticky='w',pady=8)
        ttk.Label(f,textvariable=self.status,wraplength=732,style='Title.TLabel').grid(row=7,column=0,columnspan=3,sticky='w',pady=8)
        buttons=ttk.Frame(f)
        buttons.grid(row=8,column=0,columnspan=3,sticky='ew')
        self.run=ttk.Button(buttons,text='Экспортировать',style='Run.TButton',command=self.start)
        self.locked.append(self.run)
        self.open=ttk.Button(buttons,text='Открыть папку',state='disabled',command=lambda:os.startfile(self.ready))
        self.send=ttk.Button(buttons,text='В прямой расчёт',state='disabled',command=self.select)
        for w in [self.run,self.open,self.send]:w.pack(side='left',padx=(0,8))
        ttk.Button(buttons,text='Закрыть',command=self.close).pack(side='right')
        if folder:
            try:self.fill(folder)
            except Exception:pass
        self.focus_set()

    def fill(self,path):
        for k,val in run_fields(path).items():self.v[k].set(val)
        self.status.set('Выбран итоговый manager/fit.par. Проверю соответствие параметров и исходных файлов.')

    def pick(self,key):
        try:
            if key in ('pst','par'):
                name=filedialog.askopenfilename(parent=self,filetypes=[(key.upper(),'*.'+key)])
            else:name=filedialog.askdirectory(parent=self)
            if not name:return
            if key=='run':return self.fill(name)
            if key=='dest':name=str(Path(name)/datetime.now().strftime('model_%Y%m%d_%H%M%S'))
            if key=='par':
                self.v['run'].set('')
                self.status.set('Ручной экспорт значений PAR. Завершение калибровки по этому файлу не проверяется.')
            self.v[key].set(name)
        except Exception as exc:messagebox.showerror('Экспорт',str(exc),parent=self)

    def start(self):
        if self.proc:return
        try:
            c={k:v.get().strip().strip('"') for k,v in self.v.items()}
            if not all(c[k] for k in ['pst','par','model','dest']):raise ValueError('Укажите PST, PAR, модель и папку назначения')
            self.temp=tempfile.TemporaryDirectory(prefix='pest_export_ui_')
            d=Path(self.temp.name)
            save(d/'request.json',c)
            self.proc=subprocess.Popen([PY,'-E','-s',APP/'export_model.py'],cwd=d,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            for w in [*self.locked,self.open,self.send]:w.configure(state='disabled')
            self.status.set('Проверка параметров…')
            self.poll()
        except Exception as exc:self.status.set(str(exc))

    def poll(self):
        rc=self.proc.poll()
        try:data=json.loads((Path(self.temp.name)/'state.json').read_text())
        except (OSError,ValueError):data={}
        if data.get('message'):self.status.set(data['message'])
        if rc is None:
            self.after(180,self.poll)
            return
        self.proc=None
        self.temp.cleanup()
        for w in self.locked:w.configure(state='normal')
        self.locked[0].configure(state='readonly')
        if rc or data.get('status')!='done':
            self.status.set('Экспорт не выполнен. '+data.get('message','Проверьте файлы PST, PAR и структуру модели.'))
            return
        self.ready=Path(data['dest'])
        self.open.configure(state='normal')
        self.send.configure(state='normal')
        self.status.set(f"Готово. Параметров {data['parameters']}, массивов PLPROC {data['arrays']}. Проверены подстановка и ссылки MF6. "+' '.join(data['notices']))

    def select(self):
        path=self.ready/'mfsim.nam'
        self.destroy()
        self.forward(str(path))

    def close(self):
        if self.proc:messagebox.showinfo('Экспорт','Дождитесь завершения подготовки массива.',parent=self)
        else:self.destroy()
