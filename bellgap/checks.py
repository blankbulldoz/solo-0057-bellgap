"""以临时本机实例走查可交接的生产操作。"""

from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .codec import decode, encode
from .http import make_server


CASES = (
    'validate-policy', 'register-policy', 'validate-capture', 'register-capture',
    'inspect', 'replay', 'explain', 'compare', 'seal', 'verify', 'catalog', 'receipt',
    'release-preview', 'release-register',
)


class LocalRun:
    def __init__(self, server):
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.sample = self.get('/api/sample')
        self.inputs = {key: self.sample[key] for key in ('capture', 'policy')}

    def call(self, path, body=None, status=200):
        headers, data = {}, None
        if body is not None:
            headers, data = {'Content-Type': 'application/json'}, encode(body)
        request = Request(self.base + path, data, headers)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            require(response.status == status, f'{path} 应返回 {status}，实得 {response.status}')
            return decode(response.read())

    def get(self, path, status=200):
        return self.call(path, status=status)

    def probe_documents(self, kind, register):
        raw = deepcopy(self.sample[kind])
        route = '/api/items' if register else '/api/validate'
        valid = self.call(route, {'kind': kind, 'document': raw})
        same = self.call(route, {'kind': kind, 'document': valid['document']})
        require(valid['id'] == same['id'], '规范化重放改变标识')
        if register:
            require(self.get(f'/api/items/{kind}/{valid["id"]}') == valid['document'], '保存的材料不同')
        else:
            self.get(f'/api/items/{kind}/{valid["id"]}', 404)
        if kind == 'policy':
            raw['routes'][1]['priority'] = raw['routes'][0]['priority']
        else:
            raw['events'].insert(1, deepcopy(raw['events'][0]))
        self.call(route, {'kind': kind, 'document': raw}, 422)
        return f'{kind} 摘要稳定，重复记录被拒绝'

    def inspect(self):
        rows = self.call('/api/inspect', {**self.inputs, 'tick': 2})['decisions']
        by_id = {row['id']: row for row in rows}
        require(by_id['relay-north']['mutes'] == ['root-console'], '根告警应处于静默')
        require(by_id['http-north']['inhibitors'] == [{'root': 'relay-north', 'rule': 'co-located'}], '根仍需提供抑制证据')
        require(by_id['chiller-north']['visible'], '异服务不应被同域抑制')
        self.call('/api/inspect', {**self.inputs, 'tick': self.inputs['capture']['duration']}, 422)
        return '静默根仍抑制同域，结束分钟不可查'

    def replay(self):
        result = self.call('/api/replay', self.inputs)
        notices = result['notifications']
        initial = [row for row in notices if row['kind'] == 'initial']
        require(any(n['tick'] == 7 and n['members'] == ['http-north', 'queue-north'] for n in initial), '首次通知未按时合组')
        require(all('debug-pulse' not in n['members'] for n in notices), '短时告警未取消首次等待')
        require(result['groups'][0]['next'] == 20, '结束边界外通知不应提前产生')
        night = self.get('/api/sample?name=overnight')
        result = self.call('/api/replay', {'capture': night['capture'], 'policy': night['candidate']})
        keys = {row['group']['tags']['zone'] for row in result['notifications'] if row['kind'] == 'initial'
                and row['tick'] == 1 and row['group']['tags']['cluster'] == 'west'}
        require(keys == {None, '', 'fiber'}, '空标签与缺失标签没有分组隔离')
        return '等待取消、组内合批、未完成时钟、空值标签隔离'

    def explain(self):
        result = self.call('/api/explain', {**self.inputs, 'alert': 'http-north'})
        changes = result['decisions']
        require(any(x['tick'] == 12 and x['decision'] is None for x in changes), '缺少恢复证据')
        require(any(n['tick'] == 13 and n['relabelled'] == ['http-north'] for n in result['notifications']), '缺少变更标签重报证据')
        self.call('/api/explain', {**self.inputs, 'alert': 'nonexistent'}, 404)
        return '关联恢复、同 ID 重报及通知里的标签变化'

    def compare(self):
        args = {**self.inputs, 'candidate': self.sample['candidate']}
        result = self.call('/api/compare', args)
        require({'alert':'chiller-north','receiver':'cold','before':3,'after':None} in result['effects'], '缺失通知未列出')
        require(self.call('/api/compare', {**args, 'candidate': args['policy']})['effects'] == [], '同策略应无差异')
        return '同录制对照首达变更、重路由和缺失'

    def sealed(self):
        data = self.call('/api/seal', self.inputs)
        return data, self.get(f'/api/receipt/{data["id"]}')

    def seal(self):
        refs, evidence = self.sealed()
        require(evidence['id'] == refs['receipt'] and evidence['report']['engine'] == evidence['engine'], '档案对应关系错误')
        require(refs == self.call('/api/seal', self.inputs), '固定输入重复封存应复用标识')
        return '包含两份不可变输入、引擎规约与报告'

    def verify(self):
        refs, evidence = self.sealed()
        require(self.call('/api/verify', {'archive': refs['id']})['verified'], '存档无法复算')
        require(self.call('/api/verify', {'archive': evidence})['verified'], '下载的档案无法复算')
        evidence['report']['notifications'][0]['tick'] += 1
        self.call('/api/verify', {'archive': evidence}, 422)
        return '原样回读可复算，篡改时间拒绝'

    def catalog(self):
        for kind in ('policy', 'capture'):
            item = self.call('/api/items', {'kind': kind, 'document': self.inputs[kind]})
            require(self.get(f'/api/items?kind={kind}')['items'][0]['id'] == item['id'], '目录未定位到材料')
        refs, evidence = self.sealed()
        archives = self.get('/api/items?kind=archive')['items']
        require(any(row['id'] == refs['id'] and row['archive'] == evidence['id'] for row in archives), '目录未定位到实验')
        self.get('/api/items?kind=missing', 422)
        return '策略、录制与实验均可找回'

    def receipt(self):
        refs, evidence = self.sealed()
        with urlopen(self.base + '/api/receipt/' + refs['id'], timeout=5) as response:
            require(response.headers['Content-Disposition'].startswith('attachment;'), '缺可下载证据名')
            require(decode(response.read()) == evidence, '下载材料不一致')
        self.get('/api/receipt/' + '0'*64, 404)
        return '完整档案可下载，未知档案拒绝'

    def release_materials(self):
        sample = self.get('/api/sample?name=riverside-release')
        capture = self.call('/api/items', {'kind': 'capture', 'document': sample['capture']})
        base = self.call('/api/items', {'kind': 'policy', 'document': sample['policy']})
        return sample, capture, base

    def release_preview(self):
        sample, capture, base = self.release_materials()
        args = {'capture': capture['id'], 'policy': base['id'],
                'mute': 'maint-gateway-wide', 'at': 11}
        first = self.call('/api/release/preview', args)
        same = self.call('/api/release/preview', args)
        require(first['revision']['id'] == same['revision']['id'], '同一解除预演标识不稳定')
        require(first['drift']['status'] == 'current', '刚保存的基线应是当前头版')
        by_id = {row['id']: row for row in first['analysis']['alerts']}

        overlap = by_id['a-overlap-panel']
        require(overlap['verdict'] == 'deferred-mute', '双静默目标应判为仍被另一条静默覆盖')
        require([m['id'] for m in overlap['blockers_at_release']['mutes']] == ['north-panel-shield'],
                '解除分钟的剩余静默证据错误')
        require(overlap['cleared_tick'] == 13, '窄静默结束分钟复算错误')
        require(overlap['post_release_notice'] == {
            'tick': 14, 'kind': 'update', 'receiver': 'edge',
            'group': {'route': 'gateway-north', 'tags': {'cluster': 'north'}}},
            '双静默目标的放行批次错误')

        passed = by_id['b-wide-pass']
        require(passed['verdict'] == 'released' and passed['immediate'], '宽范围唯一覆盖目标应立即放行')
        require(passed['post_release_notice']['tick'] == 14 and passed['post_release_notice']['kind'] == 'update',
                '放行目标应进入既有组的更新批次')

        rooted = by_id['c-root-blocked']
        require(rooted['verdict'] == 'deferred-inhibition', '解除后仍被根抑制的目标分类错误')
        require(rooted['blockers_at_release']['inhibitors'] == [
            {'rule': 'co-located-zone', 'root': 'r-core-north'}], '根抑制证据错误')
        require(rooted['cleared_tick'] == 17, '活跃根恢复分钟复算错误')
        require(rooted['post_release_notice']['tick'] == 18
                and rooted['post_release_notice']['receiver'] == 'primary'
                and rooted['post_release_notice']['kind'] == 'initial',
                '根清除后的首次通知错误')

        root = by_id['r-core-north']
        require(root['verdict'] == 'released' and root['post_release_notice']['tick'] == 13,
                '被同一宽静默覆盖的根自身也应在解除后首发')

        notices = first['compare']['after']['notifications']
        center = [n for n in notices if n['tick'] == 14 and n['kind'] == 'update' and n['receiver'] == 'edge']
        require(any(n['members'] == ['a-overlap-panel', 'b-wide-pass']
                    and n['departed'] == ['gw-anchor-north'] for n in center),
                '解除后的合批更新证据缺失')
        self.call('/api/release/preview', {**args, 'at': 5}, 422)
        self.call('/api/release/preview', {**args, 'at': 16}, 422)
        self.call('/api/release/preview', {**args, 'mute': 'missing-mute'}, 404)
        return '双静默重叠目标、根抑制目标与组更新批次均可复算'

    def release_register(self):
        sample, capture, base = self.release_materials()
        args = {'capture': capture['id'], 'policy': base['id'],
                'mute': 'maint-gateway-wide', 'at': 11}

        # 无并发头版时直接登记；重复确认回到同一修订。
        direct = self.call('/api/release/commit',
                           {'capture': capture['id'], 'policy': base['id'],
                            'mute': 'north-panel-shield', 'at': 10})
        require(direct['status'] == 'registered' and direct['id'], '直接解除应登记新策略')
        direct_again = self.call('/api/release/commit',
                                 {'capture': capture['id'], 'policy': base['id'],
                                  'mute': 'north-panel-shield', 'at': 10})
        require(direct_again['status'] == 'duplicate' and direct_again['id'] == direct['id'],
                '重复确认不得产生等价修订')

        # 回到基线头版，再模拟另一班在预演后登记的新头版。
        self.call('/api/items', {'kind': 'policy', 'document': sample['policy']})
        self.call('/api/items', {'kind': 'policy', 'document': sample['candidate']})

        pending = self.call('/api/release/commit', args)
        require(pending['status'] == 'needs-confirmation', '有影响的头版变更应先请求核对确认')
        assessment = pending['assessment']
        require(assessment['merge']['status'] == 'clean', '不重叠编辑应可干净合并')
        kinds = {item['kind'] for item in assessment['impact']}
        require('mute-overlap' in kinds and 'route-changed' in kinds,
                '必须识别另一班改动的静默与路由')
        changed = {(row['alert'], row['head']['first_notice']['tick'])
                   for row in assessment['outcome_changes']}
        require(('a-overlap-panel', 17) in changed and ('b-wide-pass', 13) in changed,
                '头版复算必须显示同一解除动作的结果变化')

        candidate = assessment['merge']['candidate']
        merged_replay = self.call('/api/replay', {'capture': capture['id'], 'policy': candidate})
        edge_batches = [n for n in merged_replay['notifications']
                        if n['receiver'] == 'edge' and n['kind'] == 'initial']
        require(any(n['tick'] == 13 and n['group']['tags'] == {'cluster': 'north', 'zone': 'edge'}
                    and n['members'] == ['b-wide-pass'] for n in edge_batches),
                '合并复算缺少按新分组的 B 首发')
        require(any(n['tick'] == 17 and n['group']['tags'] == {'cluster': 'north', 'zone': 'panel'}
                    and n['members'] == ['a-overlap-panel'] for n in edge_batches),
                '合并复算缺少延长窄静默后的 A 首发')

        # 冲突一：头版删除了目标静默。
        removed = deepcopy(sample['policy'])
        removed['mutes'] = [m for m in removed['mutes'] if m['id'] != 'maint-gateway-wide']
        self.call('/api/items', {'kind': 'policy', 'document': removed})
        conflict = self.call('/api/release/commit', args)
        require(conflict['status'] == 'conflict'
                and conflict['assessment']['merge']['conflicts'][0]['code'] == 'mute-removed',
                '删除目标静默必须报冲突')

        # 冲突二：头版也改了同一静默的结束分钟；仍给出强制复算候选。
        collided = deepcopy(sample['policy'])
        for mute in collided['mutes']:
            if mute['id'] == 'maint-gateway-wide':
                mute['end'] = 10
        self.call('/api/items', {'kind': 'policy', 'document': collided})
        collision = self.call('/api/release/commit', args)
        require(collision['status'] == 'conflict'
                and collision['assessment']['merge']['conflicts'][0]['code'] == 'end-changed',
                '同一结束窗口被两边修改必须报冲突')
        require(collision['assessment']['merge']['candidate'] is not None
                and collision['assessment']['recompute'] is not None,
                '冲突也须提供可核对的复算')

        # 回到另一班头版，确认合并登记；重复确认幂等。
        self.call('/api/items', {'kind': 'policy', 'document': sample['candidate']})
        done = self.call('/api/release/commit', {**args, 'accept_merge': True})
        require(done['status'] == 'merged'
                and done['id'] == pending['assessment']['merge']['policy_id'],
                '确认后应登记三方合并策略')
        readback = self.get(f"/api/items/policy/{done['id']}")
        require(readback['name'] == done['policy']['name'], '合并策略未按内容标识读回')
        repeat = self.call('/api/release/commit', {**args, 'accept_merge': True})
        require(repeat['status'] == 'duplicate' and repeat['id'] == done['id'],
                '合并修订的重复确认不得产生等价新版本')

        head = self.get('/api/head')
        wide_entries = [r for r in head['revisions']
                        if r.get('kind') == 'release' and r.get('mute') == 'maint-gateway-wide'
                        and r.get('at') == 11]
        require(len(wide_entries) == 1 and wide_entries[0]['policy'] == done['id'],
                '登记日志中同一解除只能有一个修订事件')

        # 旧基线档案与新合并档案都仍按各自输入复算。
        old_archive = self.call('/api/seal', {'capture': capture['id'], 'policy': base['id']})
        old_verify = self.call('/api/verify', {'archive': old_archive['id']})
        require(old_verify['verified'] and old_verify['policy'] == base['id'],
                '旧策略交接档案必须按当时内容复算一致')
        new_archive = self.call('/api/seal', {'capture': capture['id'], 'policy': done['id']})
        require(self.call('/api/verify', {'archive': new_archive['id']})['verified'],
                '新合并策略的交接档案必须可复算')
        return '头版漂移识别、复算、冲突、合并登记与幂等全部成立'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_cases(selection):
    if selection not in (*CASES, 'all'):
        raise SystemExit('未知工作流。可用入口：' + '、'.join(CASES))
    with TemporaryDirectory(prefix='bellgap-') as directory, make_server(directory, 0, quiet=True) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            local = LocalRun(server)
            for case in CASES if selection == 'all' else (selection,):
                operation, _, kind = case.partition('-')
                if operation in ('validate', 'register'):
                    outcome = local.probe_documents(kind, operation == 'register')
                else:
                    outcome = getattr(local, case.replace('-', '_'))()
                print(f'{case} ✓ {outcome}')
        finally:
            server.shutdown()
            thread.join()
