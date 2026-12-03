def boundaries(policy, event_frames, start, end):
    marked = {start, *event_frames}
    for window in policy['mutes']:
        marked.update(value for value in (window['start'], window['end']) if start < value < end)
    return iter(sorted(marked))


def next_deadline(clocks, routes, current, tick, limit):
    deadlines = (
        clocks[key].due(routes[key[0]], current.get(key, {}))
        for key in clocks
    )
    return min((deadline for deadline in deadlines if tick < deadline < limit), default=limit)
