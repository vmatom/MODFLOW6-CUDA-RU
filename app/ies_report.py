"""Analyse saved PEST++ ensembles without importing MODFLOW or CUDA."""
import csv
import math
import statistics

from calibration import require
from gpu_control import save


def ensemble(path):
    rows = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream)
        header = [x.strip().lower() for x in next(reader)]
        require(header[0] == 'real_name' and len(header) == len(set(header)), 'Проверьте заголовок ' + path.name)
        for line in reader:
            if not line:
                continue
            key = line[0].strip().lower()
            data = dict(zip(header[1:], map(float, line[1:])))
            require(key and key not in rows and len(line) == len(header) and
                    all(math.isfinite(v) and abs(v) < 1e29 for v in data.values()),
                    'Недопустимая реализация в ' + path.name)
            rows[key] = data
    require(rows, 'Пустой ансамбль ' + path.name)
    return rows


def interval(values):
    v = sorted(values)
    def quantile(p):
        x = p * (len(v)-1)
        i = int(x)
        return v[i] + (x-i)*(v[math.ceil(x)]-v[i])
    return dict(p05=quantile(.05), p50=quantile(.5), p95=quantile(.95))


def analyse(pest, case, stem='fit'):
    obs, params = case['obs'], case['params']
    withheld = {k: y for k, (y, w) in obs.items() if not w}
    history, best = [], None
    with (pest / f'{stem}.phi.actual.csv').open(encoding='utf-8-sig') as f:
        trace = list(csv.DictReader(f))
    require(trace and int(trace[0]['iteration']) == 0 and int(trace[-1]['iteration']) >= 1,
            'IES не завершил ни одной итерации')
    for step in trace:
        i = int(step['iteration'])
        par = ensemble(pest / f'{stem}.{i}.par.csv')
        sim = ensemble(pest / f'{stem}.{i}.obs.csv')
        require(par.keys() == sim.keys() and len(par) >= 2, 'Неполные пары параметров и наблюдений')
        scores = {}
        for key, row in par.items():
            for name, p in params.items():
                if p['fixed']:
                    row[name] = p['initial']
                require(name in row and p['lo'] - 1.e-10 <= row[name] <= p['hi'] + 1.e-10,
                        'Параметр вне границ — ' + name)
            require(obs.keys() <= sim[key].keys(), 'Отсутствуют наблюдения в obs.csv')
            phi = math.fsum(((sim[key][k]-y)*w)**2 for k, (y, w) in obs.items() if w)
            require(math.isfinite(phi), 'Нечисловая целевая функция')
            scores[key] = phi
            if best is None or phi < best['phi']:
                best = dict(iteration=i, realization=key, phi=phi, parameters=row,
                            predictions={k: sim[key][k] for k in withheld})
        history.append(dict(iteration=i, size=len(par), total_runs=int(step['total_runs']),
                            mean_phi=statistics.fmean(scores.values()), min_phi=min(scores.values()),
                            ies_mean_phi=float(step['mean'])))
    members = [k for k in par if k != 'base']
    forecasts = {}
    for name, target in withheld.items():
        stats = interval(sim[k][name] for k in members)
        forecasts[name] = dict(**stats, reference=target, best=best['predictions'][name],
                               error=best['predictions'][name]-target)
    spread = {name: interval(par[k][name] for k in members) for name in params}
    reference = (case.get('drn') or {}).get('truth', {})
    errors = {key: dict(reference=ref, best=best['parameters'][key], error=best['parameters'][key]-ref)
              for key, ref in reference.items() if key in params and math.isfinite(ref)}
    return dict(history=history, best=best, forecasts=forecasts, final_parameters=spread,
                parameter_check=errors,
                mean_phi_change=history[-1]['mean_phi']-history[0]['mean_phi'],
                runs=history[-1]['total_runs'], final_size=len(members))


def comparison(folder, cpu, gpu):
    left, right = (folder / mode / 'pest' for mode in ('cpu', 'gpu'))
    require(cpu['input_hash'] == gpu['input_hash'], 'Различаются входные файлы CPU и GPU')
    for file in ('fit.0.par.csv', 'fit.obs+noise.csv'):
        require(ensemble(left / file) == ensemble(right / file), 'Различаются стартовые ансамбли — ' + file)
    a, b = [ensemble(d / 'fit.0.obs.csv') for d in (left, right)]
    require(a.keys() == b.keys() and all(a[k].keys() == b[k].keys() for k in a),
            'Различаются начальные реализации наблюдений')
    diff = {name: max(abs(row[name]-b[key][name]) for key, row in a.items()) for name in next(iter(a.values()))}
    same_work = (cpu['evaluations'] == gpu['evaluations'] and
                 [(x['iteration'], x['size']) for x in cpu['history']] ==
                 [(x['iteration'], x['size']) for x in gpu['history']])
    result = dict(same_initial_ensemble=True, initial_max_abs_by_obs=diff, same_run_counts=same_work,
                  initial_max_abs=max(diff.values()),
                  wall_ratio_cpu_gpu=cpu['seconds']/gpu['seconds'],
                  throughput_ratio_gpu_cpu=gpu['runs_per_min']/cpu['runs_per_min'],
                  best_delta_gpu_minus_cpu={k: gpu['best']['parameters'][k]-v
                                            for k, v in cpu['best']['parameters'].items()},
                  cpu=cpu, gpu=gpu)
    save(folder / 'comparison.json', result)
    with (folder / 'comparison.csv').open('w', encoding='utf-8-sig', newline='') as out:
        writer = csv.writer(out)
        writer.writerow(['metric', 'cpu', 'gpu'])
        for name in ('seconds', 'evaluations', 'runs_per_min', 'max_balance_pct', 'final_size'):
            writer.writerow([name, cpu[name], gpu[name]])
        for i, name in ((0, 'prior_mean_phi'), (-1, 'final_mean_phi')):
            writer.writerow([name, cpu['history'][i]['mean_phi'], gpu['history'][i]['mean_phi']])
        writer.writerow(['best_phi', cpu['best']['phi'], gpu['best']['phi']])
        for key, value in cpu['best']['parameters'].items():
            writer.writerow(['best_'+key, value, gpu['best']['parameters'][key]])
        for group in ('final_parameters', 'forecasts', 'parameter_check'):
            for key, row in cpu[group].items():
                for field, value in row.items():
                    writer.writerow([f'{group}_{key}_{field}', value, gpu[group][key][field]])
    return result
