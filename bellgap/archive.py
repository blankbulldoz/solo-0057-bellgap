"""按秒级规约构造与复算完整档案，并保留 bellgap/1 档案的独立复算路径。"""

from . import ENGINE_VERSION, LEGACY_VERSION
from . import legacy
from .capture import parse_capture
from .codec import digest
from .policy import parse_policy
from .rehearsal import replay
from .schema import InputError, fields
from .units import SCALES, unit_name


def make_archive(capture, policy):
    report = replay(capture, policy)
    body = {'engine': ENGINE_VERSION, 'capture': capture, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def _requested(archive):
    if not isinstance(archive, dict):
        raise InputError('档案应是对象')
    engine = archive.get('engine')
    if not isinstance(engine, str):
        raise InputError('档案没有有效的规约版本')
    if engine == LEGACY_VERSION:
        return legacy.verify(archive)
    if engine != ENGINE_VERSION:
        raise InputError(f'当前服务无法复算 {engine} 规约的档案')
    return None


def verify(archive):
    frozen = _requested(archive)
    if frozen is not None:
        return frozen
    fields(archive, '交接档案', ('engine', 'capture', 'policy', 'report', 'id'))
    report = archive['report']
    if not isinstance(report, dict):
        raise InputError('档案报告应是对象')
    if report.get('engine') != ENGINE_VERSION:
        raise InputError('档案报告声明的规约版本与档案不一致')
    if report.get('unit') != 'second':
        raise InputError('档案报告必须声明秒为单位')
    for name in ('capture', 'policy'):
        document = archive[name]
        unit = document.get('unit') if isinstance(document, dict) else None
        if unit not in SCALES:
            shown = unit_name(unit) if unit in SCALES else repr(unit)
            raise InputError(f'档案中的{name}没有明确单位（{shown}）')
    expected = make_archive(parse_capture(archive['capture']), parse_policy(archive['policy']))
    try:
        supplied = digest({key: value for key, value in archive.items() if key != 'id'})
    except (ValueError, RecursionError) as exc:
        raise InputError('档案内含无法规范化的数据') from exc
    if supplied != archive['id'] or supplied != expected['id']:
        raise InputError('档案内容摘要或复算结果不一致')
    return {
        'id': expected['id'], 'engine': ENGINE_VERSION,
        'policy': expected['report']['policy'], 'capture': expected['report']['capture'],
        'verified': True,
    }
