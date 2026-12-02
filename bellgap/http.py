from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .api import Operations
from .codec import MAX_BODY, decode, encode
from .schema import InputError, MissingError
from .static import read_asset
from .vault import Vault


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format_string, *args):
        if not self.server.quiet:
            super().log_message(format_string, *args)

    def deliver(self, status, payload, content_type, filename=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(payload)

    def json(self, status, value, filename=None):
        self.deliver(status, encode(value), 'application/json; charset=utf-8', filename)

    def serve_action(self, action):
        try:
            host = self.headers.get('Host', '')
            accepted = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            if self.server.server_port == 80:
                accepted.update(('localhost', '127.0.0.1'))
            origin = self.headers.get('Origin')
            if host not in accepted or (origin and origin != f'http://{host}'):
                self.json(403, {'error': '仅接受本机同源访问'})
                return
            action()
        except InputError as exc:
            self.json(422, {'error': str(exc)})
        except MissingError as exc:
            self.json(404, {'error': str(exc)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except OSError as exc:
            self.log_error('材料读写失败：%s', exc)
            self.json(500, {'error': '材料读写失败，请检查本机目录'})

    def do_GET(self):
        self.serve_action(self.read)

    def read(self):
        try:
            url = urlsplit(self.path)
            query = parse_qs(url.query, keep_blank_values=True, max_num_fields=12)
        except ValueError as exc:
            raise InputError('查询参数无效') from exc
        if url.path.startswith('/api/'):
            document = self.server.operations.read(url.path, query)
            filename = f'bellgap-{document["id"][:12]}.json' if url.path.startswith('/api/receipt/') else None
            self.json(200, document, filename)
        else:
            self.deliver(200, *read_asset(url.path))

    def do_POST(self):
        self.serve_action(self.write)

    def write(self):
        if self.headers.get_content_type() != 'application/json':
            self.json(415, {'error': '请求必须使用 JSON'})
            return
        raw_size = self.headers.get('Content-Length', '')
        if not raw_size.isascii() or not raw_size.isdecimal() or len(raw_size) > 9:
            self.json(411, {'error': '请求缺少有效长度'})
            return
        size = int(raw_size)
        if size > MAX_BODY:
            self.json(413, {'error': '请求超过材料大小上限'})
            return
        payload = self.rfile.read(size)
        if len(payload) != size:
            raise InputError('请求未完整上传')
        self.json(200, self.server.operations.write(self.path, decode(payload)))


def make_server(directory, port=8875, quiet=False):
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.operations, server.quiet = Operations(Vault(directory)), quiet
    return server
