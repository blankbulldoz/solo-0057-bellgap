from pathlib import Path

from .codec import decode
from .schema import MissingError


ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {
    'riverside': ('riverside-capture', 'riverside-baseline', 'riverside-proposed'),
    'overnight': ('overnight-capture', 'overnight-policy', 'overnight-proposed'),
}
SEGMENT_SAMPLES = {
    'overnight-split': (('overnight-part1', 'overnight-part2'), 'overnight-policy'),
    'overnight-gap': (('overnight-part1', 'overnight-gap2'), 'overnight-policy'),
}


def load(stem):
    return decode((ROOT / f'{stem}.json').read_bytes())


def sample(name):
    if name in SAMPLES:
        return {
            key: load(stem)
            for key, stem in zip(('capture', 'policy', 'candidate'), SAMPLES[name])
        }
    if name in SEGMENT_SAMPLES:
        stems, policy = SEGMENT_SAMPLES[name]
        return {'segments': [load(stem) for stem in stems], 'policy': load(policy)}
    raise MissingError('没有这项演练示例')
