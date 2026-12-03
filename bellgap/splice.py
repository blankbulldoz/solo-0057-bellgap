from .activity import initial_state
from .decision import evaluate
from .engine import Replay
from .events import frames
from .keys import group_view, partition, sort_key
from .schema import InputError, array


MAX_SEGMENTS = 8


def window(segment):
    start = segment.get('start', 0)
    return start, start + segment['duration']


def offset_frames(segment, start):
    return frames([{**event, 'tick': event['tick'] + start} for event in segment['events']])


def visible_groups(replay, active, tick):
    return partition(evaluate(replay.policy, active, tick), replay.routes)


def fact_diff(left, right):
    parts = []
    only_left = sorted(left.keys() - right.keys())
    only_right = sorted(right.keys() - left.keys())
    changed = sorted(alert for alert in left.keys() & right.keys() if left[alert] != right[alert])
    if only_left:
        parts.append('仅左段活跃：' + '、'.join(only_left))
    if only_right:
        parts.append('仅右段活跃：' + '、'.join(only_right))
    if changed:
        parts.append('标签不一致：' + '、'.join(changed))
    return '；'.join(parts)


def carried_evidence(key, route, clock, members):
    return {
        'group': group_view(key), 'receiver': route['receiver'],
        'opened': clock.opened, 'last': clock.last,
        'phase': 'waiting' if clock.last is None else 'open' if members else 'closing',
        'members': sorted(members), 'sent': sorted(clock.sent),
        'pending': clock.last is not None and clock.sent != members,
    }


def uncertain_evidence(key, route, clock, before, after):
    departed = sorted(before.keys() - after.keys())
    joined = sorted(after.keys() - before.keys())
    relabelled = sorted(alert for alert in before.keys() & after.keys() if before[alert] != after[alert])
    reasons = []
    if clock is None:
        reasons.append('交接前该组没有可沿用的时钟，首发等待从右段起点重新累计')
    if departed:
        reasons.append('缺口期间退出：' + '、'.join(departed))
    if joined:
        reasons.append('缺口期间加入：' + '、'.join(joined))
    if relabelled:
        reasons.append('缺口期间更换标签（可能恢复再触发）：' + '、'.join(relabelled))
    return {
        'group': group_view(key), 'receiver': route['receiver'],
        'before': sorted(before), 'after': sorted(after),
        'departed': departed, 'joined': joined, 'relabelled': relabelled,
        'anchors': {'opened': clock.opened, 'last': clock.last} if clock else None,
        'reason': '；'.join(reasons), 'confirm': None,
    }


def classify(replay, left_end, segment):
    """在右段起点核对交接事实，区分可沿用与证据不足的组时钟。"""
    start = segment.get('start', 0)
    initial = {row['id']: row['labels'] for row in segment['initial']}
    left_active = dict(replay.active)
    gap = start - left_end
    if gap == 0 and initial != left_active:
        raise InputError(
            f'第 {start} 分钟相邻两段交接的活跃事实不兼容（{fact_diff(left_active, initial)}），'
            '如中间确有未录制分钟，请为右段标注更晚的起点'
        )
    compatible = initial == left_active
    left = visible_groups(replay, left_active, left_end)
    right = visible_groups(replay, initial, start)
    carried, uncertain = [], []
    for key in sorted(replay.clocks.keys() | right.keys(), key=sort_key):
        route = replay.routes[key[0]]
        clock = replay.clocks.get(key)
        before, after = left.get(key, {}), right.get(key, {})
        if clock is not None and (compatible or before == after):
            carried.append(carried_evidence(key, route, clock, before))
        elif not compatible:
            uncertain.append(uncertain_evidence(key, route, clock, before, after))
    return {
        'at': start, 'observed': left_end, 'gap': gap, 'compatible': compatible,
        'carried': carried, 'uncertain': uncertain,
    }


def confirm_tick(notices, handoff):
    for entry in handoff['uncertain']:
        entry['confirm'] = min(
            (notice['tick'] for notice in notices
             if notice['tick'] >= handoff['at'] and notice['group'] == entry['group']),
            default=None,
        )


def run_segments(segments, policy):
    array(segments, '分段录制', 2, MAX_SEGMENTS)
    replay = Replay(policy)
    handoffs = []
    left_end = None
    for segment in segments:
        start, end = window(segment)
        if left_end is None:
            replay.active = initial_state(segment)
        else:
            if start < left_end:
                raise InputError(f'第 {start} 分钟的录制与上一段观察区间重叠，无法按顺序拼接')
            handoff = classify(replay, left_end, segment)
            if handoff['gap'] and handoff['compatible']:
                replay.run_window({}, left_end, start)
            replay.active = initial_state(segment)
            handoffs.append(handoff)
        replay.run_window(offset_frames(segment, start), start, end)
        left_end = end
    for handoff in handoffs:
        confirm_tick(replay.notices, handoff)
    return {
        'start': window(segments[0])[0],
        'duration': left_end,
        'receivers': policy['receivers'],
        'notifications': replay.notices,
        'changes': replay.trace,
        'groups': replay.describe_groups(),
        'handoffs': handoffs,
    }
