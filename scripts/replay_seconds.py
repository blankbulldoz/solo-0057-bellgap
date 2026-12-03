"""秒级回放与旧分钟材料的换算核对。

用法（在独立目录也能运行）：

    python3 scripts/replay_seconds.py          # 核对 bellgap/1 档案与秒级报告
    python3 scripts/replay_seconds.py --units  # 把旧分钟材料按显式 minute 单位重放为秒
    python3 scripts/replay_seconds.py --json   # 以 JSON 输出核对结果

``--units`` 证明旧材料原样带入的路径：分钟数值保持不变，只在 ``unit`` 上写明
minute，报告统一换算为秒。默认核对则读取 ``examples/riverside-legacy-archive.json``，
按签发时的 bellgap/1 规约复算，再以现行规约重放同一输入，逐条比对首次、恢复与
重报是否落在相同物理时刻。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bellgap import legacy  # noqa: E402
from bellgap.capture import parse_capture  # noqa: E402
from bellgap.codec import decode  # noqa: E402
from bellgap.policy import parse_policy  # noqa: E402
from bellgap.rehearsal import replay  # noqa: E402


def load(name):
    return decode((ROOT / 'examples' / name).read_bytes())


def as_minute(raw):
    """旧材料原样带入：数值不动，只显式写明 unit=minute。"""
    return {**raw, 'unit': 'minute'}


def units_report():
    capture = as_minute(load('riverside-capture.json'))
    policy = as_minute(load('riverside-baseline.json'))
    return {
        'capture': capture,
        'policy': policy,
        'report': replay(parse_capture(capture), parse_policy(policy)),
    }


def legacy_conversion():
    archived = load('riverside-legacy-archive.json')
    restored = legacy.verify(archived)
    if not restored['verified'] or archived['engine'] != legacy.ENGINE_VERSION:
        raise SystemExit('旧档案无法按签发规约复算')
    seconds = replay(parse_capture(as_minute(archived['capture'])), parse_policy(as_minute(archived['policy'])))
    old_notices, new_notices = archived['report']['notifications'], seconds['notifications']
    if len(old_notices) == len(new_notices):
        pairs = [
            {
                'kind': old['kind'], 'receiver': old['receiver'], 'group': old['group'],
                'members': old['members'], 'departed': old['departed'],
                'minute': old['tick'], 'second': new['tick'],
                'same_instant': old['tick'] * 60 == new['tick'],
                'matches_members': old['members'] == new['members'] and old['departed'] == new['departed'],
            }
            for old, new in zip(old_notices, new_notices)
        ]
    else:
        pairs = []
    return {
        'legacy_engine': archived['engine'],
        'legacy_notifications': len(old_notices),
        'seconds_notifications': len(new_notices),
        'pairs': pairs,
    }


def main():
    parser = argparse.ArgumentParser(description='秒级回放与旧分钟材料换算核对')
    parser.add_argument('--units', action='store_true', help='导出旧分钟材料按显式 minute 重放后的秒级报告')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出核对结果')
    options = parser.parse_args()
    if options.units:
        print(json.dumps(units_report(), ensure_ascii=False, indent=2))
        return
    outcome = legacy_conversion()
    if options.json:
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
        return
    print(f"旧档案规约 {outcome['legacy_engine']}：{outcome['legacy_notifications']} 条通知")
    print(f"现行秒级报告：{outcome['seconds_notifications']} 条通知")
    print('逐条时刻与成员（分钟 → 秒）：')
    for row in outcome['pairs']:
        same = row['same_instant'] and row['matches_members']
        print(f"  {'✓' if same else '✗'} {row['kind']:<8} {row['minute']:>2} 分钟 → {row['second']:>7} 秒"
              f"  {row['receiver']} {row['group']['route']} {row['group']['tags']}")
    failures = [row for row in outcome['pairs'] if not (row['same_instant'] and row['matches_members'])]
    if failures or not outcome['pairs']:
        raise SystemExit('旧版通知没有落在相同的物理时刻')


if __name__ == '__main__':
    main()
