"""按真实发送时刻裁决通知的值班归属。

通知本身的模拟结果不变，仍可按原接收端与通知组追溯；本模块在其之上
附加值班证据：每条通知以第 tick 分钟的真实 UTC 时点，在该接收端的半开
值班段 [start, end) 内匹配当班人。落在交接边界、排班空窗或多人同时有效
时段时，不当作异常吞掉，而是明确标出非唯一归属与全部候选班次依据。
"""

from datetime import datetime, timezone

from .walltime import at_tick, format_utc, local_view, zone_for


def _parse_utc(value):
    return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)


def attribute(plan, anchor, people):
    """把方案里的绝对值班段建成按接收端的半开区间索引。"""
    names = {row['id']: row['name'] for row in people}
    index = {}
    for interval in plan['intervals']:
        index.setdefault(interval['receiver'], []).append({
            'shift': interval['id'],
            'oncall': interval['oncall'],
            'oncall_name': names.get(interval['oncall'], interval['oncall']),
            'start': _parse_utc(interval['start_utc']),
            'end': _parse_utc(interval['end_utc']),
        })
    return index


def oncall_at(index, receiver, moment_utc):
    """返回某接收端在真实时点的当班候选与归属状态。"""
    matches = [
        row for row in index.get(receiver, ())
        if row['start'] <= moment_utc < row['end']
    ]
    people = sorted({row['oncall'] for row in matches})
    if not matches:
        status = 'uncovered'
    elif len(people) == 1:
        status = 'unique'
    else:
        status = 'shared'
    return status, matches


def annotate_notices(plan, roster, anchor, report):
    """在通知报告上附加按真实发送时刻裁决的值班归属。"""
    index = attribute(plan, anchor, roster['people'])
    annotated = []
    for notice in report['notifications']:
        moment = at_tick(anchor, notice['tick'])
        wall = local_view(anchor, moment)
        status, matches = oncall_at(index, notice['receiver'], moment)
        boundaries = [
            row for row in index.get(notice['receiver'], ())
            if row['start'] == moment or row['end'] == moment
        ]
        entry = {
            **notice,
            'sent_utc': format_utc(moment),
            'sent_local': wall['local'],
            'offset_seconds': wall['offset_seconds'],
            'oncall_status': status,
            'oncall': sorted({row['oncall'] for row in matches}),
            'oncall_names': sorted({row['oncall_name'] for row in matches}),
            'shift_basis': [
                {'shift': row['shift'], 'oncall': row['oncall'], 'name': row['oncall_name']}
                for row in sorted(matches, key=lambda item: item['shift'])
            ],
            'on_boundary': bool(boundaries),
            'boundary_shifts': sorted({row['shift'] for row in boundaries}),
        }
        if status == 'uncovered':
            entry['attribution_note'] = '发送时刻该接收端处于排班空窗，没有当班人'
        elif status == 'shared':
            entry['attribution_note'] = '发送时刻多人同时有效，没有唯一当班人'
        elif entry['on_boundary']:
            entry['attribution_note'] = '发送时刻正落在交接边界，按半开区间取接班班次'
        else:
            entry['attribution_note'] = '发送时刻在唯一值班段内'
        annotated.append(entry)
    return annotated


def group_handovers(plan, anchor, annotated):
    """同一通知组在交接前后的连续性：接班人可见旧告警仍在同组。"""
    groups = {}
    for notice in annotated:
        key = (notice['receiver'], notice['group']['route'],
               tuple(sorted(notice['group']['tags'].items())))
        groups.setdefault(key, []).append(notice)
    result = []
    for (receiver, route, tags), rows in sorted(groups.items()):
        people_sequence = []
        for row in rows:
            current = tuple(row['oncall']) or ('（空窗）',)
            if not people_sequence or people_sequence[-1] != current:
                people_sequence.append(current)
        if len(people_sequence) > 1:
            result.append({
                'receiver': receiver, 'route': route, 'tags': dict(tags),
                'sequence': [
                    {'oncall': list(people), 'from_tick': next(
                        row['tick'] for row in rows
                        if (tuple(row['oncall']) or ('（空窗）',)) == people)}
                    for people in people_sequence
                ],
                'last_notice_tick': rows[-1]['tick'],
                'last_members': rows[-1]['members'],
            })
    return result


def coverage_window(plan, anchor, duration):
    """把方案的空窗与重叠投影到录制分钟，供值班人逐分钟核对。"""
    zone = zone_for(anchor['timezone'])
    window = []
    for row in plan['coverage']:
        entry = {'receiver': row['receiver'], 'gaps': [], 'overlaps': []}
        for kind, spans in (('gaps', row['gaps']), ('overlaps', row['overlaps'])):
            for span in spans:
                start_utc = _parse_utc(span['from_utc'])
                end_utc = _parse_utc(span['to_utc'])
                first = at_tick(anchor, 0)
                last = at_tick(anchor, duration - 1)
                clipped_start = max(start_utc, first)
                clipped_end = min(end_utc, last)
                if clipped_start > clipped_end:
                    continue
                tick_from = int((clipped_start - first).total_seconds() // 60)
                tick_to = int((clipped_end - first).total_seconds() // 60)
                local = local_view(anchor, clipped_start)
                item = {
                    'from_tick': tick_from, 'to_tick': tick_to,
                    'from_utc': span['from_utc'], 'to_utc': span['to_utc'],
                    'from_local': local['local'],
                }
                if kind == 'overlaps':
                    item['shifts'] = span['shifts']
                entry[kind].append(item)
        window.append(entry)
    return window
