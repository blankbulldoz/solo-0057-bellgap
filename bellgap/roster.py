"""值班表与交接方案。

值班表用带时区的本地交接时间表达每个值班段；同一逻辑接收端可以各自排班。
本地时钟在夏令时回拨时，同一个本地时刻对应两个真实时点，本模块把所有
受影响的交接点展开成多个候选方案，交由值班人明确选择后才能重放。排班
空窗与多人同时有效不是录入错误，原样保留并在方案里标出。
"""

from datetime import timezone
from itertools import product

from .codec import digest
from .matcher import labels as parse_labels
from .schema import InputError, array, fields, identifier, text, unique
from .walltime import (
    classify_wall, format_local, format_utc, offset_seconds, parse_wall, zone_for,
)


def parse_roster(raw):
    fields(raw, '值班表', ('name', 'timezone', 'people', 'shifts'))
    name = text(raw['name'], '值班表名称')
    zone_name = text(raw['timezone'], '值班时区', 1, 64)
    zone = zone_for(zone_name)
    people = parse_people(raw['people'])
    normalized_shifts = [
        {
            'id': row['id'], 'receiver': row['receiver'], 'oncall': row['oncall'],
            'start': row['local_start'] if 'local_start' in row else row['start'],
            'end': row['local_end'] if 'local_end' in row else row['end'],
        }
        for row in raw['shifts']
    ]
    shifts = parse_shifts(normalized_shifts, zone, {row['id'] for row in people})
    return {
        'name': name, 'timezone': zone_name, 'people': people,
        'shifts': sorted(shifts, key=lambda row: (row['receiver'], row['local_start'], row['id'])),
    }


def parse_people(raw):
    rows = []
    for row in array(raw, '值班人员', 1, 32):
        fields(row, '值班人员', ('id', 'name'), ('labels',))
        person = {
            'id': identifier(row['id'], '值班人员 ID'),
            'name': text(row['name'], '值班人员姓名'),
        }
        if 'labels' in row:
            person['labels'] = parse_labels(row['labels'], person['id'])
        rows.append(person)
    unique([row['id'] for row in rows], '值班人员 ID')
    return sorted(rows, key=lambda row: row['id'])


def parse_shifts(raw, zone, people_ids):
    rows = []
    for row in array(raw, '值班段', 1, 64):
        fields(row, '值班段', ('id', 'receiver', 'oncall', 'start', 'end'),
               ('local_start', 'local_end', 'start_fold', 'end_fold'))
        shift_id = identifier(row['id'], '值班段 ID')
        receiver = identifier(row['receiver'], f'{shift_id} 的接收端')
        oncall = identifier(row['oncall'], f'{shift_id} 的接班人')
        if oncall not in people_ids:
            raise InputError(f'{shift_id} 引用了未知值班人员 {oncall}')
        start_wall = parse_wall(row['start'], zone, f'{shift_id} 的本地开始')
        end_wall = parse_wall(row['end'], zone, f'{shift_id} 的本地结束')
        if format_local(start_wall) >= format_local(end_wall) and start_wall.utcoffset() == end_wall.utcoffset():
            raise InputError(f'{shift_id} 的本地结束必须晚于开始')
        rows.append({
            'id': shift_id, 'receiver': receiver, 'oncall': oncall,
            'local_start': row['start'], 'local_end': row['end'],
            'start_fold': start_wall.fold, 'end_fold': end_wall.fold,
        })
    unique([row['id'] for row in rows], '值班段 ID')
    return rows


def _resolve(shift, zone, fold_start, fold_end):
    start = parse_wall(shift['local_start'], zone, shift['id']).replace(fold=fold_start)
    end = parse_wall(shift['local_end'], zone, shift['id']).replace(fold=fold_end)
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if not start_utc < end_utc:
        raise InputError(f"值班段 {shift['id']} 解析后结束不晚于开始")
    return start_utc, end_utc


def _ambiguities(roster):
    """返回每个值班段两端的可选 fold，以及全部歧义交接点说明。"""
    zone = zone_for(roster['timezone'])
    options, ambiguous = [], []
    for shift in roster['shifts']:
        folds = []
        for edge, raw_value in (('start', shift['local_start']), ('end', shift['local_end'])):
            wall = parse_wall(raw_value, zone, shift['id'])
            kind = classify_wall(wall.replace(fold=0), zone)
            if kind == 'skipped':
                raise InputError(
                    f"值班段 {shift['id']} 的{ '开始' if edge == 'start' else '结束'} "
                    f'{raw_value} 落在时钟前跳空隙，该本地时刻不存在'
                )
            if kind == 'ambiguous':
                folds.append((edge, [0, 1]))
                ambiguous.append({
                    'shift': shift['id'], 'edge': edge, 'local': raw_value.split('#', 1)[0],
                    'options': [
                        {
                            'fold': fold,
                            'utc': format_utc(parse_wall(raw_value, zone, shift['id']).replace(fold=fold).astimezone(timezone.utc)),
                            'offset_seconds': offset_seconds(parse_wall(raw_value, zone, shift['id']).replace(fold=fold)),
                        }
                        for fold in (0, 1)
                    ],
                })
            else:
                folds.append((edge, [wall.fold]))
        options.append((shift, dict(folds)))
    return options, ambiguous


def build_plans(roster, policy=None):
    """把带本地交接时间的值班表展开为绝对时间上的候选方案。"""
    zone = zone_for(roster['timezone'])
    if policy is not None:
        receivers = {row['id'] for row in policy['receivers']}
        unknown = sorted({shift['receiver'] for shift in roster['shifts']} - receivers)
        if unknown:
            raise InputError(f'值班表引用了策略中不存在的接收端：{", ".join(unknown)}')
    options, ambiguous = _ambiguities(roster)
    choice_lists = [
        [(shift, fold_start, fold_end) for fold_start, fold_end in product(folds['start'], folds['end'])]
        for shift, folds in options
    ]
    plans = []
    for index, combination in enumerate(product(*choice_lists)):
        intervals, basis = [], []
        for shift, fold_start, fold_end in combination:
            start_utc, end_utc = _resolve(shift, zone, fold_start, fold_end)
            intervals.append({
                'id': shift['id'], 'receiver': shift['receiver'], 'oncall': shift['oncall'],
                'start_utc': format_utc(start_utc), 'end_utc': format_utc(end_utc),
                'start_local': shift['local_start'].split('#', 1)[0],
                'end_local': shift['local_end'].split('#', 1)[0],
                'start_fold': fold_start, 'end_fold': fold_end,
                'start_offset_seconds': offset_seconds(start_utc.astimezone(zone)),
                'end_offset_seconds': offset_seconds(end_utc.astimezone(zone)),
            })
            basis.append({'shift': shift['id'], 'start_fold': fold_start, 'end_fold': fold_end})
        intervals.sort(key=lambda row: (row['receiver'], row['start_utc'], row['id']))
        coverage = describe_coverage(intervals)
        plan = {
            'index': index,
            'label': f'方案 {index + 1}',
            'timezone': roster['timezone'],
            'intervals': intervals,
            'coverage': coverage,
            'fold_basis': sorted(basis, key=lambda row: row['shift']),
        }
        plan['id'] = digest(plan)
        plans.append(plan)
    return {
        'roster_id': digest(roster), 'roster': roster, 'ambiguities': ambiguous,
        'plans': plans,
        'needs_choice': len(plans) > 1,
    }


def describe_coverage(intervals):
    """逐接收端标出排班空窗与多人同时有效的时段（半开区间扫描线）。"""
    by_receiver = {}
    for interval in intervals:
        by_receiver.setdefault(interval['receiver'], []).append(interval)
    coverage = []
    for receiver, rows in sorted(by_receiver.items()):
        events = []
        for row in rows:
            events.append((row['start_utc'], 1, row['id']))
            events.append((row['end_utc'], -1, row['id']))
        # 同一瞬间先收尾后开班，契合半开区间 [start, end)
        events.sort(key=lambda event: (event[0], event[1]))
        gaps, overlaps = [], []
        active, cursor = set(), None
        for moment, delta, shift_id in events:
            if cursor is not None and moment > cursor:
                if not active:
                    gaps.append({'from_utc': cursor, 'to_utc': moment})
                elif len(active) > 1:
                    overlaps.append({'from_utc': cursor, 'to_utc': moment, 'shifts': sorted(active)})
            if delta > 0:
                active.add(shift_id)
            else:
                active.discard(shift_id)
            cursor = moment
        coverage.append({'receiver': receiver, 'gaps': gaps, 'overlaps': overlaps})
    return coverage
