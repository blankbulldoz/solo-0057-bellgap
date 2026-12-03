"""带语义偏差的调度器（仅回归自检用，绝不进入生产包）。

这里实现两类真实改时钟时最容易引入的偏差，用来证明回归套件确实有牙齿：

* ``send_then_apply``：颠倒规格第 2 条的分钟内顺序——先按旧状态发送，再
  应用同分钟事件。间隔边界上发生的加入/退出会被整体推迟一个分钟。
* ``stale_members``：事件已经应用、裁决也更新了，但发通知时仍读上一分钟
  的组成员。成员集合与时钟锚点错位，退出/重入会落到错误的批次里。

两个调度器都复用同一份裁决与分组函数（偏差只在计时/取数环节），保证失败
信号精确指向调度语义，而不是路由或静默规则。
"""

from copy import deepcopy

from oracle import (
    Clock,
    advance_clock,
    evaluate,
    group_sort_key,
    partition,
)


def _frames(capture):
    frames = {}
    for event in capture['events']:
        frames.setdefault(event['tick'], []).append(event)
    for rows in frames.values():
        rows.sort(key=lambda event: event['id'])
    return frames


def _apply(active, event):
    if event['kind'] == 'firing':
        active[event['id']] = event['labels']
    else:
        del active[event['id']]


def _empty_report(capture, policy):
    return {
        'duration': capture['duration'],
        'receivers': policy['receivers'],
        'notifications': [],
        'changes': [],
        'groups': [],
    }


def send_then_apply(capture, policy):
    """偏差一：先发送后应用同分钟事件（规格要求先应用后裁决再发送）。"""
    routes_by_id = {route['id']: route for route in policy['routes']}
    frames = _frames(capture)
    end = capture['duration']

    active = {row['id']: row['labels'] for row in capture['initial']}
    clocks = {}
    decisions = evaluate(policy, active, 0)
    current = partition(decisions, routes_by_id)
    notices, changes = [], []

    for tick in range(end):
        # 偏差点：用上一分钟末的 current 先过时钟、发通知
        for key in sorted(current.keys() | clocks.keys(), key=group_sort_key):
            route = routes_by_id[key[0]]
            clock = clocks.get(key)
            if clock is None:
                clock = Clock(tick)
                clocks[key] = clock
            notice, retain = advance_clock(clock, key, route, current.get(key, {}), tick)
            if notice is not None:
                notices.append(notice)
            if not retain:
                del clocks[key]

        # 然后才应用本分钟事件并重新裁决
        if tick in frames:
            for event in frames[tick]:
                _apply(active, event)
        updated = evaluate(policy, active, tick)
        for alert_id in sorted(decisions.keys() | updated.keys()):
            if decisions.get(alert_id) != updated.get(alert_id):
                changes.append({'tick': tick, 'id': alert_id, 'decision': updated.get(alert_id)})
        decisions = updated
        current = partition(decisions, routes_by_id)

    report = _empty_report(capture, policy)
    report['notifications'] = notices
    report['changes'] = changes
    return report


def stale_members(capture, policy):
    """偏差二：事件与裁决是新的，发送时却读取上一分钟的组成员。

    时钟本身仍在当前分钟推进（首发时间不漂移），只有成员集合取数错位，
    复刻「时钟改动后锚点对、成员快照旧」这类真实回归。
    """
    routes_by_id = {route['id']: route for route in policy['routes']}
    frames = _frames(capture)
    end = capture['duration']

    active = {row['id']: row['labels'] for row in capture['initial']}
    clocks = {}
    decisions = {}
    stale = {}
    notices, changes = [], []

    for tick in range(end):
        if tick in frames:
            for event in frames[tick]:
                _apply(active, event)
        updated = evaluate(policy, active, tick)
        for alert_id in sorted(decisions.keys() | updated.keys()):
            if decisions.get(alert_id) != updated.get(alert_id):
                changes.append({'tick': tick, 'id': alert_id, 'decision': updated.get(alert_id)})
        decisions = updated
        fresh = partition(decisions, routes_by_id)

        # 偏差点：到期判断与当前分钟一致，但通知读到的成员是上一分钟快照
        for key in sorted(fresh.keys() | clocks.keys(), key=group_sort_key):
            route = routes_by_id[key[0]]
            clock = clocks.get(key)
            if clock is None:
                clock = Clock(tick)
                clocks[key] = clock
            if tick < clock.due(route, fresh.get(key, {})):
                continue
            notice, retain = advance_clock(clock, key, route, stale.get(key, {}), tick)
            if notice is not None:
                notices.append(notice)
            if not retain:
                del clocks[key]
        stale = deepcopy(fresh)

    report = _empty_report(capture, policy)
    report['notifications'] = notices
    report['changes'] = changes
    return report


MUTANTS = (
    ('send-then-apply', '先发送后应用同分钟事件', send_then_apply),
    ('stale-members', '发送时读取上一分钟的组成员', stale_members),
)
