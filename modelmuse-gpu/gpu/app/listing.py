"""Reduce optional input echoes in DIS6 work copies. Never alter solver controls."""
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from calibration import package_paths, relative, require
from gpu_control import save

OPTIONS = re.compile(rb'(?im)^[ \t]*begin[ \t]+options\b[^\n]*\n(.*?)^[ \t]*end[ \t]+options\b', re.S)
ECHO = re.compile(rb'(?im)^[ \t]*print_input[ \t]*(?:#[^\r\n]*)?\r?\n')


def plan(d, outputs, generated):
    """Record only static, local model input files, never output controls or templates."""
    require(not any(Path(f).suffix.lower() == '.lst' for f in outputs),
            'PEST reads the LST file. Disable log reduction.')
    m = d / 'manager'
    names = [p for key, p in package_paths(m/'mfsim.nam', 'MODELS') if key == 'GWF6']
    candidates = {Path('mfsim.nam'), *names}
    for model in names:
        candidates.update(p for key, p in package_paths(m/model, 'PACKAGES')
                          if key in {'RCH6','DRN6','WEL6','GHB6','CHD6','RIV6','EVT6','OBS6'})
    files = []
    for name in sorted(candidates - set(generated)):
        with (m/name).open('rb') as f:
            options = OPTIONS.search(f.read(65536))
        if options and ECHO.search(options[1]):
            files.append(str(name))
    save(d/'compact_listing.json', files)
    return files


def apply_listing(folder):
    """Run only before MF6 starts, in the agent's private directory."""
    config = folder.parent/'compact_listing.json'
    if not config.is_file() or not re.fullmatch(r'agent_[0-9]+', folder.name):
        return
    for name in json.loads(config.read_text()):
        path = folder/relative(name)
        require(path.resolve().is_relative_to(folder.resolve()), 'File outside the working copy')
        with path.open('rb') as src:
            head = src.read(65536)
            options = OPTIONS.search(head)
            if not options or not ECHO.search(options[1]):
                continue
            header = head[:options.start(1)] + ECHO.sub(b'', options[1]) + head[options.end(1):]
            content = header + src.read()
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(content)
        try:
            Path(tmp.name).replace(path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
