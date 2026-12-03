"""生产引擎与独立预言机的逐批对照工具。

只负责「两份语义报告哪里第一次不同」，不参与决定正确结果——正确结果由
``oracle.simulate`` 按规格独立给出。
"""


def _group_label(group):
    return group['route'] + ':' + ','.join(
        f'{key}=<缺失>' if value is None else f'{key}={value!r}'
        for key, value in sorted(group['tags'].items())
    )


def describe_notice(notice):
    return (
        f"t={notice['tick']} {notice['kind']:<8} "
        f"receiver={notice['receiver']} group=({_group_label(notice['group'])}) "
        f"members={notice['members']} departed={notice['departed']} "
        f"relabelled={notice['relabelled']}"
    )


def diff_notifications(actual, expected):
    """返回第一个通知批次分歧的人类可读描述；完全一致返回 None。"""
    if len(actual) != len(expected):
        return f'通知总数不同：实得 {len(actual)} 批，期望 {len(expected)} 批'
    for index, (got, want) in enumerate(zip(actual, expected)):
        if got != want:
            return (
                f'第 {index} 批（从 0 起）首次出现语义分歧：\n'
                f'    实得: {describe_notice(got)}\n'
                f'  期望: {describe_notice(want)}'
            )
    return None


def diff_changes(actual, expected):
    if len(actual) != len(expected):
        return f'裁决变化条数不同：实得 {len(actual)}，期望 {len(expected)}'
    for index, (got, want) in enumerate(zip(actual, expected)):
        if got != want:
            return (
                f'第 {index} 条裁决变化首次分歧：\n'
                f'    实得: {got}\n'
                f'  期望: {want}'
            )
    return None


def diff_groups(actual, expected):
    if len(actual) != len(expected):
        return f'末态组数不同：实得 {len(actual)}，期望 {len(expected)}'
    for index, (got, want) in enumerate(zip(actual, expected)):
        if got != want:
            return (
                f'第 {index} 个组末态首次分歧：\n'
                f'    实得: {got}\n'
                f'  期望: {want}'
            )
    return None


def first_divergence(actual_report, expected_report):
    """按通知 → 裁决变化 → 组末态的顺序定位第一个语义分歧。"""
    for section, comparer in (
        ('notifications', diff_notifications),
        ('changes', diff_changes),
        ('groups', diff_groups),
    ):
        problem = comparer(actual_report.get(section, []), expected_report[section])
        if problem:
            return f'[{section}] {problem}'
    return None
