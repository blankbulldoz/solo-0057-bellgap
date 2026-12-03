"""维护静默拟定：在现行策略之上派生、预演并登记可审查的静默草案。

入口只读取现行策略与同一份录制，所有草案都是“现行策略 + 追加静默窗口”的新策略：
现行策略对象不会被改写，既有回放引擎负责每个草案的预演。搜索空间、已检查组合与
是否穷尽都会随结果返回，以便值班员区分“确实无可交付方案”与“搜索预算不足以确认”。
"""

from copy import deepcopy
from itertools import combinations

from .activity import apply_event, initial_state
from .codec import digest
from .decision import evaluate
from .engine import run
from .matcher import matches
from .schema import InputError, array, fields, identifier, integer, text, unique

PLAN_KIND = 'maintenance-draft'
MAX_DIFF_RECORDS = 300
MAX_SELECTOR_ATOMS = 64
STEMS = '甲乙丙丁戊己庚辛壬癸'


class _BudgetStop(Exception):
    """组合预算耗尽的内部信号。"""


# ---------------------------------------------------------------- 拟定输入

def identity_cycles(capture):
    """每个告警身份在各触发周期携带过的标签集合（恢复后可携新标签重报）。"""
    cycles = {}
    for row in capture['initial']:
        cycles.setdefault(row['id'], []).append(row['labels'])
    for event in capture['events']:
        if event['kind'] == 'firing' and event.get('labels'):
            cycles.setdefault(event['id'], []).append(event['labels'])
    return cycles


def _optional_int(raw, key, default, low, high):
    if key not in raw:
        return default
    return integer(raw[key], f'搜索预算.{key}', low, high)


def parse_brief(raw, capture, policy):
    fields(raw, '维护拟定', ('name', 'maintenance', 'protection', 'allowed_keys', 'max_windows'),
           optional=('shared_keys', 'search'))
    duration = capture['duration']
    brief = {'name': text(raw['name'], '拟定名称', 1, 120), 'duration': duration}

    scope = raw['maintenance']
    fields(scope, '维护范围', ('objects', 'ranges'))
    objects = []
    for index, row in enumerate(array(scope['objects'], '维护对象', 1, 8)):
        fields(row, f'维护对象[{index}]', ('match',), ('id', 'note'))
        obj = {'match': _conditions(row['match'], f'维护对象[{index}]', 1)}
        if 'id' in row:
            obj['id'] = identifier(row['id'], f'维护对象[{index}] ID')
        if 'note' in row:
            obj['note'] = text(row['note'], f'维护对象[{index}] 说明', 1, 120)
        objects.append(obj)
    ranges = []
    for index, row in enumerate(array(scope['ranges'], '维护时间范围', 1, 8)):
        fields(row, f'维护时间范围[{index}]', ('start', 'end'))
        start = integer(row['start'], f'维护范围[{index}] 开始', 0, duration)
        end = integer(row['end'], f'维护范围[{index}] 结束', start + 1, duration)
        ranges.append({'start': start, 'end': end})
    brief['maintenance'] = {'objects': objects, 'ranges': ranges}

    receiver_ids = {row['id'] for row in policy['receivers']}
    alert_ids = {row['id'] for row in capture['initial']} | {event['id'] for event in capture['events']}
    protection = []
    for index, row in enumerate(array(raw['protection'], '保护清单', 0, 16)):
        fields(row, f'保护项[{index}]', ('alert', 'receiver', 'deadline'), ('note',))
        alert = identifier(row['alert'], '保护告警 ID')
        if alert not in alert_ids:
            raise InputError(f'保护清单中的 {alert} 从未出现在录制里')
        receiver = identifier(row['receiver'], f'{alert} 的保护接收端')
        if receiver not in receiver_ids:
            raise InputError(f'保护项 {alert} 引用了未知接收端 {receiver}')
        deadline = integer(row['deadline'], f'{alert} 的最晚首达分钟', 0, duration)
        item = {'alert': alert, 'receiver': receiver, 'deadline': deadline}
        if 'note' in row:
            item['note'] = text(row['note'], f'保护项 {alert} 说明', 1, 120)
        protection.append(item)
    brief['protection'] = protection

    brief['allowed_keys'] = unique(
        [identifier(key, '允许静默条件标签键') for key in array(raw['allowed_keys'], '允许标签键', 1, 12)],
        '允许静默条件标签键')
    if 'shared_keys' in raw:
        brief['shared_keys'] = unique(
            [identifier(key, '共享标签键') for key in array(raw['shared_keys'], '共享标签键', 0, 12)],
            '共享标签键')
    else:
        brief['shared_keys'] = []
    brief['max_windows'] = integer(raw['max_windows'], '最多可批准窗口条数', 1, 8)

    search_raw = raw.get('search', {})
    if not isinstance(search_raw, dict):
        raise InputError('搜索预算应是对象')
    fields(search_raw, '搜索预算', (), ('max_combos', 'max_plans', 'pool_size', 'max_conj'))
    brief['search'] = {
        'max_combos': _optional_int(search_raw, 'max_combos', 6000, 1, 20000),
        'max_plans': _optional_int(search_raw, 'max_plans', 6, 1, 12),
        'pool_size': _optional_int(search_raw, 'pool_size', 48, 8, 96),
        'max_conj': _optional_int(search_raw, 'max_conj', 2, 1, 3),
    }

    cycles = identity_cycles(capture)
    maint_ids = set()
    for obj in objects:
        matched = sorted(aid for aid, labels_list in cycles.items()
                         if any(matches(obj['match'], labels) for labels in labels_list))
        if not matched:
            label = obj.get('id', '维护对象')
            raise InputError(f'维护对象 {label} 的选择器在录制的任何标签周期中都没有匹配告警')
        obj['matched'] = matched
        maint_ids.update(matched)
    brief['cycles'] = cycles
    brief['maint_ids'] = sorted(maint_ids)
    return brief


def _conditions(raw, path, minimum):
    # 延迟导入以保持与 matcher.conditions 同一套字段与操作校验。
    from .matcher import conditions
    return conditions(raw, path, minimum)


# ---------------------------------------------------------------- 时钟快照

def active_by_tick(capture):
    """每分钟应用事件后的活跃身份快照，供相关性与根证据扫描复用。"""
    frames = {}
    for event in capture['events']:
        frames.setdefault(event['tick'], []).append(event)
    active = initial_state(capture)
    by_tick = {}
    for tick in range(capture['duration']):
        for event in frames.get(tick, ()):
            apply_event(active, event)
        by_tick[tick] = dict(active)
    return by_tick


def compress_ranges(ticks):
    """把离散分钟压缩成半开区间列表，如 [1,2,3,5] -> [[1,4],[5,6]]。"""
    ticks = sorted(set(ticks))
    if not ticks:
        return []
    ranges = []
    start = previous = ticks[0]
    for tick in ticks[1:]:
        if tick == previous + 1:
            previous = tick
        else:
            ranges.append([start, previous + 1])
            start = previous = tick
    ranges.append([start, previous + 1])
    return ranges


# ---------------------------------------------------------------- 候选目录

def condition_signature(cond):
    return tuple(sorted((row['key'], row['op'], row.get('value', '')) for row in cond))


def window_signature(spec):
    return spec['start'], spec['end'], condition_signature(spec['match'])


def build_selectors(brief):
    """从维护对象的实际标签值派生条件：只允许使用值班员授权的标签键。"""
    atoms = []
    for aid in brief['maint_ids']:
        for tags in brief['cycles'].get(aid, []):
            for key in brief['allowed_keys']:
                if key in tags:
                    atom = {'key': key, 'op': 'eq', 'value': tags[key]}
                    if atom not in atoms:
                        atoms.append(atom)
    atoms.sort(key=lambda row: (row['key'], row['value']))
    truncated = len(atoms) > MAX_SELECTOR_ATOMS
    atoms = atoms[:MAX_SELECTOR_ATOMS]

    selectors, seen = [], set()
    for size in range(1, brief['search']['max_conj'] + 1):
        for combo in combinations(atoms, size):
            keys = [row['key'] for row in combo]
            if len(set(keys)) != len(keys):
                continue  # 同键不同值的合取不可能命中
            cond = sorted(combo, key=lambda row: (row['key'], row['op'], row.get('value', '')))
            signature = condition_signature(cond)
            if signature in seen:
                continue
            if any(matches(cond, tags) for aid in brief['maint_ids']
                   for tags in brief['cycles'].get(aid, [])):
                seen.add(signature)
                selectors.append(cond)
    selectors.sort(key=lambda cond: tuple((row['key'], row.get('value', '')) for row in cond))
    return selectors, truncated


def build_intervals(brief, capture, policy):
    """允许范围内的候选半开区间端点。

    跨度不超过 60 分钟时枚举全部整数端点（即完整的分钟区间语法）；更长时退化为
    范围边界、事件分钟与现行静默边界，避免无限搜索。粒度会写入搜索证据。
    """
    duration = capture['duration']
    marked = {event['tick'] for event in capture['events']}
    for window in policy['mutes']:
        marked.add(window['start'])
        marked.add(window['end'])
    intervals, granularity = [], 'minute'
    for scope in brief['maintenance']['ranges']:
        start, end = scope['start'], scope['end']
        if end - start <= 60:
            points = list(range(start, end + 1))
        else:
            points = sorted({start, end, *(tick for tick in marked if start <= tick <= end)})
            granularity = 'boundary'
        for index, left in enumerate(points):
            for right in points[index + 1:]:
                intervals.append((left, right))
    return sorted(set(intervals)), granularity


def build_templates(selectors, intervals, by_tick, maint_ids):
    """模板 = 一个条件合取 + 一个允许区间；附带录制内实际命中的身份范围证据。"""
    templates = []
    for cond in selectors:
        for start, end in intervals:
            matched_in, matched_out = set(), set()
            for tick in range(start, end):
                for aid, tags in by_tick.get(tick, {}).items():
                    if matches(cond, tags):
                        (matched_in if aid in maint_ids else matched_out).add(aid)
            if not matched_in:
                continue  # 在该区间内不触及任何获准维护对象的窗口不在草案语法内
            templates.append({
                'match': cond, 'start': start, 'end': end,
                'scope_in': sorted(matched_in), 'scope_out': sorted(matched_out),
            })
    return templates


# ---------------------------------------------------------------- 预演与度量

def occurrence_index(report):
    index = {}
    for notice in report['notifications']:
        for alert in notice['members']:
            index[(notice['receiver'], notice['tick'], alert)] = {
                'tick': notice['tick'], 'receiver': notice['receiver'], 'alert': alert,
                'kind': notice['kind'], 'route': notice['group']['route'],
                'tags': notice['group']['tags'],
            }
    return index


def build_draft_policy(policy, specs, id_prefix='planned'):
    """现行策略原样保留，返回追加了草案窗口的新策略对象。"""
    draft = deepcopy(policy)
    draft['mutes'] = deepcopy(policy['mutes'])
    for index, spec in enumerate(specs):
        draft['mutes'].append({
            'id': f'{id_prefix}-{index + 1}',
            'start': spec['start'], 'end': spec['end'],
            'match': deepcopy(spec['match']),
            'reason': spec.get('reason') or '维护静默草案',
        })
    return draft


def evaluate_draft(capture, policy, base_index, base_first, brief, specs):
    draft_policy = build_draft_policy(policy, specs)
    report = run(capture, draft_policy)
    first = {}
    for notice in report['notifications']:
        for alert in notice['members']:
            first.setdefault((alert, notice['receiver']), notice['tick'])
    index = occurrence_index(report)

    removed_keys = sorted(set(base_index) - set(index))
    added_keys = sorted(set(index) - set(base_index))
    removed = [base_index[key] for key in removed_keys]
    added = [index[key] for key in added_keys]

    maint_ids = set(brief['maint_ids'])
    maint_before = sum(1 for key in base_index if key[2] in maint_ids)
    maint_after = sum(1 for key in index if key[2] in maint_ids)
    scope_in, scope_out = set(), set()
    for spec in specs:
        # 模板自带的范围证据在组合时按窗口签名复用；这里直接由草案条件重算代价小，
        # 但组合评估频率高，故调用方通常传入模板证据；此处用 specs 上的缓存字段。
        for aid in spec.get('_scope_in', ()):
            scope_in.add(aid)
        for aid in spec.get('_scope_out', ()):
            scope_out.add(aid)

    protection = []
    all_ok = True
    for row in brief['protection']:
        key = (row['alert'], row['receiver'])
        actual = first.get(key)
        ok = actual is not None and actual <= row['deadline']
        all_ok = all_ok and ok
        protection.append({
            'alert': row['alert'], 'receiver': row['receiver'],
            'deadline': row['deadline'], 'first': actual,
            'baseline_first': base_first.get(key), 'ok': ok,
            **({'note': row['note']} if 'note' in row else {}),
        })

    return {
        'specs': specs,
        'signature': tuple(sorted(window_signature(spec) for spec in specs)),
        'draft_policy': draft_policy, 'first': first,
        'removed': removed, 'added': added,
        'protection': protection, 'ok': all_ok,
        'scope_in': sorted(scope_in), 'scope_out': sorted(scope_out),
        'metrics': {
            'windows': len(specs),
            'members_before': len(base_index), 'members_after': len(index),
            'maint_members_before': maint_before, 'maint_members_after': maint_after,
            'maint_reduced': maint_before - maint_after,
            'removed_members': len(removed), 'added_members': len(added),
            'scope_out_count': len(scope_out),
        },
    }


def feasible_rank(bundle):
    """可交付方案的取舍序：先多压维护成员通知，再少用窗口，再减少条件外溢与新增。"""
    margins = [p['deadline'] - (p['first'] if p['first'] is not None else -10 ** 6)
               for p in bundle['protection']]
    margin = min(margins, default=0)
    metrics = bundle['metrics']
    return (
        -metrics['maint_reduced'], metrics['windows'], metrics['scope_out_count'],
        -margin, metrics['added_members'], bundle['signature'],
    )


def infeasible_rank(bundle):
    """反例排序：违保护项少、超时短、压噪多的优先，便于值班员看最接近交付的方案。"""
    failed = [p for p in bundle['protection'] if not p['ok']]
    overruns = [p['first'] - p['deadline'] if p['first'] is not None else 10 ** 6
                for p in failed]
    return (len(failed), max(overruns, default=0), -bundle['metrics']['maint_reduced'],
            bundle['metrics']['windows'], bundle['signature'])


def outcome_signature(bundle):
    return (
        tuple(sorted((r['receiver'], r['tick'], r['alert']) for r in bundle['removed'])),
        tuple(sorted((a['receiver'], a['tick'], a['alert']) for a in bundle['added'])),
        tuple((p['alert'], p['receiver'], p['first']) for p in bundle['protection']),
    )


def select_counterexamples(ranked, cap=4):
    """反例既要最接近交付（超时最小），也要包含压噪最狠的越界草案。"""
    if not ranked:
        return []
    picked, signatures = [], set()

    def take(bundle):
        signature = outcome_signature(bundle)
        if signature in signatures:
            return
        signatures.add(signature)
        picked.append(bundle)

    take(ranked[0])  # 最接近保护时限的反例
    aggressive = max(ranked, key=lambda bundle: (bundle['metrics']['maint_reduced'],
                                                -infeasible_rank(bundle)[0]))
    take(aggressive)  # 压掉最多维护通知但未过保护的激进写法
    for bundle in ranked:
        if len(picked) >= cap:
            break
        take(bundle)
    return picked[:cap]


# ---------------------------------------------------------------- 根证据

def protection_evidence(capture, brief, bundle, by_tick):
    """逐条保护告警扫描：最早可见分钟，以及抑制根（含根自身被静默）的区间证据。"""
    rows = []
    for target in brief['protection']:
        alert, receiver = target['alert'], target['receiver']
        roots = {}
        earliest_visible = None
        for tick in range(capture['duration']):
            decisions = evaluate(bundle['draft_policy'], by_tick[tick], tick)
            row = decisions.get(alert)
            if row is None:
                continue
            if row['visible'] and earliest_visible is None:
                earliest_visible = tick
            for inhibitor in row['inhibitors']:
                key = (inhibitor['rule'], inhibitor['root'])
                agg = roots.setdefault(key, {'ticks': [], 'muted_ticks': [], 'mute_ids': set()})
                agg['ticks'].append(tick)
                root_row = decisions.get(inhibitor['root'])
                if root_row and root_row['mutes']:
                    agg['muted_ticks'].append(tick)
                    agg['mute_ids'].update(root_row['mutes'])
        root_evidence = []
        for (rule, root), agg in sorted(roots.items()):
            root_evidence.append({
                'rule': rule, 'root': root,
                'inhibited_ranges': compress_ranges(agg['ticks']),
                'root_silenced_ranges': compress_ranges(agg['muted_ticks']),
                'mute_ids': sorted(agg['mute_ids']),
                'note': '根在被静默的分钟内仍提供抑制证据' if agg['muted_ticks'] else '根活跃期间抑制目标',
            })
        rows.append({
            'alert': alert, 'receiver': receiver, 'deadline': target['deadline'],
            'first': next((p['first'] for p in bundle['protection']
                           if p['alert'] == alert and p['receiver'] == receiver), None),
            'earliest_visible_tick': earliest_visible, 'roots': root_evidence,
        })
    return rows


# ---------------------------------------------------------------- 搜索

def _comb_count(total, choose):
    if choose < 0 or choose > total:
        return 0
    result = 1
    for index in range(1, choose + 1):
        result = result * (total - choose + index) // index
    return result


def select_pool(templates, single_bundles, pool_size):
    """按选择器分组的多样性池：每个条件合取先取其最优单窗，再轮转补足。"""
    best_by_template = {}
    for template, bundle in single_bundles:
        key = window_signature(template)
        promise = (not bundle['ok'], -bundle['metrics']['maint_reduced'],
                   bundle['metrics']['scope_out_count'], bundle['metrics']['windows'])
        current = best_by_template.get(key)
        if current is None or promise < current[0]:
            best_by_template[key] = (promise, template)
    groups = {}
    for template in templates:
        groups.setdefault(condition_signature(template['match']), []).append(template)
    for group in groups.values():
        group.sort(key=lambda template: best_by_template.get(
            window_signature(template), ((1, 0, 0, 99), template))[0])
    pool, chosen = [], set()

    def take(template):
        key = window_signature(template)
        if key not in chosen:
            chosen.add(key)
            pool.append(template)

    rounds = max((len(group) for group in groups.values()), default=0)
    for round_index in range(rounds):
        for group in groups.values():
            if round_index < len(group):
                take(group[round_index])
                if len(pool) >= pool_size:
                    return pool
    ranked = sorted(templates, key=lambda template: best_by_template.get(
        window_signature(template), ((1, 0, 0, 99), template))[0])
    for template in ranked:
        take(template)
        if len(pool) >= pool_size:
            break
    return pool


def _fragment_splits(capture, brief, selectors, intervals, templates_by_sig, by_tick):
    """把一个精确选择器的维护覆盖在某个缺口处拆成两个窗口。

    这正是“拆开一个窗口”的候选族：缺口让组时钟可能提前开组，从而改变保护告警首达。
    仅对录制内命中身份全部属于维护范围的精确选择器生成，避免为明显越权的宽条件造拆分。
    """
    splits = []
    endpoint_set = sorted({point for interval in intervals for point in interval})
    maint_ids = set(brief['maint_ids'])
    for cond in selectors:
        sig = condition_signature(cond)
        selector_templates = [template for key, template in templates_by_sig.items()
                              if condition_signature(template['match']) == sig]
        if not selector_templates or any(template['scope_out'] for template in selector_templates):
            continue
        active_ticks = set()
        for tick, active in by_tick.items():
            if any(aid in maint_ids and matches(cond, tags) for aid, tags in active.items()):
                active_ticks.add(tick)
        if not active_ticks:
            continue
        cover_start, cover_end = min(active_ticks), max(active_ticks) + 1
        for gap_left in endpoint_set:
            for gap_right in endpoint_set:
                if not (cover_start < gap_left < gap_right < cover_end):
                    continue
                left = {'match': cond, 'start': cover_start, 'end': gap_left}
                right = {'match': cond, 'start': gap_right, 'end': cover_end}
                if left['end'] <= left['start'] or right['end'] <= right['start']:
                    continue
                splits.append([left, right])
    return splits


def plan(capture, policy, raw_brief):
    brief = parse_brief(raw_brief, capture, policy)
    by_tick = active_by_tick(capture)

    base_report = run(capture, policy)
    base_index = occurrence_index(base_report)
    base_first = {}
    for notice in base_report['notifications']:
        for alert in notice['members']:
            base_first.setdefault((alert, notice['receiver']), notice['tick'])

    selectors, selector_truncated = build_selectors(brief)
    intervals, granularity = build_intervals(brief, capture, policy)
    templates = build_templates(selectors, intervals, by_tick, set(brief['maint_ids']))
    templates_by_sig = {window_signature(template): template for template in templates}

    max_windows = brief['max_windows']
    budget = brief['search']['max_combos']
    window_count = len(templates)
    grammar_combos = sum(_comb_count(window_count, k) for k in range(1, max_windows + 1))

    cache = {}
    examined = 0
    stopped = 'exhausted'

    def evaluate(specs):
        nonlocal examined, stopped
        signature = tuple(sorted(window_signature(spec) for spec in specs))
        if signature in cache:
            return cache[signature]
        if examined >= budget:
            stopped = 'budget'
            raise _BudgetStop()
        examined += 1
        annotated = []
        for spec in specs:
            template = templates_by_sig.get(window_signature(spec))
            annotated.append({
                **spec,
                '_scope_in': template['scope_in'] if template else spec.get('_scope_in', ()),
                '_scope_out': template['scope_out'] if template else spec.get('_scope_out', ()),
            })
        bundle = evaluate_draft(capture, policy, base_index, base_first, brief, annotated)
        cache[signature] = bundle
        return bundle

    exhaustive = grammar_combos <= budget and grammar_combos <= 20000
    strategy = 'exhaustive' if exhaustive else 'bounded-pool'
    fragment_count = 0

    try:
        if exhaustive:
            for size in range(1, max_windows + 1):
                for combo in combinations(templates, size):
                    evaluate(list(combo))
        else:
            single_bundles = []
            for template in templates:
                bundle = evaluate([template])
                single_bundles.append((template, bundle))
            pool = select_pool(templates, single_bundles, brief['search']['pool_size'])

            # 拆窗候选族（两窗），直接对应维护窗口拆分的时序副作用。
            if max_windows >= 2:
                splits = _fragment_splits(capture, brief, selectors, intervals,
                                          templates_by_sig, by_tick)
                fragment_count = len(splits)
                for split in splits:
                    evaluate(split)

            for size in range(2, max_windows + 1):
                for combo in combinations(pool, size):
                    evaluate(list(combo))
    except _BudgetStop:
        pass

    complete = exhaustive and stopped == 'exhausted'
    bundles = list(cache.values())
    feasible = [bundle for bundle in bundles if bundle['ok']]
    infeasible = [bundle for bundle in bundles if not bundle['ok']]

    # 按结果签名去重：同一批首达与成员增减只保留取舍序最好的窗口写法。
    def dedupe(items, rank):
        best = {}
        for bundle in items:
            signature = outcome_signature(bundle)
            current = best.get(signature)
            if current is None or rank(bundle) < rank(current):
                best[signature] = bundle
        return sorted(best.values(), key=rank)

    ranked_feasible = dedupe(feasible, feasible_rank)
    ranked_infeasible = dedupe(infeasible, infeasible_rank)
    chosen = ranked_feasible[:brief['search']['max_plans']]
    counterexamples = select_counterexamples(ranked_infeasible, cap=4)

    receiver_names = {row['id']: row['name'] for row in policy['receivers']}
    candidates = [_candidate_view(index, bundle, capture, brief, base_first, by_tick, receiver_names)
                  for index, bundle in enumerate(chosen)]
    counter_view = [_counterexample_view(index, bundle, receiver_names)
                    for index, bundle in enumerate(counterexamples)]

    # 最激进的单窗写法：压掉维护成员通知最多的单窗口；同压噪量下优先条件不外溢的
    # 精准写法（本例为 change 全段覆盖，正是“压得最干净却丢掉开组锚点”的反例），
    # 单独带根证据返回，避免被“最接近超时”的反例挤出名单。
    single_bundles = [bundle for bundle in bundles if bundle['metrics']['windows'] == 1]
    aggressive = None
    if single_bundles:
        aggressive_bundle = min(
            single_bundles,
            key=lambda bundle: (
                -bundle['metrics']['maint_reduced'],
                bundle['metrics']['scope_out_count'],
                bundle['signature'],
            ))
        aggressive = _counterexample_view(
            0, aggressive_bundle, receiver_names, with_evidence=True,
            capture=capture, brief=brief, by_tick=by_tick)
        aggressive['kind'] = 'aggressive-single'
        aggressive['id'] = 'aggressive-single'
        aggressive['title'] = '激进单窗 · 维护段全覆盖（压噪最大但未过保护）'

    if candidates:
        status = 'deliverable'
    elif complete:
        status = 'infeasible'
    else:
        status = 'indeterminate'

    nearest = None
    if not candidates and ranked_infeasible:
        nearest = _counterexample_view(0, ranked_infeasible[0], receiver_names, with_evidence=True,
                                      capture=capture, brief=brief, by_tick=by_tick)

    echo_brief = deepcopy(brief)
    echo_brief.pop('cycles', None)
    echo_brief.pop('maint_ids', None)
    echo_brief.pop('duration', None)
    for obj in echo_brief['maintenance']['objects']:
        obj.pop('matched', None)

    return {
        'status': status,
        'brief': echo_brief,
        'maint_ids': brief['maint_ids'],
        'receivers': policy['receivers'],
        'baseline': {
            'notifications': len(base_report['notifications']),
            'members': len(base_index),
            'maint_members': sum(1 for key in base_index if key[2] in set(brief['maint_ids'])),
            'protection': [
                {**row, 'first': base_first.get((row['alert'], row['receiver'])),
                 'ok': base_first.get((row['alert'], row['receiver'])) is not None
                       and base_first[(row['alert'], row['receiver'])] <= row['deadline']}
                for row in brief['protection']
            ],
        },
        'candidates': candidates,
        'counterexamples': counter_view,
        'aggressive': aggressive,
        'nearest': nearest,
        'search': {
            'strategy': strategy,
            'complete': complete,
            'stopped': stopped,
            'budget': budget,
            'examined': examined,
            'catalog_selectors': len(selectors),
            'catalog_intervals': len(intervals),
            'interval_granularity': granularity,
            'selector_atoms_truncated': selector_truncated,
            'grammar_windows': window_count,
            'grammar_combos': grammar_combos,
            'pool_size': brief['search']['pool_size'] if not exhaustive else None,
            'fragment_splits': fragment_count,
            'unique_drafts': len(cache),
        },
        'policy_digest': digest(policy),
    }


def _diff_view(bundle):
    removed = bundle['removed']
    added = bundle['added']
    return {
        'removed': removed[:MAX_DIFF_RECORDS],
        'added': added[:MAX_DIFF_RECORDS],
        'removed_truncated': len(removed) > MAX_DIFF_RECORDS,
        'added_truncated': len(added) > MAX_DIFF_RECORDS,
    }


def _first_effects(bundle, base_first):
    after = bundle['first']
    keys = sorted(set(base_first) | set(after))
    return [
        {'alert': alert, 'receiver': receiver,
         'before': base_first.get((alert, receiver)), 'after': after.get((alert, receiver))}
        for alert, receiver in keys
        if base_first.get((alert, receiver)) != after.get((alert, receiver))
    ]


def _windows_view(bundle, prefix='planned'):
    return [
        {'id': f'{prefix}-{index + 1}', 'start': spec['start'], 'end': spec['end'],
         'match': spec['match'], 'reason': spec.get('reason') or '维护静默草案'}
        for index, spec in enumerate(bundle['specs'])
    ]


def _candidate_view(index, bundle, capture, brief, base_first, by_tick, receiver_names):
    view = {
        'id': f'plan-{index + 1}',
        'rank': index + 1,
        'title': f'方案{STEMS[index] if index < len(STEMS) else index + 1} · {bundle["metrics"]["windows"]} 个静默窗口',
        'windows': _windows_view(bundle),
        'draft_policy': bundle['draft_policy'],
        'metrics': bundle['metrics'],
        'protection': bundle['protection'],
        'first_effects': _first_effects(bundle, base_first),
        'diff': _diff_view(bundle),
        'evidence': protection_evidence(capture, brief, bundle, by_tick),
        'receiver_names': receiver_names,
    }
    return view


def _counterexample_view(index, bundle, receiver_names, with_evidence=False,
                         capture=None, brief=None, by_tick=None):
    view = {
        'id': f'counter-{index + 1}',
        'title': f'反例{index + 1} · {bundle["metrics"]["windows"]} 窗（未兑现保护时限）',
        'windows': _windows_view(bundle, prefix='counter'),
        'draft_policy': bundle['draft_policy'],
        'metrics': bundle['metrics'],
        'protection': bundle['protection'],
        'diff': _diff_view(bundle),
        'receiver_names': receiver_names,
    }
    if with_evidence and capture is not None:
        view['evidence'] = protection_evidence(capture, brief, bundle, by_tick)
    return view


# ---------------------------------------------------------------- 登记

def validate_registration_windows(brief, raw_windows, duration):
    windows = array(raw_windows, '草案窗口', 1, brief['max_windows'])
    result, signatures = [], set()
    for index, row in enumerate(windows):
        fields(row, f'草案窗口[{index}]', ('start', 'end', 'match'), ('id', 'reason'))
        start = integer(row['start'], f'草案窗口[{index}] 开始', 0, duration)
        end = integer(row['end'], f'草案窗口[{index}] 结束', start + 1, duration)
        cond = _conditions(row['match'], f'草案窗口[{index}]', 1)
        unauthorized = sorted({item['key'] for item in cond} - set(brief['allowed_keys']))
        if unauthorized:
            raise InputError(f'草案窗口使用了值班员未授权的标签键：{"、".join(unauthorized)}')
        contained = any(scope['start'] <= start and end <= scope['end']
                        for scope in brief['maintenance']['ranges'])
        if not contained:
            raise InputError(f'草案窗口 [{start},{end}) 不在获准的维护时间范围内')
        signature = (start, end, condition_signature(cond))
        if signature in signatures:
            raise InputError('草案中存在重复的静默窗口')
        signatures.add(signature)
        window = {'start': start, 'end': end, 'match': cond}
        if 'reason' in row:
            window['reason'] = text(row['reason'], f'草案窗口[{index}] 原因', 1, 120)
        result.append(window)
    return result


def register_draft(vault, capture, policy, raw_brief, raw_windows, note=None):
    brief = parse_brief(raw_brief, capture, policy)
    windows = validate_registration_windows(brief, raw_windows, capture['duration'])
    existing_ids = {window['id'] for window in policy['mutes']}
    new_mutes = []
    for index, window in enumerate(windows):
        mute_id = f'draft-window-{index + 1}'
        if mute_id in existing_ids:
            raise InputError(f'静默窗口标识 {mute_id} 与现行策略冲突')
        new_mutes.append({
            'id': mute_id,
            'start': window['start'], 'end': window['end'],
            'match': window['match'],
            'reason': window.get('reason') or f'{brief["name"]} 登记草案',
        })
    draft_policy = deepcopy(policy)
    draft_policy['mutes'] = deepcopy(policy['mutes']) + new_mutes
    policy_id = vault.save('policy', draft_policy)

    record = {
        'kind': PLAN_KIND,
        'name': f'{brief["name"]} · 登记草案（{len(new_mutes)} 窗）',
        'note': text(note, '登记备注', 0, 200) if isinstance(note, str) and note else '',
        'brief': {key: value for key, value in brief.items() if key not in ('cycles', 'maint_ids')},
        'windows': new_mutes,
        'draft_policy': draft_policy,
        'capture_id': digest(capture),
        'policy_base_id': digest(policy),
        'policy_id': policy_id,
    }
    draft_id = vault.save('draft', record)
    return {'id': draft_id, 'policy_id': policy_id, 'draft': record}
