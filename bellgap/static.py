from pathlib import Path

from .schema import MissingError


ROOT = Path(__file__).resolve().parent / 'web'
TYPES = {'.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript'}


def read_asset(route):
    if route == '/':
        path = ROOT / 'index.html'
    elif route.startswith('/web/') and len(route.split('/')) == 3:
        path = ROOT / route.split('/')[-1]
    else:
        raise MissingError('没有该页面')
    if path.suffix not in TYPES or not path.is_file():
        raise MissingError('没有该页面')
    return path.read_bytes(), f'{TYPES[path.suffix]}; charset=utf-8'
