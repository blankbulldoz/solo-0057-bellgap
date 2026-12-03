from .rehearsal import replay


def first_deliveries(report):
    first = {}
    for notice in report['notifications']:
        for alert in notice['members']:
            first.setdefault((alert, notice['receiver']), notice['tick'])
    return first


def compare(capture, policy, candidate):
    before, after = replay(capture, policy), replay(capture, candidate)
    left, right = first_deliveries(before), first_deliveries(after)
    effects = [
        {'alert': alert, 'receiver': receiver, 'before': left.get((alert, receiver)), 'after': right.get((alert, receiver))}
        for alert, receiver in sorted(left.keys() | right.keys())
        if left.get((alert, receiver)) != right.get((alert, receiver))
    ]
    return {'unit': 'second', 'before': before, 'after': after, 'effects': effects}
