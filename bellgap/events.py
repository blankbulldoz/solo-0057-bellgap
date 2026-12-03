from itertools import groupby

from .matcher import labels
from .schema import InputError, array, fields, identifier, integer, unique
from .units import unit_name


def parse_initial(raw):
    result = []
    for row in array(raw, 'initial', 0, 64):
        fields(row, '开场告警', ('id', 'labels'))
        alert = identifier(row['id'], '开场告警 ID')
        result.append({'id': alert, 'labels': labels(row['labels'], alert)})
    unique([row['id'] for row in result], '开场告警 ID')
    return sorted(result, key=lambda row: row['id'])


def parse_events(raw, duration, unit):
    result = []
    name = unit_name(unit)
    for row in array(raw, 'events', 0, 2000):
        fields(row, '告警事件', ('id', 'tick', 'kind'), ('labels',))
        alert = identifier(row['id'], '告警 ID')
        tick = integer(row['tick'], f'{alert} 的{name}', 0, duration - 1)
        kind = row['kind']
        event = {'id': alert, 'tick': tick, 'kind': kind}
        if kind == 'firing' and 'labels' in row:
            event['labels'] = labels(row['labels'], alert)
        elif kind != 'resolved' or 'labels' in row:
            raise InputError(f'{alert} 的事件类型或标签不合法')
        result.append(event)
    unique([(row['tick'], row['id']) for row in result], f'{name}与告警组合')
    return sorted(result, key=lambda row: (row['tick'], row['id']))


def frames(events):
    return {tick: list(rows) for tick, rows in groupby(events, key=lambda row: row['tick'])}
