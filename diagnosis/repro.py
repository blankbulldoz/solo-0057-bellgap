"""可复跑的诊断对照：候选策略下 chiller-north / http-north 的首达缺口。

从仓库内 examples 读取录制与两版策略，只改动候选策略的“实际候选条件”
（路由优先级与收件人、分组键、首达等待、静默窗口与匹配、抑制关联键与目标），
逐告警、逐接收端输出通知结果，并在结束时断言文档引用的每个结论。

用法（在仓库根目录）:
    python3 diagnosis/repro.py            # 断言并打印摘要
    python3 diagnosis/repro.py --write    # 同时写出 diagnosis/results.json

任何一条断言失败即说明文档与可复跑结果不符。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bellgap                                    # noqa: E402
from bellgap.activity import active_at            # noqa: E402
from bellgap.codec import digest                  # noqa: E402
from bellgap.compare import compare, first_deliveries  # noqa: E402
from bellgap.decision import evaluate             # noqa: E402
from bellgap.explain import explain               # noqa: E402
from bellgap.materials import normalize            # noqa: E402
from bellgap.rehearsal import replay              # noqa: E402

EXAMPLES = ROOT / 'examples'
RESULTS = Path(__file__).resolve().parent / 'results.json'
RECEIVERS = ('cold', 'edge', 'primary', 'review')


def load(stem):
    return json.loads((EXAMPLES / f'{stem}.json').read_text(encoding='utf-8'))


def policy(document):
    return normalize('policy', copy.deepcopy(document))


def capture(stem):
    return normalize('capture', load(stem))


def receiver_counts(report):
    return {r: sum(1 for n in report['notifications'] if n['receiver'] == r) for r in RECEIVERS}


def notice_rows(report):
    return [
        {'tick': n['tick'], 'kind': n['kind'], 'receiver': n['receiver'],
         'route': n['group']['route'], 'tags': n['group']['tags'],
         'members': n['members'], 'departed': n['departed'],
         'relabelled': n['relabelled']}
        for n in report['notifications']
    ]


def first_map(report):
    return {f'{a}@{r}': t for (a, r), t in sorted(first_deliveries(report).items())}


def classify(capture_doc, policy_doc, alert, receiver, deadline=None):
    """把“这个接收端没有收到这条告警”拆成互不相同的机制。

    返回 (category, evidence)。category 取值:
      received                 收到了（evidence 为 tick）
      received-after-deadline  收到了但在给定时限之后
      not-routed-to-receiver   裁决从未把该告警路由到该接收端（改道）
      not-sent-never-visible   活跃期内对该接收端始终被静默/抑制
      not-sent-wait-cancelled  曾可见，但在首达等待到期前又被阻断，且之后未再可见到发送
      not-sent-life-shorter    可见总时长不足以等到首达等待（如短命告警）
      not-routed-while-visible 可见但所属路由/分组在该接收端从未形成发送批次
    """
    report = replay(capture_doc, policy_doc)
    hits = [n['tick'] for n in report['notifications']
            if n['receiver'] == receiver and alert in n['members']]
    if hits:
        tick = min(hits)
        if deadline is not None and tick > deadline:
            return 'received-after-deadline', tick
        return 'received', tick

    blocked = 0
    first_block = None
    visible_ticks = []
    ever_routed = False
    route_id = route_wait = None
    for tick in range(capture_doc['duration']):
        active = active_at(capture_doc, tick)
        if alert not in active:
            continue
        row = evaluate(policy_doc, active, tick)[alert]
        route_id = row['route']
        if row['receiver'] == receiver:
            ever_routed = True
            route_wait = next(r['wait'] for r in policy_doc['routes'] if r['id'] == row['route'])
            if row['visible']:
                visible_ticks.append(tick)
            else:
                blocked += 1
                if first_block is None:
                    first_block = {'tick': tick, 'mutes': row['mutes'],
                                   'inhibitors': row['inhibitors']}
    if not ever_routed:
        return 'not-routed-to-receiver', {'route': route_id, 'receiver': receiver}

    evidence = {
        'visible_ticks': visible_ticks,
        'blocked': blocked,
        'first_block': first_block,
        'route': route_id,
        'route_wait': route_wait,
    }
    if not visible_ticks:
        return 'not-sent-never-visible', evidence
    # 曾可见，但在首达等待到期之前又被静默/抑制打断，等待被取消；
    # 之后即使重新可见，也要按组时钟重新累计，录制内没有等到。
    due = visible_ticks[0] + (route_wait or 0)
    if first_block and first_block['tick'] <= due:
        return 'not-sent-wait-cancelled', evidence
    # 从可见起从未被打断，但活跃总时长不足以等到等待到期。
    if len(visible_ticks) < (route_wait or 0):
        return 'not-sent-life-shorter', evidence
    return 'not-routed-while-visible', evidence


# --------------------------------------------------------------------------
# 候选相对现行基线的三处实际条件
#   A = 新增 urgent-gateway 路由 (priority 7 -> primary, group_by cluster+zone, wait 3)
#   B = 新增 panel-noise 静默 [6,9)，匹配 north + panel
#   C = 抑制 co-located 关联键 [cluster, service] 放宽为 [cluster]
# --------------------------------------------------------------------------

def riverside_variant(withdraw):
    p = load('riverside-proposed')
    if 'A' in withdraw:
        p['routes'] = [r for r in p['routes'] if r['id'] != 'urgent-gateway']
    if 'B' in withdraw:
        p['mutes'] = [m for m in p['mutes'] if m['id'] != 'panel-noise']
    if 'C' in withdraw:
        for rule in p['inhibitions']:
            if rule['id'] == 'co-located':
                rule['equal'] = ['cluster', 'service']
    return p


def riverside_control(which):
    p = load('riverside-proposed')
    if which == 'root-console':          # 只撤一条与本症状无关的旧静默
        p['mutes'] = [m for m in p['mutes'] if m['id'] != 'root-console']
    elif which == 'maint-south':
        p['mutes'] = [m for m in p['mutes'] if m['id'] != 'maint-south']
    elif which == 'demote-urgent':
        for r in p['routes']:
            if r['id'] == 'urgent-gateway':
                r['priority'] = 11
    elif which == 'urgent-cluster-group':
        for r in p['routes']:
            if r['id'] == 'urgent-gateway':
                r['group_by'] = ['cluster']
                r['wait'] = 2
    elif which == 'urgent-wait-1':
        for r in p['routes']:
            if r['id'] == 'urgent-gateway':
                r['wait'] = 1
    elif which == 'urgent-wait-2':
        for r in p['routes']:
            if r['id'] == 'urgent-gateway':
                r['wait'] = 2
    else:
        raise KeyError(which)
    return p


def riverside_mitigation(which):
    p = load('riverside-proposed')
    if which == 'M1-narrow-inhibition-target':
        for rule in p['inhibitions']:
            if rule['id'] == 'co-located':
                rule['target'] = [
                    {'key': 'service', 'op': 'eq', 'value': 'gateway'},
                    {'key': 'signal', 'op': 'eq', 'value': 'symptom'},
                ]
    elif which == 'M2-narrow-panel-mute':
        for m in p['mutes']:
            if m['id'] == 'panel-noise':
                m['match'] = [
                    {'key': 'cluster', 'op': 'eq', 'value': 'north'},
                    {'key': 'service', 'op': 'eq', 'value': 'gateway'},
                    {'key': 'zone', 'op': 'eq', 'value': 'panel'},
                ]
    elif which == 'M3-cooling-wait-0':
        for r in p['routes']:
            if r['id'] == 'cooling':
                r['wait'] = 0
    elif which == 'M4-drop-panel-mute':
        p['mutes'] = [m for m in p['mutes'] if m['id'] != 'panel-noise']
    elif which == 'M5-narrow-mute-no-cluster':
        for m in p['mutes']:
            if m['id'] == 'panel-noise':
                m['match'] = [
                    {'key': 'zone', 'op': 'eq', 'value': 'panel'},
                    {'key': 'service', 'op': 'eq', 'value': 'gateway'},
                ]
    else:
        raise KeyError(which)
    return p


def overnight_mitigation(which):
    p = load('overnight-proposed')
    if which == 'M1-narrow-inhibition-target':
        for rule in p['inhibitions']:
            if rule['id'] == 'co-located':
                rule['target'] = [
                    {'key': 'service', 'op': 'eq', 'value': 'gateway'},
                    {'key': 'signal', 'op': 'eq', 'value': 'symptom'},
                ]
    elif which == 'M2-narrow-panel-mute':
        pass   # 凌晨候选没有 panel-noise，预期恒等
    elif which == 'M3-cooling-wait-0':
        for r in p['routes']:
            if r['id'] == 'cooling':
                r['wait'] = 0
    elif which == 'M4-drop-panel-mute':
        pass   # 同上，预期恒等
    else:
        raise KeyError(which)
    return p


def main():
    rcap = capture('riverside-capture')
    rbase = policy(load('riverside-baseline'))
    rcand = policy(load('riverside-proposed'))
    ocap = capture('overnight-capture')
    opol = policy(load('overnight-policy'))
    ocand = policy(load('overnight-proposed'))

    scenarios = {}
    reports = {}

    def record(name, cap, pol, cand):
        report = replay(cap, pol)
        scenarios[name] = {
            'sample': 'riverside' if cap is rcap else 'overnight',
            'policy_digest': digest(pol),
            'notifications': notice_rows(report),
            'first': first_map(report),
            'receiver_counts': receiver_counts(report),
            'effects_vs_candidate': compare(cap, cand, pol)['effects'],
            'identical_to_candidate': report['notifications'] == replay(cap, cand)['notifications'],
        }
        reports[name] = report

    record('riverside/baseline', rcap, rbase, rcand)
    record('riverside/candidate', rcap, rcand, rcand)
    for w in ('A', 'B', 'C', 'AB', 'AC', 'BC', 'ABC'):
        record(f'riverside/withdraw-{w}', rcap, policy(riverside_variant(w)), rcand)
    for c in ('root-console', 'maint-south', 'demote-urgent',
              'urgent-cluster-group', 'urgent-wait-1', 'urgent-wait-2'):
        record(f'riverside/control-{c}', rcap, policy(riverside_control(c)), rcand)
    for m in ('M1-narrow-inhibition-target', 'M2-narrow-panel-mute',
              'M3-cooling-wait-0', 'M4-drop-panel-mute', 'M5-narrow-mute-no-cluster'):
        record(f'riverside/{m}', rcap, policy(riverside_mitigation(m)), rcand)

    record('overnight/policy', ocap, opol, ocand)
    record('overnight/candidate', ocap, ocand, ocand)
    for m in ('M1-narrow-inhibition-target', 'M2-narrow-panel-mute',
              'M3-cooling-wait-0', 'M4-drop-panel-mute'):
        record(f'overnight/{m}', ocap, policy(overnight_mitigation(m)), ocand)

    # 逐告警证据
    evidence = {}
    for name, cap, pol, alerts in (
        ('riverside/candidate', rcap, rcand,
         ('chiller-north', 'chiller-aux', 'http-north', 'http-south', 'queue-north',
          'relay-north', 'debug-pulse')),
        ('riverside/baseline', rcap, rbase, ('chiller-north', 'http-north', 'debug-pulse')),
        ('overnight/candidate', ocap, ocand,
         ('control', 'battery', 'old-east', 'api-drop', 'api-latency', 'switch', 'db-east')),
        ('overnight/policy', ocap, opol, ('control', 'battery', 'old-east', 'api-drop', 'switch')),
    ):
        evidence[name] = {}
        for alert in alerts:
            detail = explain(cap, pol, alert)
            evidence[name][alert] = {
                'decisions': [
                    {'tick': r['tick'],
                     'decision': None if r['decision'] is None else {
                         'route': r['decision']['route'],
                         'receiver': r['decision']['receiver'],
                         'mutes': r['decision']['mutes'],
                         'inhibitors': r['decision']['inhibitors'],
                         'visible': r['decision']['visible'],
                     }}
                    for r in detail['decisions']
                ],
                'notifications': notice_rows({'notifications': detail['notifications']}),
                'groups': detail['groups'],
            }

    # 每个 (告警, 接收端) 的机制分类；时限取“第 6 分钟前”这一本案要求
    pairs = {
        'riverside/candidate': [
            ('chiller-north', 'cold'), ('chiller-north', 'primary'),
            ('http-north', 'edge'), ('http-north', 'primary'),
            ('http-south', 'primary'), ('http-south', 'edge'),
            ('queue-north', 'edge'), ('debug-pulse', 'review'),
        ],
        'riverside/baseline': [
            ('chiller-north', 'cold'), ('http-north', 'edge'), ('debug-pulse', 'review'),
        ],
        'overnight/candidate': [
            ('control', 'edge'), ('control', 'primary'), ('battery', 'cold'),
            ('battery', 'primary'), ('old-east', 'edge'), ('api-latency', 'edge'),
        ],
        'overnight/policy': [
            ('control', 'edge'), ('battery', 'cold'), ('old-east', 'edge'),
        ],
    }
    pair_outcomes = {}
    for name, rows in pairs.items():
        cap = ocap if name.startswith('overnight') else rcap
        pol = {'riverside/candidate': rcand, 'riverside/baseline': rbase,
               'overnight/candidate': ocand, 'overnight/policy': opol}[name]
        bucket = {}
        for alert, receiver in rows:
            # “第 6 分钟前”= 录制分钟 tick 0..5 内。其余接收端按现状记录。
            category, detail = classify(cap, pol, alert, receiver,
                                        deadline=5 if alert in ('chiller-north', 'http-north') else None)
            bucket[f'{alert}@{receiver}'] = {'category': category, 'detail': detail}
        pair_outcomes[name] = bucket

    result = {
        'engine': bellgap.ENGINE_VERSION,
        'inputs': {
            'riverside-capture': digest(rcap), 'riverside-baseline': digest(rbase),
            'riverside-proposed': digest(rcand), 'overnight-capture': digest(ocap),
            'overnight-policy': digest(opol), 'overnight-proposed': digest(ocand),
        },
        'scenarios': scenarios,
        'evidence_by_alert': evidence,
        'outcomes_by_pair': pair_outcomes,
    }

    first = lambda n, k: scenarios[n]['first'].get(k)

    # ---------- 症状与基数 ----------
    assert first('riverside/baseline', 'chiller-north@cold') == 3
    assert first('riverside/candidate', 'chiller-north@cold') is None
    assert first('riverside/candidate', 'chiller-aux@cold') == 6
    assert first('riverside/baseline', 'chiller-aux@cold') == 5
    assert first('riverside/baseline', 'http-north@edge') == 7
    assert first('riverside/candidate', 'http-north@edge') is None
    assert first('riverside/candidate', 'http-north@primary') == 16

    # ---------- 机制分类：不同“无通知”不是同一原因 ----------
    assert pair_outcomes['riverside/candidate']['chiller-north@cold']['category'] == \
        'not-sent-wait-cancelled'
    assert pair_outcomes['riverside/candidate']['http-north@edge']['category'] == \
        'not-routed-to-receiver'
    assert pair_outcomes['riverside/candidate']['http-north@primary']['category'] == \
        'received-after-deadline'
    assert pair_outcomes['riverside/candidate']['http-north@primary']['detail'] == 16
    # 同一 “debug-pulse 没有通知” 在两版策略里原因不同：
    # 基线是生命周期 1 分钟短于 other 路由的 3 分钟首达等待；
    # 候选里被 C 放宽的同域抑制直接压成始终不可见（跨 service 也被根压制）。
    assert pair_outcomes['riverside/baseline']['debug-pulse@review']['category'] == \
        'not-sent-life-shorter'
    assert pair_outcomes['riverside/candidate']['debug-pulse@review']['category'] == \
        'not-sent-never-visible'
    assert pair_outcomes['riverside/candidate']['debug-pulse@review']['detail']['first_block'] \
        ['inhibitors'][0]['root'] == 'relay-north'
    # chiller-north 在 primary 上根本没被路由过（同域抑制之外的第二个原因）
    assert pair_outcomes['riverside/candidate']['chiller-north@primary']['category'] == \
        'not-routed-to-receiver'

    # ---------- 只撤回一项 ----------
    # C 单独撤回：chiller-north 回到 3，且 chiller-aux 回到 5（与基线一致）
    assert first('riverside/withdraw-C', 'chiller-north@cold') == 3
    assert first('riverside/withdraw-C', 'chiller-aux@cold') == 5
    # B 单独撤回：chiller-north 仍是首达汇总后的 6（不是 3），因为它只解决静默
    assert first('riverside/withdraw-B', 'chiller-north@cold') == 6
    assert first('riverside/withdraw-B', 'chiller-aux@cold') == 6
    # A 单独撤回：chiller-north 仍无通知（静默+抑制键都还在）
    assert first('riverside/withdraw-A', 'chiller-north@cold') is None
    # A 单独撤回：http-north 改回 edge，但首达 9（B 的静默使等待在 6-8 被取消后重开）
    assert first('riverside/withdraw-A', 'http-north@edge') == 9
    assert first('riverside/withdraw-A', 'http-north@primary') is None
    # B 单独撤回：http-north 留在 primary 首达 8
    assert first('riverside/withdraw-B', 'http-north@primary') == 8

    # ---------- 联合撤回 ----------
    assert first('riverside/withdraw-AB', 'chiller-north@cold') == 6
    assert first('riverside/withdraw-AB', 'http-north@edge') == 7
    assert first('riverside/withdraw-AC', 'chiller-north@cold') == 3
    assert first('riverside/withdraw-BC', 'chiller-north@cold') == 3
    # 全部撤回后与现行基线逐条通知、组末态一致
    assert reports['riverside/withdraw-ABC']['notifications'] == reports['riverside/baseline']['notifications']
    assert reports['riverside/withdraw-ABC']['groups'] == reports['riverside/baseline']['groups']
    assert scenarios['riverside/withdraw-ABC']['identical_to_candidate'] is False

    # ---------- 红鲱鱼：两条旧静默与“路由顺序”假设 ----------
    # root-console 单独撤回不动 chiller/http 的首达（只让 relay-north 多出一条通知）
    assert first('riverside/control-root-console', 'chiller-north@cold') is None
    assert first('riverside/control-root-console', 'http-north@primary') == 16
    assert first('riverside/control-root-console', 'relay-north@primary') == 2
    assert first('riverside/control-maint-south', 'chiller-north@cold') is None
    assert first('riverside/control-maint-south', 'http-north@primary') == 16
    # 仅把 urgent 降级到 gateway 之后，效果等同删除该路由：改道消失，迟到仍在
    assert first('riverside/control-demote-urgent', 'http-north@edge') == 9
    assert first('riverside/control-demote-urgent', 'http-north@primary') is None
    assert scenarios['riverside/control-demote-urgent']['effects_vs_candidate'] == \
        scenarios['riverside/withdraw-A']['effects_vs_candidate']
    # 保留 urgent 路由但只调分组/等待，改道与迟到仍各剩一半
    assert first('riverside/control-urgent-wait-1', 'http-north@primary') == 10
    assert first('riverside/control-urgent-wait-2', 'http-north@primary') == 11
    assert first('riverside/control-urgent-cluster-group', 'http-north@primary') == 11

    # ---------- 缓解方案 ----------
    # M1：把同域抑制的目标限定为 gateway 告警，制冷告警不再受根影响
    assert first('riverside/M1-narrow-inhibition-target', 'chiller-north@cold') == 3
    assert first('riverside/M1-narrow-inhibition-target', 'chiller-aux@cold') == 5
    assert first('riverside/M1-narrow-inhibition-target', 'http-north@primary') == 16
    assert scenarios['riverside/M1-narrow-inhibition-target']['receiver_counts'] == \
        {'cold': 6, 'edge': 2, 'primary': 3, 'review': 0}
    # M1 在凌晨样例完全等价：不改任何接收端结果
    assert scenarios['overnight/M1-narrow-inhibition-target']['identical_to_candidate'] is True

    # M2：panel-noise 静默限定到 gateway（保留 north 面板巡检对网关的意图）
    assert first('riverside/M2-narrow-panel-mute', 'chiller-north@cold') == 6
    assert scenarios['riverside/M2-narrow-panel-mute']['effects_vs_candidate'] == [
        {'alert': 'chiller-north', 'receiver': 'cold', 'before': None, 'after': 6}]
    assert scenarios['overnight/M2-narrow-panel-mute']['identical_to_candidate'] is True

    # M3：把 cooling 首达等待降到 0——第 5 分钟到达，但把同组 chiller-aux 也提前
    assert first('riverside/M3-cooling-wait-0', 'chiller-north@cold') == 5
    assert scenarios['riverside/M3-cooling-wait-0']['effects_vs_candidate'] == [
        {'alert': 'chiller-aux', 'receiver': 'cold', 'before': 6, 'after': 5},
        {'alert': 'chiller-north', 'receiver': 'cold', 'before': None, 'after': 5}]
    # 同一改动在凌晨样例动了另一个组：db-east/cold 3 -> 2
    assert scenarios['overnight/M3-cooling-wait-0']['effects_vs_candidate'] == [
        {'alert': 'db-east', 'receiver': 'cold', 'before': 3, 'after': 2}]

    # M4：整条撤掉 panel-noise——chiller 6、http-north 提前到 8，但多出一条 primary 通知
    assert first('riverside/M4-drop-panel-mute', 'chiller-north@cold') == 6
    assert first('riverside/M4-drop-panel-mute', 'http-north@primary') == 8
    assert scenarios['riverside/M4-drop-panel-mute']['receiver_counts']['primary'] == 5
    assert scenarios['riverside/M4-drop-panel-mute']['effects_vs_candidate'] == [
        {'alert': 'chiller-north', 'receiver': 'cold', 'before': None, 'after': 6},
        {'alert': 'http-north', 'receiver': 'primary', 'before': 16, 'after': 8}]

    # M5：只按 zone+service 收窄而丢掉 cluster，放过 http-south 的首达——对其他接收端有害
    assert first('riverside/M5-narrow-mute-no-cluster', 'http-south@primary') is None
    assert scenarios['riverside/M5-narrow-mute-no-cluster']['effects_vs_candidate'] == [
        {'alert': 'chiller-north', 'receiver': 'cold', 'before': None, 'after': 6},
        {'alert': 'http-south', 'receiver': 'primary', 'before': 7, 'after': None}]

    # M1/M2 只在 cold 上增加成员，edge/primary 的通知批次逐字节不变
    for name in ('riverside/M1-narrow-inhibition-target', 'riverside/M2-narrow-panel-mute'):
        others = lambda rep: [n for n in rep['notifications'] if n['receiver'] in ('edge', 'primary')]
        assert others(reports[name]) == others(reports['riverside/candidate'])

    # ---------- 凌晨样例：相同接收端的等待、重报、改道 ----------
    o = 'overnight/'
    assert first(o + 'candidate', 'old-east@edge') == 1      # zone 拆分后提前首达
    assert first(o + 'policy', 'old-east@edge') == 8         # 旧策略等静默+首达
    assert first(o + 'candidate', 'switch@edge') == 20       # 新分组键等 1 分钟
    assert first(o + 'policy', 'switch@edge') == 21          # 旧策略等 2 分钟
    assert first(o + 'candidate', 'control@primary') == 12   # 改道到 primary 的晚到
    assert first(o + 'policy', 'control@edge') == 11
    assert first(o + 'candidate', 'battery@primary') == 16   # 改道
    assert first(o + 'policy', 'battery@cold') == 13
    assert pair_outcomes['overnight/candidate']['control@edge']['category'] == 'not-routed-to-receiver'

    # ---------- 对照：仍未发送 / 收到但没赶上时限 / 时限内有收益却改动了别组 ----------
    o_entry = scenarios['overnight/candidate']
    assert o_entry['first']['control@primary'] == 12          # 收到，但晚于第 6 分钟
    assert pair_outcomes['overnight/candidate']['control@primary']['category'] == 'received'
    assert pair_outcomes['overnight/candidate']['control@edge']['category'] == 'not-routed-to-receiver'

    # 三类结果的代表：仍未发送 / 收到但没赶上时限 / 时限内到达却改动别组
    assert pair_outcomes['riverside/candidate']['chiller-north@cold']['category'] == 'not-sent-wait-cancelled'
    assert pair_outcomes['riverside/candidate']['http-north@primary']['category'] == 'received-after-deadline'
    assert scenarios['riverside/M4-drop-panel-mute']['first']['chiller-north@cold'] == 6

    # 各缓解落在哪一类，按首达时刻与对其他接收端的影响判定。
    # before-6 指“第 6 分钟之前”（tick <= 5）；at-6 指恰好第 6 分钟。
    mitigations = {
        'M1-narrow-inhibition-target': ('before-6', 'no-other-receiver-change', 3),
        'M2-narrow-panel-mute': ('at-6-boundary', 'no-other-receiver-change', 6),
        'M3-cooling-wait-0': ('before-6', 'changes-cold-group', 5),
        'M4-drop-panel-mute': ('at-6-boundary', 'changes-primary-notices', 6),
        'M5-narrow-mute-no-cluster': ('at-6-boundary', 'causes-new-unsent-on-another-receiver', 6),
    }
    for key, (timing, side_effect, expected_tick) in mitigations.items():
        name = f'riverside/{key}'
        effects = scenarios[name]['effects_vs_candidate']
        victims = sorted({e['receiver'] for e in effects})
        got = scenarios[name]['first'].get('chiller-north@cold')
        if side_effect == 'causes-new-unsent-on-another-receiver':
            assert any(e['receiver'] == 'primary' and e['after'] is None for e in effects)
        if timing == 'before-6':
            assert got is not None and got <= 5, name
        else:
            assert got is not None and got <= 6, name
        assert got == expected_tick, name
        assert scenarios[name]['receiver_counts']['review'] == 0  # 任何方案都没波及备班
        scenarios[name]['mitigation_verdict'] = {
            'timing': timing, 'side_effect': side_effect,
            'chiller-north@cold': got, 'receivers_with_changed_first': victims,
        }
    # M1/M2 只改 cold 的受抑制成员，不触碰 edge/primary 首达
    assert scenarios['riverside/M1-narrow-inhibition-target']['receiver_counts'] == \
        {'cold': 6, 'edge': 2, 'primary': 3, 'review': 0}
    assert scenarios['riverside/M2-narrow-panel-mute']['receiver_counts'] == \
        {'cold': 5, 'edge': 2, 'primary': 3, 'review': 0}
    # M3 在凌晨样例上同样改动同接收端的 db-east 组
    assert scenarios['overnight/M3-cooling-wait-0']['effects_vs_candidate'] == [
        {'alert': 'db-east', 'receiver': 'cold', 'before': 3, 'after': 2}]

    if '--write' in sys.argv:
        RESULTS.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                           encoding='utf-8')
        print(f'wrote {RESULTS.relative_to(ROOT)}')

    print('断言全部通过。关键首达（tick，None=录制内未发送）：')
    for name in (
        'riverside/baseline', 'riverside/candidate',
        'riverside/withdraw-A', 'riverside/withdraw-B', 'riverside/withdraw-C',
        'riverside/withdraw-AB', 'riverside/withdraw-AC', 'riverside/withdraw-BC',
        'riverside/withdraw-ABC', 'riverside/M1-narrow-inhibition-target',
        'riverside/M2-narrow-panel-mute', 'riverside/M3-cooling-wait-0',
        'riverside/M4-drop-panel-mute', 'riverside/M5-narrow-mute-no-cluster',
    ):
        f = scenarios[name]['first']
        print(f"  {name:<44} chiller-north@cold={f.get('chiller-north@cold')!s:<5} "
              f"http-north@edge={f.get('http-north@edge')!s:<5} "
              f"http-north@primary={f.get('http-north@primary')}")


if __name__ == '__main__':
    main()
