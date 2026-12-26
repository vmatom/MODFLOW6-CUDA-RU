"""Allocate one fresh run directory per launch, shared across backends."""
from datetime import datetime
from pathlib import Path
import re
import win32event
from gpu_control import token


DEVICES = {None: '', 'check': '', 'cpu': '_CPU', 'gpu': '_GPU',
           'opencl': '_GPU', 'compare': '_CPU_GPU'}


def new_run(destination, source, *, mode=None, forward=False):
    """Use the folder containing the original mfsim.nam, even for staged runs."""
    root = Path(destination).resolve()
    root.mkdir(parents=True, exist_ok=True)
    name = Path(source).parent.name if source else ''
    if not name or name in ('.', '..') or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        name = 'model'
    prefix = f'{datetime.now():%Y%m%d}_{name}'
    suffix = ('_F' if forward else '') + DEVICES[mode]
    pattern = re.compile(re.escape(prefix) + r'_([0-9]+)(?:_F)?(?:_CPU_GPU|_CPU|_GPU)?', re.I)
    # Different suffixes can claim the same number. Serialize the scan and
    # creation across all local launchers, including CPU and GPU processes.
    gate = win32event.CreateMutex(None, False, 'MF6_runs_' + token(root))
    if win32event.WaitForSingleObject(gate, 30000) not in (0, 128):
        raise TimeoutError('Каталог расчётов занят')
    try:
        highest = max((int(match[1]) for item in root.iterdir()
                       if (match := pattern.fullmatch(item.name))), default=0)
        while True:
            highest += 1
            folder = root / f'{prefix}_{highest}{suffix}'
            try:
                folder.mkdir()
            except FileExistsError:
                continue
            return folder
    finally:
        win32event.ReleaseMutex(gate)


def calibration_start(folder):
    """Keep the timestamp embedded in legacy names. New jobs write settings at launch."""
    if re.fullmatch(r'\d{8}_\d{6}_(?:[a-z0-9_]{8}|hq\d+_a\d+_b\d+)', folder.name):
        try:
            return datetime.strptime(folder.name[:15], '%Y%m%d_%H%M%S')
        except ValueError:
            pass
    return datetime.fromtimestamp((folder / 'settings.json').stat().st_mtime)
