from .matcher import conditions, matches
from .schema import array, fields, identifier, integer, text, unique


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


def active_windows(windows, tick):
    return [window for window in windows if window['start'] <= tick < window['end']]


def matching_mutes(windows, tags):
    return [window['id'] for window in windows if matches(window['match'], tags)]
