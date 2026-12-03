"""独立通知语义预言机（回归套件专用）。

本模块与生产包 ``bellgap.engine`` / ``bellgap.groups`` 没有任何代码复用，
只按 PROJECT_SPEC.md「时钟与事实」一节的文字规则从零重写一套逐分钟模拟器，
作为决定逐批通知正确结果的独立依据：

1. 录制覆盖整数分钟 ``[0, duration)``；``initial`` 是第 0 分钟前仍在触发的身份。
2. 每分钟先应用该分钟事件，再做裁决（先事件、后裁决的顺序是规格明文）。
3. 路由按 priority 升序取第一条完全匹配；缺失标签与空字符串是不同的标签值；
   没命中走兜底。静默在半开区间 ``[start, end)`` 生效。
4. 抑制要求根、目标是不同身份，各自满足匹配式，且 equal 里的关联标签都实际
   存在且取值全相同；根只要活跃就可以提供证据（即使根自身被静默/抑制）。
5. 通知按 (路由 ID, group_by 标签值) 分组；标签缺失用 None、空串用 ''，二者
   有别；一个告警同一时刻至多落入一个通知组。
6. 组从未发送状态开始：可见成员持续 wait 分钟后发 initial；在此之前清空会
   取消首发（时钟销毁，重新累计）。首发之后成员或标签变化、且距上次发送
   interval 分钟才发 update；全空发 resolved；成员未变按 repeat 分钟发
   repeat；暂时清空但 resolved 尚未发出就重新活跃，沿用原发送锚点。
7. 引擎在 duration 停止，只声明覆盖范围内的结果。

预言机逐分钟推进（生产引擎用跳跃时钟，两者只是性能差异，语义必须一致）。
"""

from dataclasses import dataclass, field


# --------------------------------------------------------------------------- #
# 裁决层：匹配、静默、抑制（独立实现，不 import bellgap.*）
# --------------------------------------------------------------------------- #

def condition_holds(condition, tags):
    key, op = condition['key'], condition['op']
    present = key in tags
    if op in ('eq', 'neq'):
        if not present:
            return False
        equal = tags[key] == condition['value']
        return equal if op == 'eq' else not equal
    # present / absent
    return present if op == 'present' else not present


def all_match(conditions, tags):
    return all(condition_holds(condition, tags) for condition in conditions)


def select_route(routes, tags):
    """priority 已在材料规范化时排好序；取第一条完全匹配的路由。"""
    for route in routes:
        if all_match(route['match'], tags):
            return route
    raise AssertionError('兜底路由必须匹配所有告警，理论上不可达')


def active_mutes(mutes, tick):
    return [window for window in mutes if window['start'] <= tick < window['end']]


def matching_mute_ids(windows, tags):
    return [window['id'] for window in windows if all_match(window['match'], tags)]


def inhibition_evidence(rules, active, alert_id, tags):
    evidence = []
    for rule in rules:
        equal = rule['equal']
        if not all(key in tags for key in equal):
            continue
        if not all_match(rule['target'], tags):
            continue
        shared = tuple(tags[key] for key in equal)
        for root_id, root_tags in active.items():
            if root_id == alert_id:
                continue
            if not all(key in root_tags for key in equal):
                continue
            if tuple(root_tags[key] for key in equal) != shared:
                continue
            if not all_match(rule['root'], root_tags):
                continue
            evidence.append({'rule': rule['id'], 'root': root_id})
    # 与生产端保持同样的稳定次序，便于逐字段对照
    return sorted(evidence, key=lambda item: (item['rule'], item['root']))


def evaluate(policy, active, tick):
    windows = active_mutes(policy['mutes'], tick)
    rows = {}
    for alert_id in sorted(active):
        tags = active[alert_id]
        route = select_route(policy['routes'], tags)
        mutes = matching_mute_ids(windows, tags)
        inhibitors = inhibition_evidence(policy['inhibitions'], active, alert_id, tags)
        rows[alert_id] = {
            'id': alert_id,
            'labels': tags,
            'route': route['id'],
            'receiver': route['receiver'],
            'mutes': mutes,
            'inhibitors': inhibitors,
            'visible': not (mutes or inhibitors),
        }
    return rows


# --------------------------------------------------------------------------- #
# 分组层：group_by 的缺失值 (None) 与空串 ('') 必须落到不同的组
# --------------------------------------------------------------------------- #

def group_key(route, tags):
    return route['id'], tuple((key, tags.get(key)) for key in route['group_by'])


def group_view(key):
    route_id, parts = key
    return {'route': route_id, 'tags': dict(parts)}


def partition(decisions, routes_by_id):
    groups = {}
    for alert_id in sorted(decisions):
        row = decisions[alert_id]
        if not row['visible']:
            continue
        key = group_key(routes_by_id[row['route']], row['labels'])
        groups.setdefault(key, {})[alert_id] = row['labels']
    return groups


def group_sort_key(key):
    route_id, parts = key
    return route_id, tuple((name, value is not None, value or '') for name, value in parts)


# --------------------------------------------------------------------------- #
# 通知组时钟：首发取消 / 更新 / 重复 / 恢复 / 锚点保留
# --------------------------------------------------------------------------- #

@dataclass
class Clock:
    opened: int
    last: int | None = None
    sent: dict = field(default_factory=dict)

    def due(self, route, current):
        if self.last is None:
            return self.opened + route['wait']
        spacing = route['interval'] if self.sent != current else route['repeat']
        return self.last + spacing


def make_notice(key, route, tick, kind, current, previous):
    return {
        'tick': tick,
        'kind': kind,
        'receiver': route['receiver'],
        'group': group_view(key),
        'members': sorted(current),
        'departed': sorted(previous.keys() - current.keys()),
        'relabelled': sorted(
            alert for alert in previous.keys() & current.keys()
            if previous[alert] != current[alert]
        ),
    }


def advance_clock(clock, key, route, current, tick):
    """返回 (notice 或 None, retain)。retain=False 表示该组时钟应销毁。"""
    # 从未发送且当前无人：首发等待被清空取消，时钟没有存在意义
    if not current and clock.last is None:
        return None, False
    if tick < clock.due(route, current):
        return None, True
    if clock.last is None:
        kind = 'initial'
    elif not current:
        kind = 'resolved'
    elif current == clock.sent:
        kind = 'repeat'
    else:
        kind = 'update'
    notice = make_notice(key, route, tick, kind, current, clock.sent)
    clock.last = tick
    clock.sent = current
    return notice, bool(current)


# --------------------------------------------------------------------------- #
# 逐分钟模拟器
# --------------------------------------------------------------------------- #

def simulate(capture, policy):
    """按规格逐分钟重放，返回与 bellgap.rehearsal.replay 同形的报告主体。

    报告只含语义字段（notifications / changes / groups / duration /
    receivers），摘要字段由测试入口另行计算，避免把密钥化实现细节带进
    独立依据。
    """
    routes_by_id = {route['id']: route for route in policy['routes']}
    end = capture['duration']

    # 事件按分钟归并；同分钟多事件的应用次序不影响结果（不同身份互不相交），
    # 这里仍按 id 排序，保证可复现。
    frames = {}
    for event in capture['events']:
        frames.setdefault(event['tick'], []).append(event)
    for rows in frames.values():
        rows.sort(key=lambda event: event['id'])

    active = {row['id']: row['labels'] for row in capture['initial']}
    clocks = {}
    decisions = {}
    notices = []
    changes = []

    for tick in range(end):
        # 规格：每分钟先应用事件，再裁决
        if tick in frames:
            for event in frames[tick]:
                if event['kind'] == 'firing':
                    active[event['id']] = event['labels']
                else:
                    del active[event['id']]
        updated = evaluate(policy, active, tick)
        for alert_id in sorted(decisions.keys() | updated.keys()):
            if decisions.get(alert_id) != updated.get(alert_id):
                changes.append({'tick': tick, 'id': alert_id, 'decision': updated.get(alert_id)})
        decisions = updated
        current = partition(decisions, routes_by_id)

        for key in sorted(current.keys() | clocks.keys(), key=group_sort_key):
            route = routes_by_id[key[0]]
            members = current.get(key, {})
            clock = clocks.get(key)
            if clock is None:
                clock = Clock(tick)
                clocks[key] = clock
            notice, retain = advance_clock(clock, key, route, members, tick)
            if notice is not None:
                notices.append(notice)
            if not retain:
                del clocks[key]

    groups = [
        _describe(clocks[key], key, routes_by_id[key[0]], current.get(key, {}))
        for key in sorted(clocks, key=group_sort_key)
    ]
    return {
        'duration': end,
        'receivers': policy['receivers'],
        'notifications': notices,
        'changes': changes,
        'groups': groups,
    }


def _describe(clock, key, route, current):
    return {
        'group': group_view(key),
        'receiver': route['receiver'],
        'opened': clock.opened,
        'last': clock.last,
        'next': clock.due(route, current),
        'phase': 'waiting' if clock.last is None else 'open' if current else 'closing',
        'visible': sorted(current),
        'sent': sorted(clock.sent),
    }


def first_deliveries(report):
    """首达汇总：(告警 ID, 接收端) -> 第一次把该告警列为成员的分钟。"""
    first = {}
    for notice in report['notifications']:
        for alert_id in notice['members']:
            first.setdefault((alert_id, notice['receiver']), notice['tick'])
    return dict(sorted(first.items()))


def batch_signature(report):
    """逐批语义指纹：只保留每批的时间、类型、组、成员、退出、重标。"""
    return [
        {
            'tick': notice['tick'],
            'kind': notice['kind'],
            'receiver': notice['receiver'],
            'group': notice['group'],
            'members': notice['members'],
            'departed': notice['departed'],
            'relabelled': notice['relabelled'],
        }
        for notice in report['notifications']
    ]
