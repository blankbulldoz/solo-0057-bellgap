from pathlib import Path

from .codec import decode
from .schema import MissingError


ROOT = Path(__file__).resolve().parent.parent / 'examples'
SAMPLES = {
    'riverside': ('riverside-capture', 'riverside-baseline', 'riverside-proposed'),
    'overnight': ('overnight-capture', 'overnight-policy', 'overnight-proposed'),
}

# 限额排程演练样例：同一录制与策略派生两份计划——
# budget 容量二，换序可满足关键硬时限；budget-tight 容量一再降，硬时限冲突可证无解。
BUDGET_SAMPLES = {
    'budget': ('budget-capture', 'budget-policy', 'budget-plan'),
    'budget-tight': ('budget-capture', 'budget-policy', 'budget-tight-plan'),
}


def _load(stem):
    return decode((ROOT / f'{stem}.json').read_bytes())


def sample(name):
    if name in SAMPLES:
        stems = SAMPLES[name]
        return {
            key: _load(stem)
            for key, stem in zip(('capture', 'policy', 'candidate'), stems)
        }
    if name in BUDGET_SAMPLES:
        capture, policy, plan = BUDGET_SAMPLES[name]
        return {'capture': _load(capture), 'policy': _load(policy), 'plan': _load(plan)}
    raise MissingError('没有这项演练示例')
