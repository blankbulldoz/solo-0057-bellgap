from .schema import InputError, array, fields, identifier, text, unique


def labels(raw, path):
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 24:
        raise InputError(f'{path} 应包含一至二十四个标签')
    return {
        identifier(key, f'{path} 键'): text(value, f'{path}.{key}', low=0)
        for key, value in sorted(raw.items())
    }


def conditions(raw, path, minimum=0):
    result = []
    for index, row in enumerate(array(raw, path, minimum, 12)):
        here = f'{path}[{index}]'
        fields(row, here, ('key', 'op'), ('value',))
        key = identifier(row['key'], f'{here}.key')
        op = row['op']
        if op in ('eq', 'neq') and 'value' in row:
            result.append({'key': key, 'op': op, 'value': text(row['value'], here, low=0)})
        elif op in ('present', 'absent') and 'value' not in row:
            result.append({'key': key, 'op': op})
        else:
            raise InputError(f'{here} 的匹配操作或比较值无效')
    unique([(row['key'], row['op'], row.get('value')) for row in result], path)
    return sorted(result, key=lambda row: (row['key'], row['op'], row.get('value', '')))


def matches(conditions, tags):
    for condition in conditions:
        key, op = condition['key'], condition['op']
        present = key in tags
        if op in ('eq', 'neq'):
            if not present or (tags[key] == condition['value']) != (op == 'eq'):
                return False
        elif present != (op == 'present'):
            return False
    return True
