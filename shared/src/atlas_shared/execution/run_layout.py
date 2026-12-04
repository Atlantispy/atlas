"""Directories shared by Atlas modules within a single saved run."""
from pathlib import Path
import re
from uuid import uuid4


def component(name):
    """A portable, single directory name."""
    if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', name)
            or name.upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
                                *(f'LPT{i}' for i in range(1, 10))}):
        raise ValueError(f'invalid run or module name: {name!r}')
    return name


def module_directory(save_root, run_id, module):
    return Path(save_root).resolve() / component(run_id) / component(module)


def new_attempt(module):
    """Reserve a unique attempt; the chain itself creates its journal and output."""
    attempt = module / 'attempts' / uuid4().hex[:12]
    attempt.mkdir(parents=True)
    return attempt
