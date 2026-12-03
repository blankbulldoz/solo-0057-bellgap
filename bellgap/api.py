from . import archive, compare, drill, explain, rehearsal
from .codec import MAX_BODY, digest, encode
from .materials import normalize, resolve
from .samples import sample
from .schema import InputError, MissingError, fields
from .walltime import parse_anchor


ACTION_FIELDS = {
    '/api/inspect': ('tick',),
    '/api/replay': (),
    '/api/explain': ('alert',),
    '/api/compare': ('candidate',),
    '/api/seal': (),
    '/api/oncall/plans': ('anchor', 'roster'),
    '/api/oncall/replay': ('anchor', 'roster'),
    '/api/oncall/seal': ('anchor', 'roster', 'plan_id'),
}
OPTIONAL_FIELDS = {
    '/api/oncall/replay': ('plan_id',),
}


def query_first(query, key, default=None):
    return query.get(key, [default])[0]


class Operations:
    def __init__(self, vault):
        self.vault = vault

    def read(self, route, query):
        if route == '/api/sample':
            return sample(query_first(query, 'name', 'riverside'))
        if route == '/api/items':
            return self.vault.catalog(query_first(query, 'kind'), query_first(query, 'after'))
        parts = route.split('/')
        if len(parts) == 5 and parts[:3] == ['', 'api', 'items']:
            return self.vault.read(*parts[3:])
        if len(parts) == 4 and parts[:3] == ['', 'api', 'receipt']:
            return self.vault.read('archive', parts[3])
        raise MissingError('没有该接口')

    def write(self, route, body):
        if route in ('/api/validate', '/api/items'):
            fields(body, '材料请求', ('kind', 'document'))
            kind = body['kind']
            document = normalize(kind, body['document'])
            key = self.vault.save(kind, document) if route == '/api/items' else digest(document)
            return {'id': key, 'name': document['name'], 'kind': kind, 'document': document}
        if route == '/api/verify':
            fields(body, '复算请求', ('archive',))
            source = body['archive']
            if isinstance(source, str):
                source = self.vault.read('archive', source)
            return archive.verify(source)
        if route not in ACTION_FIELDS:
            raise MissingError('没有该接口')
        fields(body, '演练请求', ('capture', 'policy', *ACTION_FIELDS[route]),
               OPTIONAL_FIELDS.get(route, ()))
        capture = resolve(self.vault, 'capture', body['capture'])
        policy = resolve(self.vault, 'policy', body['policy'])
        if route.startswith('/api/oncall/'):
            roster = resolve(self.vault, 'roster', body['roster'])
            anchor = parse_anchor(body['anchor'])
            if route == '/api/oncall/plans':
                return drill.plan_candidates(capture, policy, anchor, roster)
            plan_id = body.get('plan_id') or None
            if route == '/api/oncall/seal':
                if not plan_id:
                    raise InputError('封存值班演练必须明确所选交接方案')
                evidence = archive.make_drill_archive(capture, policy, anchor, roster, plan_id)
                if len(encode({'archive': evidence})) > MAX_BODY:
                    raise InputError('交接档案超过上传复算上限，请缩短录制或缩小值班范围')
                key = self.vault.save('drill', evidence)
                self.vault.save('archive', evidence)
                return {'id': key, 'receipt': evidence['id']}
            result, _ = drill.run_drill(capture, policy, anchor, roster, plan_id)
            return result
        if route == '/api/inspect':
            return rehearsal.inspect(capture, policy, body['tick'])
        if route == '/api/explain':
            return explain.explain(capture, policy, body['alert'])
        if route == '/api/compare':
            candidate = resolve(self.vault, 'policy', body['candidate'])
            return compare.compare(capture, policy, candidate)
        if route == '/api/seal':
            evidence = archive.make_archive(capture, policy)
            if len(encode({'archive': evidence})) > MAX_BODY:
                raise InputError('交接档案超过上传复算上限，请缩短录制或缩小策略范围')
            key = self.vault.save('archive', evidence)
            return {'id': key, 'receipt': evidence['id']}
        return rehearsal.replay(capture, policy)
