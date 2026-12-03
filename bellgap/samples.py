from pathlib import Path

from .codec import decode
from .schema import MissingError


ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {
    'riverside': ('riverside-capture', 'riverside-baseline', 'riverside-proposed'),
    'overnight': ('overnight-capture', 'overnight-policy', 'overnight-proposed'),
    'seconds': ('riverside-seconds-capture', 'riverside-seconds-policy', 'riverside-seconds-early'),
    'boundary': ('overnight-seconds-capture', 'overnight-seconds-policy', 'overnight-seconds-policy'),
}


def sample(name):
    if name not in SAMPLES:
        raise MissingError('没有这项演练示例')
    return {
        key: decode((ROOT / f'{stem}.json').read_bytes())
        for key, stem in zip(('capture', 'policy', 'candidate'), SAMPLES[name])
    }
