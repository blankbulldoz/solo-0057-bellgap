from .matcher import conditions, matches
from .schema import InputError, array, fields, identifier, integer, unique
from .units import HORIZON_SECONDS, bound_seconds, unit_name


def parse_routes(raw, receivers, fallback, unit):
    result = []
    name = unit_name(unit)
    limit = bound_seconds(HORIZON_SECONDS, unit)
    for row in array(raw, 'routes', 1, 24):
        fields(row, '路由', ('id', 'priority', 'receiver', 'match', 'group_by', 'wait', 'interval', 'repeat'))
        route_id = identifier(row['id'], '路由 ID')
        receiver = identifier(row['receiver'], f'{route_id} 的接收端')
        if receiver not in receivers:
            raise InputError(f'{route_id} 引用了未知接收端 {receiver}')
        interval = integer(row['interval'], f'{route_id} 的更新间隔{name}', 1, limit)
        result.append({
            'id': route_id,
            'priority': integer(row['priority'], f'{route_id} 的优先级'),
            'receiver': receiver,
            'match': conditions(row['match'], route_id, 0 if route_id == fallback else 1),
            'group_by': sorted(unique([
                identifier(value, '分组键') for value in array(row['group_by'], '分组键', 0, 8)
            ], f'{route_id} 的分组键')),
            'wait': integer(row['wait'], f'{route_id} 的首次等待{name}', 0, limit),
            'interval': interval,
            'repeat': integer(row['repeat'], f'{route_id} 的重复间隔{name}', interval, limit),
        })
    unique([row['id'] for row in result], '路由 ID')
    unique([row['priority'] for row in result], '路由优先级')
    result.sort(key=lambda row: row['priority'])
    if result[-1]['id'] != fallback or result[-1]['match']:
        raise InputError('兜底路由必须排在最后且匹配所有告警')
    return result


def select_route(routes, tags):
    return next(route for route in routes if matches(route['match'], tags))
