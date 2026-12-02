from collections import defaultdict


def group_key(route, tags):
    return route['id'], tuple((key, tags.get(key)) for key in route['group_by'])


def group_view(key):
    route, parts = key
    return {'route': route, 'tags': dict(parts)}


def sort_key(key):
    route, parts = key
    return route, tuple((name, value is not None, value or '') for name, value in parts)


def partition(decisions, routes):
    groups = defaultdict(dict)
    for row in decisions.values():
        if row['visible']:
            key = group_key(routes[row['route']], row['labels'])
            groups[key][row['id']] = row['labels']
    return groups
