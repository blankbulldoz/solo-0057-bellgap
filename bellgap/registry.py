"""本机策略头版与修订事件登记。

材料本身仍由内容寻址的 vault 保存；这里只记录“哪一版是当前头版”以及
提前解除等修订动作的谱系事件。登记文件是本机操作日志，所有写入走
临时文件 + 原子替换，并在进程内加锁以兼容线程化 HTTP 服务。
"""

import os
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile

from .codec import decode, encode
from .schema import InputError

REGISTRY_NAME = 'registry.json'


class Registry:
    def __init__(self, root):
        self.path = Path(root) / REGISTRY_NAME
        self.lock = threading.Lock()
        if not self.path.exists():
            self._write({'version': 1, 'head': None, 'revisions': []})

    def _read(self):
        try:
            data = decode(self.path.read_bytes())
        except FileNotFoundError:
            return {'version': 1, 'head': None, 'revisions': []}
        if not isinstance(data, dict) or not isinstance(data.get('revisions'), list):
            raise InputError('版本登记文件结构损坏')
        data.setdefault('version', 1)
        data.setdefault('head', None)
        return data

    def _write(self, data):
        temporary_path = None
        try:
            with NamedTemporaryFile(
                dir=self.path.parent, prefix='.registry-', delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(encode(data))
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, self.path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def snapshot(self):
        with self.lock:
            return self._read()

    def head_id(self):
        return self.snapshot()['head']

    def revisions(self):
        return self.snapshot()['revisions']

    def note_policy(self, policy_id, origin='register'):
        """登记一次策略版保存，并把它置为当前头版。"""
        with self.lock:
            data = self._read()
            entry = {
                'seq': len(data['revisions']) + 1,
                'kind': 'policy',
                'policy': policy_id,
                'origin': origin,
            }
            data['revisions'].append(entry)
            data['head'] = policy_id
            self._write(data)
            return entry

    def note_release(self, *, policy_id, base_id, mute, at, capture_id, mode, head_id=None):
        """登记一次成功的提前解除修订；等价重复确认不会走到这里。"""
        with self.lock:
            data = self._read()
            entry = {
                'seq': len(data['revisions']) + 1,
                'kind': 'release',
                'policy': policy_id,
                'base': base_id,
                'head': head_id,
                'mute': mute,
                'at': at,
                'capture': capture_id,
                'mode': mode,
            }
            data['revisions'].append(entry)
            data['head'] = policy_id
            self._write(data)
            return entry

    def latest_release(self, base_id, mute, at, capture_id):
        """返回同一解除请求已登记的修订事件（用于重复确认收敛）。"""
        for entry in reversed(self.revisions()):
            if (
                entry.get('kind') == 'release'
                and entry.get('base') == base_id
                and entry.get('mute') == mute
                and entry.get('at') == at
                and entry.get('capture') == capture_id
            ):
                return entry
        return None
