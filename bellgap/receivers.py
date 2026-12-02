from .schema import array, fields, identifier, text, unique


def parse_receivers(raw):
    rows = []
    for row in array(raw, 'receivers', 1, 24):
        fields(row, '接收端', ('id', 'name'))
        rows.append({'id': identifier(row['id'], '接收端 ID'), 'name': text(row['name'], '接收端名称')})
    unique([row['id'] for row in rows], '接收端 ID')
    return sorted(rows, key=lambda row: row['id'])
