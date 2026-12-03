from . import archive, compare, explain, rehearsal, release
from .codec import MAX_BODY, digest, encode
from .materials import normalize, resolve
from .registry import Registry
from .samples import sample
from .schema import InputError, MissingError, fields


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
        self.registry = Registry(vault.root)

    def read(self, route, query):
        if route == '/api/sample':
            return sample(query_first(query, 'name', 'riverside'))
        if route == '/api/head':
            return self.head_snapshot()
        if route == '/api/items':
            return self.vault.catalog(query_first(query, 'kind'), query_first(query, 'after'))
        parts = route.split('/')
        if len(parts) == 5 and parts[:3] == ['', 'api', 'items']:
            return self.vault.read(*parts[3:])
        if len(parts) == 4 and parts[:3] == ['', 'api', 'receipt']:
            return self.vault.read('archive', parts[3])
        raise MissingError('没有该接口')

    def head_snapshot(self):
        head_id = self.registry.head_id()
        if not head_id:
            return {'head': None, 'revisions': []}
        try:
            document = self.vault.read('policy', head_id)
        except MissingError:
            return {'head': head_id, 'missing': True, 'revisions': self.registry.revisions()}
        return {
            'head': head_id, 'name': document['name'], 'document': document,
            'revisions': self.registry.revisions(),
        }

    def write(self, route, body):
        if route in ('/api/validate', '/api/items'):
            fields(body, '材料请求', ('kind', 'document'))
            kind = body['kind']
            document = normalize(kind, body['document'])
            key = self.vault.save(kind, document) if route == '/api/items' else digest(document)
            if route == '/api/items' and kind == 'policy':
                self.registry.note_policy(key, origin='register')
            return {'id': key, 'name': document['name'], 'kind': kind, 'document': document}
        if route == '/api/verify':
            fields(body, '复算请求', ('archive',))
            source = body['archive']
            if isinstance(source, str):
                source = self.vault.read('archive', source)
            return archive.verify(source)
        if route == '/api/release/preview':
            return self.release_preview(body)
        if route == '/api/release/commit':
            return self.release_commit(body)
        if route not in ACTION_FIELDS:
            raise MissingError('没有该接口')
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
            evidence = archive.make_archive(capture, policy)
            if len(encode({'archive': evidence})) > MAX_BODY:
                raise InputError('交接档案超过上传复算上限，请缩短录制或缩小策略范围')
            key = self.vault.save('archive', evidence)
            return {'id': key, 'receipt': evidence['id']}
        return rehearsal.replay(capture, policy)

    # -- 维护静默提前解除 -------------------------------------------------

    def _release_inputs(self, body):
        fields(body, '提前解除请求', ('capture', 'policy', 'mute', 'at'), ('accept_merge',))
        capture = resolve(self.vault, 'capture', body['capture'])
        policy = resolve(self.vault, 'policy', body['policy'])
        return capture, policy, body['mute'], body['at']

    def _drift(self, capture, policy, mute_id, at):
        head_id = self.registry.head_id()
        if not head_id:
            return {'status': 'no-head'}
        try:
            head = self.vault.read('policy', head_id)
        except MissingError:
            return {'status': 'head-missing', 'head_id': head_id}
        return release.drift_assessment(capture, policy, head, mute_id, at)

    def release_preview(self, body):
        capture, policy, mute_id, at = self._release_inputs(body)
        drift = self._drift(capture, policy, mute_id, at)
        return release.preview(capture, policy, mute_id, at, drift=drift)

    def release_commit(self, body):
        capture, policy, mute_id, at = self._release_inputs(body)
        accept_merge = bool(body.get('accept_merge'))
        base_id, capture_id = digest(policy), digest(capture)

        # 同一解除请求已成功登记过：重复确认直接回到同一修订，不再产生等价版本。
        existing = self.registry.latest_release(base_id, mute_id, at, capture_id)
        if existing is not None:
            try:
                document = self.vault.read('policy', existing['policy'])
            except MissingError:
                document = None
            if document is not None:
                comparison = compare.compare(capture, policy, document)
                return {
                    'status': 'duplicate', 'id': existing['policy'], 'policy': document,
                    'entry': existing, 'compare': comparison,
                    'analysis': release.analyze_release(
                        capture, policy, document, mute_id, at, comparison=comparison,
                    ),
                }

        assessment = self._drift(capture, policy, mute_id, at)
        merge = assessment.get('merge', {'status': 'current'})
        merge_status = merge.get('status', 'current')

        if assessment.get('status') == 'no-head' or merge_status == 'current':
            revised = release.build_revision(policy, mute_id, at)
            policy_id = self.vault.save('policy', revised)
            entry = self.registry.note_release(
                policy_id=policy_id, base_id=base_id, mute=mute_id, at=at,
                capture_id=capture_id, mode='direct',
            )
            return {
                'status': 'registered', 'id': policy_id, 'policy': revised, 'entry': entry,
                'compare': compare.compare(capture, policy, revised),
                'analysis': release.analyze_release(capture, policy, revised, mute_id, at),
            }

        if merge_status == 'already':
            head_id = assessment.get('head_id') or merge.get('policy_id')
            head = self.vault.read('policy', head_id)
            return {
                'status': 'already-released', 'id': head_id, 'policy': head,
                'assessment': assessment,
            }

        if merge_status == 'conflict':
            return {'status': 'conflict', 'assessment': assessment}

        # 头版有不重叠的变更：先给出合并候选与头版复算，由值班员核对后确认。
        candidate = merge['candidate']
        if not accept_merge:
            return {'status': 'needs-confirmation', 'assessment': assessment}

        policy_id = self.vault.save('policy', candidate)
        entry = self.registry.note_release(
            policy_id=policy_id, base_id=base_id, head_id=assessment.get('head_id'),
            mute=mute_id, at=at, capture_id=capture_id, mode='merge',
        )
        recompute = assessment.get('recompute') or {}
        return {
            'status': 'merged', 'id': policy_id, 'policy': candidate, 'entry': entry,
            'assessment': assessment,
            'compare': recompute.get('compare'),
            'analysis': recompute.get('analysis'),
        }
