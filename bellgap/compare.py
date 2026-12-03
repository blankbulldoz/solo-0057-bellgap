"""对照两版策略的首达位置，并把每条通知放回同一次触发与成员批次。

回放报告与交接档案仍按单侧结果保存，因此这里不改通知结构，而是从同一份
录制重建触发周期，再用两侧通知给出批次来源、去向和未匹配成员。
"""

from collections import defaultdict

from .rehearsal import replay
from .schema import MissingError, identifier


SIDES = ('before', 'after')
SIDE_NAMES = {'before': '现行', 'after': '候选'}
KIND_NAMES = {'initial': '首次', 'update': '更新', 'repeat': '重复', 'resolved': '恢复'}
ROLE_NAMES = {'member': '在场', 'departed': '退出', 'replaced': '被新标签替换'}
BASIS_NAMES = {'members': '在场成员', 'departed': '退出记录', 'relabelled': '标签变化记录'}
ORDER = ('absent', 'unlinked', 'partial', 'split', 'joined', 'recovery', 'together')


def first_deliveries(report):
    first = {}
    for notice in report['notifications']:
        for alert in notice['members']:
            first.setdefault((alert, notice['receiver']), notice['tick'])
    return first


def trigger_episodes(capture):
    """按触发周期列出告警身份；开场告警从零分钟前开始，恢复后重报另起一段。"""
    episodes, running = [], {}

    def open_episode(alert, start, labels):
        item = {
            'ref': f'{alert}@{start}', 'alert': alert, 'start': start,
            'opening': start < 0, 'end': capture['duration'], 'labels': labels,
        }
        episodes.append(item)
        running[alert] = item

    for row in capture['initial']:
        open_episode(row['id'], -1, row['labels'])
    for event in capture['events']:
        if event['kind'] == 'firing':
            open_episode(event['id'], event['tick'], event['labels'])
        else:
            running.pop(event['id'])['end'] = event['tick']
    return episodes


def episode_events(capture, episode):
    """触发事实与周期内事件；开场周期没有重报，只有周期内的恢复。"""
    opening = [{'kind': 'opening', 'tick': None, 'labels': episode['labels']}] \
        if episode['opening'] else []
    rows = [{'kind': event['kind'], 'tick': event['tick'], 'labels': event.get('labels')}
            for event in capture['events']
            if event['id'] == episode['alert']
            and episode['start'] <= event['tick'] <= episode['end']]
    return opening + rows


def episode_index(episodes):
    by_alert = defaultdict(list)
    for item in sorted(episodes, key=lambda row: (row['alert'], row['start'])):
        by_alert[item['alert']].append(item)
    return by_alert


def episode_at(by_alert, alert, tick):
    for item in by_alert.get(alert, ()):
        if item['start'] <= tick < item['end']:
            return item
    return None


def group_identity(group):
    return group['route'], tuple(sorted(group['tags'].items()))


def group_view(group):
    route, tags = group
    return {'route': route, 'tags': dict(tags)}


def notice_batches(report, side, by_alert):
    """给每条通知补上成员、退出与标签变化的触发周期引用。

    退出成员和跨周期重报的旧标签没有在场成员可查，只能取自上一条同组通知
    实际发送的记录；这就是空成员恢复仍能挂回原周期的依据。
    """
    batches, sent = [], {}
    for position, notice in enumerate(report['notifications']):
        identity = group_identity(notice['group'])
        previous, sent_at, sent_batch = sent.get(identity, ({}, {}, {}))
        items = []
        for alert in notice['members']:
            episode = episode_at(by_alert, alert, notice['tick'])
            items.append({
                'alert': alert, 'episode': episode['ref'], 'role': 'member',
                'basis': 'members', 'relabelled': alert in notice['relabelled'],
                'previous': None, 'tick': notice['tick'], 'source_batch': None,
                'next': None,
            })
        for alert in notice['departed']:
            items.append({
                'alert': alert, 'episode': previous.get(alert), 'role': 'departed',
                'basis': 'departed', 'relabelled': False, 'previous': previous.get(alert),
                'tick': sent_at.get(alert), 'source_batch': sent_batch.get(alert),
                'next': None,
            })
        for alert in notice['relabelled']:
            old = previous.get(alert)
            episode = episode_at(by_alert, alert, notice['tick'])
            if old and episode and old != episode['ref']:
                items.append({
                    'alert': alert, 'episode': old, 'role': 'replaced',
                    'basis': 'relabelled', 'relabelled': True,
                    'previous': old, 'next': episode['ref'],
                    'tick': sent_at.get(alert), 'source_batch': sent_batch.get(alert),
                })
        batches.append({
            'id': f'{side}-{position}', 'side': side, 'position': position,
            'tick': notice['tick'], 'kind': notice['kind'], 'receiver': notice['receiver'],
            'group': notice['group'], 'members': notice['members'],
            'departed': notice['departed'], 'relabelled': notice['relabelled'],
            'items': items,
        })
        sent[identity] = (
            {
                alert: episode_at(by_alert, alert, notice['tick'])['ref']
                for alert in notice['members']
            },
            {alert: notice['tick'] for alert in notice['members']},
            {alert: batches[-1]['id'] for alert in notice['members']},
        )
    return batches


def occurrence_index(batches):
    """每段触发在各条通知里以何种身份出现。"""
    index = defaultdict(list)
    for batch in batches:
        for item in batch['items']:
            if item['episode'] is None:
                continue
            index[item['episode']].append({
                'batch': batch['id'], 'position': batch['position'], 'tick': batch['tick'],
                'seen': item['tick'], 'kind': batch['kind'], 'receiver': batch['receiver'],
                'group': batch['group'], 'role': item['role'], 'basis': item['basis'],
                'relabelled': item['relabelled'], 'source_batch': item['source_batch'],
                'next': item['next'],
            })
    for lines in index.values():
        lines.sort(key=lambda row: (row['position'], row['role'], row['batch']))
    return index


def deliveries(occurrences):
    return [row for row in occurrences if row['basis'] == 'members']


def signature(occurrences):
    return [
        (row['tick'], row['kind'], row['role'], row['relabelled'],
         row['receiver'], group_identity(row['group']))
        for row in deliveries(occurrences)
    ]


def tail_difference(before, after):
    """首达之后是否还有不同：更新、重复、恢复或重报的批次不一致。"""
    return signature(before)[1:] != signature(after)[1:]


def merge_evidence(occurrences, batches_by_id):
    """列出把这段触发与别的触发并进同一条通知的批次。"""
    result = []
    for row in deliveries(occurrences):
        batch = batches_by_id.get(row['batch'])
        if not batch:
            continue
        episodes = {item['episode'] for item in batch['items']
                    if item['role'] == 'member' and item['episode']}
        if len(episodes) > 1:
            result.append({'batch': batch['id'], 'tick': batch['tick'], 'episodes': sorted(episodes)})
    return result


def groups_of(occurrences):
    """这段触发出现过的全部通知组；退出与换标签记录也提示曾经所在的分组。"""
    seen = {group_identity(row['group']) for row in occurrences}
    return sorted(
        [group_view(group) for group in seen],
        key=lambda group: (group['route'], sorted(group['tags'].items())),
    )


def side_evidence(occurrences, batches_by_id, names):
    """一侧的全部发送、退出和换标签批次，以及接收端与分组。"""
    first = next(iter(deliveries(occurrences)), None)
    if first is None:
        return None
    return {
        'receiver': first['receiver'],
        'receiver_name': names.get(first['receiver'], first['receiver']),
        'group': first['group'],
        'groups': groups_of(occurrences),
        'group_notes': group_notes(occurrences, names),
        'first': {'tick': first['tick'], 'kind': first['kind'], 'batch': first['batch']},
        'arrivals': [
            {'batch': row['batch'], 'tick': row['tick'], 'kind': row['kind'],
             'group': row['group'], 'relabelled': row['relabelled']}
            for row in deliveries(occurrences)
        ],
        'departures': [{'batch': row['batch'], 'tick': row['tick'], 'group': row['group'],
                        'source_batch': row['source_batch']}
                       for row in occurrences if row['basis'] == 'departed'],
        'replaced': [{'batch': row['batch'], 'tick': row['tick'], 'group': row['group'],
                      'next': row['next'], 'source_batch': row['source_batch']}
                     for row in occurrences if row['basis'] == 'relabelled'],
        'sources': source_text(occurrences),
        'merged': merge_evidence(occurrences, batches_by_id),
    }


def outcome_for(occurrences):
    before = deliveries(occurrences.get('before', []))
    after = deliveries(occurrences.get('after', []))
    if not before or not after:
        sides = [side for side, rows in (('before', before), ('after', after)) if not rows]
        return {'relation': 'missing', 'missing': sides, 'direction': None, 'later': False}
    later = tail_difference(occurrences['before'], occurrences['after'])
    if before[0]['receiver'] != after[0]['receiver']:
        return {'relation': 'reroute', 'missing': [], 'direction': None, 'later': later}
    if before[0]['tick'] != after[0]['tick']:
        relation = 'delay'
        direction = 'after-earlier' if after[0]['tick'] < before[0]['tick'] else 'before-earlier'
    else:
        relation, direction = 'same', None
    return {'relation': relation, 'missing': [], 'direction': direction, 'later': later}


def arrival_line(rows, names):
    receiver = names.get(rows[0]['receiver'], rows[0]['receiver'])
    repeats = sum(1 for row in rows if row['kind'] == 'repeat')
    text = (
        f'第{rows[0]["tick"]}分钟经批次 ' + '、'.join(row['batch'] for row in rows)
        + f' 在{receiver}首达（{KIND_NAMES[rows[0]["kind"]]}），共{len(rows)}次发送'
    )
    if repeats:
        text += f'，其中重报{repeats}次'
    return text


def relation_text(capture, episode, occurrences, outcome, names):
    opened = '开场已活跃' if episode['opening'] else f'第{episode["start"]}分钟触发'
    closed = '录制结束时仍在场' if episode['end'] >= capture['duration'] \
        else f'第{episode["end"]}分钟恢复'
    parts = [f'{episode["ref"]} 是独立触发周期（{opened}，{closed}）']
    sides = {}
    for side in SIDES:
        rows = deliveries(occurrences.get(side, []))
        label = SIDE_NAMES[side]
        if rows:
            sides[side] = group_names(groups_of(rows))
            parts.append(f'{label}侧' + arrival_line(rows, names))
        else:
            sides[side] = None
            parts.append(f'{label}侧在录制区间内没有这次触发的发送')
    if sides.get('before') and sides.get('after') and sides['before'] != sides['after']:
        parts.append('两侧通知组不同：现行侧' + '、'.join(sides['before'])
                     + '；候选侧' + '、'.join(sides['after']))
    elif any(len(values) > 1 for values in sides.values() if values):
        parts.append('同一周期内分组键发生变化：' + '；'.join(
            f'{SIDE_NAMES[side]}侧' + '、'.join(values)
            for side, values in sides.items() if values and len(values) > 1
        ))
    if outcome['relation'] == 'missing':
        parts.append('关联依据是两侧同名的触发周期与录制中的原始事件')
    elif outcome['relation'] == 'reroute':
        parts.append('同一周期在两侧首达的接收端不同，按触发身份而非接收端对齐')
    elif outcome['relation'] == 'delay':
        earlier = '候选' if outcome['direction'] == 'after-earlier' else '现行'
        parts.append(f'同一周期在同一接收端首达时刻不同，{earlier}侧更早')
    elif outcome['later']:
        parts.append('同一周期在同一接收端首达相同，但后续更新、重复或恢复批次不同')
    else:
        parts.append('同一周期在同一接收端首达与后续批次一致')
    return '；'.join(parts)


def group_names(groups):
    return [
        f'{group["route"]}（' + '、'.join(
            f'{key}={value if value is not None else "缺失"}' for key, value in sorted(group['tags'].items())
        ) + '）'
        for group in groups
    ]


def source_text(occurrences):
    """说明每段触发挂到对照批次上的依据：在场、退出还是旧标签记录。"""
    lines = []
    for row in occurrences:
        if row['basis'] == 'members':
            continue
        basis = BASIS_NAMES[row['basis']]
        source = f'取自批次 {row["source_batch"]} 的发送记录' if row['source_batch'] else '没有可挂接的前次发送'
        if row['role'] == 'replaced' and row.get('next'):
            basis = f'标签变化记录（新触发周期 {row["next"]} 首次出现）'
        lines.append(f'{row["batch"]} · {row["role"]} · 依据{basis}（{source}）')
    return lines


def group_notes(occurrences, names):
    """分组键或接收端变化时，说明这段触发换过分组或接收端。"""
    deliveries_only = deliveries(occurrences)
    if not deliveries_only:
        return []
    receivers = {row['receiver'] for row in deliveries_only}
    groups = {group_identity(row['group']) for row in deliveries_only}
    notes = []
    if len(receivers) > 1:
        notes.append('同一周期在' + '、'.join(sorted(names.get(r, r) for r in receivers)) + '间移动')
    if len(groups) > 1:
        notes.append('分组键在周期内变化：' + '；'.join(group_names(groups_of(deliveries_only))))
    return notes


def batch_sources(batch):
    members = {item['episode'] for item in batch['items']
               if item['role'] == 'member' and item['episode']}
    if members:
        return members, 'members'
    departed = {item['episode'] for item in batch['items']
                if item['role'] == 'departed' and item['episode']}
    return departed, 'departed'


def batch_itinerary(batch, index):
    """同一侧还包含这些触发的批次，供交接人沿批次号读回更新、重复、退出或重报。"""
    sources, _ = batch_sources(batch)
    batches = set()
    for ref in sources:
        batches.update(row['batch'] for row in index.get(ref, ()))
    return sorted(batches - {batch['id']})


def batch_destinations(batch, other, other_name):
    """一条通知里的成员在对侧落到哪些批次：一起、拆开，与别组并批或没有发送。

    空成员的恢复通知没有在场成员，只能凭同组上一条通知的退出记录建立关联。
    """
    source, basis = batch_sources(batch)
    targets, missing, later, target_ids = {}, [], [], []

    def record(row, ref):
        if row['batch'] not in targets:
            targets[row['batch']] = {
                'batch': row['batch'], 'side': other['side'], 'tick': row['tick'],
                'kind': row['kind'], 'receiver': row['receiver'], 'group': row['group'],
                'role': row['role'], 'basis': row['basis'], 'episodes': [],
            }
            target_ids.append(row['batch'])
        target = targets[row['batch']]
        if ref not in target['episodes']:
            target['episodes'].append(ref)

    for ref in sorted(source):
        rows = other['index'].get(ref, ())
        first = next((row for row in rows if row['basis'] == 'members'), None)
        if first is None:
            missing.append(ref)
            continue
        if basis == 'departed':
            for row in rows:
                record(row, ref)
            continue
        record(first, ref)
        for row in rows:
            if row['batch'] != first['batch']:
                later.append({'batch': row['batch'], 'tick': row['tick'], 'kind': row['kind'],
                              'role': row['role']})

    joined = []
    for batch_id in target_ids:
        source_batch = other['by_id'].get(batch_id)
        extras = sorted({
            item['episode'] for item in (source_batch or {}).get('items', [])
            if item['role'] == 'member' and item['episode'] and item['episode'] not in source
        })
        targets[batch_id]['joined'] = extras
        if extras:
            joined.append(batch_id)
    first_targets = [targets[batch_id] for batch_id in target_ids
                     if targets[batch_id]['basis'] == 'members']
    split = len({target['batch'] for target in first_targets}) > 1

    pieces = []
    if basis == 'departed':
        if not target_ids:
            pieces.append('该恢复通知没有在场成员，只能凭同组上一条通知的退出记录关联；'
                          f'{other_name}侧也没有这些退出成员的发送记录')
        else:
            members = [row['batch'] for row in targets.values() if row['basis'] == 'members']
            exits = [row['batch'] for row in targets.values() if row['basis'] == 'departed']
            pieces.append('该恢复通知没有在场成员，只能凭同组上一条通知的退出记录关联')
            if members:
                pieces.append(f'{other_name}侧这些成员仍在通知' + '、'.join(members) + '中在场')
            if exits:
                pieces.append(f'{other_name}侧这些成员在通知' + '、'.join(exits) + '中退出')
        relations = ['recovery'] if target_ids else ['unlinked']
    else:
        if missing:
            pieces.append(f'{other_name}侧录制区间内没有这些成员的发送（可能被静默、抑制或尚未满首次等待）：'
                          + '、'.join(sorted(missing)))
        if split:
            pieces.append(f'其余成员在{other_name}侧分到{len({target["batch"] for target in first_targets})}条首次通知：'
                          + '、'.join(target['batch'] for target in first_targets))
        elif first_targets:
            pieces.append(f'成员在{other_name}侧落到通知{first_targets[0]["batch"]}')
        if later:
            pieces.append('对侧后续批次：' + '、'.join(sorted({row['batch'] for row in later})))
        if joined:
            pieces.append(f'通知{("、".join(joined))}还并入了本批以外的触发')
        relations = []
        if missing:
            relations.append('absent' if not target_ids else 'partial')
        if split:
            relations.append('split')
        if joined:
            relations.append('joined')
        if not relations:
            relations.append('together')
    relations.sort(key=ORDER.index)
    return {
        'basis': basis, 'episodes': sorted(source), 'relations': relations,
        'missing': sorted(missing), 'targets': [targets[row] for row in target_ids],
        'later': later, 'joined': joined, 'explanation': '；'.join(pieces),
    }


def batch_line(batch, index, other, other_name):
    return {
        'id': batch['id'], 'side': batch['side'], 'position': batch['position'],
        'tick': batch['tick'], 'kind': batch['kind'], 'receiver': batch['receiver'],
        'group': batch['group'], 'members': batch['members'],
        'departed': batch['departed'], 'relabelled': batch['relabelled'],
        'items': batch['items'],
        'itinerary': batch_itinerary(batch, index),
        'destinations': batch_destinations(batch, other, other_name),
    }


def linked_batches(selected):
    """对侧被指向的批次，保证交接人从任一侧引用都能读回对方批次。"""
    return {target['batch'] for batch in selected
            for target in batch['destinations']['targets']}


def lineage(capture, reports, alert=None):
    """两侧通知的批次谱系；alert 给定时只保留该身份相关周期，批次仍留完整成员。"""
    episodes = trigger_episodes(capture)
    by_alert = episode_index(episodes)
    names = {
        receiver['id']: receiver['name']
        for side in SIDES for receiver in reports[side]['receivers']
    }
    all_batches = {side: notice_batches(reports[side], side, by_alert) for side in SIDES}
    by_id = {side: {batch['id']: batch for batch in all_batches[side]} for side in SIDES}
    indexes = {side: occurrence_index(all_batches[side]) for side in SIDES}
    if alert is not None:
        identifier(alert, '告警 ID')
        if alert not in {episode['alert'] for episode in episodes}:
            raise MissingError('录制中没有这个告警')
        episodes = [episode for episode in episodes if episode['alert'] == alert]

    rows, selected = [], {side: set() for side in SIDES}
    for episode in episodes:
        occurrences = {side: indexes[side].get(episode['ref'], []) for side in SIDES}
        if not any(occurrences.values()):
            continue
        outcome = outcome_for(occurrences)
        evidence = {side: side_evidence(occurrences[side], by_id[side], names) for side in SIDES}
        row = {
            'episode': episode['ref'], 'alert': episode['alert'],
            'start': episode['start'], 'end': episode['end'], 'opening': episode['opening'],
            'labels': episode['labels'], 'events': episode_events(capture, episode),
            **outcome,
            'explanation': relation_text(capture, episode, occurrences, outcome, names),
            'sources': {side: evidence[side]['sources'] if evidence[side] else [] for side in SIDES},
            'notes': {side: evidence[side]['group_notes'] if evidence[side] else [] for side in SIDES},
            'repeats': {side: sum(1 for row in deliveries(occurrences[side])
                                  if row['kind'] == 'repeat') for side in SIDES},
        }
        for side in SIDES:
            row[side] = evidence[side]
            selected[side].update(item['batch'] for item in occurrences[side])
        rows.append(row)

    def build(side):
        other = 'after' if side == 'before' else 'before'
        return [
            batch_line(batch, indexes[side],
                       {'by_id': by_id[other], 'index': indexes[other], 'side': other},
                       SIDE_NAMES[other])
            for batch in all_batches[side] if batch['id'] in selected[side]
        ]

    batches = {side: build(side) for side in SIDES}
    for _ in range(2):
        for side in SIDES:
            other = 'after' if side == 'before' else 'before'
            selected[side].update(linked_batches(batches[other]))
            selected[side].update(
                batch['id'] for batch in all_batches[side]
                if any(item['episode'] in {episode['ref'] for episode in episodes}
                       for item in batch['items'] if item['episode'])
            )
        batches = {side: build(side) for side in SIDES}
    summary = {
        'episodes': len(rows),
        'delay': sum(1 for row in rows if row['relation'] == 'delay'),
        'reroute': sum(1 for row in rows if row['relation'] == 'reroute'),
        'missing': sum(1 for row in rows if row['relation'] == 'missing'),
        'same': sum(1 for row in rows if row['relation'] == 'same'),
        'same_later': sum(1 for row in rows if row['relation'] == 'same' and row['later']),
        'later': sum(1 for row in rows if row['later']),
        'missing_side': {side: sum(1 for row in rows if side in row['missing']) for side in SIDES},
    }
    return {
        'sides': SIDE_NAMES, 'kinds': KIND_NAMES, 'roles': ROLE_NAMES,
        'bases': BASIS_NAMES, 'batches': batches, 'episodes': rows, 'summary': summary,
    }


def compare(capture, policy, candidate, focus=None):
    before, after = replay(capture, policy), replay(capture, candidate)
    left, right = first_deliveries(before), first_deliveries(after)
    effects = [
        {'alert': alert, 'receiver': receiver, 'before': left.get((alert, receiver)), 'after': right.get((alert, receiver))}
        for alert, receiver in sorted(left.keys() | right.keys())
        if left.get((alert, receiver)) != right.get((alert, receiver))
    ]
    if focus is not None:
        identifier(focus, '告警 ID')
        if not any(
            row['id'] == focus
            for source in (capture['initial'], capture['events']) for row in source
        ):
            raise MissingError('录制中没有这个告警')
        effects = [row for row in effects if row['alert'] == focus]
    return {
        'before': before, 'after': after, 'effects': effects,
        'lineage': lineage(capture, {'before': before, 'after': after}, focus),
    }
