from dataclasses import dataclass, field

from .keys import group_view
from .notices import notification


@dataclass
class GroupClock:
    opened: int
    last: int | None = None
    sent: dict = field(default_factory=dict)

    def due(self, route, current):
        if self.last is None:
            return self.opened + route['wait']
        spacing = route['interval'] if self.sent != current else route['repeat']
        return self.last + spacing

    def advance(self, key, route, current, tick):
        if not current and self.last is None:
            return None, False
        if tick < self.due(route, current):
            return None, True
        if self.last is None:
            kind = 'initial'
        elif not current:
            kind = 'resolved'
        elif current == self.sent:
            kind = 'repeat'
        else:
            kind = 'update'
        notice = notification(key, route, tick, kind, current, self.sent)
        self.last, self.sent = tick, current
        return notice, bool(current)

    def describe(self, key, route, current):
        return {
            'group': group_view(key), 'receiver': route['receiver'], 'opened': self.opened,
            'last': self.last, 'next': self.due(route, current),
            'phase': 'waiting' if self.last is None else 'open' if current else 'closing',
            'visible': sorted(current), 'sent': sorted(self.sent),
        }
