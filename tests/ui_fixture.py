"""Isolated synthetic broker-frame + fake Telegram fixture; no external network."""
from pathlib import Path
from datetime import timedelta,datetime,timezone
import sys,json,tempfile
from copy import deepcopy
root=Path(__file__).resolve().parents[1];work=root/'runtime/qa';work.mkdir(parents=True,exist_ok=True)
sys.path[:0]=[str(root),str(root/'tests')]
from localbot.server import BotState,BotHandler,make_server
from localbot.live_feed import LiveFeed
from localbot.market_watch import MarketWatch
from test_telegram import FakeAPI
from test_auto_trade_channel import SecondAPI
import test_live_feed as feeds
case=feeds.BrowserFeedTests();case.setUp()
state=BotState(tempfile.mkdtemp(prefix='v06-fixture-',dir=work));fake=FakeAPI();clock=[feeds.NOW.timestamp()-3];bar_index=[0];pair_calls=[0];offline=[False]
class FixturePayout:
 bps=9000
 def check(self,asset,duration=None,now=None):
  allowed=self.bps>=7001
  return {'allowed':allowed,'reason':'payout_allowed' if allowed else 'payout_below_minimum','minimum_payout_bps':7001,'is_winning_probability':False,'quote':{'asset':asset,'duration_seconds':duration or 60,'payout_bps':self.bps,'basis':'SYNTHETIC_FIXTURE_ONLY'}}
 def status(self,now=None):return self.check('EUR/USD (OTC)')
state.payout_guard=FixturePayout()
state.chart_binding=case.binding;state.live_feed=LiveFeed(case.binding,state.root/'primary',account_modes=('demo','real'));state.market_watch=MarketWatch(case.binding,state.root/'watch')
state.smart_touch.binding=case.binding;state.smart_touch.clock=lambda:clock[0]
from localbot.pair_switch import PairSwitch
state.pair_switch=PairSwitch(state.market_watch.inventory)
def refresh():
 now=feeds.NOW+timedelta(minutes=bar_index[0]);clock[0]=now.timestamp();case.chart=case.binding.update(case.context,now)
 if offline[0]:state.live_feed.current=None;state.market_watch.invalidate();return
 base=deepcopy(case.payload);base['context_id']=case.chart['context_id'];base['last_tick']=now.timestamp();base['bars']=[dict(b,time=b['time']+bar_index[0]*60) for b in base['bars']]
 base['symbol']=case.context['asset'].replace('/','')+('_otc' if case.context['otc'] else '')
 for bar in base['bars']:bar['high']=float(bar['open'])+.0003;bar['low']=float(bar['open'])-.0001
 state.live_feed.update(base,now)
 a=deepcopy(base);a.pop('adapter_sha256');b=deepcopy(a);b['symbol']='USDJPY' if a['symbol']!='USDJPY' else 'EURUSD_otc'
 for book in (a,b):book['live']={'time':int(now.timestamp())//60*60,'open':1.01,'high':1.012,'low':1.009,'close':1.011,'last_tick':now.timestamp(),'complete_open_observed':False}
 state.market_watch.update({'context_id':case.chart['context_id'],'adapter_sha256':'a'*64,'books':[a,b],'catalog':['EUR/USD (OTC)','USD/JPY','CAD/CHF (OTC)']},now)
def workspace():
 now=feeds.NOW+timedelta(minutes=bar_index[0]);base={'chart':case.binding.view(now),'state':'waiting','snapshot':None,'agents':[],'price_feed_connected':False}
 v=state.live_feed.overlay(base,now);v['watch_views']=state.market_watch.views(now);return v
state.workspace_analysis=workspace;state.telegram.provider=workspace
def call(method,body):
 if method=='getUpdates':
  pair_calls[0]+=1
  if pair_calls[0]>1:fake.updates=[{'message':{'chat':{'type':'private','id':7654321},'from':{'id':7654321,'is_bot':False},'date':int(clock[0]),'text':'/start '+str(state.telegram.code)}}]
 result=FakeAPI.call(fake,method,body)
 if method in ('editMessageCaption','editMessageText'):return {'message_id':body['message_id']}
 if method in ('sendPhoto','sendMessage'):return {'message_id':len(fake.calls)+100}
 return result
fake.call=call;state.telegram.api_factory=lambda _:fake;state.telegram.clock=lambda:clock[0];state.telegram.background=False
# This fixture checks session controls independently of the outcome-window scheduler.
state.telegram.serial_signals=False
second=SecondAPI()
def second_call(method,body):
 if method=='getUpdates':
  second.updates=[{'message':{'chat':{'type':'private','id':8000002},'from':{'id':8000002,'is_bot':False},
                              'date':int(clock[0]),'text':'/start '+str(state.auto_trade_channel.telegram.code)}}]
 return SecondAPI.call(second,method,body)
second.call=second_call;state.auto_trade_channel.telegram.api_factory=lambda _:second;state.auto_trade_channel.telegram.clock=lambda:clock[0]
refresh();clock[0]-=3
real_overview=state.market_overview
def fixture_overview(preview=None):
 value=real_overview(preview);value['server_time']=datetime.fromtimestamp(clock[0],timezone.utc).isoformat();return value
state.market_overview=fixture_overview
class FixtureHandler(BotHandler):
 def do_GET(self):
  if self.path=='/_fixture/bot2':return self._response(200,{'messages':[
   {'method':method,'text':body.get('caption',body.get('text')),'png':body.get('photo',b'').startswith(b'\x89PNG')}
   for method,body in second.calls if method in ('sendMessage','sendPhoto')]})
  if self.path=='/_fixture/status':return self._response(200,{'fixture':'SYNTHETIC ONLY','messages':[{'method':m,'text':b.get('caption',b.get('text')),'png':b.get('photo',b'').startswith(b'\x89PNG')} for m,b in fake.calls if m in ('sendPhoto','sendMessage')]})
  return super().do_GET()
 def do_POST(self):
  if self.path in ('/_fixture/next','/_fixture/repeat','/_fixture/offline','/_fixture/restart-telegram','/_fixture/payout-below','/_fixture/payout-allowed','/_fixture/real-observation','/_fixture/change-chart-pair'):
   if not self._host_allowed() or self.headers.get('X-Local-Token')!=state.token or self.headers.get('Origin')!=f'http://127.0.0.1:{self.server.server_address[1]}':return self._response(403,{})
   self.rfile.read(int(self.headers.get('Content-Length','0')))
   if self.path=='/_fixture/restart-telegram':
    from localbot.telegram_alerts import TelegramAlerts
    from localbot.telegram_vault import TelegramVault
    state.telegram.close();state.telegram=TelegramAlerts(workspace,state.root/'telegram',api_factory=lambda _:fake,clock=lambda:clock[0],background=False,vault=TelegramVault(state.root/'telegram/private'),outcomes=__import__('localbot.outcomes',fromlist=['OutcomeBook']).OutcomeBook(state.root/'telegram'))
    return self._response(200,{'restored':True})
   if self.path=='/_fixture/next':bar_index[0]+=1
   if self.path=='/_fixture/payout-below':state.payout_guard.bps=7000
   if self.path=='/_fixture/payout-allowed':state.payout_guard.bps=9000
   if self.path=='/_fixture/offline':offline[0]=True
   if self.path=='/_fixture/real-observation':case.context['account_mode']='real'
   if self.path=='/_fixture/change-chart-pair':
    changed=case.context['asset']=='EUR/USD'
    case.context.update(asset='USD/JPY' if changed else 'EUR/USD',otc=not changed)
   refresh()
   if self.path in ('/_fixture/real-observation','/_fixture/offline'):
    cash={'state':'observed','account_mode':'real','balance':'7.47','currency':'$','basis':'visible_account_badge'}
    state.smart_touch.update_account({'context_id':case.chart['context_id'],'observation':None if offline[0] else cash,'adapter_sha256':'a'*64})
   state.telegram.poll_once();return self._response(200,{})
  return super().do_POST()
server=make_server(state,0);server.RequestHandlerClass=FixtureHandler;(work/'v06-qa-port.txt').write_text(str(server.server_address[1]));print('SYNTHETIC V06 FIXTURE READY',flush=True)
try:server.serve_forever(poll_interval=.1)
finally:server.server_close();state.close();case.tearDown()
