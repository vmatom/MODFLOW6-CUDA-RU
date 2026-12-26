"""Prepare a private, serial PEST++ IES case. No solver imports or execution."""
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess

from calibration import APP, BIN, PY, ROOT, Control, require
from forward_inputs import local, stage
from gpu_control import save

EXAMPLES = ROOT / 'examples'
OPTIONS = {'ies_num_reals', 'ies_subset_size', 'ies_include_base', 'ies_save_binary',
           'ies_lambda_mults', 'random_seed'}
IDENT = re.compile(r'[a-zA-Z0-9_.-]+')
NUMBER = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][-+]?\d+)?')


def find_exe():
    installed = BIN / 'pestpp-ies.exe'
    return str(installed) if installed.is_file() else (shutil.which('pestpp-ies.exe') or '')


def settings(reals, iterations, seed, subset):
    n, it, seed, sub = map(int, (reals, iterations, seed, subset))
    require(n >= 4 and it >= 1 and 0 < seed < 2**31 and 2 <= sub <= n,
            'Нужно не менее 4 реализаций, от 1 итерации, положительный seed и подвыборка от 2 до размера ансамбля.')
    return dict(reals=n, iterations=it, seed=seed, subset=sub)


def observations(ctl):
    n = int(ctl.lines[3].split()[1])
    start = ctl.sections['* observation data'] + 1
    obs = {}
    for row in ctl.lines[start:start+n]:
        name, value, weight, group = row.lower().split()
        y, w = float(value), float(weight)
        require(IDENT.fullmatch(name) and name not in obs and math.isfinite(y) and
                math.isfinite(w) and w >= 0, 'Некорректное наблюдение ' + name)
        obs[name] = (y, w)
    require(len(obs) == n and any(w for y, w in obs.values()), 'Нужны наблюдения с положительным весом')
    return obs


def check_control(ctl):
    lines = ctl.lines
    require(not ctl.script and ctl.mode == 'estimation',
            'IES поддерживает текстовый PST в режиме estimation с одной командой mf6.exe. BAT и CMD не выполняются.')
    n, _, _, priors, _ = map(int, lines[3].split()[:5])
    nt, ni = map(int, lines[4].split()[:2])
    require(n and nt and ni and not priors and len(ctl.generated) == nt and
            ctl.start + n == ctl.sections['* observation groups'] and
            ctl.sections['* observation data'] + 1 + int(lines[3].split()[1]) == ctl.cmd - 1,
            'Проверьте размерности PST. Нужны отдельные TPL и INS, без tied и prior information.')
    sections = ['* control data', '* singular value decomposition', '* parameter groups',
                '* parameter data', '* observation groups', '* observation data',
                '* model command line', '* model input/output']
    actual = [' '.join(s.lower().split()) for s in lines if s.startswith('*')]
    require(actual in (sections, sections[:1]+sections[2:]), 'Нужен классический PST без дополнительных секций')
    require(not any('++' in s or 'external' in s.lower().split() for s in lines[:ctl.cmd]),
            'Встроенные опции и внешние таблицы PST не поддерживаются')
    for opt in lines[ctl.cmd+2+nt+ni:]:
        match = re.fullmatch(r'\+\+(\w+)\s*\(([^()]*)\)', opt)
        require(match and match[1].lower() in OPTIONS, 'Неподдерживаемая опция IES — ' + opt)
    params = {}
    for p in ctl.params:
        name = p[0].lower()
        x, lo, hi, scale, offset = map(float, (p[3], p[4], p[5], p[7], p[8]))
        fixed = p[1].lower() == 'fixed'
        require(IDENT.fullmatch(name) and name not in params and
                all(map(math.isfinite, (x, lo, hi, scale, offset))) and lo <= x <= hi and
                (fixed or lo < hi) and (p[1].lower() != 'log' or lo > 0),
                'Проверьте параметр ' + name)
        params[name] = dict(initial=x, lo=lo, hi=hi, scale=scale, offset=offset, fixed=fixed)
    require(any(not p['fixed'] for p in params.values()), 'Нет свободных параметров')
    return params, observations(ctl)


def template(text, original, params, values=None):
    """Allow numeric fields only. Preserve every other token, including MF6 file links."""
    header, body = text.split('\n', 1)
    tag, marker = header.split()
    require(tag.lower() == 'ptf' and len(marker) == 1, 'Ожидается ptf и один разделитель')
    used = set()
    parts = body.split(marker)
    require(len(parts) >= 3 and len(parts) % 2 == 1, 'Проверьте разделители TPL')
    for i in range(1, len(parts), 2):
        key = parts[i].strip().lower()
        require(key in params and '\n' not in parts[i] and
                (not parts[i-1] or parts[i-1][-1].isspace()) and
                (not parts[i+1] or parts[i+1][0].isspace()), 'Нужен отдельный числовой параметр TPL — ' + key)
        used.add(key)
        if values is None:
            parts[i] = '\x00'
        else:
            p = params[key]
            value = values.get(key, p['initial']) * p['scale'] + p['offset']
            require(math.isfinite(value), 'Некорректное значение ' + key)
            parts[i] = format(value, '.17g')
    result = ''.join(parts)
    if values is None:
        a, b = result.splitlines(), original.splitlines()
        require(len(a) == len(b), 'Число строк TPL и входного файла различается')
        for idx, (tpl, old) in enumerate(zip(a, b), 1):
            if tpl == old:
                continue
            left, right = tpl.split(), old.split()
            require(len(left) == len(right) and all(NUMBER.fullmatch(y) if x == '\x00' else x == y
                    for x, y in zip(left, right)), f'TPL меняет структуру модели в строке {idx}')
    return used, result


def prepare(folder, cfg, mode, tick=lambda: None):
    opts = settings(**cfg['settings'])
    ctl = Control(Path(cfg['pst']).resolve())
    params, obs = check_control(ctl)
    folder.mkdir()
    work, pest = folder / 'model', folder / 'pest'
    manifest = stage(cfg['source'], work, mode, tick)
    save(folder / 'manifest.json', manifest)
    pest.mkdir()
    base = ctl.file.parent
    nt = len(ctl.generated)
    pairs, inputs, outputs = [], [], []
    used = set()
    drn = None
    for i, (src, dest) in enumerate(ctl.pairs):
        src, dest = local(str(src)), local(str(dest))
        path = next((d / src for d in (base, Path(cfg['source']).resolve().parent)
                     if (d / src).is_file() and (d / src).resolve().is_relative_to(d)), None)
        require(path is not None, 'Нет файла ' + str(src))
        content = path.read_text(encoding='utf-8-sig')
        if i < nt:
            require(dest in map(Path, manifest['inputs']), 'TPL должен обновлять существующий вход MF6 — ' + str(dest))
            names, _ = template(content, (work / dest).read_text(encoding='utf-8-sig'), params)
            used.update(names)
            name, target = f'in{i}.tpl', f'in{i}.dat'
            inputs.append(str(dest))
        else:
            if dest == Path('sim.dat') and (base / 'ies_drn.json').exists():
                drn = json.loads((base / 'ies_drn.json').read_text())
                days = drn['times']
                require(len(outputs) == 0 and len(ctl.outputs) == 1 and
                        manifest['models'][0]['budgetcsv'] == 'water.csv' and
                        days == sorted(set(days)) and 1 <= days[0] <= days[-1] <= drn['steps'] and
                        set(obs) == {f'q{t}' for t in days} and
                        content.split() == ['pif', '~'] + [s for t in days for s in ('l1', f'!q{t}!')],
                        'Проверьте времена наблюдений DRN и sim.ins')
            else:
                require(dest in map(Path, manifest['outputs']), 'INS должен читать прямой выход MF6 — ' + str(dest))
                require(content.split()[0].lower() in ('pif', 'jif'), 'Не распознан INS')
            name, target = f'out{i-nt}.ins', f'out{i-nt}.dat'
            outputs.append(str(dest))
        (pest / name).write_text(content, encoding='utf-8')
        pairs.append(f'{name} {target}')
    require(used == set(params), 'Параметры PST и TPL различаются — ' + ', '.join(set(params)-used))
    lines = ctl.lines[:ctl.cmd]
    lines[8] = ' '.join([str(opts['iterations']), *lines[8].split()[1:]])
    lines += [subprocess.list2cmdline([str(PY), '-I', '-S', str(APP / 'ies_bridge.py')]),
              '* model input/output', *pairs, f"++ies_num_reals({opts['reals']})",
              f"++ies_subset_size({opts['subset']})", '++ies_lambda_mults(1.0)',
              '++ies_save_binary(False)', '++ies_include_base(True)', f"++random_seed({opts['seed']})"]
    (pest / 'fit.pst').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    digest = hashlib.sha256()
    digest.update(json.dumps(drn, sort_keys=True).encode())
    for p in sorted([work / s for s in manifest['inputs']] + list(pest.iterdir())):
        digest.update(str(p.relative_to(folder)).encode())
        digest.update(p.stat().st_size.to_bytes(8, 'little'))
        with p.open('rb') as f:
            while data := f.read(1024*1024):
                digest.update(data)
    case = dict(mode=mode, backend=cfg.get('backend','gpu') if mode=='gpu' else 'cpu', params=params, obs=obs, inputs=inputs, outputs=outputs, drn=drn,
                settings=opts, input_hash=digest.hexdigest())
    save(folder / 'case.json', case)
    return case


def extract_drn(work, path, drn):
    selected = set(drn['times'])
    data = []
    count = 0
    with (work / 'water.csv').open(encoding='utf-8-sig') as stream:
        for count, row in enumerate(csv.DictReader(stream), 1):
            q = float(row['DRN(DRN_0)_OUT'])
            require(float(row['time']) == count and math.isfinite(q) and
                    abs(float(row['PERCENT_DIFFERENCE'])) <= .001, f'Проверьте время и баланс DRN за сутки {count}')
            if count in selected:
                data.append(q)
    require(count == drn['steps'] and len(data) == len(selected), 'Неполный ряд DRN')
    path.write_text(''.join(f'{q:.16g}\n' for q in data))


def export_best(folder, case, best):
    """Export only MF6 inputs, never outputs of the last forward run."""
    dest = folder / 'best_model'
    dest.mkdir()
    for name in json.loads((folder / 'manifest.json').read_text())['inputs']:
        target = dest / name
        target.parent.mkdir(exist_ok=True, parents=True)
        if name in case['inputs']:
            i = case['inputs'].index(name)
            text = (folder / f'pest/in{i}.tpl').read_text(encoding='utf-8')
            _, content = template(text, None, case['params'], best['parameters'])
            target.write_text(content, encoding='utf-8')
        else:
            shutil.copyfile(folder / 'model' / name, target)
