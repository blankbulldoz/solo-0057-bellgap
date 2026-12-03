"""材料时刻与时长单位，以及统一到秒的换算。

材料在自身声明的时间单位中保存数值；回放引擎统一按整数秒运行。现行入口
要求材料显式声明 ``unit``；只有 ``bellgap/1`` 的冻结复算路径沿用签发时
“缺省即分钟”的读法。报告一律声明 ``unit: second``。
"""

from .schema import InputError


SCALES = {'minute': 60, 'second': 1}
UNIT_NAMES = {'minute': '分钟', 'second': '秒'}

# 旧规约允许的上限是七天：10080 分钟，也就是 604800 秒。
HORIZON_SECONDS = 10080 * 60
CAPTURE_SECONDS = 1440 * 60


def unit_of(raw, path, optional=False):
    """读取材料声明的单位。

    只有旧版 ``bellgap/1`` 的冻结复算路径会按签发时的缺省把材料视为分钟；
    现行入口要求材料显式声明单位，避免分钟与秒混淆。
    """
    if 'unit' not in raw:
        if optional:
            return 'minute'
        raise InputError(f'{path} 缺少单位，应显式声明 minute 或 second')
    value = raw['unit']
    if not isinstance(value, str) or value not in SCALES:
        raise InputError(f'{path} 的单位应是 minute 或 second')
    return value


def scale_of(unit):
    return SCALES[unit]


def unit_name(unit):
    return UNIT_NAMES[unit]


def bound_seconds(seconds, unit):
    """把以秒表达的上限换算成材料自身单位的整数上限。"""
    return seconds // scale_of(unit)


def capture_to_seconds(capture):
    scale = scale_of(capture['unit'])
    return {
        'name': capture['name'],
        'unit': 'second',
        'duration': capture['duration'] * scale,
        'initial': capture['initial'],
        'events': [{**event, 'tick': event['tick'] * scale} for event in capture['events']],
    }


def policy_to_seconds(policy):
    scale = scale_of(policy['unit'])
    routes = [
        {
            **route,
            'wait': route['wait'] * scale,
            'interval': route['interval'] * scale,
            'repeat': route['repeat'] * scale,
        }
        for route in policy['routes']
    ]
    mutes = [
        {**window, 'start': window['start'] * scale, 'end': window['end'] * scale}
        for window in policy['mutes']
    ]
    return {**policy, 'unit': 'second', 'routes': routes, 'mutes': mutes}
