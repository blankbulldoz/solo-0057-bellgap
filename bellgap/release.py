"""维护静默提前解除：派生修订、影响识别、三方合并与可核对预演投影。

解除动作本身只是把已保存策略中某条静默的半开窗口 ``[start, end)``
缩短为 ``[start, at)``。本模块不直接接触存储：API 层负责解析材料与
头版，这里全部是纯函数，可用同一份录制反复复算。

裁决与通知引擎对“只改一条静默的结束分钟”天然给出反事实：基线策略与
解除策略的逐分钟差异只来自该窗口，因此投影可以把每条告警的放行、
继续静默、继续抑制和组等待都定位到具体分钟与证据。
"""

from copy import deepcopy

from .codec import digest
from .compare import compare
from .decision import evaluate
from .activity import active_at
from .matcher import matches
from .policy import parse_policy
from .rehearsal import replay
from .schema import InputError, MissingError, identifier, integer


# ---------------------------------------------------------------------------
# 修订构造
# ---------------------------------------------------------------------------

def find_mute(policy, mute_id):
    identifier(mute_id, '静默 ID')
    for row in policy['mutes']:
        if row['id'] == mute_id:
            return row
    raise MissingError(f'策略「{policy["name"]}」中没有静默 {mute_id}')


def revision_name(base_name, mute_id, at):
    suffix = f' · 提前解除 {mute_id}@{at}'
    limit = 120 - len(suffix)
    if len(base_name) > limit:
        base_name = base_name[:max(1, limit)]
    return f'{base_name}{suffix}'


def build_revision(base, mute_id, at, *, mode='direct'):
    """返回把 mute_id 的结束改为 at 后的规范化新策略。

    要求 ``start < at < 原 end``：解除必须是真正的提前结束，且新窗口
    仍至少包含一个裁决分钟。生成的策略仍是普通策略文档，可直接走既有
    回放、对照与封存复算路径。
    """
    mute = find_mute(base, mute_id)
    at = integer(at, '解除分钟', 0, 10080)
    if not (mute['start'] < at < mute['end']):
        raise InputError(
            f'解除分钟须晚于静默开始 {mute["start"]} 且早于原定结束 {mute["end"]}；'
            f'半开区间中第 {at} 分钟起该静默不再裁决'
        )
    revised = deepcopy(base)
    target = next(row for row in revised['mutes'] if row['id'] == mute_id)
    target['end'] = at
    revised['name'] = revision_name(base['name'], mute_id, at)
    # parse_policy 会重建为只含策略契约字段的规范化文档；谱系模式由登记
    # 日志记录，不写进策略本身，保证策略文档始终可被既有校验与档案复算接受。
    return parse_policy(revised)


def release_edit(base, mute_id, at):
    """不经过命名的最小编辑结果，供合并与复算共用。"""
    mute = find_mute(base, mute_id)
    at = integer(at, '解除分钟', 0, 10080)
    if not (mute['start'] < at < mute['end']):
        raise InputError(
            f'解除分钟须在静默窗口内：{mute["start"]} < {at} < {mute["end"]}'
        )
    edited = deepcopy(base)
    next(row for row in edited['mutes'] if row['id'] == mute_id)['end'] = at
    return edited


# ---------------------------------------------------------------------------
# 策略语义差异
# ---------------------------------------------------------------------------

def _scalar(base, head):
    if base == head:
        return None
    return {'base': base, 'head': head}


def _row_section(base_rows, head_rows):
    base_map = {row['id']: row for row in base_rows}
    head_map = {row['id']: row for row in head_rows}
    result = {}
    for row_id in sorted(set(base_map) | set(head_map)):
        if row_id not in base_map:
            result[row_id] = {'status': 'added', 'head': head_map[row_id]}
            continue
        if row_id not in head_map:
            result[row_id] = {'status': 'removed', 'base': base_map[row_id]}
            continue
        changes = {}
        for key in sorted(set(base_map[row_id]) | set(head_map[row_id])):
            before, after = base_map[row_id].get(key), head_map[row_id].get(key)
            if before != after:
                changes[key] = {'base': before, 'head': after}
        result[row_id] = {
            'status': 'changed' if changes else 'same',
            'changes': changes,
        }
    return result


def policy_diff(base, head):
    """两版已解析策略的逐对象差异，全部可直接核对。"""
    return {
        'name': _scalar(base['name'], head['name']),
        'fallback': _scalar(base['fallback'], head['fallback']),
        'receivers': _row_section(base['receivers'], head['receivers']),
        'routes': _row_section(base['routes'], head['routes']),
        'mutes': _row_section(base['mutes'], head['mutes']),
        'inhibitions': _row_section(base['inhibitions'], head['inhibitions']),
    }


# ---------------------------------------------------------------------------
# 录制内标签范围与影响识别
# ---------------------------------------------------------------------------

def tag_sets(capture):
    """录制中出现过的全部标签集（开场与每次触发携带的标签）。"""
    sets = [row['labels'] for row in capture['initial']]
    for event in capture['events']:
        if event['kind'] == 'firing' and 'labels' in event:
            sets.append(event['labels'])
    return sets


def scopes_overlap(capture, mute_a, mute_b):
    """两条静默的匹配范围是否在本录制中覆盖过同一个标签集。"""
    for tags in tag_sets(capture):
        if matches(mute_a['match'], tags) and matches(mute_b['match'], tags):
            return True
    return False


def windows_overlap(start_a, end_a, start_b, end_b):
    return max(start_a, start_b) < min(end_a, end_b)


def _mute_view(row):
    return {
        'id': row['id'], 'start': row['start'], 'end': row['end'],
        'reason': row['reason'], 'match': row['match'],
    }


def impact_items(capture, base, head, diff, mute_id, at):
    """识别头版相对预演基线的、可能改变同一解除动作结果的变更。"""
    items = []
    base_mute = find_mute(base, mute_id)
    base_mute_map = {row['id']: row for row in base['mutes']}
    head_mute_map = {row['id']: row for row in head['mutes']}
    mute_diff = diff['mutes'].get(mute_id)

    if mute_diff and mute_diff['status'] == 'removed':
        items.append({
            'kind': 'mute-removed', 'mute': mute_id,
            'message': f'头版已删除待解除静默 {mute_id}，解除动作失去作用对象',
        })
    elif mute_diff and mute_diff['status'] == 'changed':
        fields = sorted(mute_diff['changes'])
        items.append({
            'kind': 'mute-target-changed', 'mute': mute_id, 'fields': fields,
            'message': f'头版修改了待解除静默 {mute_id} 的字段：{", ".join(fields)}',
        })

    for other_id, change in diff['mutes'].items():
        if other_id == mute_id or change['status'] == 'same':
            continue
        head_row = head_mute_map.get(other_id) or base_mute_map.get(other_id)
        if head_row is None:
            continue
        overlapping_scope = scopes_overlap(capture, base_mute, head_row)
        overlapping_window = windows_overlap(
            base_mute['start'], base_mute['end'], head_row['start'], head_row['end'],
        )
        if change['status'] == 'added' or overlapping_scope or overlapping_window:
            items.append({
                'kind': 'mute-overlap', 'mute': other_id, 'change': change['status'],
                'scope_overlap': overlapping_scope, 'window_overlap': overlapping_window,
                'message': (
                    f'头版{ "新增" if change["status"] == "added" else "修改" }的静默 '
                    f'{other_id} 与 {mute_id} 范围或窗口相交，可能继续覆盖同一目标'
                ),
            })

    for route_id, change in diff['routes'].items():
        if change['status'] == 'same':
            continue
        fields = sorted(change['changes'])
        items.append({
            'kind': 'route-changed', 'route': route_id, 'change': change['status'],
            'fields': fields,
            'message': f'头版{ "新增" if change["status"] == "added" else "删除" if change["status"] == "removed" else "修改" }路由 {route_id}（{", ".join(fields)}），分组、等待或接收归属可能变化',
        })

    for rule_id, change in diff['inhibitions'].items():
        if change['status'] == 'same':
            continue
        items.append({
            'kind': 'inhibition-changed', 'rule': rule_id, 'change': change['status'],
            'message': f'头版的抑制规则 {rule_id} 发生 {change["status"]}，根证据可能变化',
        })

    for receiver_id, change in diff['receivers'].items():
        if change['status'] == 'same':
            continue
        items.append({
            'kind': 'receiver-changed', 'receiver': receiver_id, 'change': change['status'],
            'message': f'头版接收端 {receiver_id} 发生 {change["status"]}',
        })

    if diff['fallback']:
        items.append({
            'kind': 'fallback-changed',
            'message': f'兜底路由由 {diff["fallback"]["base"]} 改为 {diff["fallback"]["head"]}',
        })
    return items


# ---------------------------------------------------------------------------
# 三方合并：把“缩短 M.end=at”这一编辑落到当前头版
# ---------------------------------------------------------------------------

def plan_merge(base, head, mute_id, at):
    """返回合并计划。

    - current：头版与基线同内容（调用方也可直接走 direct）。
    - clean：头版未动目标静默的结束分钟，字段级合并可直接成立。
    - already：头版该静默的结束分钟已经是 at，解除意图已在头版中。
    - conflict：目标静默被删，或双方都改了结束分钟；附带尽力复算候选。
    """
    base_mute = find_mute(base, mute_id)
    head_map = {row['id']: row for row in head['mutes']}
    head_mute = head_map.get(mute_id)

    if head['name'] == base['name'] and digest(head) == digest(base):
        return {'status': 'current', 'candidate': None, 'policy_id': digest(head), 'conflicts': []}

    if head_mute is None:
        return {
            'status': 'conflict', 'candidate': None, 'policy_id': None,
            'conflicts': [{
                'code': 'mute-removed', 'mute': mute_id,
                'message': f'当前头版已不存在静默 {mute_id}，无法把解除动作合并进去',
            }],
        }

    if head_mute['end'] == at:
        return {
            'status': 'already', 'candidate': head, 'policy_id': digest(head), 'conflicts': [],
            'message': f'头版中静默 {mute_id} 的结束分钟已经是 {at}，同一解除结果已登记',
        }

    if head_mute['end'] != base_mute['end']:
        conflicts = [{
            'code': 'end-changed', 'mute': mute_id,
            'base_end': base_mute['end'], 'head_end': head_mute['end'], 'requested_at': at,
            'message': (
                f'基线中 {mute_id} 原定结束 {base_mute["end"]}，本次要提前到 {at}；'
                f'头版已把它的结束改为 {head_mute["end"]}，同一窗口被两边修改'
            ),
        }]
        forced = deepcopy(head)
        next(row for row in forced['mutes'] if row['id'] == mute_id)['end'] = at
        candidate = None
        try:
            candidate = parse_policy(forced)
        except InputError:
            candidate = None
        return {'status': 'conflict', 'candidate': candidate, 'policy_id': digest(candidate) if candidate else None,
                'conflicts': conflicts}

    try:
        candidate = build_revision(head, mute_id, at, mode='merge')
    except InputError as exc:
        return {
            'status': 'conflict', 'candidate': None, 'policy_id': None,
            'conflicts': [{
                'code': 'window-incompatible', 'mute': mute_id,
                'message': f'头版中 {mute_id} 的窗口与解除分钟 {at} 不相容：{exc}',
            }],
        }
    return {'status': 'clean', 'candidate': candidate, 'policy_id': digest(candidate), 'conflicts': []}


# ---------------------------------------------------------------------------
# 解除预演投影
# ---------------------------------------------------------------------------

VERDICT_LABELS = {
    'released': '解除即放行 · 已通知',
    'released-waiting': '解除即放行 · 组等待中',
    'deferred-mute': '仍被另一条静默覆盖',
    'deferred-inhibition': '仍被活跃根抑制',
    'deferred-blocked': '仍被静默与抑制共同阻挡',
    'still-blocked': '录制结束仍受阻',
    'waiting-group': '裁决可发送 · 通知组等待',
    'resolved-before': '解除前已恢复',
    'unaffected': '本动作不改变其结果',
}


def _first_member_notice(report, alert_id, minimum_tick=None):
    for notice in sorted(report['notifications'], key=lambda row: (row['tick'], row['receiver'])):
        if alert_id in notice['members'] and (minimum_tick is None or notice['tick'] >= minimum_tick):
            return {
                'tick': notice['tick'], 'kind': notice['kind'],
                'receiver': notice['receiver'], 'group': notice['group'],
            }
    return None


def _compact_batch(notice):
    return {
        'tick': notice['tick'], 'kind': notice['kind'], 'receiver': notice['receiver'],
        'group': notice['group'], 'members': notice['members'],
        'departed': notice['departed'], 'relabelled': notice['relabelled'],
    }


def analyze_release(capture, base, revised, mute_id, at, comparison=None):
    """逐条告警与逐组核对解除前后的可发送状态与通知批次。"""
    mute = find_mute(base, mute_id)
    base_report = comparison['before'] if comparison else replay(capture, base)
    rev_report = comparison['after'] if comparison else replay(capture, revised)

    duration = capture['duration']
    ticks = list(range(at, duration))
    base_decisions = {tick: evaluate(base, active_at(capture, tick), tick) for tick in ticks}
    rev_decisions = {tick: evaluate(revised, active_at(capture, tick), tick) for tick in ticks}
    mute_rows = {row['id']: row for row in revised['mutes']}

    alert_ids = sorted(
        {row['id'] for row in capture['initial']}
        | {event['id'] for event in capture['events']}
    )
    alerts = []
    differential_end = min(mute['end'], duration)
    scope_ticks = [tick for tick in ticks if tick < differential_end]
    for alert_id in alert_ids:
        active_ticks = [tick for tick in ticks if alert_id in rev_decisions[tick]]
        base_first = _first_member_notice(base_report, alert_id)
        rev_first = _first_member_notice(rev_report, alert_id)
        post_notice = _first_member_notice(rev_report, alert_id, at)
        entry = {
            'id': alert_id,
            'labels': None,
            'verdict': 'unaffected',
            'verdict_label': VERDICT_LABELS['unaffected'],
            'in_scope': False,
            'counterfactual_changed': False,
            'immediate': False,
            'release_caused_tick': None,
            'cleared_tick': None,
            'blockers_at_release': {'mutes': [], 'inhibitors': []},
            'remaining_blockers': {'mutes': [], 'inhibitors': []},
            'first_notice': rev_first,
            'post_release_notice': post_notice,
            'base_first_notice': base_first,
            'group': (post_notice or rev_first or {}).get('group'),
        }
        # 标签取录制中最近一次事实（开场或最近触发）
        labels = next((row['labels'] for row in reversed(capture['initial']) if row['id'] == alert_id), None)
        for event in capture['events']:
            if event['id'] == alert_id and event['kind'] == 'firing' and 'labels' in event:
                labels = event['labels']
        entry['labels'] = labels or {}

        # 动作作用域：在被缩短的区间 [at, 原 end) 内，基线中该告警确实被
        # 本次解除的静默覆盖。即使另有更“硬”的阻断（如同域抑制），它仍是
        # 解除动作的目标，投影必须说明解除后它靠什么继续被挡。
        in_scope = any(
            alert_id in base_decisions[tick]
            and mute_id in base_decisions[tick][alert_id]['mutes']
            for tick in scope_ticks
        )
        entry['in_scope'] = in_scope

        if not in_scope:
            if not active_ticks:
                entry['verdict'] = 'resolved-before'
                entry['verdict_label'] = VERDICT_LABELS['resolved-before']
            alerts.append(entry)
            continue

        at_row = rev_decisions[at].get(alert_id)
        if at_row is not None:
            entry['blockers_at_release'] = {
                'mutes': [_mute_view(mute_rows[mid]) for mid in at_row['mutes'] if mid in mute_rows],
                'inhibitors': [dict(item) for item in at_row['inhibitors']],
            }

        caused = [
            tick for tick in active_ticks
            if alert_id in base_decisions[tick]
            and not base_decisions[tick][alert_id]['visible']
            and rev_decisions[tick][alert_id]['visible']
        ]
        entry['counterfactual_changed'] = bool(caused)
        if caused:
            entry['release_caused_tick'] = caused[0]

        visible_ticks = [tick for tick in active_ticks if rev_decisions[tick][alert_id]['visible']]
        first_visible = visible_ticks[0] if visible_ticks else None
        entry['cleared_tick'] = first_visible

        # 汇总解除后到首次可发送之间，修订策略里仍然存在的全部阻断证据。
        scan_start = active_ticks[0] if active_ticks else at
        scan_end = first_visible if first_visible is not None else duration - 1
        blocker_mutes, blocker_inhibitors = {}, {}
        for tick in range(scan_start, scan_end + 1):
            row = rev_decisions[tick].get(alert_id)
            if not row:
                continue
            for mid in row['mutes']:
                if mid in mute_rows:
                    blocker_mutes[mid] = _mute_view(mute_rows[mid])
            for item in row['inhibitors']:
                blocker_inhibitors[(item['rule'], item['root'])] = dict(item)
        entry['remaining_blockers'] = {
            'mutes': list(blocker_mutes.values()),
            'inhibitors': list(blocker_inhibitors.values()),
        }

        immediate = bool(at_row and at_row['visible'])
        entry['immediate'] = immediate
        if immediate:
            code = 'released' if post_notice else 'released-waiting'
        elif not visible_ticks:
            code = 'still-blocked'
        elif blocker_mutes and blocker_inhibitors:
            code = 'deferred-blocked'
        elif blocker_mutes:
            code = 'deferred-mute'
        elif blocker_inhibitors:
            code = 'deferred-inhibition'
        elif post_notice:
            code = 'released'
        else:
            code = 'waiting-group'
        entry['verdict'] = code
        entry['verdict_label'] = VERDICT_LABELS[code]
        alerts.append(entry)

    # 通知组批次对照（按组身份归并）
    def group_key(notice):
        return (notice['group']['route'], tuple(sorted(notice['group']['tags'].items())))

    group_views = {}
    batches = {}
    for report, tag in ((base_report, 'base'), (rev_report, 'released')):
        for notice in report['notifications']:
            key = group_key(notice)
            group_views[key] = notice['group']
            batches.setdefault(key, {'base': [], 'released': []})[tag].append(_compact_batch(notice))
    end_states = {}
    for report, tag in ((base_report, 'base'), (rev_report, 'released')):
        for group in report['groups']:
            key = (group['group']['route'], tuple(sorted(group['group']['tags'].items())))
            end_states.setdefault(key, {})[tag] = group

    affected_ids = {
        entry['id'] for entry in alerts
        if entry['verdict'] != 'unaffected' and entry['verdict'] != 'resolved-before'
    }
    groups = []
    for key in sorted(group_views, key=lambda item: (item[0], item[1])):
        view = group_views[key]
        base_batches = sorted(batches[key]['base'], key=lambda row: row['tick'])
        released_batches = sorted(batches[key]['released'], key=lambda row: row['tick'])
        touched = any(
            alert_id in (batch['members'] + batch['departed'])
            for batch in released_batches + base_batches
            for alert_id in affected_ids
        )
        differs = base_batches != released_batches
        groups.append({
            'group': view,
            'receiver': (released_batches[-1]['receiver'] if released_batches else
                         base_batches[-1]['receiver'] if base_batches else None),
            'affected': touched or differs,
            'batch_differs': differs,
            'base_batches': base_batches,
            'released_batches': released_batches,
            'base_end': end_states.get(key, {}).get('base'),
            'released_end': end_states.get(key, {}).get('released'),
        })

    counts = {}
    for entry in alerts:
        counts[entry['verdict']] = counts.get(entry['verdict'], 0) + 1

    return {
        'action': {
            'mute': _mute_view(mute),
            'at': at,
            'scheduled_end': mute['end'],
            'effective_end': at,
        },
        'alerts': alerts,
        'groups': groups,
        'summary': {
            'alerts': len(alerts),
            'affected': len(affected_ids),
            'verdicts': counts,
            'base_notifications': len(base_report['notifications']),
            'released_notifications': len(rev_report['notifications']),
            'groups_with_batch_changes': sum(1 for group in groups if group['batch_differs']),
        },
    }


# ---------------------------------------------------------------------------
# 头版漂移评估（预览与登记共用）
# ---------------------------------------------------------------------------

def drift_assessment(capture, base, head, mute_id, at):
    """比较预演基线与当前头版，给出差异、影响、合并计划与头版复算。"""
    base_id, head_id = digest(base), digest(head)
    diff = policy_diff(base, head)
    if head_id == base_id:
        return {
            'status': 'current', 'base_id': base_id, 'head_id': head_id,
            'head_name': head['name'], 'diff': diff, 'impact': [],
            'outcome_changes': [],
            'merge': {'status': 'current', 'candidate': None, 'policy_id': head_id, 'conflicts': []},
            'recompute': None,
        }

    merge = plan_merge(base, head, mute_id, at)
    impact = impact_items(capture, base, head, diff, mute_id, at)

    base_revised = build_revision(base, mute_id, at)
    base_compare = compare(capture, base, base_revised)
    base_analysis = analyze_release(capture, base, base_revised, mute_id, at, base_compare)

    recompute = None
    outcome_changes = []
    candidate = merge.get('candidate')
    if candidate is not None and merge['status'] in ('clean', 'conflict', 'already'):
        cmp_head = compare(capture, head, candidate)
        head_analysis = analyze_release(capture, head, candidate, mute_id, at, cmp_head)
        recompute = {'analysis': head_analysis, 'compare': cmp_head}
        base_map = {row['id']: row for row in base_analysis['alerts']}
        for row in head_analysis['alerts']:
            before = base_map.get(row['id'])
            if before is None:
                continue
            before_sig = (before['verdict'], _notice_sig(before['first_notice']))
            after_sig = (row['verdict'], _notice_sig(row['first_notice']))
            if before_sig != after_sig:
                outcome_changes.append({
                    'alert': row['id'],
                    'base': {'verdict': before['verdict'], 'first_notice': before['first_notice']},
                    'head': {'verdict': row['verdict'], 'first_notice': row['first_notice']},
                })

    return {
        'status': 'drift', 'base_id': base_id, 'head_id': head_id,
        'head_name': head['name'], 'diff': diff, 'impact': impact,
        'outcome_changes': outcome_changes, 'merge': merge, 'recompute': recompute,
    }


def _notice_sig(notice):
    if not notice:
        return None
    return (notice['tick'], notice['kind'], notice['receiver'])


def preview(capture, policy, mute_id, at, drift=None):
    """组装一次解除预演的完整响应载荷。"""
    revised = build_revision(policy, mute_id, at)
    comparison = compare(capture, policy, revised)
    analysis = analyze_release(capture, policy, revised, mute_id, at, comparison)
    return {
        'base': {'id': digest(policy), 'name': policy['name']},
        'revision': {'id': digest(revised), 'document': revised},
        'compare': comparison,
        'analysis': analysis,
        'drift': drift or {'status': 'no-head'},
    }
