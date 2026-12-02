from .keys import group_view


def notification(key, route, tick, kind, members, previous):
    return {
        'tick': tick,
        'kind': kind,
        'receiver': route['receiver'],
        'group': group_view(key),
        'members': sorted(members),
        'departed': sorted(previous.keys() - members.keys()),
        'relabelled': sorted(alert for alert in previous.keys() & members.keys() if previous[alert] != members[alert]),
    }
