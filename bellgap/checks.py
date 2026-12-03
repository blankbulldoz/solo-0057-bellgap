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
    'maintenance-plan',
)


class LocalRun:
    def __init__(self, server):
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.sample = self.get('/api/sample')
        self.inputs = {key: self.sample[key] for key in ('capture', 'policy')}

    def call(self, path, body=None, status=200, timeout=5):
        headers, data = {}, None
        if body is not None:
            headers, data = {'Content-Type': 'application/json'}, encode(body)
        request = Request(self.base + path, data, headers)
        try:
            response = urlopen(request, timeout=timeout)
        except HTTPError as exc:
            response = exc
        with response:
            require(response.status == status, f'{path} 应返回 {status}，实得 {response.status}')
            return decode(response.read())

    def get(self, path, status=200, timeout=5):
        return self.call(path, status=status, timeout=timeout)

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

    def maintenance_plan(self):
        sample = self.get('/api/sample?name=riverside-maint', timeout=10)
        capture, policy, brief = sample['capture'], sample['policy'], sample['brief']
        require(brief['max_windows'] == 2 and brief['shared_keys'] == ['cluster', 'service'], '维护示例前置参数变化')

        def plan(brief_doc):
            return self.call('/api/maintenance/plan',
                             {'capture': capture, 'policy': policy, 'brief': brief_doc}, timeout=60)

        result = plan(deepcopy(brief))
        require(result['status'] == 'deliverable', '河岸维护示例应找到可交付草案')
        search = result['search']
        require(search['catalog_selectors'] >= 3 and search['catalog_intervals'] == 136, '候选目录规模证据缺失')
        require(len(result['candidates']) >= 4, '应给出多个可比较方案')

        def shape(candidate):
            return {(w['start'], w['end']): tuple(sorted(c['key'] for c in w['match']))
                    for w in candidate['windows']}

        split = next((c for c in result['candidates']
                      if len(c['windows']) == 2 and shape(c) == {(0, 3): ('change',), (5, 15): ('change',)}), None)
        require(split is not None, '拆窗方案 [0,3)+[5,15) 应在候选中')
        require(split['metrics']['maint_reduced'] == 5 and split['metrics']['maint_members_after'] == 0,
                '拆窗方案应压掉全部五条维护成员通知')
        split_guard = {(p['alert'], p['receiver']): p for p in split['protection']}
        require(split_guard[('crit-edge-north', 'edge')]['first'] == 5
                and split_guard[('crit-edge-north', 'edge')]['ok'], '拆窗不得晚于关键告警第 5 分钟时限')
        require(split_guard[('http-north', 'edge')]['first'] == 5
                and split_guard[('fan-north', 'cold')]['first'] == 11, '其余保护首达被改变')
        root_evidence = next(row for row in split['evidence'] if row['alert'] == 'crit-edge-north')
        relay = next((root for root in root_evidence['roots'] if root['root'] == 'relay-north'), None)
        require(relay is not None and relay['root_silenced_ranges'], '静默根仍需留下抑制证据')
        require(any('planned-' in mute for mute in relay['mute_ids']), '草案窗口本身应参与根静默证据')

        anchor = next((c for c in result['candidates']
                       if len(c['windows']) == 1 and shape(c) == {(3, 15): ('change',)}), None)
        require(anchor is not None and anchor['metrics']['maint_reduced'] == 4,
                '单窗锚点方案应保留第 2 分钟开组锚点并压掉四次维护成员通知')

        aggressive = result.get('aggressive')
        require(aggressive is not None
                and any(w['start'] == 0 and w['end'] >= 14
                        and any(x['key'] == 'change' for x in w['match'])
                        for w in aggressive['windows'])
                and any(not p['ok'] and p['alert'] == 'crit-edge-north'
                        and p['first'] == 7 for p in aggressive['protection']),
                '全段精准覆盖应作为未兑现保护的激进可重放反例')
        require(aggressive.get('evidence'), '激进反例应带根抑制证据')

        # 限制收紧：最多 1 窗，完整授权键 -> 仍可交付，且单窗空间被完整枚举。
        one_window = deepcopy(brief)
        one_window['max_windows'] = 1
        tight = plan(one_window)
        require(tight['status'] == 'deliverable', '窗口条数收紧到 1 后仍应可交付')
        require(all(len(c['windows']) <= 1 for c in tight['candidates']), '候选不得超过窗口上限')
        require(tight['search']['complete'] and tight['search']['examined'] == tight['search']['grammar_combos'],
                '单窗搜索应穷尽整个候选目录')
        require(any(shape(c) == {(3, 15): ('change',)} for c in tight['candidates']), '单窗推荐方案丢失')

        # 限制收紧：只允许同域共享标签键 + 1 窗 -> 仍有交付，但压噪与外溢取舍变差。
        shared = deepcopy(brief)
        shared['allowed_keys'] = list(brief['shared_keys'])
        shared['max_windows'] = 1
        shared_result = plan(shared)
        require(shared_result['status'] == 'deliverable', '仅共享键下应仍能找到带取舍的方案')
        require(shared_result['search']['complete'] and shared_result['search']['examined'] == 405,
                '共享键单窗目录应为 3 条件 × 135 区间并穷尽')
        require(all(p['ok'] for c in shared_result['candidates'] for p in c['protection']), '收紧后候选仍须过保护')

        # 无可交付且搜索穷尽：把关键告警时限压到根抑制解除之前（第 4 分钟）。
        impossible = deepcopy(shared)
        impossible['protection'] = [{'alert': 'crit-edge-north', 'receiver': 'edge', 'deadline': 4}]
        impossible['search'] = {'max_combos': 8000, 'max_plans': 6}
        none_result = plan(impossible)
        require(none_result['status'] == 'infeasible', '穷尽后无解必须判定 infeasible')
        require(none_result['search']['complete'] and none_result['search']['examined'] == 405,
                '无解结论必须建立在穷尽证据上')
        require(none_result['nearest'] is not None, '无解时应给出最接近的反例证据')
        nearest_guard = next(p for p in none_result['nearest']['protection']
                            if p['alert'] == 'crit-edge-north')
        require(nearest_guard['first'] == 5 and nearest_guard['deadline'] == 4, '反例应显示实际最早首达 5')
        require(none_result['nearest'].get('evidence'), '无解证据应包含根抑制扫描')

        # 搜索范围不足：同一无解问题但组合预算只给 20 -> indeterminate，而不是误报无解。
        limited = deepcopy(impossible)
        limited['search'] = {'max_combos': 20, 'max_plans': 6}
        limited_result = plan(limited)
        require(limited_result['status'] == 'indeterminate', '预算耗尽且未找到方案必须判定 indeterminate')
        require(not limited_result['search']['complete']
                and limited_result['search']['examined'] == 20
                and limited_result['search']['budget'] == 20, '搜索范围证据应说明已查与预算')
        require(limited_result['nearest'] is not None, '范围不足时也要给已检查的最近证据')

        # 登记拆分草案：落为内容寻址的草案记录与可回放策略，现行两个静默原样保留。
        registered = self.call('/api/maintenance/register', {
            'capture': capture, 'policy': policy, 'brief': brief,
            'windows': result['candidates'][0]['windows'], 'note': '验收登记',
        }, timeout=30)
        draft_id, policy_id = registered['id'], registered['policy_id']
        saved_draft = self.get(f'/api/items/draft/{draft_id}')
        require(saved_draft == registered['draft'], '草案记录读回不一致')
        catalog = self.get('/api/items?kind=draft')
        require(any(row['id'] == draft_id and row['state'] == 'ready' for row in catalog['items']),
                '草案应进入材料目录')
        saved_policy = self.get(f'/api/items/policy/{policy_id}')
        mute_ids = [row['id'] for row in saved_policy['mutes']]
        require({'maint-south', 'root-console'} <= set(mute_ids), '现行策略既有静默必须保留')
        require(len([mid for mid in mute_ids if mid.startswith('draft-window-')]) == 2, '登记应含两条新窗口')
        replay = self.call('/api/replay', {'capture': capture, 'policy': policy_id}, timeout=30)
        require(any(n['tick'] == 5 and n['kind'] == 'initial'
                    and {'crit-edge-north', 'http-north'} <= set(n['members'])
                    for n in replay['notifications']), '登记草案经生产回放应复现拆窗首达')
        self.call('/api/maintenance/register', {
            'capture': capture, 'policy': policy, 'brief': brief,
            'windows': [{'start': 0, 'end': 3, 'match': [{'key': 'crew', 'op': 'eq', 'value': 'netops'}]}],
        }, status=422)
        return '河岸维护示例的多方案取舍、收紧交付、无解/搜索不足证据与草案登记复算'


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
                if case == 'maintenance-plan':
                    outcome = local.maintenance_plan()
                else:
                    operation, _, kind = case.partition('-')
                    if operation in ('validate', 'register'):
                        outcome = local.probe_documents(kind, operation == 'register')
                    else:
                        outcome = getattr(local, case)()
                print(f'{case} ✓ {outcome}')
        finally:
            server.shutdown()
            thread.join()
