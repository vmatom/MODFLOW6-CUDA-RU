"""Tk client for the independent, cancellable tuning controller."""
from datetime import datetime
import json, os, subprocess, tempfile, time
import tkinter as tk
from tkinter import ttk, messagebox
from calibration import APP, PY, require
from pathlib import Path
from gpu_control import save
from tune_plan import HOME
from ui_help import Tips, window_icon

class Tuner(tk.Toplevel):
    def __init__(self,parent,model,apply):
        super().__init__(parent)
        self.tips=Tips(self)
        self.model=model
        self.commit=apply
        self.title('PEST GPU   •   Автоподбор конфигурации')
        self.geometry(f'{min(1020,self.winfo_screenwidth()-50)}x{min(660,self.winfo_screenheight()-92)}')
        self.minsize(790,540)
        self.transient(parent)
        window_icon(self)
        self.protocol('WM_DELETE_WINDOW',self.close)
        self.grab_set()
        self.proc=self.folder=self.data=None
        self.exit_after=False
        self.mode=tk.StringVar(value='model' if model else 'system')
        self.minutes=tk.StringVar(value='5')
        self.count=tk.StringVar(value='12')
        self.note=tk.StringVar()
        self.info=tk.StringVar(value='Проверка ресурсов выполняется при запуске')
        self.progress=tk.StringVar(value='Выберите нагрузку и продолжительность теста')
        self.hint=tk.StringVar()
        self.summary=tk.StringVar(value='Настройки калибровки изменятся только после применения результата.')
        body=ttk.Frame(self,padding=(18,12))
        body.pack(fill='both',expand=True)
        top=ttk.Frame(body)
        top.pack(fill='x')
        ttk.Label(top,text='Автоподбор конфигурации',font=('Segoe UI',14,'bold')).pack(side='left')
        ttk.Label(top,textvariable=self.info).pack(side='right')
        opts=ttk.Frame(body)
        opts.pack(fill='x',pady=(8,4))
        self.inputs=[]
        for val,name in [('system','Тест системы'),('model','Выбранная модель')]:
            w=ttk.Radiobutton(opts,text=name,value=val,variable=self.mode,command=self.reset)
            w.pack(side='left',padx=(0,14))
            self.tips.attach('system' if val=='system' else 'model_test',w)
            if val=='model' and not model:w.configure(state='disabled')
            else:self.inputs.append(w)
        for text,v,upper,lo in [('Параметров до',self.count,48,2),('Лимит, мин',self.minutes,60,1)]:
            label=ttk.Label(opts,text=text)
            label.pack(side='left',padx=(10,6))
            w=ttk.Spinbox(opts,textvariable=v,from_=lo,to=upper,width=4)
            w.pack(side='left')
            self.tips.attach('count' if v is self.count else 'minutes',label,w)
            self.inputs.append(w)
            v.trace_add('write',self.reset)
        def line(v,**kw):
            w=ttk.Label(body,textvariable=v,justify='left',anchor='w',wraplength=900,**kw)
            w.pack(fill='x',pady=3)
            w.bind('<Configure>',lambda e:w.configure(wraplength=max(300,e.width-3)))
        line(self.note)
        line(self.progress,style='Title.TLabel')
        self.bar=ttk.Progressbar(body,maximum=1)
        self.bar.pack(fill='x',pady=(4,1))
        line(self.hint)
        actions=ttk.Frame(body)
        actions.pack(side='bottom',fill='x',pady=(8,0))
        def button(title,command,style='TButton'):
            w=ttk.Button(actions,text=title,command=command,style=style)
            w.pack(side='left',padx=(0,7))
            return w
        self.run=button('Начать тест',self.start,'Run.TButton')
        self.restore=button('Загрузить профиль',lambda:self.start(True))
        self.cancel=button('Отменить',self.stop)
        self.show=button('Журнал',self.logs)
        self.apply=button('Применить',self.use,'Run.TButton')
        ttk.Button(actions,text='Закрыть',command=self.close).pack(side='right')
        self.inputs.extend([self.run,self.restore])
        self.cancel.configure(state='disabled')
        self.show.configure(state='disabled')
        ttk.Label(body,textvariable=self.summary,wraplength=750,justify='left',style='Title.TLabel').pack(side='bottom',fill='x',pady=(8,0))
        ttk.Label(body,text='Время PEST включает базовый вызов и короткий Якобиан. Загрузка и пики памяти даны по всей системе.',
                  wraplength=750).pack(side='bottom',fill='x',pady=(5,0))
        mid=ttk.Frame(body)
        mid.pack(fill='both',expand=True)
        names=['№','Агенты','Пакеты','Вызовы','PEST, с','Выз./с','CPU %','GPU %','RAM, ГиБ','VRAM, ГиБ','Итог']
        self.table=ttk.Treeview(mid,columns=names,show='headings',height=6,selectmode='browse')
        scroll=ttk.Scrollbar(mid,command=self.table.yview)
        scroll.pack(side='right',fill='y')
        self.table.configure(yscrollcommand=scroll.set)
        self.table.pack(fill='both',expand=True)
        for name,w in zip(names,[36,70,76,73,78,70,63,63,90,97,112]):
            self.table.column(name,width=w,minwidth=30,anchor='center')
            self.table.heading(name,text=name)
        self.table.tag_configure('failed',foreground='#b23924')
        self.table.tag_configure('winner',background='#d8f1e9',foreground='#005548')
        self.table.bind('<<TreeviewSelect>>',self.details)
        self.reset()
        self.focus_set()

    def reset(self,*args):
        if self.proc:return
        self.data=None
        self.apply.configure(state='disabled')
        self.table.delete(*self.table.get_children())
        self.bar['value']=0
        self.hint.set('Временная папка до 2 ГиБ. Варианты сравниваются по времени одинаковой нагрузки, два лидера проверяются повторно.')
        self.progress.set('Готов к запуску')
        self.summary.set('Ручные настройки сохраняются до нажатия «Применить».')
        if self.mode.get()=='system':
            self.note.set('Две сетки DIS6 создаются на время теста. Результат служит ориентиром. Для рабочей модели уточните его во втором режиме.')
        elif self.model:
            count=sum(p[1] for p in self.model['params'])
            self.note.set(f"{Path(self.model['pst']).name}   ·   активных параметров {count}. Временный расчёт PEST с NOPTMAX = −1. DIS6 — потоки × матрицы, DISV — процессы GPU. Большая модель может не уложиться в лимит.")

    def start(self,load=False):
        if self.proc:return
        try:
            minutes=int(self.minutes.get())
            n=int(self.count.get())
            require(1<=minutes<=60 and 2<=n<=48,'Задайте от 1 до 60 минут и от 2 до 48 параметров')
            req=dict(mode=self.mode.get(),limit=minutes*60,count=n,load=load)
            if self.mode.get()=='model':
                require(self.model,'Выберите модель и PST в основном окне')
                req['model']=self.model
            self.reset()
            HOME.mkdir(exist_ok=True)
            path=Path(tempfile.mkdtemp(dir=HOME,prefix=datetime.now().strftime('test_%Y%m%d_%H%M%S_')))
            save(path/'request.json',req)
            with (path/'profile.log').open('wb') as log:
                self.proc=subprocess.Popen([PY,'-E','-s',APP/'autotune.py'],cwd=path,stdout=log,stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            self.folder=path
            self.started=time.monotonic()
            self.show.configure(state='normal')
            self.cancel.configure(state='normal')
            for w in self.inputs:w.configure(state='disabled')
            self.progress.set('Проверка профиля' if load else 'Подготовка теста')
            self.poll()
        except Exception as exc:messagebox.showerror('Автоподбор',str(exc),parent=self)

    def poll(self):
        rc=self.proc.poll()
        try:
            s=json.loads((self.folder/'state.json').read_text())
            self.data=s
            self.bar['value']=s.get('fraction',0)
            self.progress.set(s['message'][:225])
            if 'hardware' in s:
                h=s['hardware']
                self.info.set(f"{h['threads']} CPU   ·   {h['gpu']}   ·   {h['vram']/1024:.1f} ГиБ")
            if rc is None:
                v=s.get('sample')
                stats=(f"   ·   CPU {v['cpu']:.0f}%   ·   GPU {v['gpu']}%   ·   свободно VRAM {v['vfree']} МиБ   ·   RAM {v['free']/1024:.1f} ГиБ" if v else '')
                self.hint.set(f"Прошло {int(time.monotonic()-self.started)} из {int(self.minutes.get())*60} с"+stats)
            if len(s['results'])!=len(self.table.get_children()) or rc is not None:self.render(s)
        except (OSError,ValueError):pass
        if rc is None:
            self.after(250,self.poll)
            return
        self.proc=None
        for w in self.inputs:w.configure(state='normal')
        self.cancel.configure(state='disabled')
        if self.exit_after:
            self.destroy()
            return
        if rc or not self.data or self.data['status']=='running':
            self.progress.set('Ошибка контроллера. Откройте журнал profile.log.')
        elif self.data['status']=='done':
            best=self.data['winner']
            c=best['config']
            pack=f"{c['batch_lanes']} × {c['batch_size']}" if c['batch'] else f"процессов GPU {c['slots']}"
            self.summary.set(f"Агентов {c['agents']}   ·   {pack}   ·   среднее за {best['repeats']} замера {best['seconds']:.2f} с   ·   {best['rate']:.2f} выз./с")
            self.apply.configure(state='normal')
        else:self.summary.set('Новый профиль не применён. Результаты завершённых замеров доступны в журнале.')
        self.hint.set('Выберите строку для подробностей. Журнал включает время подготовки и проверки точности.')

    def render(self,s):
        self.table.delete(*self.table.get_children())
        for i,r in enumerate(s['results']):
            c=r['config']
            pack=f"{c['batch_lanes']}×{c['batch_size']}" if c['batch'] else f"GPU {c['slots']}"
            row=[i+1,c['agents'],pack]
            tag=''
            if 'error' in r:
                tag='failed'
                row.extend(['—']*7+['Отклонён'])
            else:
                if s.get('winner',{}).get('id')==r['id']:tag='winner'
                row.extend([r['calls'],f"{r['seconds']:.2f}",f"{r['rate']:.2f}",f"{r['cpu']:.0f}",f"{r['gpu']:.0f}",
                            f"{r['ram']/1024:.2f}",f"{r['vram']/1024:.2f}",'Выбран' if tag else 'Проверен'])
            self.table.insert('','end',iid=str(i),values=row,tags=(tag,))
        if s['results']:self.table.see(str(len(s['results'])-1))

    def details(self,event=None):
        if not self.table.selection() or not self.data or self.proc:return
        r=self.data['results'][int(self.table.selection()[0])]
        if 'error' in r:
            self.hint.set(r['error'][:220])
            return
        tests=r['tests']
        balance='нет вывода' if any(t['balance'] is None for t in tests) else f"{max(t['balance'] for t in tests):g}%"
        self.hint.set(f"С запуском {r['elapsed']:.2f} с   ·   Якобиан {r['jac_seconds']:.2f} с   ·   макс. ΔJ {max(t['delta_jco'] for t in tests):.2g}   ·   баланс {balance}   ·   ячейки "+' / '.join(str(t['cells']) for t in tests))

    def logs(self):
        path=Path((self.data or {}).get('source',str(self.folder))).resolve()
        if path.parent!=HOME.resolve() or not path.is_dir():path=self.folder
        os.startfile(path)

    def stop(self):
        if self.proc:
            (self.folder/'cancel.request').touch()
            self.cancel.configure(state='disabled')
            self.hint.set('Остановка теста и очистка рабочей папки…')

    def close(self):
        if self.proc:
            self.exit_after=True
            self.stop()
        else:self.destroy()

    def use(self):
        if self.proc or not self.data or self.data['status']!='done':return
        try:
            c=self.data['winner']['config']
            self.commit(c,self.mode.get())
            self.destroy()
        except Exception as exc:messagebox.showerror('Автоподбор',str(exc),parent=self)
