from . import ENGINE_VERSION
from .capture import parse_capture
from .codec import digest
from .policy import parse_policy
from .rehearsal import replay
from .schema import InputError, fields


def make_archive(capture, policy):
    report = replay(capture, policy)
    body = {'engine': ENGINE_VERSION, 'capture': capture, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def verify(archive):
    fields(archive, '交接档案', ('engine', 'capture', 'policy', 'report', 'id'))
    if archive['engine'] != ENGINE_VERSION:
        raise InputError('当前服务无法复算此档案的规约版本')
    expected = make_archive(parse_capture(archive['capture']), parse_policy(archive['policy']))
    try:
        supplied = digest({key: value for key, value in archive.items() if key != 'id'})
    except (ValueError, RecursionError) as exc:
        raise InputError('档案内含无法规范化的数据') from exc
    if supplied != archive['id'] or supplied != expected['id']:
        raise InputError('档案内容摘要或复算结果不一致')
    return {'id': expected['id'], 'policy': expected['report']['policy'], 'capture': expected['report']['capture'], 'verified': True}
