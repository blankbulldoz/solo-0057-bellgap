"""bellgap/1 签发档案的冻结复算路径。

交接出去或已存档的 ``bellgap/1`` 档案必须继续按签发时的分钟规约复算，
不能随新版引擎升级而改变结果。这里保留旧版解析上限与旧版展开循环；新版
``bellgap/2`` 的秒级语义全部走现行模块。
"""

from collections import defaultdict
from itertools import groupby

from .codec import digest
from .decision import evaluate
from .inhibitions import parse_inhibitions
from .matcher import conditions, labels, matches
from .receivers import parse_receivers
from .schema import InputError, array, fields, identifier, integer, text, unique


ENGINE_VERSION = 'bellgap/1'
MAX_NOTIFICATIONS = 12000
MAX_EVIDENCE_REFERENCES = 100000


# ---- 旧版材料解析（上限与字段集合按签发时冻结） ----

def parse_initial(raw):
    result = []
    for row in array(raw, 'initial', 0, 64):
        fields(row, '开场告警', ('id', 'labels'))
        alert = identifier(row['id'], '开场告警 ID')
        result.append({'id': alert, 'labels': labels(row['labels'], alert)})
    unique([row['id'] for row in result], '开场告警 ID')
    return sorted(result, key=lambda row: row['id'])


def parse_events(raw, duration):
    result = []
    for row in array(raw, 'events', 0, 2000):
        fields(row, '告警事件', ('id', 'tick', 'kind'), ('labels',))
        alert = identifier(row['id'], '告警 ID')
        tick = integer(row['tick'], f'{alert} 的分钟', 0, duration - 1)
        kind = row['kind']
        event = {'id': alert, 'tick': tick, 'kind': kind}
        if kind == 'firing' and 'labels' in row:
            event['labels'] = labels(row['labels'], alert)
        elif kind != 'resolved' or 'labels' in row:
            raise InputError(f'{alert} 的事件类型或标签不合法')
        result.append(event)
    unique([(row['tick'], row['id']) for row in result], '分钟与告警组合')
    return sorted(result, key=lambda row: (row['tick'], row['id']))


def parse_capture(raw):
    fields(raw, '录制', ('name', 'duration', 'initial', 'events'))
    duration = integer(raw['duration'], '录制时长', 1, 1440)
    capture = {
        'name': text(raw['name'], '录制名称'), 'duration': duration,
        'initial': parse_initial(raw['initial']),
        'events': parse_events(raw['events'], duration),
    }
    active = {row['id']: row['labels'] for row in capture['initial']}
    for events in frames(capture['events']).values():
        for event in events:
            apply_event(active, event)
        if len(active) > 64:
            raise InputError('一段录制只支持同时在场至多六十四个告警')
    return capture


def parse_mutes(raw):
    windows = []
    for row in array(raw, 'mutes', 0, 32):
        fields(row, '静默', ('id', 'start', 'end', 'match', 'reason'))
        key = identifier(row['id'], '静默 ID')
        start = integer(row['start'], f'{key} 的开始', 0, 10079)
        windows.append({
            'id': key, 'start': start,
            'end': integer(row['end'], f'{key} 的结束', start + 1),
            'match': conditions(row['match'], key, 1),
            'reason': text(row['reason'], f'{key} 的原因'),
        })
    unique([row['id'] for row in windows], '静默 ID')
    return sorted(windows, key=lambda row: row['id'])


def parse_routes(raw, receivers, fallback):
    result = []
    for row in array(raw, 'routes', 1, 24):
        fields(row, '路由', ('id', 'priority', 'receiver', 'match', 'group_by', 'wait', 'interval', 'repeat'))
        route_id = identifier(row['id'], '路由 ID')
        receiver = identifier(row['receiver'], f'{route_id} 的接收端')
        if receiver not in receivers:
            raise InputError(f'{route_id} 引用了未知接收端 {receiver}')
        interval = integer(row['interval'], f'{route_id} 的更新间隔', 1)
        result.append({
            'id': route_id,
            'priority': integer(row['priority'], f'{route_id} 的优先级'),
            'receiver': receiver,
            'match': conditions(row['match'], route_id, 0 if route_id == fallback else 1),
            'group_by': sorted(unique([
                identifier(value, '分组键') for value in array(row['group_by'], '分组键', 0, 8)
            ], f'{route_id} 的分组键')),
            'wait': integer(row['wait'], f'{route_id} 的首次等待'),
            'interval': interval,
            'repeat': integer(row['repeat'], f'{route_id} 的重复间隔', interval),
        })
    unique([row['id'] for row in result], '路由 ID')
    unique([row['priority'] for row in result], '路由优先级')
    result.sort(key=lambda row: row['priority'])
    if result[-1]['id'] != fallback or result[-1]['match']:
        raise InputError('兜底路由必须排在最后且匹配所有告警')
    return result


def parse_policy(raw):
    fields(raw, '策略', ('name', 'receivers', 'routes', 'fallback', 'mutes', 'inhibitions'))
    receivers = parse_receivers(raw['receivers'])
    fallback = identifier(raw['fallback'], '兜底路由 ID')
    return {
        'name': text(raw['name'], '策略名称'),
        'receivers': receivers,
        'routes': parse_routes(raw['routes'], {row['id'] for row in receivers}, fallback),
        'fallback': fallback,
        'mutes': parse_mutes(raw['mutes']),
        'inhibitions': parse_inhibitions(raw['inhibitions']),
    }


# ---- 旧版展开循环（含签发时的边界记账） ----

def frames(events):
    return {tick: list(rows) for tick, rows in groupby(events, key=lambda row: row['tick'])}


def apply_event(active, event):
    alert, kind = event['id'], event['kind']
    if (alert in active) == (kind == 'firing'):
        raise InputError(f'第 {event["tick"]} 分钟的 {alert} 不能执行 {kind} 事件')
    if kind == 'firing':
        active[alert] = event['labels']
    else:
        del active[alert]


def boundaries(capture, policy, event_frames):
    marked = {0, *event_frames}
    for window in policy['mutes']:
        marked.update(value for value in (window['start'], window['end']) if value < capture['duration'])
    return iter(sorted(marked))


def next_deadline(clocks, routes, current, tick, limit):
    deadlines = (clocks[key].due(routes[key[0]], current.get(key, {})) for key in clocks)
    return min((deadline for deadline in deadlines if tick < deadline < limit), default=limit)


def decision_changes(before, after, tick):
    for alert in sorted(before.keys() | after.keys()):
        if before.get(alert) != after.get(alert):
            yield {'tick': tick, 'id': alert, 'decision': after.get(alert)}


def group_key(route, tags):
    return route['id'], tuple((key, tags.get(key)) for key in route['group_by'])


def group_view(key):
    route, parts = key
    return {'route': route, 'tags': dict(parts)}


def sort_key(key):
    route, parts = key
    return route, tuple((name, value is not None, value or '') for name, value in parts)


def partition(decisions, routes):
    groups = defaultdict(dict)
    for row in decisions.values():
        if row['visible']:
            key = group_key(routes[row['route']], row['labels'])
            groups[key][row['id']] = row['labels']
    return groups


def notification(key, route, tick, kind, members, previous):
    return {
        'tick': tick, 'kind': kind, 'receiver': route['receiver'], 'group': group_view(key),
        'members': sorted(members), 'departed': sorted(previous.keys() - members.keys()),
        'relabelled': sorted(alert for alert in previous.keys() & members.keys() if previous[alert] != members[alert]),
    }


class GroupClock:
    def __init__(self, opened, last=None, sent=None):
        self.opened, self.last, self.sent = opened, last, sent if sent is not None else {}

    def due(self, route, current):
        if self.last is None:
            return self.opened + route['wait']
        spacing = route['interval'] if self.sent != current else route['repeat']
        return self.last + spacing

    def advance(self, key, route, current, tick):
        if not current and self.last is None:
            return None, False
        if tick < self.due(route, current):
            return None, True
        if self.last is None:
            kind = 'initial'
        elif not current:
            kind = 'resolved'
        elif current == self.sent:
            kind = 'repeat'
        else:
            kind = 'update'
        notice = notification(key, route, tick, kind, current, self.sent)
        self.last, self.sent = tick, current
        return notice, bool(current)

    def describe(self, key, route, current):
        return {
            'group': group_view(key), 'receiver': route['receiver'], 'opened': self.opened,
            'last': self.last, 'next': self.due(route, current),
            'phase': 'waiting' if self.last is None else 'open' if current else 'closing',
            'visible': sorted(current), 'sent': sorted(self.sent),
        }


def run(capture, policy):
    routes = {route['id']: route for route in policy['routes']}
    event_frames = frames(capture['events'])
    changes = boundaries(capture, policy, event_frames)
    end = capture['duration']
    active, clocks = {row['id']: row['labels'] for row in capture['initial']}, {}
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
        'duration': end,
        'receivers': policy['receivers'],
        'notifications': notices,
        'changes': trace,
        'groups': [
            clocks[key].describe(key, routes[key[0]], current.get(key, {}))
            for key in sorted(clocks, key=sort_key)
        ],
    }


def replay(capture, policy):
    return {'engine': ENGINE_VERSION, 'capture': digest(capture), 'policy': digest(policy), **run(capture, policy)}


def make_archive(capture, policy):
    report = replay(capture, policy)
    body = {'engine': ENGINE_VERSION, 'capture': capture, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def verify(archive):
    fields(archive, '档案', ('engine', 'capture', 'policy', 'report', 'id'))
    if archive['engine'] != ENGINE_VERSION:
        raise InputError('档案声明的规约版本与内容不符')
    if not isinstance(archive['report'], dict) or archive['report'].get('engine') != ENGINE_VERSION:
        raise InputError('档案报告没有声明签发时的规约版本')
    if 'unit' in archive['capture'] or 'unit' in archive['policy']:
        raise InputError('bellgap/1 档案不应带单位字段')
    expected = make_archive(parse_capture(archive['capture']), parse_policy(archive['policy']))
    supplied = digest({key: value for key, value in archive.items() if key != 'id'})
    if supplied != archive['id'] or supplied != expected['id']:
        raise InputError('档案内容摘要或复算结果不一致')
    return {
        'id': expected['id'], 'engine': ENGINE_VERSION,
        'policy': expected['report']['policy'], 'capture': expected['report']['capture'],
        'verified': True,
    }
