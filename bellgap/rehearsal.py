from . import ENGINE_VERSION
from .activity import active_at
from .codec import digest
from .decision import evaluate
from .engine import run
from .schema import integer
from .splice import run_segments


def inspect(capture, policy, tick):
    tick = integer(tick, '检查分钟', 0, capture['duration'] - 1)
    return {'tick': tick, 'decisions': list(evaluate(policy, active_at(capture, tick), tick).values())}


def replay(capture, policy):
    return {
        'engine': ENGINE_VERSION, 'capture': digest(capture), 'policy': digest(policy),
        **run(capture, policy),
    }


def splice(segments, policy):
    return {
        'engine': ENGINE_VERSION, 'segments': [digest(segment) for segment in segments],
        'policy': digest(policy), **run_segments(segments, policy),
    }
