"""PEST++ IES is independent of the PEST_HP agent and Jacobian settings."""
import json
import os
import tkinter as tk
from ui_help import window_icon
from tkinter import filedialog, messagebox, ttk

from calibration import ROOT
from ies_case import EXAMPLES, find_exe, settings
from ies_run import launch


def read_state(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


class IES(tk.Toplevel):
    def __init__(self, parent, model, pst, dest, backend='gpu'):
        self.backend=backend
        super().__init__(parent)
        window_icon(self)
        self.title('PEST++ IES   •   Ансамблевая калибровка MODFLOW 6')
        self.transient(parent)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.proc = self.folder = None
        self.locked = []
        self.model = tk.StringVar(value=model)
        self.pst = tk.StringVar(value=pst)
        self.exe = tk.StringVar(value=find_exe())
        self.dest = tk.StringVar(value=dest or str(ROOT / 'runs'))
        self.status = tk.StringVar(value='Проверка файлов не запускает PEST++, MODFLOW или GPU.')
        self.progress = tk.StringVar()
        self.action = tk.StringVar(value='cpu')
        self.persistent = tk.BooleanVar(value=False)
        self.numbers = [tk.StringVar(value=v) for v in ('12', '3', '61224', '4')]
        body = ttk.Frame(self, padding=(18, 14))
        body.pack(fill='both', expand=True)
        body.columnconfigure(1, weight=1)
        samples = ttk.Frame(body)
        samples.grid(row=0, column=0, columnspan=3, sticky='ew', pady=(0, 9))
        ttk.Label(samples, text='DISV · 40 000 ячеек · 400 дрен · суточное питание',
                  style='Title.TLabel').pack(side='left', padx=(0, 12))
        for n, title in [(60, 'Пример на 60 суток'), (10000, 'На 10 000 суток')]:
            b = ttk.Button(samples, text=title, command=lambda n=n: self.example(n))
            b.pack(side='left', padx=3)
            self.locked.append(b)
        for i, (label, var, mask) in enumerate([
            ('Модель', self.model, 'mfsim.nam'), ('Управление', self.pst, '*.pst'),
            ('PEST++ IES', self.exe, 'pestpp-ies.exe'), ('Результаты', self.dest, None)
        ], 1):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky='w', padx=(0, 8))
            entry = ttk.Entry(body, textvariable=var, width=60)
            entry.grid(row=i, column=1, sticky='ew', pady=3)
            b = ttk.Button(body, text='Обзор…', command=lambda v=var, m=mask: self.browse(v, m))
            b.grid(row=i, column=2, padx=(8, 0))
            self.locked.extend([entry, b])
        opts = ttk.Frame(body)
        opts.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(10, 6))
        for i, (label, var) in enumerate(zip(('Реализации', 'Итерации', 'Seed', 'Подвыборка'), self.numbers)):
            ttk.Label(opts, text=label).grid(row=0, column=2*i, sticky='w')
            entry = ttk.Entry(opts, textvariable=var, width=8)
            entry.grid(row=0, column=2*i+1, padx=(5, 12))
            self.locked.append(entry)
        ttk.Label(body, text='Начальные значения, границы и веса берутся из PST. Настройки ансамбля задаются здесь.'
                  ).grid(row=6, column=0, columnspan=3, sticky='w')
        modes = ttk.Frame(body)
        modes.grid(row=7, column=0, columnspan=3, sticky='ew', pady=10)
        for key, label in [('cpu', 'CPU'), ('gpu', 'Radeon OpenCL' if backend=='opencl' else 'NVIDIA CUDA'), ('compare', 'Сравнить CPU и GPU последовательно')]:
            b = ttk.Radiobutton(modes, text=label, variable=self.action, value=key)
            b.pack(side='left', padx=(0, 12))
            self.locked.append(b)
        reuse = ttk.Checkbutton(body, text='Сохранять контекст CUDA между реализациями (экспериментально, возможен сбой)',
                                variable=self.persistent)
        reuse.grid(row=8, column=0, columnspan=3, sticky='w')
        if backend=='opencl':
            reuse.grid_remove()
        else:
            self.locked.append(reuse)
        row = ttk.Frame(body)
        row.grid(row=9, column=0, columnspan=3, sticky='ew', pady=(12, 8))
        check = ttk.Button(row, text='Проверить файлы', command=lambda: self.start('check'))
        start = ttk.Button(row, text='Запустить IES', style='Run.TButton', command=lambda: self.start(self.action.get()))
        self.locked.extend([check, start])
        self.stop_button = ttk.Button(row, text='Остановить', command=self.stop, state='disabled')
        self.open_button = ttk.Button(row, text='Открыть результаты', state='disabled',
                                      command=lambda: os.startfile(self.folder))
        for button in (check, start, self.stop_button, self.open_button):
            button.pack(side='left', padx=(0, 8))
        ttk.Label(body, textvariable=self.status, wraplength=760, justify='left', style='Title.TLabel'
                  ).grid(row=10, column=0, columnspan=3, sticky='w')
        ttk.Label(body, textvariable=self.progress, wraplength=760).grid(row=11, column=0, columnspan=3, sticky='w')
        if not model and not pst:
            self.example(60)
        self.grab_set()

    def example(self, n):
        directory = EXAMPLES / f'ies_drn_{n}'
        if not (directory / 'mine.pst').is_file():
            self.status.set('Сначала запустите tests/make_ies_examples.py по инструкции в docs/IES.md.')
            return
        self.model.set(str(directory / 'mfsim.nam'))
        self.pst.set(str(directory / 'mine.pst'))
        self.status.set(f'Выбрано {n:,} суток. Подбираются множитель K и проводимость DRN.'.replace(',', ' '))
        self.progress.set('В проверку прогноза входят сутки ' + ('60.' if n == 60 else '9000 и 10 000. '
                          'Полный ансамбль потребует длительных расчётов.'))

    def browse(self, var, mask):
        path = (filedialog.askopenfilename(parent=self, filetypes=[(mask, mask)])
                if mask else filedialog.askdirectory(parent=self))
        if path:
            var.set(path)

    def start(self, action):
        if self.proc:
            return
        try:
            cfg = dict(action=action, backend=self.backend, source=self.model.get(), pst=self.pst.get(), exe=self.exe.get(),
                       settings=settings(*(v.get() for v in self.numbers)), persistent=self.persistent.get())
            self.folder, self.proc = launch(cfg, self.dest.get())
        except Exception as exc:
            messagebox.showerror('PEST++ IES', str(exc), parent=self)
            return
        for w in self.locked:
            w.configure(state='disabled')
        self.open_button.configure(state='normal')
        self.stop_button.configure(state='normal')
        self.status.set('Подготовка входных файлов…')
        self.progress.set(str(self.folder))
        self.after(200, self.poll)

    def poll(self):
        rc = self.proc.poll()
        state = read_state(self.folder / 'state.json')
        if state:
            self.status.set(state['message'])
        mode = state.get('mode')
        if rc is None:
            if mode:
                p = read_state(self.folder / mode / 'progress.json')
                if p:
                    self.progress.set(f"Завершено расчётов MODFLOW на {mode.upper()} — {p['completed']}")
            self.after(400, self.poll)
            return
        self.proc = None
        self.stop_button.configure(state='disabled')
        for w in self.locked:
            w.configure(state='normal')
        if state.get('status') not in ('checked', 'stopped', 'done', 'error'):
            self.status.set('Процесс завершился неожиданно. Подробности в launcher.log.')
        self.progress.set(str(self.folder))

    def stop(self):
        if self.proc:
            (self.folder / 'stop.request').touch()
            self.stop_button.configure(state='disabled')

    def close(self):
        if self.proc:
            messagebox.showinfo('PEST++ IES', 'Остановите расчёт или дождитесь завершения.', parent=self)
        else:
            self.destroy()
