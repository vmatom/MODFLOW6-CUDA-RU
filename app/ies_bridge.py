"""Serial PEST++ model command. The only service is the worker in this private run."""
import os
from pathlib import Path
import time


def request(directory):
    token = os.urandom(16).hex()
    reply = directory / (token + '.done')
    tmp = directory / (token + '.tmp')
    tmp.write_text(token)
    tmp.rename(directory / 'solve.request')
    while not reply.exists():
        if (directory / 'failed.txt').exists() or (directory.parent / 'stop.request').exists():
            raise SystemExit(1)
        time.sleep(.01)
    reply.unlink()


if __name__ == '__main__':
    request(Path.cwd().parent)
