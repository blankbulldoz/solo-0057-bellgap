import hashlib
import json
import re

from .schema import InputError


MAX_BODY = 24 * 1024 * 1024
DIGEST = re.compile(r'[a-f0-9]{64}\Z')


def object_pairs(rows):
    result = {}
    for key, value in rows:
        if key in result:
            raise InputError(f'JSON 对象有重复字段 {key}')
        result[key] = value
    return result


def reject_constant(value):
    raise InputError(f'JSON 数值 {value} 不受支持')


def decode(payload):
    try:
        return json.loads(payload.decode('utf-8'), object_pairs_hook=object_pairs, parse_constant=reject_constant)
    except InputError:
        raise
    except (ValueError, RecursionError, OverflowError) as exc:
        raise InputError('无法解析 UTF-8 JSON') from exc


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise InputError('材料标识应是六十四位 SHA-256 摘要')
    return value
