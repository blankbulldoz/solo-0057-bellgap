from pathlib import Path
import os
from tempfile import NamedTemporaryFile

from .codec import decode, digest, encode, identifier
from .schema import InputError, MissingError


KINDS = ('policy', 'capture', 'archive')


class Vault:
    def __init__(self, root):
        self.root = Path(root)
        for kind in KINDS:
            (self.root / kind).mkdir(parents=True, exist_ok=True)

    def folder(self, kind):
        if kind not in KINDS:
            raise InputError('未知材料种类')
        return self.root / kind

    def save(self, kind, document):
        key = digest(document)
        path = self.folder(kind) / f'{key}.json'
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, prefix='.incoming-', delete=False) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(encode(document))
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, path)
        finally:
            if temporary_path:
                temporary_path.unlink(missing_ok=True)
        return key

    def read(self, kind, key):
        path = self.folder(kind) / f'{identifier(key)}.json'
        try:
            document = decode(path.read_bytes())
        except FileNotFoundError as exc:
            raise MissingError('材料不存在') from exc
        if digest(document) != key:
            raise InputError('本机材料内容与其标识不符')
        return document

    def catalog(self, kind, after=None, limit=32):
        folder = self.folder(kind)
        if after is not None:
            identifier(after)
        keys = sorted(path.stem for path in folder.glob('*.json') if after is None or path.stem > after)
        items = []
        for key in keys[:limit]:
            try:
                doc = self.read(kind, key)
            except (InputError, MissingError):
                items.append({'id': key, 'state': 'unreadable'})
                continue
            if kind == 'archive':
                if 'capture' in doc:
                    label = doc['policy']['name'] + ' / ' + doc['capture']['name']
                else:
                    label = doc['policy']['name'] + ' / ' + ' + '.join(
                        segment['name'] for segment in doc['segments']
                    )
                items.append({'id': key, 'archive': doc['id'], 'name': label, 'state': 'ready'})
            else:
                items.append({'id': key, 'name': doc['name'], 'state': 'ready'})
        return {'items': items, 'after': keys[limit - 1] if len(keys) > limit else None}
