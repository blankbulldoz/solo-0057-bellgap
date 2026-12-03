from . import ENGINE_VERSION
from .activity import active_at
from .codec import digest
from .decision import evaluate
from .engine import run
from .schema import integer
from .units import capture_to_seconds, policy_to_seconds


def inspect(capture, policy, tick):
    """检查指定秒的瞬时裁决；检查时刻与输出都使用秒。"""
    capture, policy = capture_to_seconds(capture), policy_to_seconds(policy)
    tick = integer(tick, '检查时刻（秒）', 0, capture['duration'] - 1)
    return {'unit': 'second', 'tick': tick, 'decisions': list(evaluate(policy, active_at(capture, tick), tick).values())}


def replay(capture, policy):
    return {
        'engine': ENGINE_VERSION, 'unit': 'second', 'capture': digest(capture), 'policy': digest(policy),
        **run(capture, policy),
    }
