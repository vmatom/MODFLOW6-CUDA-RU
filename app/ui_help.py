"""Shared window icons and non-modal contextual help for the Windows GUI."""
from pathlib import Path
import ctypes
import sys
import tkinter as tk


def window_icon(window):
    if sys.platform == 'win32':
        window.iconbitmap(str(Path(__file__).with_name('msgeo.ico')))


def application_window():
    if sys.platform == 'win32':
        # Give pythonw-hosted windows a taskbar group of their own before Tk starts.
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                ctypes.c_wchar_p('MSGeo.MODFLOW6.CUDA'))
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    if sys.platform == 'win32':
        icon = str(Path(__file__).with_name('msgeo.ico'))
        root.iconbitmap(default=icon)
        window_icon(root)
    return root


def work_area(widget, x, y):
    if sys.platform == 'win32':
        from ctypes import wintypes as wt
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', wt.DWORD), ('monitor', wt.RECT),
                        ('work', wt.RECT), ('flags', wt.DWORD)]
        user = ctypes.windll.user32
        monitor_at = user.MonitorFromPoint
        monitor_at.argtypes = [wt.POINT, wt.DWORD]
        monitor_at.restype = wt.HANDLE
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        handle = monitor_at(wt.POINT(x, y), 2)
        if handle and user.GetMonitorInfoW(wt.HANDLE(handle), ctypes.byref(info)):
            r = info.work
            return r.left, r.top, r.right, r.bottom
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


class Tips:
    """One pending timer and at most one visible hint per window."""
    def __init__(self, window):
        self.parent = window
        self.popup = self.timer = self.owner = None
        self.topics = {}
        for sequence in ('<Unmap>', '<Destroy>', '<FocusOut>', '<Escape>'):
            window.bind(sequence, self.hide, add='+')

    def attach(self, topic, *widgets):
        for widget in widgets:
            self.topics[widget] = topic
            widget.bind('<Enter>', self.schedule, add='+')
            widget.bind('<F1>', self.keyboard, add='+')
            for sequence in ('<Leave>', '<ButtonPress>', '<KeyPress>', '<Unmap>', '<Destroy>'):
                widget.bind(sequence, self.hide, add='+')

    def hide(self, event=None):
        if self.timer is not None:
            self.parent.after_cancel(self.timer)
            self.timer = None
        self.owner = None
        if self.popup is not None:
            tip, self.popup = self.popup, None
            tip.destroy()

    def schedule(self, event):
        self.hide()
        self.owner = event.widget
        self.timer = self.parent.after(450, self.show)

    def keyboard(self, event):
        self.hide()
        self.owner = event.widget
        self.show(keyboard=True)
        return 'break'

    def show(self, keyboard=False):
        self.timer = None
        w = self.owner
        if not w or not w.winfo_viewable():
            return
        if keyboard:
            x, y = w.winfo_rootx(), w.winfo_rooty()
        else:
            x, y = w.winfo_pointerxy()
            if w.winfo_containing(x, y) != w:
                return
        key = self.topics[w]
        title, message = HELP[key() if callable(key) else key]
        left, top, right, bottom = work_area(w, x, y)
        frame = tk.Toplevel(self.parent, bg='#91aab9', takefocus=0)
        self.popup = frame
        frame.withdraw()
        frame.overrideredirect(True)
        frame.attributes('-topmost', True)
        pane = tk.Frame(frame, bg='#ffffff', padx=12, pady=9)
        pane.pack(padx=1, pady=1)
        width = max(160, min(round(w.winfo_fpixels('255p')), right-left-54))
        for text, color, font in ((title, '#006858', ('Segoe UI', 10, 'bold')),
                                  (message, '#192f48', ('Segoe UI', 10))):
            tk.Label(pane, text=text, bg='#ffffff', fg=color, font=font,
                     justify='left', wraplength=width, anchor='w').pack(fill='x')
        frame.update_idletasks()
        if self.popup is not frame:
            return
        fw, fh = frame.winfo_reqwidth(), frame.winfo_reqheight()
        px = max(left+6, min(x+10, right-fw-6))
        py = w.winfo_rooty() + w.winfo_height() + 6
        if py + fh > bottom-6:
            py = max(top+6, w.winfo_rooty()-fh-6)
        frame.geometry(f'+{px}+{py}')
        frame.deiconify()


HELP = {
    'model': ('Модель MODFLOW 6',
        'Выберите mfsim.nam в папке модели. Чтобы выполнить прямой расчёт без PEST, нажмите «Прямой расчёт» вверху окна.'),
    'pst': ('Управляющий файл PEST',
        'Файл .pst задаёт параметры, наблюдения и команду запуска модели. При загрузке обновляется таблица параметров и сбрасывается разрешение на запуск сценариев.'),
    'output': ('Папка результатов',
        'Выберите папку за пределами исходной модели. Для каждого запуска создаётся отдельная папка с журналами, результатами и рабочими копиями агентов. Учитывайте место на диске.'),
    'iterations': ('Максимум итераций',
        'Сколько итераций калибровки разрешено выполнить PEST_HP (NOPTMAX). Минимум 1. За одну итерацию модель может запускаться много раз. При сходимости расчёт может закончиться раньше.'),
    'agents': ('Агенты PEST',
        'Каждый агент рассчитывает по одному варианту модели в своей рабочей папке. Минимум 1. Чем больше агентов, тем больше нужно оперативной памяти и места на диске. Число одновременных заданий на GPU задаётся отдельно.'),
    'processes': ('Процессы GPU',
        'Сколько агентов могут одновременно вести отдельные расчёты на видеокарте. От 1 до числа агентов PEST. Остальные ждут свободного места. Если не хватает видеопамяти, уменьшите это значение.'),
    'slots': ('Лимит заданий GPU',
        'Сколько моделей одновременно могут передавать задания общему решателю CUDA. От 1 до числа агентов PEST. Вместимость одновременных пакетов равна числу потоков, умноженному на размер пакета.'),
    'trials': ('Варианты за шаг',
        'При выборе шага PEST_HP проверяет несколько пробных наборов параметров. Укажите 0 для автоматического выбора или от 3 до 16 для фиксированного числа вариантов. Это не число агентов или столбцов матрицы Якоби.'),
    'trust': ('Разрешение на запуск BAT или CMD',
        'Сначала проверьте содержимое сценария из PST. Его команды выполняются в рабочих копиях с вашими правами Windows и могут менять другие файлы. Если PST вызывает только mf6.exe, галочка не нужна.'),
    'batch': ('Пакетный режим для DIS6',
        'Общий процесс CUDA объединяет системы уравнений от разных агентов в пакеты. Подходит для структурированной сетки DIS6. Для DISV оставьте выключенным. В этом режиме действуют настройки потоков, размера пакета и ожидания.'),
    'lanes': ('Потоки CUDA',
        'В пакетном режиме DIS6 можно задать от 1 до 10 потоков. Например, 2 потока по 5 матриц позволяют обрабатывать до 10 систем одновременно. Дополнительные потоки могут увеличить расход видеопамяти.'),
    'width': ('Матриц в пакете',
        'Сколько систем уравнений может войти в один пакет одного потока CUDA. Минимум 1. Большой пакет требует больше видеопамяти. Когда время ожидания истекает, пакет может стартовать неполным.'),
    'wait': ('Ожидание набора пакета',
        'Сколько секунд после первого задания ждать остальных. Полный пакет запускается сразу. При 0 дополнительного ожидания нет. Допустимы значения от 0 до 60 секунд, не включая 60. Для базового расчёта ожидание задаётся отдельно.'),
    'standby': ('Резерв агентов',
        'Устанавливает число агентов и лимит заданий GPU равными удвоенной вместимости пакетов. Для 2 потоков по 5 матриц это 20 агентов. Дополнительные агенты готовят следующие задания и занимают память и место на диске.'),
    'compact': ('Сокращение файлов LST',
        'Уменьшает объём записи в листинги при пакетном расчёте. Оставьте выключенным, если сценарий или файл INS извлекает данные из входных таблиц LST.'),
    'adjust': ('Подбирать параметр',
        'Выберите строку в таблице. С галочкой PEST_HP меняет параметр в заданных пределах. Без галочки значение фиксируется на уровне «Старт». Для калибровки нужно выбрать хотя бы один параметр.'),
    'start': ('Начальное значение',
        'Значение выбранного параметра для базового расчёта до подбора. Оно должно лежать между минимумом и максимумом, включая границы. Для логарифмического параметра нужно положительное число.'),
    'min': ('Минимум',
        'Нижняя граница выбранного параметра. Она не должна превышать стартовое значение. При подборе минимум должен быть меньше максимума, а для логарифмических параметров он должен быть больше нуля.'),
    'max': ('Максимум',
        'Верхняя граница выбранного параметра. Она не должна быть ниже стартового значения. При подборе максимум должен быть больше минимума.'),
    'system': ('Тест системы',
        'Программа создаёт две временные сетки DIS6 для предварительной оценки настроек компьютера. Перед длительным расчётом уточните результат на своей модели.'),
    'model_test': ('Выбранная модель',
        'Сравнивает короткие расчёты матрицы Якоби на временной копии вашей модели. До открытия этого окна выберите модель и PST в главном окне. Полная калибровка не запускается.'),
    'count': ('Параметров в тесте',
        'Сколько параметров включить в короткий расчёт матрицы Якоби при сравнении настроек. Укажите от 2 до 48. На вашей модели берётся не больше параметров, чем отмечено для подбора. Чем их больше, тем дольше тест.'),
    'minutes': ('Лимит времени автоподбора',
        'От 1 до 60 минут на весь подбор конфигурации, включая повторные тесты. Если времени не хватит для сравнения, программа может не дать рекомендации. На длительность калибровки этот лимит не влияет.'),
}
