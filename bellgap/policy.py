from .inhibitions import parse_inhibitions
from .mutes import parse_mutes
from .receivers import parse_receivers
from .routes import parse_routes
from .schema import fields, identifier, text


def parse_policy(raw):
    fields(raw, '策略', ('name', 'receivers', 'routes', 'fallback', 'mutes', 'inhibitions'))
    receivers = parse_receivers(raw['receivers'])
    fallback = identifier(raw['fallback'], '兜底路由 ID')
    return {
        'name': text(raw['name'], '策略名称'),
        'receivers': receivers,
        'routes': parse_routes(raw['routes'], {row['id'] for row in receivers}, fallback),
        'fallback': fallback,
        'mutes': parse_mutes(raw['mutes']),
        'inhibitions': parse_inhibitions(raw['inhibitions']),
    }
