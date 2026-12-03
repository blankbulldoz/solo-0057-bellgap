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
        lineage = result['lineage']
        missing = next(row for row in lineage['episodes'] if row['episode'] == 'chiller-north@2')
        require(missing['relation'] == 'missing' and missing['after'] is None, '缺失触发应标明候选侧无发送')
        require(missing['sources']['before'], '缺失触发应保留退出成员挂回周期的依据')
        merged = next(batch for batch in lineage['batches']['before'] if batch['id'] == 'before-9')
        require(any(target['joined'] for target in merged['destinations']['targets']),
                '批次去向未指出并批的触发')
        split = next(batch for batch in lineage['batches']['before'] if batch['id'] == 'before-7')
        require(split['destinations']['relations'] == ['split'], '一批成员拆到多批时未标明')
        recovery = next(batch for batch in lineage['batches']['before'] if batch['id'] == 'before-5')
        require(recovery['destinations']['relations'] == ['recovery'] and
                recovery['items'][0]['source_batch'] == 'before-2',
                '空成员恢复应标明退出记录来源')
        sampled = self.get('/api/sample?name=overnight')
        night = self.call('/api/compare', {'capture': sampled['capture'], 'policy': sampled['policy'], 'candidate': sampled['candidate']})
        night_lineage = night['lineage']
        require(any(row['relation'] == 'same' and row['later'] for row in night_lineage['episodes']),
                '缺少首达相同而后续批次不同的触发')
        require(any(row['relation'] == 'delay' for row in night_lineage['episodes']), '缺少同端延迟')
        split = next(row for row in night_lineage['episodes'] if row['episode'] == 'old-east@-1')
        require(split['relation'] == 'delay' and split['direction'] == 'after-earlier', '改道与延迟未区分')
        relabel = next(batch for batch in result['lineage']['batches']['before'] if batch['id'] == 'before-8')
        require(relabel['items'][-1]['role'] == 'replaced' and
                relabel['items'][-1]['next'] == 'http-north@13', '重报通知未关联旧触发周期')
        grouped = next(batch for batch in night_lineage['batches']['before'] if batch['id'] == 'before-0')
        require('split' in grouped['destinations']['relations'] and
                len(grouped['destinations']['targets']) == 3, '空值与缺失标签的拆分去向缺失')
        require(len(grouped['destinations']['targets'][0]['group']['tags']) == 2,
                '拆分去向应带各目标的分组键')
        recovery = next(batch for batch in night_lineage['batches']['after'] if batch['id'] == 'after-7')
        require(recovery['destinations']['basis'] == 'departed' and recovery['destinations']['relations'] == ['recovery'],
                '空成员恢复未从退出记录关联')
        focused = self.call('/api/compare', {**args, 'alert': 'http-north'})
        require(focused['lineage']['summary']['episodes'] == 2, '聚焦告警应只列该身份的两个触发周期')
        require(all(row['alert'] == 'http-north' for row in focused['effects']), '聚焦告警不应保留其他首达差异')
        require(self.call('/api/compare', {**args, 'alert': 'nonexistent'}, 404), '未知告警应拒绝聚焦')
        return '同录制对照首达变更、重路由、延迟与缺失，批次可双向追溯'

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
