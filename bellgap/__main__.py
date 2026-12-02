import argparse
from pathlib import Path

from .checks import check_cases
from .http import make_server


def main():
    parser = argparse.ArgumentParser(description='鸣隙告警演练台')
    parser.add_argument('--data', type=Path, default=Path('.bellgap-data'), help='本机档案位置')
    parser.add_argument('--port', type=int, default=8875, help='环回监听端口')
    parser.add_argument('--check', metavar='WORKFLOW', help='运行内置工作流探针，all 检查全部')
    options = parser.parse_args()
    if options.check:
        check_cases(options.check)
        return
    with make_server(options.data, options.port) as server:
        print(f'鸣隙已监听 http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
