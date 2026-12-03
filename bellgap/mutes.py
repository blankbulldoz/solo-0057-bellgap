from .matcher import conditions, matches
from .schema import array, fields, identifier, integer, text, unique
from .units import HORIZON_SECONDS, bound_seconds, unit_name


def parse_mutes(raw, unit):
    windows = []
    name = unit_name(unit)
    limit = bound_seconds(HORIZON_SECONDS, unit)
    for row in array(raw, 'mutes', 0, 32):
        fields(row, '静默', ('id', 'start', 'end', 'match', 'reason'))
        key = identifier(row['id'], '静默 ID')
        start = integer(row['start'], f'{key} 的开始{name}', 0, limit)
        windows.append({
            'id': key, 'start': start,
            'end': integer(row['end'], f'{key} 的结束{name}', start + 1, limit),
            'match': conditions(row['match'], key, 1),
            'reason': text(row['reason'], f'{key} 的原因'),
        })
    unique([row['id'] for row in windows], '静默 ID')
    return sorted(windows, key=lambda row: row['id'])


def active_windows(windows, tick):
    return [window for window in windows if window['start'] <= tick < window['end']]


def matching_mutes(windows, tags):
    return [window['id'] for window in windows if matches(window['match'], tags)]
