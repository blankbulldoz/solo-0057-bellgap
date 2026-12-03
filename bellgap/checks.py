"""以临时本机实例走查可交接的生产操作。"""

from copy import deepcopy
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path

from .codec import decode, encode, digest
from .http import make_server


ROOT = Path(__file__).resolve().parent.parent / 'examples'
CASES = (
    'validate-policy', 'register-policy', 'validate-capture', 'register-capture',
    'inspect', 'replay', 'explain', 'compare', 'seal', 'verify', 'catalog', 'receipt',
    'boundary', 'convert', 'legacy',
)


class LocalRun:
    def __init__(self, server):
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.sample = self.get('/api/sample')
        self.inputs = {key: self.sample[key] for key in ('capture', 'policy')}
        self.seconds = self.get('/api/sample?name=seconds')
        self.boundary_sample = self.get('/api/sample?name=boundary')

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

    def example(self, name):
        return decode((ROOT / name).read_bytes())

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
        # 单位必填且只接受 minute / second。
        bare = deepcopy(self.sample[kind])
        bare.pop('unit')
        self.call(route, {'kind': kind, 'document': bare}, 422)
        bad = deepcopy(self.sample[kind])
        bad['unit'] = 'hour'
        self.call(route, {'kind': kind, 'document': bad}, 422)
        return f'{kind} 摘要稳定，重复记录与未知单位被拒绝'

    def inspect(self):
        rows = self.call('/api/inspect', {**self.inputs, 'tick': 120})['decisions']
        by_id = {row['id']: row for row in rows}
        require(by_id['relay-north']['mutes'] == ['root-console'], '根告警应处于静默')
        require(by_id['http-north']['inhibitors'] == [{'rule': 'co-located', 'root': 'relay-north'}], '根仍需提供抑制证据')
        require(by_id['chiller-north']['visible'], '异服务不应被同域抑制')
        require(self.call('/api/inspect', {**self.inputs, 'tick': 120})['unit'] == 'second', '检查应声明秒')
        self.call('/api/inspect', {**self.inputs, 'tick': self.inputs['capture']['duration'] * 60}, 422)
        return '按秒检查，静默根仍抑制同域，结束时刻不可查'

    def replay(self):
        result = self.call('/api/replay', self.inputs)
        notices = result['notifications']
        require(result['unit'] == 'second', '回放应声明秒')
        initial = [row for row in notices if row['kind'] == 'initial']
        require(any(n['tick'] == 420 and n['members'] == ['http-north', 'queue-north'] for n in initial), '首次通知未按时合组')
        require(all('debug-pulse' not in n['members'] for n in notices), '短时告警未取消首次等待')
        require(result['groups'][0]['next'] == 1200, '结束边界外通知不应提前产生')
        night = self.get('/api/sample?name=overnight')
        night_result = self.call('/api/replay', {'capture': night['capture'], 'policy': night['candidate']})
        require(all(n['tick'] % 60 == 0 for n in night_result['notifications']), '分钟材料换算后应落在整分钟')
        keys = {row['group']['tags']['zone'] for row in night_result['notifications'] if row['kind'] == 'initial'
                and row['tick'] == 60 and row['group']['tags']['cluster'] == 'west'}
        require(keys == {None, '', 'fiber'}, '空标签与缺失标签没有分组隔离')
        return '等待取消、组内合批、未完成时钟、空值标签隔离'

    def explain(self):
        result = self.call('/api/explain', {**self.inputs, 'alert': 'http-north'})
        require(result['unit'] == 'second', '追查应声明秒')
        changes = result['decisions']
        require(any(x['tick'] == 720 and x['decision'] is None for x in changes), '缺少恢复证据')
        require(any(n['tick'] == 780 and n['relabelled'] == ['http-north'] for n in result['notifications']), '缺少变更标签重报证据')
        self.call('/api/explain', {**self.inputs, 'alert': 'nonexistent'}, 404)
        return '关联恢复、同 ID 重报及通知里的标签变化'

    def compare(self):
        args = {**self.inputs, 'candidate': self.sample['candidate']}
        result = self.call('/api/compare', args)
        require(result['unit'] == 'second', '对照应声明秒')
        require({'alert': 'chiller-north', 'receiver': 'cold', 'before': 180, 'after': None} in result['effects'], '缺失通知未列出')
        require(self.call('/api/compare', {**args, 'candidate': args['policy']})['effects'] == [], '同策略应无差异')
        pair = {'capture': self.example('riverside-seconds-early.json')}
        late = self.example('riverside-seconds-late.json')
        early_result = self.call('/api/replay', {**pair, 'policy': self.example('riverside-seconds-policy.json')})
        late_result = self.call('/api/replay', {'capture': late, 'policy': self.example('riverside-seconds-policy.json')})
        require(early_result['notifications'] == [], '首发前一刻恢复的告警不应发出通知')
        require([(row['tick'], row['kind']) for row in late_result['notifications']] == [(121, 'initial'), (181, 'resolved')],
                '首发后一刻恢复的告警应发出首次与恢复')
        require(self.call('/api/compare', {**pair, 'policy': self.example('riverside-seconds-policy.json'),
                                           'candidate': self.example('riverside-seconds-policy.json')})['effects'] == [], '相同策略不应有差异')
        return '同录制对照首达变更、重路由和缺失，同一分钟内仅一侧实际发出通知'

    def boundary(self):
        args = {'capture': self.boundary_sample['capture'], 'policy': self.boundary_sample['policy']}
        result = self.call('/api/replay', args)
        ticks = {(n['tick'], n['kind']) for n in result['notifications']}
        require((380, 'initial') in ticks and (450, 'resolved') in ticks, '静默结束的终止证据缺失')
        require((600, 'initial') in ticks and (660, 'update') in ticks, '发送时刻与成员退出的证据缺失')
        rows = self.call('/api/inspect', {**args, 'tick': 449})['decisions']
        require(next(row for row in rows if row['id'] == 'battery')['visible'], '恢复时刻前应可见')
        require(next(row for row in rows if row['id'] == 'battery')['mutes'] == [], '静默结束前仍应可见')
        muted = self.call('/api/inspect', {**args, 'tick': 299})['decisions']
        require(not next(row for row in muted if row['id'] == 'relay')['visible'], '静默窗内应受阻')
        visible = self.call('/api/inspect', {**args, 'tick': 300})['decisions']
        require(next(row for row in visible if row['id'] == 'relay')['visible'], '静默结束时刻应放行')
        self.call('/api/inspect', {**args, 'tick': self.boundary_sample['capture']['duration']}, 422)
        return '静默结束、发送时刻与录制右端均可分辨'

    def convert(self):
        minute = self.sample
        result = self.call('/api/convert', {'capture': minute['capture'], 'policy': minute['policy']})
        require(result['capture']['unit'] == 'second' and result['capture']['duration'] == 1200, '录制未换算成秒')
        require(result['policy']['unit'] == 'second', '策略未换算成秒')
        route = next(row for row in result['policy']['routes'] if row['id'] == 'gateway')
        require(route['wait'] == 120 and route['interval'] == 180 and route['repeat'] == 420, '路由时钟未按分钟换算')
        mute = next(row for row in result['policy']['mutes'] if row['id'] == 'maint-south')
        require(mute['start'] == 0 and mute['end'] == 240, '静默窗未按分钟换算')
        require(self.call('/api/convert', {'capture': result['capture'], 'policy': result['policy']})['capture']['duration'] == 1200, '秒材料不应再被乘')
        return '分钟材料原样带入并换算为整数秒，重复换算不变'

    def sealed(self):
        data = self.call('/api/seal', self.seconds and {'capture': self.seconds['capture'], 'policy': self.seconds['policy']} or self.inputs)
        return data, self.get(f'/api/receipt/{data["id"]}')

    def seal(self):
        refs, evidence = self.sealed()
        require(evidence['id'] == refs['receipt'] and evidence['report']['engine'] == evidence['engine'], '档案对应关系错误')
        require(refs['engine'] == 'bellgap/2' and evidence['report']['unit'] == 'second', '新版档案未声明秒')
        require(self.call('/api/seal', {'capture': self.seconds['capture'], 'policy': self.seconds['policy']}) == refs, '固定输入重复封存应复用标识')
        return '包含两份不可变输入、引擎规约与秒级报告'

    def verify(self):
        refs, evidence = self.sealed()
        require(self.call('/api/verify', {'archive': refs['id']})['verified'], '存档无法复算')
        require(self.call('/api/verify', {'archive': evidence})['verified'], '下载的档案无法复算')
        stored = self.example('riverside-seconds-archive.json')
        require(stored['id'] == refs['receipt'] or self.call('/api/verify', {'archive': stored})['verified'], '示例档案无法复算')
        for mutate in ('unit', 'engine', 'report', 'tick', 'id'):
            tampered = deepcopy(evidence)
            if mutate == 'unit':
                tampered['capture']['unit'] = 'minute'
            elif mutate == 'engine':
                tampered['engine'] = 'bellgap/1'
            elif mutate == 'report':
                tampered['report']['unit'] = 'minute'
            elif mutate == 'tick':
                tampered['report']['notifications'][0]['tick'] += 1
            else:
                tampered['id'] = '0' * 64
            self.call('/api/verify', {'archive': tampered}, 422)
        return '原样回读可复算，单位、规约、报告与时刻篡改均拒绝'

    def catalog(self):
        for kind in ('policy', 'capture'):
            item = self.call('/api/items', {'kind': kind, 'document': self.inputs[kind]})
            require(self.get(f'/api/items?kind={kind}')['items'][0]['id'] == item['id'], '目录未定位到材料')
        refs, evidence = self.sealed()
        archives = self.get('/api/items?kind=archive')['items']
        require(any(row['id'] == refs['id'] and row['archive'] == evidence['id'] and row['engine'] == 'bellgap/2'
                    for row in archives), '目录未定位到实验')
        self.get('/api/items?kind=missing', 422)
        return '策略、录制与实验均可找回'

    def receipt(self):
        refs, evidence = self.sealed()
        with urlopen(self.base + '/api/receipt/' + refs['id'], timeout=5) as response:
            require(response.headers['Content-Disposition'].startswith('attachment;'), '缺可下载证据名')
            require(decode(response.read()) == evidence, '下载材料不一致')
        self.get('/api/receipt/' + '0' * 64, 404)
        return '完整档案可下载，未知档案拒绝'

    def legacy(self):
        frozen = self.example('riverside-legacy-archive.json')
        result = self.call('/api/verify', {'archive': frozen})
        require(result['verified'] and result['engine'] == 'bellgap/1', '旧档案未按签发规约复算')
        registered = self.call('/api/items', {'kind': 'archive', 'document': frozen})
        require(self.call('/api/verify', {'archive': registered['id']})['verified'], '按旧 ID 取回的档案不可复算')
        require(self.get(f'/api/items/archive/{registered["id"]}') == frozen, '旧档案读回内容不同')
        # 旧档案经浏览器导入后再按旧 ID 下载，必须与签发时逐字节相同。
        with urlopen(self.base + '/api/receipt/' + registered['id'], timeout=5) as response:
            require(decode(response.read()) == frozen, '旧档案下载内容不同')
        for mutate in ('unit', 'engine', 'report', 'capture'):
            tampered = deepcopy(frozen)
            if mutate == 'unit':
                tampered['capture']['unit'] = 'second'
            elif mutate == 'engine':
                tampered['engine'] = 'bellgap/2'
            elif mutate == 'report':
                tampered['report']['notifications'][0]['tick'] = 180
            else:
                tampered['capture'] = self.example('riverside-capture.json')
            self.call('/api/verify', {'archive': tampered}, 422)
        # 同一份分钟材料按旧规约与新规约都要能复算，时刻只差单位换算。
        minute = self.sample
        converted = self.call('/api/convert', {'capture': minute['capture'], 'policy': minute['policy']})
        replay_seconds = self.call('/api/replay', {'capture': converted['capture'], 'policy': converted['policy']})
        old_ticks = [row['tick'] for row in frozen['report']['notifications']]
        new_ticks = [row['tick'] for row in replay_seconds['notifications']]
        require([tick * 60 for tick in old_ticks] == new_ticks, '旧版通知未落在相同的物理时刻')
        require(digest(frozen) != digest(converted['capture']), '换算后的录制不应与旧录制同摘要')
        return '按签发时规约复算旧档，完整 JSON 与旧 ID 均可验，单位篡改拒绝'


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
