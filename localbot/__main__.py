"""Run the local analysis bot: python -m localbot [--port 8765] [--no-browser]."""

import argparse
from pathlib import Path
from threading import Thread,Timer
import webbrowser

from .server import BotState,make_server


def main():
    parser=argparse.ArgumentParser(description='Local market analysis with passive REAL or DEMO chart observation. Broker order execution is disabled.')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parents[1]/'runtime'/'localbot')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--desktop',action='store_true',help='Open the bundled desktop workspace on the local server.')
    args=parser.parse_args()
    if not 0<=args.port<=65535:
        parser.error('port must be between 0 and 65535')
    state=BotState(args.data_dir)
    try:
        try:
            server=make_server(state,args.port)
        except OSError as exc:
            print(f'Local bot could not start: {exc}. Choose another --port.')
            return 2
        url=f'http://127.0.0.1:{server.server_address[1]}/'
        try:
            if args.desktop:
                try:result=state.workspace.open(server.server_address[1])
                except OSError:
                    print('Desktop workspace could not start.',flush=True)
                    return 3
                if result['status']!='launched':
                    print('Bundled desktop runtime is missing.',flush=True)
                    return 3
                def shutdown_on_window_close():
                    state.workspace.process.wait()
                    server.shutdown()
                Thread(target=shutdown_on_window_close,daemon=True).start()
            print(f'LOCAL CSV BOT READY: {url}',flush=True)
            print('Passive REAL or DEMO chart observation. Broker order execution is disabled. Ctrl+C or Stop ends the server.',flush=True)
            if not args.desktop and not args.no_browser:
                Timer(.3,lambda:webbrowser.open(url)).start()
            server.serve_forever(poll_interval=.2)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    finally:
        try:
            if args.desktop:state.workspace.close()
        finally:
            state.close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
