"""接收端分钟容量下的限额排程演练。

在既有分组时钟（:mod:`bellgap.groups`）语义之上增加一层共享时隙：

* 值班员为每个接收端给出「每分钟最多发出的通知条数」，同一接收端下的
  所有通知组共享该额度；未给容量的接收端与无计划演练保持原行为。
* 可对指定告警的指定通知阶段（首次/更新/重复/恢复/任意）设置最晚到达分钟。
* 任何实际发送分钟都不得早于组时钟按现行可见成员算出的合格分钟。
* 组在排队等待期间事实继续演变：并入、恢复、再触发都只改变发送时刻的
  可见快照；通知成员以实际发送时为准，发送后锚点也沿实际发送时刻更新。

模块提供三种确定性排程（无约束对照、先到先发、时限优先）和一个带记忆
的穷举搜索作为可行性裁决：找到解即给出可复算排程；遍历完合法选择则
证明确实无解；触及节点预算则只能报告「所选搜索未找到解」，不得冒充无解。
"""

from collections import defaultdict
from copy import deepcopy
from itertools import combinations
import sys

from .events import frames
from .activity import apply_event, initial_state
from .decision import evaluate
from .groups import GroupClock
from .keys import group_view, partition, sort_key
from .notices import notification
from .schema import InputError, array, fields, identifier, integer, text

sys.setrecursionlimit(10000)

ENGINE = 'bellgap-budget/1'

PHASES = ('initial', 'update', 'repeat', 'resolved', 'any')
PHASE_NAMES = {
    'initial': '首次', 'update': '更新', 'repeat': '重复',
    'resolved': '恢复', 'any': '任意阶段',
}

MAX_DEADLINES = 64
MAX_CAPACITY = 100
SEARCH_NODE_LIMIT = 150000
MAX_SCHEDULE_NOTICES = 12000


# ---------------------------------------------------------------------------
# 计划校验
# ---------------------------------------------------------------------------

def parse_budget_plan(raw, capture, policy):
    if not isinstance(raw, dict):
        raise InputError('限额计划应是对象')
    extra = set(raw) - {'name', 'capacity', 'deadlines'}
    if extra:
        raise InputError(f'限额计划含未知字段 {sorted(extra)}')
    name = text(raw['name'], '限额计划名称', low=1, high=120) if 'name' in raw else '限额排程'

    receivers = {row['id'] for row in policy['receivers']}
    capacity = {}
    if 'capacity' in raw:
        cap_raw = raw['capacity']
        if not isinstance(cap_raw, dict) or len(cap_raw) > len(receivers):
            raise InputError('capacity 应是接收端 ID 到分钟容量的对象（可留空表示不限）')
        for recv, value in cap_raw.items():
            rid = identifier(recv, '容量接收端 ID')
            if rid not in receivers:
                raise InputError(f'容量引用了未知接收端 {rid}')
            capacity[rid] = integer(value, f'{rid} 的分钟容量', 0, MAX_CAPACITY)

    alert_ids = {row['id'] for row in capture['initial']}
    alert_ids.update(row['id'] for row in capture['events'])
    deadlines = []
    for index, row in enumerate(array(raw.get('deadlines', []), '最晚到达点', 0, MAX_DEADLINES)):
        fields(row, f'最晚到达点[{index}]', ('alert', 'phase', 'by'), ('label', 'priority'))
        alert = identifier(row['alert'], f'最晚到达点[{index}] 的告警')
        if alert not in alert_ids:
            raise InputError(f'最晚到达点引用了录制中不存在的告警 {alert}')
        phase = row['phase']
        if phase not in PHASES:
            raise InputError(f'{alert} 的通知阶段应为 {"/".join(PHASES)} 之一')
        by = integer(row['by'], f'{alert} 的最晚到达分钟', 0, capture['duration'])
        item = {'index': index, 'alert': alert, 'phase': phase, 'by': by}
        if 'label' in row:
            item['label'] = text(row['label'], f'{alert} 时限说明', low=1, high=120)
        if 'priority' in row:
            item['priority'] = integer(row['priority'], f'{alert} 的优先数字', 1, 99)
        else:
            item['priority'] = _severity_priority(capture, alert)
        deadlines.append(item)
    return {'name': name, 'capacity': dict(sorted(capacity.items())), 'deadlines': deadlines}


def _severity_priority(capture, alert):
    """未显式给优先数字时，按录制中出现过的严重度推断（critical 最高）。"""
    labels = []
    opening = next((row for row in capture['initial'] if row['id'] == alert), None)
    if opening:
        labels.append(opening['labels'])
    for event in capture['events']:
        if event['id'] == alert and event['kind'] == 'firing' and 'labels' in event:
            labels.append(event['labels'])
    severities = {tags.get('severity') for tags in labels}
    if 'critical' in severities:
        return 1
    if 'warning' in severities:
        return 2
    return 3


# ---------------------------------------------------------------------------
# 确定性事实时间线：每分钟的裁决与分组可见成员（与 engine 同一套原语）
# ---------------------------------------------------------------------------

def build_timeline(capture, policy):
    event_frames = frames(capture['events'])
    active = initial_state(capture)
    routes = {route['id']: route for route in policy['routes']}
    views, decision_rows, event_by_tick = [], [], {}
    for tick in range(capture['duration']):
        events = event_frames.get(tick, ())
        if events:
            event_by_tick[tick] = list(events)
            for event in events:
                apply_event(active, event)
        rows = evaluate(policy, active, tick)
        decision_rows.append(rows)
        views.append(partition(rows, routes))
    return {'views': views, 'rows': decision_rows, 'events': event_by_tick, 'routes': routes}


def _member_diff(previous, current):
    previous, current = previous or {}, current or {}
    joined = sorted(current.keys() - previous.keys())
    departed = sorted(previous.keys() - current.keys())
    relabelled = sorted(alert for alert in previous.keys() & current.keys()
                        if previous[alert] != current[alert])
    return joined, departed, relabelled


def build_mutations(timeline, capture, policy):
    """每个组键在每个分钟的成员变化及可核对原因（事件 + 裁决翻转）。"""
    views, rows, events_by_tick = timeline['views'], timeline['rows'], timeline['events']
    result = defaultdict(list)
    prev_rows = {}
    for tick, current in enumerate(views):
        previous = views[tick - 1] if tick else {}
        affected = set()
        diffs = {}
        for key in set(previous) | set(current):
            joined, departed, relabelled = _member_diff(previous.get(key), current.get(key))
            if joined or departed or relabelled:
                diffs[key] = {'joined': joined, 'departed': departed, 'relabelled': relabelled}
                affected.update(joined + departed + relabelled)
        decision_changes = []
        for alert in sorted(affected):
            before = prev_rows.get(alert)
            after = rows[tick].get(alert)
            if before != after:
                decision_changes.append({
                    'alert': alert,
                    'visible': after['visible'] if after else False,
                    'route': after['route'] if after else None,
                    'receiver': after['receiver'] if after else None,
                    'mutes': after['mutes'] if after else [],
                    'inhibitors': after['inhibitors'] if after else [],
                })
        causes_events = [
            {'id': event['id'], 'kind': event['kind'],
             'labels': event.get('labels')}
            for event in events_by_tick.get(tick, ())
            if event['id'] in affected
        ]
        for key, diff in diffs.items():
            result[key].append({
                'tick': tick,
                'key': group_view(key),
                **diff,
                'causes': {'events': causes_events, 'decisions': decision_changes},
            })
        prev_rows = rows[tick]
    return dict(result)


# ---------------------------------------------------------------------------
# 时限匹配
# ---------------------------------------------------------------------------

def notice_carries(alert, kind, members, previous):
    departed = sorted(previous.keys() - members.keys())
    relabelled = sorted(alert_id for alert_id in previous.keys() & members.keys()
                       if previous[alert_id] != members[alert_id])
    return alert in members or alert in departed or alert in relabelled


def deadline_matches(deadline, kind, members, previous):
    if deadline['phase'] != 'any' and deadline['phase'] != kind:
        return False
    return notice_carries(deadline['alert'], kind, members, previous)


def notice_matches_deadline(deadline, notice):
    """对已生成通知（members/departed/relabelled 均为 ID 列表）做时限匹配。"""
    if deadline['phase'] != 'any' and deadline['phase'] != notice['kind']:
        return False
    alert = deadline['alert']
    return (alert in notice['members'] or alert in notice['departed']
            or alert in notice['relabelled'])


def evaluate_deadlines(plan, notifications):
    outcome = []
    for deadline in plan['deadlines']:
        matches = [
            (index, notice) for index, notice in enumerate(notifications)
            if notice_matches_deadline(deadline, notice)
        ]
        earliest = min(matches, key=lambda item: item[1]['tick'], default=None)
        arrival = earliest[1]['tick'] if earliest else None
        outcome.append({
            **deadline,
            'arrival': arrival,
            'slack': None if arrival is None else deadline['by'] - arrival,
            'met': arrival is not None and arrival <= deadline['by'],
            'notice_index': earliest[0] if earliest else None,
            'receiver': earliest[1]['receiver'] if earliest else None,
            'group': earliest[1]['group'] if earliest else None,
            'kind': earliest[1]['kind'] if earliest else None,
        })
    return outcome


# ---------------------------------------------------------------------------
# 排程模拟
# ---------------------------------------------------------------------------

def _preview_kind(clock, members):
    if clock.last is None:
        return 'initial'
    if not members:
        return 'resolved'
    if members == clock.sent:
        return 'repeat'
    return 'update'


def _candidate(item):
    key, clock, route, members, due = item
    return {'key': key, 'clock': clock, 'route': route, 'members': members, 'due': due}


def run_schedule(timeline, plan, mode='fcfs', choices=None):
    """按给定策略跑完整分钟模拟。

    mode: ``eager`` 不施容量（顺序与现行引擎一致）；``fcfs`` 先到先发；
    ``priority`` 硬时限优先。``choices`` 供搜索回放：{(tick, receiver): [key...]}。
    """
    views = timeline['views']
    routes = timeline['routes']
    duration = len(views)
    changes_by_key = timeline.get('mutations') or build_mutations(timeline, {}, {})
    clocks = {}
    notifications, traces, minute_log = [], [], []
    eligible_since = {}
    deferrals_by_key = defaultdict(list)
    satisfied = set()
    notice_serial = 0
    rank_mode = 'fcfs' if choices is not None else mode

    for tick in range(duration):
        current = views[tick]

        # 新组在本分钟首次出现，组时钟从本分钟起算（与 engine 的 setdefault 一致）。
        for key in current:
            if key not in clocks:
                clocks[key] = GroupClock(tick)

        # 首发前整组清空：首次发送取消，时钟删除（先于合格判断，同现行语义）。
        for key in list(clocks):
            clock = clocks[key]
            if not current.get(key) and clock.last is None:
                minute_log.append({
                    'tick': tick, 'receiver': routes[key[0]]['receiver'],
                    'capacity': plan['capacity'].get(routes[key[0]]['receiver']),
                    'event': 'initial-cancelled', 'group': group_view(key),
                    'reason': '首发等待期间组内可见成员全部退出，首次通知取消',
                })
                del clocks[key]
                eligible_since.pop(key, None)
                deferrals_by_key.pop(key, None)

        candidates_by_recv = defaultdict(list)
        eligible_keys = set()
        for key, clock in clocks.items():
            route = routes[key[0]]
            members = current.get(key, {})
            due = clock.due(route, members)
            if tick >= due:
                candidates_by_recv[route['receiver']].append((key, clock, route, members, due))
                eligible_keys.add(key)

        # 连续合格区间的起点：若组时钟因成员回到与已送快照一致而暂时不再合格，
        # 旧的排队起点作废，下次合格重新计时。
        for key in list(eligible_since):
            if key not in eligible_keys:
                eligible_since.pop(key)
        for key in eligible_keys:
            eligible_since.setdefault(key, tick)

        tick_dispatches = []
        for receiver in sorted(candidates_by_recv):
            candidates = candidates_by_recv[receiver]
            # eager 是无容量对照，必须逐分钟按现行顺序发完所有合格组。
            capacity = None if rank_mode == 'eager' else plan['capacity'].get(receiver)
            ordered = rank_candidates(candidates, rank_mode, plan, tick,
                                      eligible_since, satisfied)

            if choices is not None and (tick, receiver) in choices:
                chosen_keys = choices[(tick, receiver)]
                by_key = {item[0]: item for item in ordered}
                chosen = [by_key[key] for key in chosen_keys if key in by_key]
                if capacity is not None and len(chosen) > capacity:
                    raise InputError('搜索排程选择超出接收端容量')
            elif capacity is None:
                chosen = ordered
            else:
                chosen = ordered[:capacity]
            chosen_keys = {item[0] for item in chosen}

            eligible_refs = [group_view(item[0]) for item in ordered]
            sent_refs = [group_view(item[0]) for item in chosen]
            deferred_items = [item for item in ordered if item[0] not in chosen_keys]
            deferred_refs = [group_view(item[0]) for item in deferred_items]
            if deferred_items or capacity is not None:
                minute_log.append({
                    'tick': tick, 'receiver': receiver, 'capacity': capacity,
                    'event': 'slot-allocation',
                    'eligible': eligible_refs, 'sent': sent_refs, 'deferred': deferred_refs,
                    'contenders': len(ordered),
                    'reason': _allocation_reason(capacity, len(ordered), len(chosen)),
                })

            for item in deferred_items:
                key = item[0]
                deferrals_by_key[key].append({
                    'tick': tick, 'receiver': receiver, 'capacity': capacity,
                    'contenders': len(ordered), 'position': ordered.index(item) + 1,
                    'sent': sent_refs,
                })

            for item in chosen:
                key, clock, route, members, due = item
                since = eligible_since.get(key, tick)
                anchor = clock.last if clock.last is not None else clock.opened
                previous_snapshot = dict(clock.sent)
                kind = _preview_kind(clock, members)
                notice = notification(key, route, tick, kind, members, previous_snapshot)
                member_changes = [
                    {**record, 'during_queue': record['tick'] >= since}
                    for record in changes_by_key.get(key, [])
                    if anchor <= record['tick'] <= tick
                ]
                tick_dispatches.append({
                    'key': key, 'clock': clock, 'notice': notice, 'kind': kind,
                    'receiver': receiver, 'due': due, 'since': since,
                    'members': members,
                    'member_changes': member_changes,
                    'deferrals': deferrals_by_key.pop(key, []),
                    'previous_snapshot': previous_snapshot,
                })

        # 同一分钟内的通知按现行引擎的组键顺序落账，保证无容量对照与原回放逐字一致。
        for dispatch in sorted(tick_dispatches, key=lambda row: sort_key(row['key'])):
            key, clock = dispatch['key'], dispatch['clock']
            notice, kind, members = dispatch['notice'], dispatch['kind'], dispatch['members']
            notifications.append(notice)
            traces.append({
                'index': notice_serial,
                'tick': tick,
                'group': group_view(key),
                'kind': kind,
                'receiver': dispatch['receiver'],
                'earliest_tick': dispatch['due'],
                'eligible_since': dispatch['since'],
                'queue_wait': tick - dispatch['since'],
                'deferrals': dispatch['deferrals'],
                'member_changes': dispatch['member_changes'],
            })
            notice_serial += 1
            eligible_since.pop(key, None)
            clock.last, clock.sent = tick, dict(members)
            for deadline in plan['deadlines']:
                if deadline_matches(deadline, kind, members, dispatch['previous_snapshot']):
                    satisfied.add(deadline['index'])
            if kind == 'resolved':
                del clocks[key]

        if len(notifications) > MAX_SCHEDULE_NOTICES:
            raise InputError('限额排程展开的通知过多，请缩短录制或放宽分组')

    deadlines = evaluate_deadlines(plan, notifications)
    groups = group_statistics(clocks, traces, timeline)
    metrics = build_metrics(notifications, traces, deadlines, groups)
    return {
        'strategy': mode if choices is None else 'search',
        'notifications': notifications,
        'traces': traces,
        'minute_log': minute_log,
        'deadlines': deadlines,
        'feasible': all(item['met'] for item in deadlines),
        'metrics': metrics,
        'groups': groups,
    }


def _allocation_reason(capacity, contenders, sent_count):
    if capacity is None:
        return '该接收端未设分钟容量，全部合格组即时发送'
    if contenders <= capacity:
        return f'合格组 {contenders} 个未超过容量 {capacity}，全部发送'
    return f'合格组 {contenders} 个共享每分钟 {capacity} 条额度，本分钟发出 {sent_count} 条，其余顺延'


def rank_candidates(candidates, mode, plan, tick, eligible_since, satisfied):
    if mode == 'eager':
        return sorted(candidates, key=lambda item: sort_key(item[0]))
    if mode == 'fcfs':
        return sorted(candidates, key=lambda item: (
            eligible_since.get(item[0], tick), sort_key(item[0])))
    if mode == 'priority':
        def urgency(item):
            key, clock, route, members, due = item
            kind = _preview_kind(clock, members)
            top = (10 ** 9, 10 ** 9, 99)
            for deadline in plan['deadlines']:
                if deadline['index'] in satisfied:
                    continue
                if deadline_matches(deadline, kind, members, clock.sent):
                    rank = (0, deadline['by'], deadline.get('priority', 50))
                    top = min(top, rank)
            return (top[0], top[1], top[2],
                    eligible_since.get(key, tick), sort_key(key))
        return sorted(candidates, key=urgency)
    raise InputError(f'未知排程策略 {mode}')


def group_statistics(clocks_at_end, traces, timeline):
    stats = {}
    for index, trace in enumerate(traces):
        view = trace['group']
        key = (view['route'], tuple(sorted(view['tags'].items())))
        row = stats.setdefault(key, {
            'group': view, 'receiver': trace['receiver'],
            'sends': 0, 'first_tick': trace['tick'], 'last_tick': trace['tick'],
            'queue_waits': [], 'send_ticks': [],
        })
        row['sends'] += 1
        row['last_tick'] = trace['tick']
        row['queue_waits'].append(trace['queue_wait'])
        row['send_ticks'].append(trace['tick'])
    result = []
    for key, row in stats.items():
        ticks = row['send_ticks']
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        result.append({
            'group': row['group'], 'receiver': row['receiver'],
            'sends': row['sends'], 'first_tick': row['first_tick'], 'last_tick': row['last_tick'],
            'max_queue_wait': max(row['queue_waits'], default=0),
            'total_queue_wait': sum(row['queue_waits']),
            'max_send_gap': max(gaps, default=0),
        })
    for key, clock in clocks_at_end.items():
        view = group_view(key)
        if key not in stats:
            result.append({
                'group': view, 'receiver': timeline['routes'][key[0]]['receiver'],
                'sends': 0, 'first_tick': clock.opened, 'last_tick': None,
                'max_queue_wait': 0, 'total_queue_wait': 0, 'max_send_gap': 0,
                'open_clock': {'opened': clock.opened, 'last': clock.last,
                               'next': clock.due(timeline['routes'][key[0]],
                                                 timeline['views'][-1].get(key, {}))},
            })
    return sorted(result, key=lambda row: sort_key((row['group']['route'],
                                                    tuple(sorted(row['group']['tags'].items())))))


def build_metrics(notifications, traces, deadlines, groups):
    queue_waits = [trace['queue_wait'] for trace in traces]
    critical = [d for d in deadlines if d.get('priority', 50) <= 2] or deadlines
    slack_values = [d['slack'] for d in critical if d['slack'] is not None]
    return {
        'notifications': len(notifications),
        'total_queue_wait': sum(queue_waits),
        'max_queue_wait': max(queue_waits, default=0),
        'max_group_starvation': max((row['max_queue_wait'] for row in groups), default=0),
        'long_wait_groups': [
            {'group': row['group'], 'max_queue_wait': row['max_queue_wait']}
            for row in groups if row['max_queue_wait'] >= 2
        ],
        'critical_min_slack': min(slack_values, default=None),
        'deadlines_met': sum(1 for d in deadlines if d['met']),
        'deadlines_total': len(deadlines),
        'latency_by_alert': [
            {'alert': d['alert'], 'phase': d['phase'], 'arrival': d['arrival'],
             'by': d['by'], 'slack': d['slack'], 'met': d['met']}
            for d in deadlines
        ],
    }


# ---------------------------------------------------------------------------
# 穷举搜索：可行性裁决 + 容量冲突证书
# ---------------------------------------------------------------------------

def search_schedule(timeline, plan, node_limit=SEARCH_NODE_LIMIT):
    views, routes, duration = timeline['views'], timeline['routes'], len(timeline['views'])
    info = {'nodes': 0, 'memo_states': 0, 'limit': node_limit, 'status': 'unknown'}
    memo_failed = set()

    def clock_signature(clocks):
        rows = [
            (sort_key(key), clock.opened, clock.last,
             tuple(sorted((alert, tuple(sorted(labels.items())))
                          for alert, labels in clock.sent.items())))
            for key, clock in clocks.items()
        ]
        return tuple(sorted(rows, key=lambda row: row[0]))

    def setup_tick(tick, clocks):
        current = views[tick]
        for key in current:
            if key not in clocks:
                clocks[key] = GroupClock(tick)
        for key in list(clocks):
            if not current.get(key) and clocks[key].last is None:
                del clocks[key]

    def gather(tick, clocks):
        tasks = []
        by_recv = defaultdict(list)
        for key, clock in clocks.items():
            route = routes[key[0]]
            members = views[tick].get(key, {})
            if tick >= clock.due(route, members):
                by_recv[route['receiver']].append((key, clock, route, members))
        for receiver in sorted(by_recv):
            candidates = sorted(by_recv[receiver], key=lambda item: sort_key(item[0]))
            tasks.append((receiver, candidates, plan['capacity'].get(receiver)))
        return tasks

    def matches_for_dispatch(deadline_indexes, kind, members, previous):
        hit = set()
        for index in deadline_indexes:
            deadline = plan['deadlines'][index]
            if deadline_matches(deadline, kind, members, previous):
                hit.add(index)
        return hit

    def branch_order(candidates, cap):
        combos = list(combinations(candidates, cap))
        if cap == 0:
            return combos
        def score(combo):
            rank = []
            for item in combo:
                key, clock, route, members = item
                kind = _preview_kind(clock, members)
                urgency = (10 ** 9, 10 ** 9)
                for deadline in plan['deadlines']:
                    if deadline_matches(deadline, kind, members, clock.sent):
                        urgency = min(urgency, (0, deadline['by']))
                rank.append((urgency, sort_key(key)))
            return sorted(rank)
        return sorted(combos, key=lambda combo: score(combo))

    def dfs_tick(tick, clocks, satisfied, choices):
        info['nodes'] += 1
        if info['nodes'] > node_limit:
            info['status'] = 'budget'
            return None
        if tick >= duration:
            return choices if len(satisfied) == len(plan['deadlines']) else None
        if any(index not in satisfied and plan['deadlines'][index]['by'] < tick
               for index in range(len(plan['deadlines']))):
            return None
        sig = (tick, clock_signature(clocks), tuple(sorted(satisfied)))
        if sig in memo_failed:
            return None
        setup_tick(tick, clocks)
        tasks = gather(tick, clocks)
        result = dfs_tasks(tick, 0, tasks, clocks, satisfied, choices)
        if result is None:
            memo_failed.add(sig)
        else:
            info['memo_states'] = len(memo_failed)
        return result

    def dfs_tasks(tick, ti, tasks, clocks, satisfied, choices):
        if ti == len(tasks):
            return dfs_tick(tick + 1, clocks, satisfied, choices)
        receiver, candidates, cap = tasks[ti]
        if cap is None or len(candidates) <= cap:
            selected = candidates
            new_clocks = clocks
            new_satisfied = set(satisfied)
            for key, clock, route, members in selected:
                kind = _preview_kind(clock, members)
                new_satisfied |= matches_for_dispatch(
                    range(len(plan['deadlines'])), kind, members, clock.sent)
                clock.last, clock.sent = tick, dict(members)
                if kind == 'resolved':
                    del new_clocks[key]
            return dfs_tasks(tick, ti + 1, tasks, new_clocks, new_satisfied, choices)

        for combo in branch_order(candidates, cap):
            branch_clocks = deepcopy(clocks)
            branch_satisfied = set(satisfied)
            branch_choices = dict(choices)
            chosen_keys = []
            for key, clock, route, members in combo:
                live = branch_clocks[key]
                kind = _preview_kind(live, members)
                branch_satisfied |= matches_for_dispatch(
                    range(len(plan['deadlines'])), kind, members, live.sent)
                live.last, live.sent = tick, dict(members)
                chosen_keys.append(key)
                if kind == 'resolved':
                    del branch_clocks[key]
            branch_choices[(tick, receiver)] = tuple(chosen_keys)
            result = dfs_tasks(tick, ti + 1, tasks, branch_clocks,
                               branch_satisfied, branch_choices)
            if result is not None:
                return result
        return None

    choices = dfs_tick(0, {}, set(), {})
    if choices is not None:
        info['status'] = 'feasible'
        return {'status': 'feasible', 'choices': choices, 'search': info}
    if info['status'] == 'budget':
        return {'status': 'unknown', 'choices': None, 'search': info}
    info['status'] = 'infeasible'
    return {'status': 'infeasible', 'choices': None, 'search': info,
            'certificate': capacity_certificate(timeline, plan)}


def capacity_certificate(timeline, plan, eager=None):
    """用无约束（现行时钟）排程定位「零余量必占时隙」的容量冲突证据。

    对首次阶段而言，组时钟的最早合格分钟只由组首次出现分钟与 wait 决定，
    不会被排队改变；若时限恰好等于该最早分钟，则该通知必须占据那个
    ``(接收端, 分钟)`` 时隙。同一时隙的这类硬性需求超过容量即构成
    可复核的必要条件冲突。
    """
    if eager is None:
        eager = run_schedule(timeline, {**plan, 'capacity': {}}, mode='eager')
    slots = defaultdict(list)
    for deadline in plan['deadlines']:
        matches = [d for d in eager['deadlines'] if d['index'] == deadline['index']]
        if not matches:
            continue
        row = matches[0]
        if row['arrival'] is None:
            continue
        if row['arrival'] > deadline['by']:
            slots[('unconstrained-late', deadline['by'])].append({
                'alert': deadline['alert'], 'phase': deadline['phase'],
                'earliest': row['arrival'], 'by': deadline['by'],
            })
            continue
        if deadline['by'] == row['arrival'] and row['receiver'] is not None:
            slots[(row['receiver'], row['arrival'])].append({
                'alert': deadline['alert'], 'phase': deadline['phase'],
                'deadline': deadline['by'], 'group': row['group'],
            })
    conflicts = []
    for (receiver, tick), demands in slots.items():
        if receiver == 'unconstrained-late':
            conflicts.append({'type': 'unconstrained-late', 'demands': demands})
            continue
        capacity = plan['capacity'].get(receiver)
        if capacity is None:
            continue
        if len(demands) > capacity:
            conflicts.append({
                'type': 'deadline-capacity', 'receiver': receiver, 'tick': tick,
                'capacity': capacity, 'required': len(demands), 'demands': demands,
                'rule': f'第 {tick} 分钟接收端 {receiver} 有 {len(demands)} 个零余量硬时限'
                        f'必须在本分钟发送，而分钟容量只有 {capacity}',
            })
    return conflicts


# ---------------------------------------------------------------------------
# 报告编排与方案比较
# ---------------------------------------------------------------------------

def compare_rows(schedules):
    rows = []
    labels = {'eager': '无容量约束（现行行为）', 'fcfs': '先到先发',
              'priority': '时限优先', 'search': '搜索可行排程'}
    for name, result in schedules.items():
        if result is None:
            rows.append({'strategy': name, 'label': labels.get(name, name), 'available': False})
            continue
        m = result['metrics']
        rows.append({
            'strategy': name,
            'label': labels.get(name, name),
            'available': True,
            'feasible': result['feasible'],
            'deadlines_met': m['deadlines_met'],
            'deadlines_total': m['deadlines_total'],
            'critical_min_slack': m['critical_min_slack'],
            'total_queue_wait': m['total_queue_wait'],
            'max_queue_wait': m['max_queue_wait'],
            'max_group_starvation': m['max_group_starvation'],
            'notifications': m['notifications'],
            'long_wait_groups': m['long_wait_groups'],
        })
    return rows


def build_story(plan, schedules, verdict):
    story = []
    fcfs = schedules.get('fcfs')
    priority = schedules.get('priority')
    search = schedules.get('search')
    for deadline in plan['deadlines']:
        if deadline['phase'] != 'initial':
            continue
        if fcfs is not None:
            row = next((d for d in fcfs['deadlines'] if d['index'] == deadline['index']), None)
            if row and not row['met'] and row['arrival'] is not None:
                story.append(
                    f"先到先发把 {deadline['alert']} 的首次通知排在第 {row['arrival']} 分钟，"
                    f"晚于最晚到达点第 {deadline['by']} 分钟（余量 {row['slack']}）；"
                    f"原因是同一合格分钟内该组在共享接收端的组键顺序中靠后，"
                    f"容量槽位被先排序的组占用。")
        if priority is not None:
            row = next((d for d in priority['deadlines'] if d['index'] == deadline['index']), None)
            if row and row['met']:
                story.append(
                    f"时限优先把 {deadline['alert']} 的首次通知提前到第 {row['arrival']} 分钟，"
                    f"满足第 {deadline['by']} 分钟的硬时限（余量 {row['slack']} 分钟）。")
    if verdict['status'] == 'infeasible':
        for cert in verdict.get('certificate') or []:
            if cert.get('type') == 'deadline-capacity':
                story.append('容量再降后出现硬性时隙冲突：' + cert['rule'] +
                             '；穷举搜索同样遍历完全部合法选择，结论为确实无解，'
                             '而不是某个启发式排序没有找到。')
    if verdict['status'] == 'unknown':
        story.append('搜索触及节点预算仍未判定，不能据此宣称无解；请放宽容量或减少时限后重试。')
    if not story:
        story.append('各排程均按输入容量与时限完成模拟，可在比较表与通知追查中核对。')
    return story


def schedule_rehearsal(capture, policy, plan_raw):
    plan = parse_budget_plan(plan_raw or {}, capture, policy)
    timeline = build_timeline(capture, policy)
    timeline['mutations'] = build_mutations(timeline, capture, policy)

    eager = run_schedule(timeline, plan, mode='eager')
    fcfs = run_schedule(timeline, plan, mode='fcfs')
    priority = run_schedule(timeline, plan, mode='priority')
    search_outcome = search_schedule(timeline, plan)

    search_run = None
    if search_outcome['status'] == 'feasible':
        search_run = run_schedule(timeline, plan, mode='search',
                                  choices=search_outcome['choices'])
        search_run['search_info'] = search_outcome['search']
    elif search_outcome['status'] == 'infeasible':
        search_run = {'strategy': 'search', 'notifications': [], 'traces': [],
                      'minute_log': [], 'deadlines': [], 'feasible': False,
                      'metrics': build_metrics([], [], [], []), 'groups': [],
                      'search_info': search_outcome['search']}

    schedules = {'eager': eager, 'fcfs': fcfs, 'priority': priority,
                 'search': search_run}

    if search_outcome['status'] == 'feasible':
        verdict = {'status': 'feasible', 'basis': 'search-found',
                   'search': search_outcome['search'], 'certificate': None,
                   'message': '穷举搜索找到满足全部硬时限的排程，可复算其逐分钟选择。'}
    elif search_outcome['status'] == 'infeasible':
        verdict = {'status': 'infeasible', 'basis': 'search-proved-infeasible',
                   'search': search_outcome['search'],
                   'certificate': search_outcome['certificate'],
                   'message': '穷举搜索遍历全部合法容量分配后仍无满足全部硬时限的排程。'}
    else:
        any_feasible = any(result and result['feasible']
                           for name, result in schedules.items() if name != 'eager')
        verdict = {'status': 'feasible' if any_feasible else 'uncertain',
                   'basis': 'heuristic' if any_feasible else 'search-budget',
                   'search': search_outcome['search'], 'certificate': None,
                   'message': '搜索达到节点预算；当前启发式排程'
                             + ('已找到可行解。' if any_feasible else '也未满足全部时限，'
                                '但这不能证明确实无解。')}

    return {
        'engine': ENGINE,
        'duration': capture['duration'],
        'plan': plan,
        'receivers': policy['receivers'],
        'schedules': schedules,
        'comparison': compare_rows(schedules),
        'verdict': verdict,
        'story': build_story(plan, schedules, verdict),
    }
