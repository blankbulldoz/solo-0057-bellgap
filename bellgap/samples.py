from pathlib import Path

from .codec import decode
from .schema import MissingError


ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {
    'riverside': ('riverside-capture', 'riverside-baseline', 'riverside-proposed'),
    'overnight': ('overnight-capture', 'overnight-policy', 'overnight-proposed'),
}
MAINT_SAMPLES = {
    'riverside-maint': ('riverside-maint-capture', 'riverside-maint-policy', 'riverside-maint-brief'),
}


def _read(stem):
    return decode((ROOT / f'{stem}.json').read_bytes())


def sample(name):
    if name in SAMPLES:
        return {
            key: _read(stem)
            for key, stem in zip(('capture', 'policy', 'candidate'), SAMPLES[name])
        }
    if name in MAINT_SAMPLES:
        capture, policy, brief = MAINT_SAMPLES[name]
        return {'capture': _read(capture), 'policy': _read(policy), 'brief': _read(brief)}
    raise MissingError('没有这项演练示例')
