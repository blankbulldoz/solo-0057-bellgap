from . import ENGINE_VERSION
from .capture import parse_capture
from .codec import digest
from .policy import parse_policy
from .rehearsal import replay, splice
from .schema import InputError, array, fields
from .splice import MAX_SEGMENTS


def make_archive(capture, policy):
    report = replay(capture, policy)
    body = {'engine': ENGINE_VERSION, 'capture': capture, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def make_splice_archive(segments, policy):
    report = splice(segments, policy)
    body = {'engine': ENGINE_VERSION, 'segments': segments, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def verify(archive):
    fields(archive, '交接档案', ('engine', 'policy', 'report', 'id'), ('capture', 'segments'))
    if archive['engine'] != ENGINE_VERSION:
        raise InputError('当前服务无法复算此档案的规约版本')
    if ('capture' in archive) == ('segments' in archive):
        raise InputError('档案应恰好包含一份录制或一组分段录制')
    policy = parse_policy(archive['policy'])
    if 'capture' in archive:
        expected = make_archive(parse_capture(archive['capture']), policy)
    else:
        segments = [parse_capture(raw) for raw in array(archive['segments'], '分段录制', 2, MAX_SEGMENTS)]
        expected = make_splice_archive(segments, policy)
    try:
        supplied = digest({key: value for key, value in archive.items() if key != 'id'})
    except (ValueError, RecursionError) as exc:
        raise InputError('档案内含无法规范化的数据') from exc
    if supplied != archive['id'] or supplied != expected['id']:
        raise InputError('档案内容摘要或复算结果不一致')
    result = {'id': expected['id'], 'policy': expected['report']['policy'], 'verified': True}
    if 'capture' in expected:
        result['capture'] = expected['report']['capture']
    else:
        result['segments'] = expected['report']['segments']
    return result
