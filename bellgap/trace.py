def decision_changes(before, after, tick):
    for alert in sorted(before.keys() | after.keys()):
        if before.get(alert) != after.get(alert):
            yield {'tick': tick, 'id': alert, 'decision': after.get(alert)}
