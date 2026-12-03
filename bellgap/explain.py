from .rehearsal import replay
from .schema import MissingError, identifier
from .units import capture_to_seconds


def explain(capture, policy, alert):
    identifier(alert, '告警 ID')
    seconds = capture_to_seconds(capture)
    opening = next((row for row in seconds['initial'] if row['id'] == alert), None)
    events = [row for row in seconds['events'] if row['id'] == alert]
    if not opening and not events:
        raise MissingError('录制中没有这个告警')
    report = replay(capture, policy)
    return {
        'unit': 'second', 'alert': alert, 'opening': opening, 'events': events,
        'decisions': [row for row in report['changes'] if row['id'] == alert],
        'notifications': [row for row in report['notifications'] if alert in row['members'] or alert in row['departed']],
        'groups': [row for row in report['groups'] if alert in row['visible'] or alert in row['sent']],
    }
