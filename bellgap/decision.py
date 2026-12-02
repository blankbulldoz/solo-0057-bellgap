from .inhibitions import root_indexes, suppressors
from .mutes import active_windows, matching_mutes
from .routes import select_route


def evaluate(policy, active, tick):
    windows = active_windows(policy['mutes'], tick)
    roots = list(root_indexes(policy['inhibitions'], active))
    rows = {}
    for alert_id, tags in sorted(active.items()):
        route = select_route(policy['routes'], tags)
        muted = matching_mutes(windows, tags)
        inhibited = suppressors(roots, alert_id, tags)
        rows[alert_id] = {
            'id': alert_id, 'labels': tags, 'route': route['id'], 'receiver': route['receiver'],
            'mutes': muted, 'inhibitors': inhibited, 'visible': not (muted or inhibited),
        }
    return rows
