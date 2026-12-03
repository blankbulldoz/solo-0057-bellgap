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
    'inspect', 'replay', 'explain', 'compare', 'splice', 'handoff', 'seal', 'verify', 'catalog', 'receipt',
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

    def splice(self):
        night = self.get('/api/sample?name=overnight')
        split = self.get('/api/sample?name=overnight-split')
        policy = night['policy']
        joined = self.call('/api/splice', {'segments': split['segments'], 'policy': policy})
        full = self.call('/api/replay', {'capture': night['capture'], 'policy': policy})
        for key in ('notifications', 'changes', 'groups'):
            require(joined[key] == full[key], f'拼接后的{key}与整段回放不一致')
        handoff, = joined['handoffs']
        require(handoff['gap'] == 0 and handoff['compatible'] and not handoff['uncertain'], '相邻两段应兼容交接')
        carried = {row['group']['tags']['cluster']: row for row in handoff['carried']}
        require(carried['east']['phase'] == 'waiting', '切点应有等首发的组')
        require(carried['west']['pending'] and carried['west']['sent'] == ['api-latency'], '切点应有已发送待更新的组')
        cuts = [row for row in joined['changes'] if row['tick'] == 8 and row['id'] == 'control']
        require(len(cuts) == 1 and cuts[0]['decision'] is None, '切点事件应只应用一次')
        left, right = deepcopy(split['segments'])
        right.update({'name': '凌晨 · 校验右段', 'start': 11, 'duration': 3, 'events': []})
        bridged = self.call('/api/splice', {'segments': [left, right], 'policy': policy})
        whole = {'name': '凌晨 · 校验整段', 'duration': 14, 'initial': left['initial'], 'events': left['events']}
        expect = self.call('/api/replay', {'capture': whole, 'policy': policy})
        handoff, = bridged['handoffs']
        require(handoff['gap'] == 3 and handoff['compatible'], '漏录但事实一致的缺口应直接沿用')
        for key in ('notifications', 'changes', 'groups'):
            require(bridged[key] == expect[key], f'缺口补齐后的{key}与整段回放不一致')
        self.call('/api/splice', {'segments': [left, left], 'policy': policy}, 422)
        right = deepcopy(split['segments'][1])
        next(row for row in right['initial'] if row['id'] == 'control')['labels']['zone'] = 'fiber'
        self.call('/api/splice', {'segments': [left, right], 'policy': policy}, 422)
        return '相邻拼接与整段一致、切点事件一次、兼容缺口补齐、重叠与矛盾拒绝'

    def handoff(self):
        gap = self.get('/api/sample?name=overnight-gap')
        policy = gap['policy']
        joined = self.call('/api/splice', {'segments': gap['segments'], 'policy': policy})
        handoff, = joined['handoffs']
        require(handoff['gap'] == 5 and not handoff['compatible'], '漏录缺口应标记为不兼容交接')
        carried, = handoff['carried']
        require(carried['group']['tags']['cluster'] == 'west' and carried['pending'], '缺口两侧一致的组应可沿用')
        uncertain = {row['group']['route']: row for row in handoff['uncertain']}
        east, cooling = uncertain['gateway'], uncertain['cooling']
        require(east['departed'] == ['old-east'] and east['relabelled'] == ['control'], '缺口恢复再触发应留下标签证据')
        require(east['anchors'] == {'opened': 6, 'last': None} and east['confirm'] == 13, '等首发时钟应沿锚点并在首发后确认')
        require(cooling['anchors'] is None and cooling['confirm'] == 14, '无可沿用时钟的组应重新累计首发')
        require(cooling['before'] == cooling['after'] == ['db-east'], '边界成员证据应可重查')
        sealed = self.call('/api/seal', {'segments': gap['segments'], 'policy': policy})
        evidence = self.get(f'/api/receipt/{sealed["id"]}')
        require(evidence['segments'][1]['start'] == 13 and evidence['report']['handoffs'] == joined['handoffs'], '档案应保留分段区间与交接判断')
        require(self.call('/api/verify', {'archive': sealed['id']})['verified'], '分段档案应可按标识复算')
        require(self.call('/api/verify', {'archive': evidence})['segments'], '下载的分段档案应可复算')
        require(any(row['id'] == sealed['id'] for row in self.get('/api/items?kind=archive')['items']), '目录未定位到分段实验')
        evidence['report']['handoffs'][0]['uncertain'][0]['confirm'] = 99
        self.call('/api/verify', {'archive': evidence}, 422)
        return '缺口交接分类、可确认范围、封存重查与篡改拒绝'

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
                    outcome = getattr(local, case)()
                print(f'{case} ✓ {outcome}')
        finally:
            server.shutdown()
            thread.join()
