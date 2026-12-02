def boundaries(capture, policy, event_frames):
    marked = {0, *event_frames}
    for window in policy['mutes']:
        marked.update(value for value in (window['start'], window['end']) if value < capture['duration'])
    return iter(sorted(marked))


def next_deadline(clocks, routes, current, tick, limit):
    deadlines = (
        clocks[key].due(routes[key[0]], current.get(key, {}))
        for key in clocks
    )
    return min((deadline for deadline in deadlines if tick < deadline < limit), default=limit)
