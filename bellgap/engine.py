from .activity import apply_event, initial_state
from .clock import boundaries, next_deadline
from .decision import evaluate
from .events import frames
from .groups import GroupClock
from .keys import partition, sort_key
from .schema import InputError
from .trace import decision_changes


MAX_NOTIFICATIONS = 12000
MAX_EVIDENCE_REFERENCES = 100000


class Replay:
    """一次连续回放的可携带状态：活跃事实、组时钟与裁决轨迹。"""

    def __init__(self, policy):
        self.policy = policy
        self.routes = {route['id']: route for route in policy['routes']}
        self.active = {}
        self.clocks = {}
        self.decisions = {}
        self.current = {}
        self.notices = []
        self.trace = []
        self.budget = 0

    def run_window(self, event_frames, start, end):
        changes = boundaries(self.policy, event_frames, start, end)
        tick = next_change = next(changes)
        while tick < end:
            if tick == next_change:
                for event in event_frames.get(tick, ()):
                    apply_event(self.active, event)
                updated = evaluate(self.policy, self.active, tick)
                for change in decision_changes(self.decisions, updated, tick):
                    detail = change['decision']
                    self.budget += 1 + len(detail['inhibitors']) if detail else 1
                    self.trace.append(change)
                self.decisions, self.current = updated, partition(updated, self.routes)
                next_change = next(changes, end)

            for key in sorted(self.current.keys() | self.clocks.keys(), key=sort_key):
                route, members = self.routes[key[0]], self.current.get(key, {})
                clock = self.clocks.setdefault(key, GroupClock(tick))
                notice, retain = clock.advance(key, route, members, tick)
                if notice:
                    self.notices.append(notice)
                    self.budget += 1 + len(notice['members']) + len(notice['departed'])
                if not retain:
                    del self.clocks[key]
            if len(self.notices) > MAX_NOTIFICATIONS or self.budget > MAX_EVIDENCE_REFERENCES:
                raise InputError('展开后的通知或裁决证据过多，请缩短录制或缩小策略范围')
            tick = min(next_change, next_deadline(self.clocks, self.routes, self.current, tick, end))

    def describe_groups(self):
        return [
            self.clocks[key].describe(key, self.routes[key[0]], self.current.get(key, {}))
            for key in sorted(self.clocks, key=sort_key)
        ]


def run(capture, policy):
    replay = Replay(policy)
    replay.active = initial_state(capture)
    replay.run_window(frames(capture['events']), 0, capture['duration'])
    return {
        'duration': capture['duration'],
        'receivers': policy['receivers'],
        'notifications': replay.notices,
        'changes': replay.trace,
        'groups': replay.describe_groups(),
    }
