from pathlib import Path

from .codec import decode
from .schema import MissingError


ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {
    'riverside': ('riverside-capture', 'riverside-baseline', 'riverside-proposed'),
    'overnight': ('overnight-capture', 'overnight-policy', 'overnight-proposed'),
}
DRILL_SAMPLES = ('handoff', 'fallback')


def sample(name):
    if name in DRILL_SAMPLES:
        return {
            'capture': decode((ROOT / f'{name}-capture.json').read_bytes()),
            'policy': decode((ROOT / f'{name}-policy.json').read_bytes()),
            'roster': decode((ROOT / f'{name}-roster.json').read_bytes()),
            'anchor': decode((ROOT / f'{name}-anchor.json').read_bytes()),
        }
    if name not in SAMPLES:
        raise MissingError('没有这项演练示例')
    return {
        key: decode((ROOT / f'{stem}.json').read_bytes())
        for key, stem in zip(('capture', 'policy', 'candidate'), SAMPLES[name])
    }
