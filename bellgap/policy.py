from .inhibitions import parse_inhibitions
from .mutes import parse_mutes
from .receivers import parse_receivers
from .routes import parse_routes
from .schema import fields, identifier, text
from .units import unit_of


def parse_policy(raw):
    """规范化策略。

    材料必须在自身单位中声明 ``unit``；路由与静默的时钟数值按该单位校验
    上限，回放引擎随后统一换算成整数秒。
    """
    fields(raw, '策略', ('name', 'receivers', 'routes', 'fallback', 'mutes', 'inhibitions'), ('unit',))
    unit = unit_of(raw, '策略')
    receivers = parse_receivers(raw['receivers'])
    fallback = identifier(raw['fallback'], '兜底路由 ID')
    return {
        'name': text(raw['name'], '策略名称'),
        'unit': unit,
        'receivers': receivers,
        'routes': parse_routes(raw['routes'], {row['id'] for row in receivers}, fallback, unit),
        'fallback': fallback,
        'mutes': parse_mutes(raw['mutes'], unit),
        'inhibitions': parse_inhibitions(raw['inhibitions']),
    }
