from .activity import apply_event, initial_state
from .events import frames, parse_events, parse_initial
from .schema import InputError, fields, integer, text


def parse_capture(raw):
    fields(raw, '录制', ('name', 'duration', 'initial', 'events'))
    duration = integer(raw['duration'], '录制时长', 1, 1440)
    capture = {
        'name': text(raw['name'], '录制名称'), 'duration': duration,
        'initial': parse_initial(raw['initial']),
        'events': parse_events(raw['events'], duration),
    }
    active = initial_state(capture)
    for events in frames(capture['events']).values():
        for event in events:
            apply_event(active, event)
        if len(active) > 64:
            raise InputError('一段录制只支持同时在场至多六十四个告警')
    return capture
