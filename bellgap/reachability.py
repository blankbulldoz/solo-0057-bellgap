"""上线评审用的告警策略可达性分析。

路由可达性回答：是否存在一组标签让告警真正首匹配到该路由。判定时考虑所有
优先级更靠前的规则：只有当满足本路由的整个标签子空间被靠前规则的子句联合
覆盖时，才出具不可达证据；否则给出可直接送入瞬时检查的见证。

抑制可达性回答：是否能构造两个不同身份、可同时活跃、关联标签同值的根与目标。
分析在联合标签域上进行，见证会用生产裁决代码复算目标的抑制证据与双方路由。

搜索按标签键分域、带回溯与记忆化，节点数受预算约束。预算耗尽时只声明
``unknown``（当前分析尚未完成），与已证明的 ``unreachable`` 严格区分。
"""

from collections import Counter, defaultdict

from . import ENGINE_VERSION
from .matcher import matches
from .mutes import active_windows, matching_mutes
from .rehearsal import inspect
from .schema import InputError, integer

ABSENT = ('absent',)
OTHER = ('other',)


def value(text):
    return ('value', text)


DEFAULT_BUDGET = 50000
MIN_BUDGET, MAX_BUDGET = 100, 2_000_000
EVIDENCE_LEAF_LIMIT = 48
PROBE_KEY = 'reachability_probe'

SCHEMA_LIMITS = {
    'routes': 24, 'inhibitions': 16, 'label_keys': 24,
    'conditions_per_match': 12, 'equal_keys': 8,
}


def describe_value(symbol):
    if symbol == ABSENT:
        return '缺失'
    if symbol == OTHER:
        return '其他存在值'
    text = symbol[1]
    return '空字符串' if text == '' else f'值「{text}」'


def group_by_key(conditions):
    grouped = defaultdict(list)
    for cond in conditions:
        grouped[cond['key']].append(cond)
    return grouped


def collect_constants(*groups):
    constants = defaultdict(set)
    for conditions in groups:
        for cond in conditions:
            if cond['op'] in ('eq', 'neq'):
                constants[cond['key']].add(cond['value'])
    return constants


def initial_domain(key, constants):
    return {ABSENT, OTHER, *(value(text) for text in sorted(constants.get(key, ())))}


def restrict(domain, cond):
    op = cond['op']
    if op == 'eq':
        kept = {value(cond['value'])}
    elif op == 'neq':
        kept = domain - {ABSENT, value(cond['value'])}
    elif op == 'present':
        kept = domain - {ABSENT}
    else:
        kept = domain & {ABSENT}
    return domain & kept


def conflict_reason(incoming, blockers):
    ops = {block['op'] for block in blockers} | {incoming['op']}
    if 'absent' in ops and ({'eq', 'neq', 'present'} & ops):
        return '同一标签键被同时要求缺失与存在'
    if incoming['op'] == 'eq' and any(
        block['op'] == 'eq' and block['value'] != incoming['value'] for block in blockers
    ):
        return '同一标签键被要求等于两个不同常量'
    if 'eq' in ops and 'neq' in ops:
        return '等值条件与不等值条件落在同一常量上'
    return '同一标签键上的条件合取后没有可选值'


def build_domain(key, conditions, constants):
    """依次施加同键条件，返回（域，冲突证据）。域为空即该键自相矛盾。"""
    domain = initial_domain(key, constants)
    applied = []
    for cond in conditions:
        narrowed = restrict(domain, cond)
        if not narrowed:
            conflict = {
                'key': key,
                'conditions': [*applied, cond],
                'reason': conflict_reason(cond, applied),
            }
            return domain, conflict
        domain, applied = narrowed, [*applied, cond]
    return domain, None


def ordered_symbols(domain):
    return sorted(domain, key=lambda symbol: (
        symbol == OTHER, symbol[0] != 'absent',
        symbol[1] if symbol[0] == 'value' else '', symbol[0]))


def is_entailed(cond, assignment, index):
    position = index.get(cond['key'])
    if position is None or position >= len(assignment):
        return False
    symbol = assignment[position]
    op = cond['op']
    if op == 'eq':
        return symbol == value(cond['value'])
    if op == 'neq':
        return symbol != ABSENT and symbol != value(cond['value'])
    if op == 'present':
        return symbol != ABSENT
    return symbol == ABSENT


def concrete_tags(assignment, keys, constants, extra_present=None):
    used = set()
    for values in constants.values():
        used.update(values)
    tags = {}
    for key, symbol in zip(keys, assignment):
        if symbol == ABSENT:
            continue
        if symbol == OTHER:
            fresh = '__other__'
            stamp = 0
            while fresh in used:
                stamp += 1
                fresh = f'__other_{stamp}__'
            used.add(fresh)
            tags[key] = fresh
        else:
            tags[key] = symbol[1]
    for key, text_value in (extra_present or {}).items():
        tags.setdefault(key, text_value)
    if not tags:
        tags[PROBE_KEY] = 'witness'
    return tags


def dimension_rows(keys, domains, sides=None):
    rows = []
    for position, (key, domain) in enumerate(zip(keys, domains)):
        row = {'key': key, 'domain_size': len(domain),
               'domain': [describe_value(symbol) for symbol in ordered_symbols(domain)]}
        if sides is not None:
            row['side'] = sides[position]
        rows.append(row)
    return rows


def nominal_space(domains):
    total = 1
    for domain in domains:
        total *= len(domain)
    return total


class Budget:
    def __init__(self, limit):
        self.limit = limit
        self.nodes = 0

    def tick(self):
        self.nodes += 1
        return self.nodes <= self.limit


def witness_capture(name, alerts):
    return {
        'name': name, 'duration': 1,
        'initial': [{'id': alert_id, 'labels': tags} for alert_id, tags in alerts],
        'events': [],
    }


def route_witness(policy, route, tags):
    probe = f"{route['id']}-probe"
    capture = witness_capture(f"路由可达见证 · {route['id']}", [(probe, tags)])
    decision = inspect(capture, policy, 0)['decisions'][0]
    if decision['id'] != probe or decision['route'] != route['id']:
        raise InputError(f"路由 {route['id']} 的见证复算未命中本路由")
    return {
        'tick': 0, 'probe': probe, 'capture': capture,
        'verification': {'route': decision['route'], 'receiver': decision['receiver'],
                         'mutes': decision['mutes'], 'visible': decision['visible']},
    }


def collect_cover_evidence(clauses, keys, domains, index, constants):
    """对已证明全覆盖的空间做一次独立、有界的叶节点抽样，每个覆盖规则都尽量留证。"""
    wanted = [route_id for route_id, _ in clauses]
    collected, remaining = [], set(wanted)

    def walk(assignment):
        if len(collected) >= EVIDENCE_LEAF_LIMIT or not remaining:
            return
        entailed = next(
            (route_id for route_id, clause in clauses
             if all(is_entailed(cond, assignment, index) for cond in clause)), None)
        if entailed is not None:
            if entailed in remaining:
                remaining.discard(entailed)
                tags = concrete_tags(assignment, keys, constants)
                collected.append({
                    'cell': {key: describe_value(symbol) for key, symbol in zip(keys, assignment)},
                    'tags': tags, 'first_match': entailed,
                })
            return
        if len(assignment) == len(keys):
            return
        for symbol in ordered_symbols(domains[len(assignment)]):
            walk([*assignment, symbol])
            if len(collected) >= EVIDENCE_LEAF_LIMIT or not remaining:
                return

    walk([])
    return collected


def analyze_route(policy, route, earlier, budget_limit):
    own = group_by_key(route['match'])
    clauses = [(row['id'], row['match']) for row in earlier]
    constants = collect_constants(route['match'], *(row['match'] for row in earlier))
    # 联合标签空间包含靠前规则提到的全部键：本路由未约束的键仍取完整域，
    # 否则会漏掉靠前规则在这些键上完成的覆盖。
    keys = sorted(set(own) | {cond['key'] for _, clause in clauses for cond in clause})
    domains, conflicts = [], []
    for key in keys:
        if key in own:
            domain, conflict = build_domain(key, own[key], constants)
        else:
            domain, conflict = initial_domain(key, constants), None
        domains.append(domain)
        if conflict:
            conflicts.append(conflict)

    identity = {'id': route['id'], 'priority': route['priority'], 'receiver': route['receiver']}
    analysis = {'nodes': len(keys), 'dimensions': dimension_rows(keys, domains),
                'nominal_space': nominal_space(domains)}
    if conflicts:
        return {**identity, 'status': 'unreachable', 'analysis': analysis,
                'basis': {'kind': 'contradiction', 'conflicts': conflicts}, 'witness': None}

    budget = Budget(budget_limit)
    index = {key: position for position, key in enumerate(keys)}
    memo = {}
    exhausted = False

    def dfs(assignment):
        nonlocal exhausted
        if not budget.tick():
            exhausted = True
            return 'unknown', None
        entailed_ids = [
            route_id for route_id, clause in clauses
            if all(is_entailed(cond, assignment, index) for cond in clause)
        ]
        if entailed_ids:
            return 'covered', Counter({entailed_ids[0]: 1})
        if len(assignment) == len(keys):
            return 'open', list(assignment)
        state = tuple(assignment)
        if state in memo:
            return 'covered', memo[state]
        merged = Counter()
        for symbol in ordered_symbols(domains[len(assignment)]):
            standing, payload = dfs([*assignment, symbol])
            if standing == 'unknown':
                return 'unknown', None
            if standing == 'open':
                return 'open', payload
            merged.update(payload)
        memo[state] = merged
        return 'covered', merged

    if not keys:
        standing, payload = 'open', []
    else:
        standing, payload = dfs([])
    analysis['nodes'] = budget.nodes

    if exhausted:
        return {**identity, 'status': 'unknown', 'analysis': analysis,
                'basis': {'kind': 'budget', 'node_budget': budget.limit,
                          'explored_nodes': budget.nodes,
                          'note': '节点预算耗尽，尚未证明可达或不可达；提高预算后可继续分析。'},
                'witness': None}

    if standing == 'open':
        tags = concrete_tags(payload, keys, constants)
        return {**identity, 'status': 'reachable', 'analysis': analysis,
                'basis': {'kind': 'witness'},
                'witness': route_witness(policy, route, tags)}

    evidence = collect_cover_evidence(clauses, keys, domains, index, constants)
    return {
        **identity, 'status': 'unreachable', 'analysis': analysis,
        'basis': {
            'kind': 'covered',
            'covering_rules': sorted(payload),
            'leaf_total': nominal_space(domains),
            'leaf_samples_shown': len(evidence),
            'cover_hits': dict(sorted(payload.items())),
            'evidence': evidence,
        },
        'witness': None,
    }


def analyze_inhibition(policy, rule, budget_limit):
    equal = set(rule['equal'])
    root_groups, target_groups = group_by_key(rule['root']), group_by_key(rule['target'])
    constants = collect_constants(rule['root'], rule['target'])
    variables, conflicts = [], []

    def add_variable(kind, key, conditions):
        domain = initial_domain(key, constants)
        if kind == 'shared':
            domain = restrict(domain, {'key': key, 'op': 'present'})
        applied = []
        for cond in conditions:
            narrowed = restrict(domain, cond)
            if not narrowed:
                conflicts.append({
                    'key': key, 'side': kind,
                    'conditions': [{'side': kind, **item} for item in [*applied, cond]],
                    'reason': conflict_reason(cond, applied),
                })
                domain = narrowed
                break
            domain, applied = narrowed, [*applied, cond]
        variables.append({'kind': kind, 'key': key, 'domain': domain})

    for key in sorted(equal):
        add_variable('shared', key, [*root_groups.get(key, []), *target_groups.get(key, [])])
    for key in sorted(set(root_groups) - equal):
        add_variable('root', key, root_groups[key])
    for key in sorted(set(target_groups) - equal):
        add_variable('target', key, target_groups[key])

    keys = [item['key'] for item in variables]
    sides = [item['kind'] for item in variables]
    domains = [item['domain'] for item in variables]
    analysis = {'nodes': len(variables),
                'dimensions': dimension_rows(keys, domains, sides),
                'nominal_space': nominal_space(domains)}
    if conflicts:
        return {'id': rule['id'], 'status': 'unreachable', 'analysis': analysis,
                'basis': {'kind': 'contradiction', 'conflicts': conflicts}, 'witness': None}

    budget = Budget(budget_limit)
    solution, exhausted = None, False

    def dfs(assignment):
        nonlocal solution, exhausted
        if not budget.tick():
            exhausted = True
            return False
        if len(assignment) == len(variables):
            solution = list(assignment)
            return True
        for symbol in ordered_symbols(domains[len(assignment)]):
            if dfs([*assignment, symbol]):
                return True
        return False

    dfs([])
    analysis['nodes'] = budget.nodes
    if exhausted:
        return {'id': rule['id'], 'status': 'unknown', 'analysis': analysis,
                'basis': {'kind': 'budget', 'node_budget': budget.limit,
                          'explored_nodes': budget.nodes,
                          'note': '节点预算耗尽，尚未证明可达或不可达；提高预算后可继续分析。'},
                'witness': None}

    shared_tags, root_only, target_only = {}, {}, {}
    for item, symbol in zip(variables, solution):
        if symbol == ABSENT:
            continue
        text_value = symbol[1] if symbol[0] == 'value' else f"other-{item['key']}"
        if item['kind'] == 'shared':
            shared_tags[item['key']] = text_value
        elif item['kind'] == 'root':
            root_only[item['key']] = text_value
        else:
            target_only[item['key']] = text_value
    root_tags = {**shared_tags, **root_only}
    target_tags = {**shared_tags, **target_only}
    if not root_tags:
        root_tags[PROBE_KEY] = 'root'
    if not target_tags:
        target_tags[PROBE_KEY] = 'target'
    if not matches(rule['root'], root_tags) or not matches(rule['target'], target_tags):
        raise InputError(f"抑制规则 {rule['id']} 的见证未通过匹配式复算")
    return {'id': rule['id'], 'status': 'reachable', 'analysis': analysis,
            'basis': {'kind': 'witness'},
            'witness': inhibition_witness(policy, rule, root_tags, target_tags)}


def inhibition_witness(policy, rule, root_tags, target_tags):
    root_id, target_id = f"{rule['id']}-root", f"{rule['id']}-target"
    capture = witness_capture(
        f"抑制可达见证 · {rule['id']}", [(root_id, root_tags), (target_id, target_tags)])
    decisions = {row['id']: row for row in inspect(capture, policy, 0)['decisions']}
    root_row, target_row = decisions[root_id], decisions[target_id]
    expected = {'rule': rule['id'], 'root': root_id}
    if expected not in target_row['inhibitors']:
        raise InputError(f"抑制规则 {rule['id']} 的见证未复算出目标抑制证据")
    root_mutes = matching_mutes(active_windows(policy['mutes'], 0), root_tags)
    return {
        'tick': 0, 'root': root_id, 'target': target_id,
        'equal': {key: root_tags[key] for key in rule['equal']}, 'capture': capture,
        'verification': {
            'target': {'route': target_row['route'], 'receiver': target_row['receiver'],
                       'inhibitors': target_row['inhibitors'], 'visible': target_row['visible']},
            'root': {'route': root_row['route'], 'receiver': root_row['receiver'],
                     'mutes': root_mutes, 'visible': root_row['visible']},
        },
    }


def reachability_report(policy, scope='all', budget=None):
    if scope not in ('all', 'routes', 'inhibitions'):
        raise InputError('可达性范围应为 all、routes 或 inhibitions')
    limit = integer(budget, '分析节点预算', MIN_BUDGET, MAX_BUDGET) if budget is not None else DEFAULT_BUDGET

    routes = []
    if scope in ('all', 'routes'):
        for position, route in enumerate(policy['routes']):
            routes.append(analyze_route(policy, route, policy['routes'][:position], limit))
    inhibitions = []
    if scope in ('all', 'inhibitions'):
        inhibitions = [analyze_inhibition(policy, rule, limit) for rule in policy['inhibitions']]

    def summary(rows):
        counts = Counter(row['status'] for row in rows)
        return {status: counts.get(status, 0) for status in ('reachable', 'unreachable', 'unknown')}

    from .codec import digest
    return {
        'engine': ENGINE_VERSION, 'policy': digest(policy), 'policy_name': policy['name'],
        'scope': scope, 'limits': {**SCHEMA_LIMITS, 'node_budget': limit},
        'summary': {'routes': summary(routes), 'inhibitions': summary(inhibitions)},
        'routes': routes, 'inhibitions': inhibitions,
    }
