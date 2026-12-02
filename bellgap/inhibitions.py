from collections import defaultdict

from .matcher import conditions, matches
from .schema import array, fields, identifier, unique


def parse_inhibitions(raw):
    rules = []
    for row in array(raw, 'inhibitions', 0, 16):
        fields(row, '抑制规则', ('id', 'root', 'target', 'equal'))
        key = identifier(row['id'], '抑制规则 ID')
        equal = unique([identifier(value, '同域标签') for value in array(row['equal'], '同域标签', 1, 8)], key)
        rules.append({
            'id': key, 'root': conditions(row['root'], f'{key} 根', 1),
            'target': conditions(row['target'], f'{key} 目标', 1), 'equal': sorted(equal),
        })
    unique([row['id'] for row in rules], '抑制规则 ID')
    return sorted(rules, key=lambda row: row['id'])


def shared_values(rule, tags):
    if all(key in tags for key in rule['equal']):
        return tuple(tags[key] for key in rule['equal'])
    return None


def root_indexes(rules, active):
    for rule in rules:
        index = defaultdict(list)
        for alert_id, tags in active.items():
            shared = shared_values(rule, tags)
            if shared is not None and matches(rule['root'], tags):
                index[shared].append(alert_id)
        yield rule, {key: sorted(values) for key, values in index.items()}


def suppressors(indexes, alert_id, tags):
    reasons = []
    for rule, index in indexes:
        shared = shared_values(rule, tags)
        if shared in index and matches(rule['target'], tags):
            reasons.extend({'rule': rule['id'], 'root': other} for other in index[shared] if other != alert_id)
    return reasons
