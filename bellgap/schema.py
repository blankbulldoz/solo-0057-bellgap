import re


class InputError(ValueError):
    """可向操作人显示的输入问题。"""


class MissingError(LookupError):
    """没有该材料或告警。"""


IDENTIFIER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}\Z')


def fields(value, path, required, optional=()):
    if not isinstance(value, dict):
        raise InputError(f'{path} 应是对象')
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        raise InputError(f'{path} 缺少 {sorted(missing)} 或含未知字段 {sorted(extra)}')
    return value


def array(value, path, low=0, high=128):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise InputError(f'{path} 应包含 {low} 至 {high} 项')
    return value


def integer(value, path, low=0, high=10080):
    if type(value) is not int or not low <= value <= high:
        raise InputError(f'{path} 应是 {low} 至 {high} 的整数')
    return value


def text(value, path, low=1, high=120):
    if not isinstance(value, str) or not low <= len(value) <= high:
        raise InputError(f'{path} 应是长度 {low} 至 {high} 的文本')
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise InputError(f'{path} 含不支持的字符')
    return value


def identifier(value, path):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise InputError(f'{path} 应由字母、数字、点、短横或下划线组成')
    return value


def unique(values, path):
    if len(values) != len(set(values)):
        raise InputError(f'{path} 存在重复值')
    return values
