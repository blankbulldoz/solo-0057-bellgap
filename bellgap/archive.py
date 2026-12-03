from . import ENGINE_VERSION
from .capture import parse_capture
from .codec import digest
from . import drill as drill_module
from .policy import parse_policy
from .rehearsal import replay
from .roster import parse_roster
from .schema import InputError, fields
from .walltime import parse_anchor


def make_archive(capture, policy):
    report = replay(capture, policy)
    body = {'engine': ENGINE_VERSION, 'capture': capture, 'policy': policy, 'report': report}
    return {'id': digest(body), **body}


def make_drill_archive(capture, policy, anchor_raw, roster, plan_id):
    """封存一次值班归属演练，输入、所选方案与归属报告全部绑定。"""
    drill, _ = drill_module.run_drill(capture, policy, anchor_raw, roster, plan_id)
    body = {
        'engine': ENGINE_VERSION,
        'capture': capture,
        'policy': policy,
        'roster': roster,
        'anchor': anchor_raw,
        'plan_id': plan_id,
        'drill': drill,
    }
    return {'id': digest(body), **body}


def verify(archive):
    if 'drill' in archive:
        fields(archive, '值班演练档案',
               ('engine', 'capture', 'policy', 'roster', 'anchor', 'plan_id', 'drill', 'id'))
        if archive['engine'] != ENGINE_VERSION:
            raise InputError('当前服务无法复算此档案的规约版本')
        capture = parse_capture(archive['capture'])
        policy = parse_policy(archive['policy'])
        roster = parse_roster(archive['roster'])
        anchor = parse_anchor(archive['anchor'])
        expected = make_drill_archive(capture, policy, anchor, roster, archive['plan_id'])
        supplied = digest({key: value for key, value in archive.items() if key != 'id'})
        if supplied != archive['id'] or supplied != expected['id']:
            raise InputError('档案内容摘要或演练复算结果不一致')
        return {
            'id': expected['id'], 'verified': True, 'kind': 'drill',
            'capture': expected['drill']['capture_id'],
            'policy': expected['drill']['policy_id'],
            'roster': expected['drill']['roster_id'],
            'plan': expected['drill']['plan']['id'],
        }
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
