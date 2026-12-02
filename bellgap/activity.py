from .schema import InputError


def apply_event(active, event):
    alert = event['id']
    kind = event['kind']
    if (alert in active) == (kind == 'firing'):
        raise InputError(f'第 {event["tick"]} 分钟的 {alert} 不能执行 {kind} 事件')
    if kind == 'firing':
        active[alert] = event['labels']
    else:
        del active[alert]


def initial_state(capture):
    return {row['id']: row['labels'] for row in capture['initial']}


def active_at(capture, tick):
    active = initial_state(capture)
    for event in capture['events']:
        if event['tick'] > tick:
            break
        apply_event(active, event)
    return active
