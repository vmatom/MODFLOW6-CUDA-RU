from pathlib import Path
import ctypes, runpy, traceback
base = Path(__file__).resolve().parent
try:
    runpy.run_path(str(base/'gui.py'),run_name='__main__')
except Exception as exc:
    try:(base.parent/'startup_error.txt').write_text(traceback.format_exc(),encoding='utf-8')
    except Exception:pass
    msg = 'Не удалось запустить программу. Выполните Check.cmd.'
    ctypes.windll.user32.MessageBoxW(None,msg+'\n\n'+str(exc),'PEST GPU',16)
    raise
