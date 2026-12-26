"""Explicit PEST++ IES launches only. 'check' stages files and exits without any solver."""
from run_folders import new_run
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

from calibration import APP, BIN, PY, require
from forward import Interrupted, own_process_tree, tail
from forward_inputs import simulation
from gpu_control import save
from ies_case import prepare, export_best
from ies_report import analyse, comparison

MODES = {'check': ('gpu',), 'cpu': ('cpu',), 'gpu': ('gpu',), 'compare': ('cpu', 'gpu')}


def launch(cfg, dest):
    require(cfg['action'] in MODES, 'Неизвестная операция')
    model = simulation(cfg['source'])
    pst = Path(cfg['pst']).resolve()
    require(pst.is_file() and pst.suffix.lower() == '.pst', 'Выберите файл PST')
    require(dest.strip(), 'Укажите папку результатов')
    out = Path(dest).resolve()
    require(not out.is_relative_to(model.parent), 'Результаты должны быть вне исходной модели')
    folder = new_run(out, model, mode=cfg['action'])
    exe = str(Path(cfg['exe']).resolve()) if cfg['exe'] else ''
    save(folder / 'request.json', dict(cfg, source=str(model), pst=str(pst), exe=exe))
    with (folder / 'launcher.log').open('wb') as log:
        proc = subprocess.Popen([PY, '-E', '-s', APP / 'ies_run.py'], cwd=folder,
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    return folder, proc


def run_case(folder, cfg, case, tick):
    pest = folder / 'pest'
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    start = time.perf_counter()
    with (folder / 'worker.log').open('wb') as worker_log, (folder / 'ies.log').open('wb') as ies_log:
        worker = subprocess.Popen([PY, '-E', '-s', APP / 'ies_worker.py'], cwd=folder, env=env,
                                  stdout=worker_log, stderr=subprocess.STDOUT)
        manager = subprocess.Popen([cfg['exe'], 'fit.pst'], cwd=pest, env=env,
                                   stdout=ies_log, stderr=subprocess.STDOUT)
        while manager.poll() is None:
            tick()
            require(worker.poll() is None, 'Ошибка MODFLOW. ' + (tail(folder / 'failed.txt') or
                    tail(folder / 'worker.log'))[-600:])
            time.sleep(.15)
        elapsed = time.perf_counter() - start
        tick()
        require(manager.returncode == 0, 'Ошибка PEST++ IES. ' + tail(folder / 'ies.log')[-550:])
        (folder / 'finish.request').touch()
        require(worker.wait(timeout=10) == 0, 'Ошибка исполнителя. ' + tail(folder / 'failed.txt')[-600:])
    require('analysis complete' in tail(pest / 'fit.rec').lower(), 'Нет подтверждения завершения в fit.rec')
    report = analyse(pest, case)
    require(report['history'][0]['size'] == case['settings']['reals'],
            'Размер начального ансамбля отличается от заданного. Проверьте fit.rec.')
    runs = [json.loads(line) for line in (folder / 'evaluations.jsonl').read_text().splitlines()]
    require(len(runs) == report['runs'] > 0, 'Число выполненных расчётов не совпало с отчётом IES')
    report.update(input_hash=case['input_hash'], mode=case['mode'], seconds=elapsed,
                  evaluations=len(runs), runs_per_min=len(runs)*60/elapsed,
                  max_balance_pct=max((r['max_balance_pct'] for r in runs if r['max_balance_pct'] is not None),
                                      default=None),
                  warnings=sorted({w for r in runs for w in r['warnings']}))
    if case.get('backend')=='opencl':
        report.update(device=runs[0]['device'], backend='OpenCL', persistent=False,
                      opencl_solves=sum(r['opencl_solves'] for r in runs),
                      max_residual=max(r['max_residual'] for r in runs))
    elif case['mode'] == 'gpu':
        report.update(device=runs[0]['device'], persistent=cfg['persistent'],
                      cuda_solves=sum(r['cuda_solves'] for r in runs),
                      wet_assembly_calls=sum(r['wet_assembly_calls'] for r in runs),
                      max_residual=max(r['max_residual'] for r in runs))
    export_best(folder, case, report['best'])
    save(folder / 'summary.json', report)
    save(folder / 'best.json', report['best'])
    return report


def main(folder):
    def publish(status, message, mode=None):
        save(folder / 'state.json', dict(status=status, message=message, mode=mode))

    def tick():
        if (folder / 'stop.request').exists():
            raise Interrupted()

    try:
        cfg = json.loads((folder / 'request.json').read_text())
        action = cfg['action']
        if action != 'check':
            own_process_tree()
        publish('running', 'Проверка файлов и подготовка рабочих копий…')
        exe = Path(cfg['exe'])
        available = exe.is_file() and exe.name.lower() == 'pestpp-ies.exe'
        if action != 'check':
            require(available, 'Укажите установленный pestpp-ies.exe')
            require('cpu' not in MODES[action] or (BIN / 'mf6.exe').is_file(), 'В bin нужен mf6.exe')
        cases = {}
        for mode in MODES[action]:
            tick()
            dest = folder / ('check' if action == 'check' else mode)
            cases[mode] = prepare(dest, cfg, mode, tick)
        if action == 'check':
            case = cases['gpu']
            count = sum(w > 0 for y, w in case['obs'].values())
            note = 'Путь к IES найден.' if available else 'Укажите путь к pestpp-ies.exe перед запуском.'
            publish('checked', f"Входы подготовлены. Параметров {len(case['params'])}, наблюдений {count}, "
                    f"с нулевым весом {len(case['obs'])-count}. {note} Расчёты не запускались.")
            return 0
        if action == 'compare':
            require(cases['cpu']['input_hash'] == cases['gpu']['input_hash'],
                    'Входы различаются. Проверьте опции IMS и отключите вывод CSV итераций для сравнения.')
        reports = {}
        notes = []
        for mode, case in cases.items():
            tick()
            publish('running', f'PEST++ IES · {mode.upper()}', mode)
            report = reports[mode] = run_case(folder / mode, cfg, case, tick)
            hist = report['history']
            notes.append(f"{mode.upper()} · {report['evaluations']} прогонов за {report['seconds']:.1f} с, "
                         f"средняя Φ {hist[0]['mean_phi']:.5g} → {hist[-1]['mean_phi']:.5g}, "
                         f"лучшая Φ {report['best']['phi']:.5g}")
            if report['mean_phi_change'] >= 0:
                notes.append('Средняя Φ не уменьшилась. Проверьте веса и границы параметров.')
            if report['warnings']:
                notes.append('Проверьте предупреждения баланса в summary.json.')
        if action == 'compare':
            result = comparison(folder, **reports)
            notes.append(f"Отношение времени CPU/GPU {result['wall_ratio_cpu_gpu']:.2f}×"
                         if result['same_run_counts'] else 'Число прогонов различается. См. сравнение прогонов в минуту.')
            notes.append(f"Максимум |CPU − GPU| для начального ансамбля {result['initial_max_abs']:.5g}.")
        publish('done', '\n'.join(notes))
        return 0
    except Interrupted:
        publish('stopped', 'Остановлено. Промежуточные файлы сохранены.')
        return 2
    except Exception as exc:
        traceback.print_exc()
        publish('error', str(exc)[:750])
        return 1


if __name__ == '__main__':
    sys.exit(main(Path.cwd()))
