#!/usr/bin/env python3
"""鸣隙通知组时钟回归套件 · 可复跑入口。

用法（在仓库根目录）：
    python3 -I regression/run_regression.py              # 全量回归
    python3 -I regression/run_regression.py --record     # 重写期望快照
    python3 -I regression/run_regression.py --case twin-a
    python3 -I regression/run_regression.py --mutation-selfcheck

套件的正确结果不依赖生产引擎自证：每个用例都由 regression/oracle.py 按
PROJECT_SPEC.md 的文字规则独立重放，再与 bellgap 生产引擎的报告逐批对照；
期望快照只是独立依据的固化副本，值班员可随时用 --record 重新生成并审阅。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO))

from bellgap.capture import parse_capture  # noqa: E402
from bellgap.codec import decode, digest, encode  # noqa: E402
from bellgap.policy import parse_policy  # noqa: E402
from bellgap.rehearsal import replay as production_replay  # noqa: E402

import oracle  # noqa: E402
from replay_diff import first_divergence  # noqa: E402
from mutants import MUTANTS  # noqa: E402

EXPECTED_DIR = ROOT / 'expected'


class Failure(Exception):
    pass


def load_json(relative):
    return decode((ROOT / relative).read_bytes())


def load_case(spec):
    capture = parse_capture(load_json(spec['capture']))
    policy = parse_policy(load_json(spec['policy']))
    return capture, policy


def semantic_report(case_spec):
    """生产报告去掉摘要字段，只留语义字段，与预言机报告同形。"""
    capture, policy = load_case(case_spec)
    report = production_replay(capture, policy)
    return {key: report[key] for key in ('duration', 'receivers', 'notifications', 'changes', 'groups')}


def expected_payload(case_spec):
    capture, policy = load_case(case_spec)
    report = oracle.simulate(capture, policy)
    return {
        'case': case_spec['name'],
        'title': case_spec['title'],
        'basis': '由 regression/oracle.py 按 PROJECT_SPEC.md 独立重放生成',
        'capture_digest': digest(capture),
        'policy_digest': digest(policy),
        'first_deliveries': [
            {'alert': alert, 'receiver': receiver, 'tick': tick}
            for (alert, receiver), tick in oracle.first_deliveries(report).items()
        ],
        'notification_count': len(report['notifications']),
        'report': report,
    }


# --------------------------------------------------------------------------- #
# 检查 1：生产引擎 vs 独立预言机（逐批，定位第一个分歧）
# --------------------------------------------------------------------------- #

def check_oracle_consistency(spec):
    capture, policy = load_case(spec)
    expected = oracle.simulate(capture, policy)
    actual = semantic_report(spec)
    divergence = first_divergence(actual, expected)
    if divergence:
        raise Failure(f'生产引擎与独立预言机不一致：{divergence}')


# --------------------------------------------------------------------------- #
# 检查 2：期望快照（固化的独立依据）
# --------------------------------------------------------------------------- #

def expected_path(name):
    return EXPECTED_DIR / f'{name}.json'


def check_expected_snapshot(spec, record):
    path = expected_path(spec['name'])
    payload = expected_payload(spec)
    if record:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        return '已重写'
    if not path.exists():
        raise Failure(f'缺少期望快照 {path.relative_to(REPO)}，先运行 --record 并人工审阅')
    stored = json.loads(path.read_text(encoding='utf-8'))
    if stored != payload:
        # 先区分是输入变了还是结果变了，给值班员更直接的定位
        if stored.get('capture_digest') != payload['capture_digest'] or stored.get('policy_digest') != payload['policy_digest']:
            raise Failure('夹具内容摘要变化，请审阅后重新 --record')
        divergence = first_divergence(payload['report'], stored['report'])
        raise Failure(f'期望快照与独立重放分歧：{divergence}')
    return '一致'


# --------------------------------------------------------------------------- #
# 检查 3：孪生对不变量
# --------------------------------------------------------------------------- #

def check_twin_pair(manifest, record_cases):
    names = manifest['twin_pair']
    specs = {spec['name']: spec for spec in manifest['cases']}
    reports, firsts, counts = {}, {}, {}
    for name in names:
        capture, policy = load_case(specs[name])
        report = oracle.simulate(capture, policy)
        reports[name] = report
        firsts[name] = oracle.first_deliveries(report)
        counts[name] = len(report['notifications'])
    if len(set(counts.values())) != 1:
        raise Failure(f'孪生对通知总数本应相同：{counts}')
    if firsts[names[0]] != firsts[names[1]]:
        raise Failure(f'孪生对首达汇总本应相同：{firsts}')
    signatures = {name: oracle.batch_signature(reports[name]) for name in names}
    if signatures[names[0]] == signatures[names[1]]:
        raise Failure('孪生对逐批语义本应不同，夹具失去区分力')
    # 指出第一个语义分歧落在第几批，证明总数与首达都抓不住它
    for index, (left, right) in enumerate(zip(signatures[names[0]], signatures[names[1]])):
        if left != right:
            return f'总数 {counts[names[0]]} 相同、首达 {firsts[names[0]]} 相同；第 {index} 批首先分歧（{left["kind"]} vs {right["kind"]}）'
    raise Failure('孪生对批次数量相同但未找到分歧批，夹具异常')


# --------------------------------------------------------------------------- #
# 检查 4：事件顺序无关（等价输入顺序不改变结论）
# --------------------------------------------------------------------------- #

def check_order_independence(spec):
    capture, policy = load_case(spec)
    baseline = oracle.simulate(capture, policy)

    shuffled = json.loads(json.dumps(capture))
    # 同分钟事件按 id 逆序；解析器会重新归并排序
    grouped = {}
    for event in shuffled['events']:
        grouped.setdefault(event['tick'], []).append(event)
    reordered = []
    for tick in sorted(grouped, reverse=True):
        reordered.extend(sorted(grouped[tick], key=lambda event: event['id'], reverse=True))
    shuffled['events'] = reordered
    reparsed = parse_capture(shuffled)
    if reparsed != capture:
        raise Failure('重排事件后规范化结果不同，夹具本身不满足顺序等价前提')
    rerun = oracle.simulate(reparsed, policy)
    divergence = first_divergence(rerun, baseline)
    if divergence:
        raise Failure(f'事件输入顺序改变了结论：{divergence}')

    # 生产引擎对同一规范化录制也必须给出相同结果
    prod_run = production_replay(reparsed, policy)
    prod_semantic = {key: prod_run[key] for key in ('duration', 'receivers', 'notifications', 'changes', 'groups')}
    divergence = first_divergence(prod_semantic, baseline)
    if divergence:
        raise Failure(f'生产引擎对重排输入给出不同结论：{divergence}')


# --------------------------------------------------------------------------- #
# 检查 5：不同 JSON 表示不得误判为回归
# --------------------------------------------------------------------------- #

def check_representation_variants(manifest):
    for item in manifest['representation_variants']:
        base = parse_capture(load_json(item['base_capture']))
        variant = parse_capture(load_json(item['variant']))
        if variant != base:
            raise Failure(f"{item['name']} 规范化后应与原件语义相同")
        policy = parse_policy(load_json(item['policy']))
        report_variant = oracle.simulate(variant, policy)
        report_base = oracle.simulate(base, policy)
        if first_divergence(report_variant, report_base):
            raise Failure(f"{item['name']} 仅 JSON 表示不同却产生语义分歧")
        # 摘要也必须一致：档案级证据不会因为排版变化而失效
        if digest(variant) != digest(base):
            raise Failure(f"{item['name']} 规范化摘要不同，档案复算会被误判")
        # 与对应期望快照对拍
        spec = next(spec for spec in manifest['cases'] if spec['name'] == item['expect_case'])
        stored = json.loads(expected_path(spec['name']).read_text(encoding='utf-8'))
        if first_divergence(report_variant, stored['report']):
            raise Failure(f"{item['name']} 与期望快照分歧")


# --------------------------------------------------------------------------- #
# 检查 6：夹具级语义不变量（直接断言规格条款）
# --------------------------------------------------------------------------- #

def check_fixture_invariants(spec):
    messages = []
    for invariant in spec.get('invariants', []):
        capture, policy = load_case(spec)
        report = oracle.simulate(capture, policy)
        runner = INVARIANTS[invariant]
        messages.append(runner(capture, policy, report))
    return messages


def _invariant_missing_vs_empty(capture, policy, report):
    # 缺失标签 zone=None 与空串 zone='' 必须是两个不同的组，各自独立首发
    initial_groups = {
        tuple(sorted(notice['group']['tags'].items()))
        for notice in report['notifications'] if notice['kind'] == 'initial'
    }
    missing = (('zone', None),)
    empty = (('zone', ''),)
    if missing not in initial_groups or empty not in initial_groups:
        raise Failure('缺失标签与空字符串未被分成独立通知组')
    return '缺失标签与空串各自成组、独立首发'


def _invariant_mute_half_open(capture, policy, report):
    # 静默窗 [7,10)：t=7 恰好是等待到期点，此时被静默不得首发；t=10 恢复后重算锚点
    z3 = [n for n in report['notifications'] if n['group']['tags'].get('zone') == 'z3']
    if not z3:
        raise Failure('z3 组在静默结束后应产生首发通知')
    first_tick = z3[0]['tick']
    if first_tick != 18:
        raise Failure(f'z3 首发应在静默半开区间结束并重新等待后的 t=18，实得 t={first_tick}')
    if any(n['tick'] in (7, 8, 9) for n in z3):
        raise Failure('静默窗 [7,10) 内不应出现 z3 通知（半开区间边界被破坏）')
    return '静默 [7,10) 半开生效，t=7 到期点被压制，恢复后重新等待'


def _invariant_same_id_retrigger(capture, policy, report):
    # g6：t13 触发 → t16 恢复 → t17 带新标签再触发。
    # 恢复与重触发首先是裁决事实（changes 里必须各有一条独立证据），
    # 通知层则在下一批次以 relabelled 把同一身份的标签变化关联出来。
    lifecycle = [change for change in report['changes'] if change['id'] == 'g6']
    ticks = [(change['tick'], change['decision'] is not None) for change in lifecycle]
    if (13, True) not in ticks or (16, False) not in ticks or (17, True) not in ticks:
        raise Failure(f'g6 的触发/恢复/重触发裁决证据不完整：{ticks}')
    related = [n for n in report['notifications'] if 'g6' in n['members'] or 'g6' in n['departed'] or 'g6' in n['relabelled']]
    if not any('g6' in n['relabelled'] for n in related):
        raise Failure('同 ID 恢复后重报未在通知批次中以 relabelled 关联')
    return '同 ID 恢复再触发：裁决层先切断再续接，通知层以 relabelled 关联回同一身份'


def _invariant_interval_boundary(capture, policy, report):
    # 多个事件刻意放在时钟到期分钟（t7/t11/t15/t19），逐批核对边界分钟没有被推迟
    boundary_ticks = {7, 11, 15, 19}
    seen = {n['tick'] for n in report['notifications']}
    if not (boundary_ticks & seen):
        raise Failure('间隔边界分钟上的事件没有触发任何批次，边界语义未被覆盖')
    # t7 的 z2 组必须在同一批完成 g1 退出 + g5 加入（先应用后发送的直接证据）
    t7_z2 = [n for n in report['notifications'] if n['tick'] == 7 and n['group']['tags'].get('zone') == 'z2']
    if len(t7_z2) != 1 or t7_z2[0]['departed'] != ['g1'] or t7_z2[0]['members'] != ['g5']:
        raise Failure(f't=7 边界批未在同批完成退出与加入：{t7_z2}')
    return '到期分钟事件当分钟生效，退出与加入合入同一批'


def _invariant_mute_due_anchor(capture, policy, report):
    # 静默窗 [3,7) 同时压住 muted 组的首发到期点 t3 与下一个锚点 t7。
    muted = [n for n in report['notifications'] if n['group']['tags'].get('zone') == 'muted']
    clear = [n for n in report['notifications'] if n['group']['tags'].get('zone') == 'clear']
    if any(n['tick'] in (3, 4, 5, 6) for n in muted):
        raise Failure('静默窗 [3,7) 内 muted 组不应发送任何通知（半开区间被破坏）')
    if [n['tick'] for n in muted] != [10, 14]:
        raise Failure(f'muted 组应在 t=10 首发、t=14 恢复，实得 {[n["tick"] for n in muted]}')
    if muted[0]['kind'] != 'initial' or muted[1]['kind'] != 'resolved':
        raise Failure('静默结束后应保留原时钟锚点：首发仍是 initial，随后才是 resolved')
    # 对照组 clear 不受静默影响，t3 首发、t7 重复，证明差别只来自静默而非时钟整体漂移
    if [n['tick'] for n in clear] != [3, 7, 11, 15]:
        raise Failure(f'clear 对照组时间线异常：{[n["tick"] for n in clear]}')
    return '静默 [3,7) 压住到期点不发送，窗结束后锚点保留，半开边界 t=7 恢复发送'


INVARIANTS = {
    'missing-vs-empty-groups': _invariant_missing_vs_empty,
    'mute-half-open': _invariant_mute_half_open,
    'mute-due-point-anchor': _invariant_mute_due_anchor,
    'same-id-retrigger': _invariant_same_id_retrigger,
    'interval-boundary-events': _invariant_interval_boundary,
}


# --------------------------------------------------------------------------- #
# 检查 7：变异自检——套件必须能抓住真实风险偏差
# --------------------------------------------------------------------------- #

def mutation_selfcheck(manifest):
    target_names = ('boundary', 'mute-anchor', 'twin-a', 'twin-b')
    specs = {spec['name']: spec for spec in manifest['cases']}
    lines = []
    for mutant_id, description, runner in MUTANTS:
        caught_by = []
        for name in target_names:
            spec = specs[name]
            capture, policy = load_case(spec)
            mutated_report = runner(capture, policy)
            expected = oracle.simulate(capture, policy)
            if first_divergence(mutated_report, expected) is not None:
                caught_by.append(name)
        if not caught_by:
            raise Failure(f'变异 {mutant_id}（{description}）没有被任何夹具抓住，套件失效')
        lines.append(f'变异 {mutant_id}（{description}）被 {", ".join(caught_by)} 抓住')
    return lines


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

def main():
    parser = argparse.ArgumentParser(description='鸣隙通知组时钟回归套件')
    parser.add_argument('--record', action='store_true', help='按独立预言机重写 expected/ 快照')
    parser.add_argument('--case', metavar='NAME', help='只运行指定用例')
    parser.add_argument('--mutation-selfcheck', action='store_true', help='只运行变异自检')
    options = parser.parse_args()

    manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
    cases = manifest['cases']
    if options.case:
        cases = [spec for spec in cases if spec['name'] == options.case]
        if not cases:
            print(f'未知用例：{options.case}', file=sys.stderr)
            return 2

    failures = []
    passed = 0

    def run_step(label, fn):
        nonlocal passed
        try:
            detail = fn()
        except Failure as exc:
            failures.append(f'{label} ✗ {exc}')
            print(f'{label} ✗ {exc}', file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - 任何意外都要让值班员看到完整出处
            failures.append(f'{label} ✗ 意外错误：{type(exc).__name__}: {exc}')
            print(f'{label} ✗ 意外错误：{type(exc).__name__}: {exc}', file=sys.stderr)
        else:
            passed += 1
            suffix = f' — {detail}' if isinstance(detail, str) and detail else ''
            print(f'{label} ✓{suffix}')

    if options.mutation_selfcheck:
        for line in mutation_selfcheck(manifest):
            print(f'变异自检 ✓ {line}')
        return 0

    for spec in cases:
        name = spec['name']
        run_step(f'[{name}] 预言机对拍', lambda spec=spec: check_oracle_consistency(spec))
        run_step(f'[{name}] 期望快照', lambda spec=spec: check_expected_snapshot(spec, options.record))
        run_step(f'[{name}] 顺序无关', lambda spec=spec: check_order_independence(spec))
        if spec.get('invariants'):
            for message in check_fixture_invariants(spec):
                passed += 1
                print(f'[{name}] 不变量 ✓ {message}')

    if not options.case:
        run_step('[孪生对] 总数/首达相同而批次语义不同', lambda: check_twin_pair(manifest, cases))
        run_step('[表示等价] 变形 JSON 不判回归', lambda: check_representation_variants(manifest))
        for line in mutation_selfcheck(manifest):
            passed += 1
            print(f'变异自检 ✓ {line}')

    if options.record:
        print(f'\n已重写 {len(cases)} 份期望快照，请人工审阅 expected/ 后提交。')
    if failures:
        print(f'\n回归失败 {len(failures)} 项，通过 {passed} 项。第一个分歧已在上方标出。', file=sys.stderr)
        return 1
    print(f'\n全部通过：{passed} 项检查。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
