from .activity import apply_event, initial_state
from .events import frames, parse_events, parse_initial
from .schema import InputError, fields, integer, text
from .units import CAPTURE_SECONDS, bound_seconds, unit_of


def parse_capture(raw):
    """规范化录制。

    材料必须在自身单位中声明 ``unit`` 与 ``duration``；回放引擎随后统一
    换算成整数秒。旧材料可按原单位继续带入，也可先经 ``/api/convert``
    换算成显式秒材料。
    """
    fields(raw, '录制', ('name', 'duration', 'initial', 'events'), ('unit',))
    unit = unit_of(raw, '录制')
    duration = integer(raw['duration'], '录制时长', 1, bound_seconds(CAPTURE_SECONDS, unit))
    capture = {
        'name': text(raw['name'], '录制名称'), 'unit': unit, 'duration': duration,
        'initial': parse_initial(raw['initial']),
        'events': parse_events(raw['events'], duration, unit),
    }
    active = initial_state(capture)
    for events in frames(capture['events']).values():
        for event in events:
            apply_event(active, event)
        if len(active) > 64:
            raise InputError('一段录制只支持同时在场至多六十四个告警')
    return capture
