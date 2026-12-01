"""Temporary public-name catalogue UI fixture; no broker, Telegram or desktop launch."""
from pathlib import Path
import json,sys,tempfile
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root),str(root/'tests')]
from localbot.server import BotState,make_server
from localbot.alert_policy import DEFAULT_POLICY
with tempfile.TemporaryDirectory(prefix='sniper-catalog-ui-') as folder:
 state=BotState(folder);state.workspace.open=lambda port:{'status':'already_running','available':True,'running':True,'execution_enabled':False}
 names=['AA'+chr(65+i)+'/USD'+suffix for i in range(20) for suffix in ('',' (OTC)')]+['EUR/USD','EUR/USD (OTC)']
 state.telegram.policy_config=dict(DEFAULT_POLICY,watchlist=['*'],analysis_mode='research',entry_policy='next_minute',ml_enabled=False)
 state.market_watch.observe_pairs({'pairs':names,'adapter_sha256':'a'*64,'discovery':{'source':'visible_asset_menu','complete':True,'reason':'end_reached','page_origin':'https://quotex.com','page_path':'/en/demo-trade','scanned_rows':len(names)}})
 server=make_server(state,0);print(json.dumps({'port':server.server_address[1],'basis':'SYNTHETIC CATALOGUE UI FIXTURE','count':len(names)}),flush=True)
 try:server.serve_forever(poll_interval=.1)
 finally:server.server_close();state.close()
