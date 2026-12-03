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
    'oncall-handoff', 'oncall-rollback', 'oncall-verify',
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

    def drill_inputs(self, name):
        sample = self.get(f'/api/sample?name={name}')
        saved = {
            'capture': self.call('/api/items', {'kind': 'capture', 'document': sample['capture']})['id'],
            'policy': self.call('/api/items', {'kind': 'policy', 'document': sample['policy']})['id'],
            'roster': self.call('/api/items', {'kind': 'roster', 'document': sample['roster']})['id'],
        }
        return {**saved, 'anchor': sample['anchor']}

    def oncall_handoff(self):
        inputs = self.drill_inputs('handoff')
        plans = self.call('/api/oncall/plans', inputs)
        require(not plans['needs_choice'] and len(plans['plans']) == 1, '无歧义值班表只应有一个方案')
        require(plans['anchor']['start_utc'] == '2026-11-15T16:00:00Z', '绝对起点未换算为可复核 UTC')
        result = self.call('/api/oncall/replay', inputs)
        notices = {(row['tick'], row['receiver']): row for row in result['notifications']}
        boundary = notices[(60, 'edge')]
        require(boundary['on_boundary'] and boundary['oncall'] == ['shen'], '交接边界未按半开区间取接班人')
        gap = [row for row in result['notifications'] if row['oncall_status'] == 'uncovered']
        require(gap and all(row['receiver'] == 'cold' for row in gap), '排班空窗未被识别为无当班人')
        kinds = result['summary']['by_kind']
        require(all(kinds[kind] > 0 for kind in ('initial', 'update', 'repeat', 'resolved')), '四类通知未全部出现')
        edge = next(row for row in result['group_handovers'] if row['receiver'] == 'edge')
        require([s['oncall'] for s in edge['sequence']] == [['ye'], ['shen']], '同组跨交接的接班人序列缺失')
        self.call('/api/oncall/replay', {**inputs, 'plan_id': '0'*64}, 422)
        return '绝对起点、交接边界、空窗与同组接班序列均可核对'

    def oncall_rollback(self):
        inputs = self.drill_inputs('fallback')
        plans = self.call('/api/oncall/plans', inputs)
        require(plans['needs_choice'] and len(plans['plans']) == 2, '时钟回拨应展开两个候选交接点')
        options = plans['ambiguities'][0]['options']
        require({row['utc'] for row in options} == {'2026-11-01T05:30:00Z', '2026-11-01T06:30:00Z'},
                '同一本地时刻未展开为两个真实时点')
        self.call('/api/oncall/replay', inputs, 422)
        first, second = plans['plans']
        left = self.call('/api/oncall/replay', {**inputs, 'plan_id': first['id']})
        right = self.call('/api/oncall/replay', {**inputs, 'plan_id': second['id']})
        require(left['id'] != right['id'], '不同交接点选择应得到不同演练结果')
        left_edge = [row for row in left['notifications']
                     if row['receiver'] == 'edge' and row['tick'] == 150]
        right_edge = [row for row in right['notifications']
                      if row['receiver'] == 'edge' and row['tick'] == 150]
        require(left_edge and not left_edge[0]['on_boundary'], '早交接方案不应把 01:30 视为边界')
        require(right_edge and right_edge[0]['on_boundary'], '晚交接方案应识别 01:30 边界')
        shared = [row for row in right['notifications'] if row['oncall_status'] == 'shared']
        require(shared, '多人同时有效时段未被识别')
        self.call('/api/oncall/seal', inputs, 422)
        spring = self.get('/api/sample?name=fallback')
        spring['roster']['shifts'][0]['start'] = '2026-03-08T02:30:00'
        spring['roster']['shifts'][0]['end'] = '2026-03-08T04:00:00'
        rejected = self.call('/api/oncall/plans', {
            'capture': inputs['capture'], 'policy': inputs['policy'],
            'roster': spring['roster'], 'anchor': inputs['anchor'],
        }, 422)
        require('不存在' in rejected['error'], '时钟前跳的空时刻应被拒绝')
        return '两个可能交接点需明确选择，边界与多人同时有效结论不同'

    def oncall_verify(self):
        inputs = self.drill_inputs('fallback')
        plans = self.call('/api/oncall/plans', inputs)
        plan_id = plans['plans'][1]['id']
        sealed = self.call('/api/oncall/seal', {**inputs, 'plan_id': plan_id})
        require(sealed['receipt'] == self.get(f"/api/items/drill/{sealed['id']}")['id'], '演练档案未登记')
        require(self.call('/api/verify', {'archive': sealed['id']})['verified'], '演练档案无法复算')
        evidence = self.get(f"/api/receipt/{sealed['id']}")
        require(self.call('/api/verify', {'archive': evidence})['verified'], '下载的演练档案无法复算')
        evidence['drill']['notifications'][0]['oncall'] = ['forged']
        self.call('/api/verify', {'archive': evidence}, 422)
        replay = self.call('/api/oncall/replay', {**inputs, 'plan_id': plan_id})
        require(replay['plan']['id'] == evidence['drill']['plan']['id'], '重放应采用同一交接方案依据')
        return '封存演练可异地原样复算，归属篡改被拒绝'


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
