"""值班归属演练编排。

输入为告警录制、策略、一个绝对起点和一份带时区本地交接时间的值班表。
先按值班表生成全部候选交接方案；存在时钟回拨歧义时必须由值班人明确
选择方案后才能重放。重放保留原有通知引擎的全部结果，再附加每条通知
的真实发送时刻、当班人、班次依据，以及交接边界、空窗和多人同时有效
的识别结果，全部材料带内容摘要，供异地值班人原样复查。
"""

from . import ENGINE_VERSION
from .codec import digest
from .oncall import annotate_notices, coverage_window, group_handovers
from .rehearsal import replay
from .roster import build_plans
from .schema import InputError
from .walltime import at_tick, local_view, parse_anchor, zone_for


def plan_candidates(capture, policy, anchor_raw, roster):
    """预检绝对起点并展开值班表的候选交接方案，不做重放。"""
    anchor = parse_anchor(anchor_raw)
    bundle = build_plans(roster, policy)
    _validate_window(anchor, capture)
    end = at_tick(anchor, capture['duration'])
    bundle['anchor'] = anchor
    bundle['capture_id'] = digest(capture)
    bundle['policy_id'] = digest(policy)
    bundle['recording_window'] = {
        'from_utc': anchor['start_utc'],
        'to_utc': end.strftime('%Y-%m-%dT%H:%M:%SZ'),
        'from_local': local_view(anchor, at_tick(anchor, 0))['local'],
        'to_local': local_view(anchor, end)['local'],
        'timezone': anchor['timezone'],
    }
    return bundle


def _validate_window(anchor, capture):
    zone = zone_for(anchor['timezone'])
    start = at_tick(anchor, 0).astimezone(zone)
    end = at_tick(anchor, capture['duration']).astimezone(zone)
    if not start < end:
        raise InputError('录制窗口在绝对起点上为空')


def select_plan(bundle, plan_id):
    for plan in bundle['plans']:
        if plan['id'] == plan_id:
            return plan
    raise InputError('所选交接方案不在候选列表中，请先查看全部可能的交接点')


def run_drill(capture, policy, anchor_raw, roster, plan_id=None):
    anchor = parse_anchor(anchor_raw)
    _validate_window(anchor, capture)
    bundle = build_plans(roster, policy)
    if bundle['needs_choice'] and not plan_id:
        raise InputError('值班表含时钟回拨歧义，存在多个可能的交接点，必须明确选择方案后重放')
    plan = select_plan(bundle, plan_id) if plan_id else bundle['plans'][0]
    report = replay(capture, policy)
    annotated = annotate_notices(plan, roster, anchor, report)
    drill = {
        'engine': ENGINE_VERSION,
        'anchor': anchor,
        'roster': roster,
        'roster_id': bundle['roster_id'],
        'plan': {key: value for key, value in plan.items()},
        'ambiguities': bundle['ambiguities'],
        'needs_choice': bundle['needs_choice'],
        'capture_id': report['capture'],
        'policy_id': report['policy'],
        'notifications': annotated,
        'group_handovers': group_handovers(plan, anchor, annotated),
        'coverage': coverage_window(plan, anchor, capture['duration']),
        'changes': report['changes'],
        'groups': report['groups'],
        'receivers': report['receivers'],
        'duration': report['duration'],
        'summary': summarize(annotated),
    }
    drill['id'] = digest({key: value for key, value in drill.items() if key != 'id'})
    return drill, bundle


def summarize(annotated):
    """按通知种类与归属状态汇总，保证首次、更新、重复、恢复均可核对。"""
    kinds = {}
    statuses = {}
    for notice in annotated:
        kinds[notice['kind']] = kinds.get(notice['kind'], 0) + 1
        statuses[notice['oncall_status']] = statuses.get(notice['oncall_status'], 0) + 1
    return {
        'total': len(annotated),
        'by_kind': {kind: kinds.get(kind, 0) for kind in ('initial', 'update', 'repeat', 'resolved')},
        'by_status': statuses,
        'boundary_notices': [notice['tick'] for notice in annotated if notice['on_boundary']],
        'non_unique': [
            {'tick': notice['tick'], 'receiver': notice['receiver'], 'status': notice['oncall_status']}
            for notice in annotated if notice['oncall_status'] != 'unique'
        ],
    }
