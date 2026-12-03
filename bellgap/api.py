from . import archive, compare, explain, rehearsal
from .codec import MAX_BODY, digest, encode
from .materials import normalize, resolve
from .samples import sample
from .schema import InputError, MissingError, array, fields
from .splice import MAX_SEGMENTS


ACTION_FIELDS = {
    '/api/inspect': ('tick',),
    '/api/replay': (),
    '/api/explain': ('alert',),
    '/api/compare': ('candidate',),
    '/api/seal': (),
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

    def splice_inputs(self, body):
        fields(body, '拼接演练请求', ('segments', 'policy'))
        segments = [
            resolve(self.vault, 'capture', item)
            for item in array(body['segments'], '分段录制', 2, MAX_SEGMENTS)
        ]
        return segments, resolve(self.vault, 'policy', body['policy'])

    def seal(self, evidence):
        if len(encode({'archive': evidence})) > MAX_BODY:
            raise InputError('交接档案超过上传复算上限，请缩短录制或缩小策略范围')
        key = self.vault.save('archive', evidence)
        return {'id': key, 'receipt': evidence['id']}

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
        if route == '/api/splice':
            segments, policy = self.splice_inputs(body)
            return rehearsal.splice(segments, policy)
        if route not in ACTION_FIELDS:
            raise MissingError('没有该接口')
        if route == '/api/seal' and 'segments' in body:
            segments, policy = self.splice_inputs(body)
            return self.seal(archive.make_splice_archive(segments, policy))
        fields(body, '演练请求', ('capture', 'policy', *ACTION_FIELDS[route]))
        capture = resolve(self.vault, 'capture', body['capture'])
        policy = resolve(self.vault, 'policy', body['policy'])
        if route == '/api/inspect':
            return rehearsal.inspect(capture, policy, body['tick'])
        if route == '/api/explain':
            return explain.explain(capture, policy, body['alert'])
        if route == '/api/compare':
            candidate = resolve(self.vault, 'policy', body['candidate'])
            return compare.compare(capture, policy, candidate)
        if route == '/api/seal':
            return self.seal(archive.make_archive(capture, policy))
        return rehearsal.replay(capture, policy)
