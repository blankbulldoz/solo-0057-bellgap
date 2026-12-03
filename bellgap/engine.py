from .activity import apply_event, initial_state
from .clock import boundaries, next_deadline
from .decision import evaluate
from .events import frames
from .groups import GroupClock
from .keys import partition, sort_key
from .schema import InputError
from .trace import decision_changes
from .units import capture_to_seconds, policy_to_seconds


MAX_NOTIFICATIONS = 12000
MAX_EVIDENCE_REFERENCES = 100000


def run(capture, policy):
    """按整数秒展开通知时钟。

    材料声明的单位先在这里统一换算成秒：分钟材料的数值乘以 60，因此旧版
    的首次、恢复与重报都落在与签发时相同的物理时刻。
    """
    capture, policy = capture_to_seconds(capture), policy_to_seconds(policy)
    routes = {route['id']: route for route in policy['routes']}
    event_frames = frames(capture['events'])
    changes = boundaries(capture, policy, event_frames)
    end = capture['duration']
    active, clocks = initial_state(capture), {}
    decisions, current = {}, {}
    notices, trace = [], []
    budget = 0
    tick = next_change = next(changes)

    while tick < end:
        if tick == next_change:
            for event in event_frames.get(tick, ()):
                apply_event(active, event)
            updated = evaluate(policy, active, tick)
            for change in decision_changes(decisions, updated, tick):
                detail = change['decision']
                budget += 1 + len(detail['inhibitors']) if detail else 1
                trace.append(change)
            decisions, current = updated, partition(updated, routes)
            next_change = next(changes, end)

        for key in sorted(current.keys() | clocks.keys(), key=sort_key):
            route, members = routes[key[0]], current.get(key, {})
            clock = clocks.setdefault(key, GroupClock(tick))
            notice, retain = clock.advance(key, route, members, tick)
            if notice:
                notices.append(notice)
                budget += 1 + len(notice['members']) + len(notice['departed'])
            if not retain:
                del clocks[key]
        if len(notices) > MAX_NOTIFICATIONS or budget > MAX_EVIDENCE_REFERENCES:
            raise InputError('展开后的通知或裁决证据过多，请缩短录制或缩小策略范围')
        tick = min(next_change, next_deadline(clocks, routes, current, tick, end))

    return {
        'unit': 'second',
        'duration': end,
        'receivers': policy['receivers'],
        'notifications': notices,
        'changes': trace,
        'groups': [
            clocks[key].describe(key, routes[key[0]], current.get(key, {}))
            for key in sorted(clocks, key=sort_key)
        ],
    }
