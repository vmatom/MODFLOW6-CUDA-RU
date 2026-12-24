"""Opt-in, small tests only. GUI launcher and worker code run in a scratch directory."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"app"))


def main():
    local = sys.argv[1:] == ["--local"]
    folder = ROOT/".test-runs"
    folder.mkdir(exist_ok=True)
    log = Path(tempfile.mkdtemp(prefix="gpu_" if local else "rtx50_",dir=folder))/"verification.log"
    print(log, flush=True)
    with log.open("x", encoding="utf8") as out:
        def emit(text):
            print(text, file=out, flush=True)
            print(text, flush=True)
        try:
            from cuda_profile import detect
            device = detect()
            emit(str(device))
            if not local and (device["sm"] != 120 or "RTX 50" not in device["gpu"].upper()):
                raise RuntimeError("Для проверки нужна RTX 50. Тест остановлен.")
            from tune_metrics import competing
            if competing():
                raise RuntimeError("Дождитесь завершения других расчётов PEST.")
            env = dict(os.environ, PATH=str(ROOT/"bin")+os.pathsep+os.environ["PATH"])
            tests = [["tools/doctor.py"], ["tests/test_profiles.py"], ["tests/test_gpu.py"],
                     ["tests/test_transient.py"], ["tests/test_transport.py"],
                     ["tests/smoke.py", "--disv"], ["tests/smoke.py", "--wet"],
                     ["tests/smoke.py", "--pest"], ["tests/smoke.py","--single"]]
            if not local:
                tests[2].append("--rtx50")
            for args in tests:
                emit(" ".join(args))
                p = subprocess.run([sys.executable,"-B","-E","-s","-X","utf8",*args], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding="utf8",errors="replace")
                emit(p.stdout.rstrip())
                if p.returncode:
                    raise RuntimeError(f"{args[0]} ({p.returncode})")
            emit("OK  " + device["gpu"])
        except RuntimeError as exc:
            emit(str(exc))
            return 1
        except Exception:
            emit(traceback.format_exc())
            return 1
        finally:
            print(log, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
