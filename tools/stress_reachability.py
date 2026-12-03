"""构造触及可达性分析边界的大维度策略，供上线评审演示 unknown 与预算的关系。

用法：
    python3 -I tools/stress_reachability.py 维度数 [节点预算]

生成一个 victim 路由与若干更靠前的覆盖规则：
- victim 对 n 个标签维度都只要求 present，匹配空间为每维三单元，共 3^n 个叶；
- 2^n 条全维度合取规则覆盖每个命名常量组合，前缀互不相同、无法靠记忆化合并，
  证明“全覆盖”必须把整个枚举树展开，节点数随维度指数增长；
- n 条单维双 neq 规则覆盖每个维度的“其他存在值”单元，再由兜底收尾。

受策略 24 条路由上限约束，维度数取 2 至 4。默认 50000 节点预算下可完成分析；
把预算调低（例如 100）即可看到 unknown：评审员据此区分“已证不可达”和
“当前分析尚未完成”，并能通过提高预算让同一份策略重新完成分析。
"""

import json
import sys
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bellgap.policy import parse_policy
from bellgap.reachability import reachability_report


def build_policy(dimensions):
    if not 2 <= dimensions <= 4:
        raise SystemExit('维度数应在 2 至 4 之间（2^n 条合取规则加单维规则不超过 24 条路由）')
    routes, priority = [], 10
    for combo in product('ab', repeat=dimensions):
        routes.append({
            'id': 'cube-' + ''.join(combo), 'priority': priority, 'receiver': 'review',
            'match': [
                {'key': f'dim{index}', 'op': 'eq', 'value': combo[index]}
                for index in range(dimensions)
            ],
            'group_by': [], 'wait': 1, 'interval': 1, 'repeat': 1,
        })
        priority += 1
    for index in range(dimensions):
        routes.append({
            'id': f'other-{index}', 'priority': priority, 'receiver': 'review',
            'match': [
                {'key': f'dim{index}', 'op': 'neq', 'value': 'a'},
                {'key': f'dim{index}', 'op': 'neq', 'value': 'b'},
            ],
            'group_by': [], 'wait': 1, 'interval': 1, 'repeat': 1,
        })
        priority += 1
    routes.append({
        'id': 'victim', 'priority': 90, 'receiver': 'review',
        'match': [{'key': f'dim{index}', 'op': 'present'} for index in range(dimensions)],
        'group_by': [], 'wait': 1, 'interval': 1, 'repeat': 1,
    })
    routes.append({
        'id': 'other', 'priority': 99, 'receiver': 'review',
        'match': [], 'group_by': [], 'wait': 1, 'interval': 1, 'repeat': 1,
    })
    return {
        'name': f'边界演示 · {dimensions} 维全枚举覆盖',
        'receivers': [{'id': 'review', 'name': '巡检备班'}],
        'fallback': 'other', 'routes': routes, 'mutes': [], 'inhibitions': [],
    }


def main():
    dimensions = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    budget = int(sys.argv[2]) if len(sys.argv) > 2 else None
    policy = parse_policy(build_policy(dimensions))
    report = reachability_report(policy, scope='routes', budget=budget)
    victim = next(row for row in report['routes'] if row['id'] == 'victim')
    print(json.dumps({
        'dimensions': dimensions,
        'rule_count': len(policy['routes']),
        'node_budget': report['limits']['node_budget'],
        'victim_status': victim['status'],
        'nominal_space': victim['analysis']['nominal_space'],
        'explored_nodes': victim['analysis']['nodes'],
        'basis': victim['basis'],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
