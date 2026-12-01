"""Isolated visual lab HTTP fixture. Synthetic data only; no external transport."""
from pathlib import Path
import argparse,json,sys,tempfile
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root),str(root/'tests')]
from localbot.server import BotState,make_server
from localbot.visual_mock import VisualMock
from localbot.alert_policy import DEFAULT_POLICY
from test_visual_mock import SyntheticSource

parser=argparse.ArgumentParser();parser.add_argument('--direction',choices=('UP','DOWN','NATURAL'),default='NATURAL');args=parser.parse_args()
with tempfile.TemporaryDirectory(prefix='sniper-visual-http-') as folder:
 state=BotState(folder)
 if args.direction!='NATURAL':
  state.visual_mock.close();state.visual_mock=VisualMock(Path(folder)/'fixture-lab',lambda:dict(DEFAULT_POLICY,analysis_mode='indicators'),lambda:SyntheticSource(args.direction))
 server=make_server(state,0)
 print(json.dumps({'port':server.server_address[1],'basis':'SYNTHETIC FIXTURE ONLY','direction':args.direction}),flush=True)
 try:server.serve_forever(poll_interval=.1)
 finally:server.server_close();state.close()
