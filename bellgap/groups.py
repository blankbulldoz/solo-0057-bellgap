from dataclasses import dataclass, field

from .keys import group_view
from .notices import notification


@dataclass
class GroupClock:
    opened: int
    last: int | None = None
    sent: dict = field(default_factory=dict)

    def due(self, route, current):
        """下一有资格时刻（秒）。

        首次等待从打开时刻起算；已发送后以最近发送时刻为锚点，成员未变时
        用重复间隔，成员有变动（含清空待恢复）时用更新间隔。暂时清空后
        重新活跃的组沿用原发送锚点。
        """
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
