"""Telegram transport is replaced by a local fake: no real token, recipient or network."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from pathlib import Path
from io import BytesIO
from threading import Thread,Event
import tempfile,unittest,json,http.client
from unittest.mock import patch
from localbot.telegram_alerts import TelegramAPI,TelegramAlerts,TelegramError,NoRedirect,eligible,format_alert
from localbot.server import BotState,make_server
from localbot.outcomes import OutcomeBook

STAMP=datetime(2026,10,28,14,tzinfo=timezone.utc);EPOCH=STAMP.timestamp()
FAKE_TOKEN='123456:LOCAL_FIXTURE_NOT_A_REAL_TOKEN_000000'
def view(vote='UP',stamp=STAMP,period=60):
 ctx={'context_id':'c'*64,'state':'observed','account_mode':'demo','fresh':True,'asset':'EUR/USD','otc':True,'step_seconds':period,'received_at':(stamp+timedelta(seconds=2)).isoformat()}
 data={'kind':'quotex-browser-observed','capture':{'synthetic':False},'workspace_binding':{k:ctx[k] for k in ('context_id','asset','otc','step_seconds','account_mode')}}
 s={'asset':'EUR/USD (OTC)','available_at':stamp.isoformat(),'assumptions':{'step_seconds':period},'data':data,'decision':{'vote':vote,'reasons':['consensus_with_risk_approval']},'agents':[{'agent':'technical','vote':vote,'score':1,'evidence':{'PRIVATE_ACCOUNT_AMOUNT':'DO_NOT_SEND'}}],'signal_id':'a'*64}
 return {'state':'browser_candles_analysis','price_feed_connected':True,'chart':ctx,'snapshot':s,'feed':{'last_tick':stamp.timestamp()+2}}
class FakeAPI:
 def __init__(self):self.calls=[];self.updates=[];self.fail=None
 def call(self,method,body):
  self.calls.append((method,deepcopy(body)))
  if method=='getMe':return {'id':123456,'is_bot':True,'username':'SniperLocalTestBot'}
  if method=='getUpdates':return self.updates
  if method=='getChat':return {'id':-1002408640,'type':'channel','username':'Sniper_Pro_Signals','title':'SNIPER PRO Signals'}
  if method=='getChatMember':return {'status':'administrator','can_post_messages':True}
  if self.fail:raise self.fail
  return {'message_id':42}
class TelegramTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.api=FakeAPI();self.clock=EPOCH-1;self.value=view();self.alerts=TelegramAlerts(lambda:self.value,Path(self.temp.name),lambda token:self.api,lambda:self.clock,False);self.alerts.presentation={"photos_enabled":False,"timezone":"UTC","broker_url":""};self.addCleanup(self.alerts.close)
 def pair(self):
  self.alerts.connect(FAKE_TOKEN);code=self.alerts.code;self.api.updates=[{'message':{'chat':{'type':'private','id':7654321},'from':{'id':7654321,'is_bot':False},'date':int(self.clock),'text':'/start '+code}}];self.alerts.pair()
 def activate(self,abstain=False):
  self.pair();self.alerts.settings(True,abstain);self.clock=EPOCH+2
 def sends(self):return [body for method,body in self.api.calls if method=='sendMessage']
 def test_transient_local_source_failure_recovers_with_existing_delivery_settings(self):
  self.activate()
  provider=self.alerts.provider
  events=[]
  self.alerts.health_event=lambda *args:events.append(args)
  self.alerts.provider=lambda:(_ for _ in ()).throw(OSError('fixture outage'))
  self.alerts.poll_once()
  self.assertTrue(self.alerts.enabled)
  self.assertFalse(self.sends())
  self.alerts.provider=provider
  self.alerts.poll_once()
  self.assertFalse(self.sends())
  self.clock+=5
  self.alerts.poll_once()
  self.assertIn(('bot','recovered','feed'),events)
  self.assertEqual(len(self.sends()),1)
 def test_disabled_default_has_no_calls_thread_or_credentials_on_disk(self):
  self.alerts.poll_once();self.assertFalse(self.alerts.status()['enabled']);self.assertFalse(self.api.calls);self.assertIsNone(self.alerts.thread);self.assertFalse(list(Path(self.temp.name).iterdir()))
 def test_verified_bot_does_not_send_until_explicit_private_pair_and_enable(self):
  self.alerts.connect(FAKE_TOKEN);self.alerts.poll_once();self.assertFalse(self.sends());self.assertIn('/start ',self.alerts.status()['pair_command']);self.assertNotIn(FAKE_TOKEN,json.dumps(self.alerts.status()))
 def test_pairing_rejects_old_group_mismatched_or_missing_challenge(self):
  self.alerts.connect(FAKE_TOKEN);code=self.alerts.code
  base={'chat':{'type':'private','id':5},'from':{'id':5,'is_bot':False},'date':int(self.clock),'text':'/start '+code}
  for change in ({'date':int(self.clock)-4},{'text':'/start'},{'chat':{'type':'group','id':-5}},{'from':{'id':6,'is_bot':False}}):
   self.api.updates=[{'message':dict(base,**change)}]
   with self.assertRaisesRegex(TelegramError,'not_found'):self.alerts.pair()
 def test_pairing_does_not_guess_between_two_private_chats(self):
  self.alerts.connect(FAKE_TOKEN)
  self.api.updates=[{'message':{'chat':{'type':'private','id':i},'from':{'id':i,'is_bot':False},'date':int(self.clock),'text':'/start '+self.alerts.code}} for i in (5,6)]
  with self.assertRaisesRegex(TelegramError,'ambiguous'):self.alerts.pair()
 def test_pairing_expires_without_sending_any_message(self):
  self.alerts.connect(FAKE_TOKEN);self.clock+=301
  with self.assertRaisesRegex(TelegramError,'expired'):self.alerts.pair()
  self.assertFalse(self.sends())
 def test_live_directional_bar_sends_once_even_after_signal_digest_correction(self):
  self.activate();self.alerts.poll_once();self.value['snapshot']['signal_id']='b'*64;self.alerts.poll_once();self.assertEqual(len(self.sends()),1);self.assertEqual(self.alerts.status()['state'],'telegram_api_accepted');text=self.sends()[0]['text'];self.assertIn('SNIPER PRO · Quotex AI Signals',text);self.assertIn('14:00',text);self.assertIn('♻️ 1.ª GALE ×2',text);self.assertNotIn('♻️ 2.ª GALE ×3',text);self.assertNotIn('DO_NOT_SEND',text);self.assertNotIn(FAKE_TOKEN,text)
 def test_abstention_is_silent_by_default_and_can_be_opted_in(self):
  self.value=view('ABSTAIN');self.activate();self.alerts.poll_once();self.assertFalse(self.sends());self.alerts.settings(True,True);self.alerts.poll_once();self.assertEqual(len(self.sends()),1);self.assertIn('امتناع',self.sends()[0]['text'])
 def test_old_current_bar_is_not_replayed_after_enabling(self):
  self.pair();self.clock=EPOCH+2;self.alerts.settings(True,False);self.alerts.poll_once();self.assertFalse(self.sends())
 def test_stale_forming_csv_unknown_and_mismatched_views_never_send(self):
  self.activate();base=deepcopy(self.value)
  cases=[]
  for group,key,value in [('chart','fresh',False),('chart','account_mode','real'),('chart','account_mode','unknown'),('chart','asset','USD/JPY'),('chart','otc',False),('chart','step_seconds',300),('snapshot','available_at',(STAMP+timedelta(seconds=60)).isoformat())]:
   v=deepcopy(base);v[group][key]=value;cases.append(v)
  v=deepcopy(base);v['snapshot']['data']['kind']='synthetic';cases.append(v)
  v=deepcopy(base);v['snapshot']['data']['capture']['synthetic']=True;cases.append(v)
  v=deepcopy(base);v['feed']['last_tick']-=11;cases.append(v)
  v=deepcopy(base);v['snapshot']['data']['workspace_binding']['context_id']='x';cases.append(v)
  for v in cases:self.value=v;self.alerts.poll_once()
  self.assertFalse(self.sends());self.value=base;self.clock+=91;self.alerts.poll_once();self.assertFalse(self.sends())
 def test_timeout_is_unknown_and_never_retried_for_same_bar(self):
  self.activate();self.api.fail=TelegramError('telegram_delivery_unknown');self.alerts.poll_once();self.alerts.poll_once();self.assertEqual(len(self.sends()),1);self.assertEqual(self.alerts.status()['state'],'telegram_delivery_unknown')
 def test_rate_limit_waits_before_any_next_bar_or_test_message(self):
  self.activate();self.api.fail=TelegramError('telegram_rate_limited',120);self.alerts.poll_once();self.clock=EPOCH+62;self.value=view(stamp=STAMP+timedelta(seconds=60));self.alerts.poll_once();self.assertEqual(len(self.sends()),1)
  with self.assertRaisesRegex(TelegramError,'rate_limited'):self.alerts.test_message()
 def test_forbidden_disables_automatic_delivery(self):
  self.activate();self.api.fail=TelegramError('telegram_forbidden');self.alerts.poll_once();self.assertFalse(self.alerts.status()['enabled'])
 def test_persisted_dedup_is_hashed_and_startup_is_still_disabled(self):
  self.activate();self.alerts.poll_once();text=(Path(self.temp.name)/'attempted-bars.json').read_text();self.assertNotIn(FAKE_TOKEN,text);self.assertNotIn('7654321',text);self.assertNotIn('EUR',text);self.assertEqual(len(json.loads(text)[0]),64)
  other=TelegramAlerts(lambda:self.value,Path(self.temp.name),lambda token:self.api,lambda:self.clock,False);self.addCleanup(other.close);self.assertEqual(other.sent,self.alerts.sent);self.assertFalse(other.enabled);self.assertIsNone(other.api)
 def test_test_message_requires_pair_is_distinct_and_does_not_enable(self):
  with self.assertRaises(TelegramError):self.alerts.test_message()
  self.pair();self.alerts.test_message();self.assertFalse(self.alerts.enabled);self.assertIn('ليس إشارة',self.sends()[0]['text'])
  with self.assertRaisesRegex(TelegramError,'cooldown'):self.alerts.test_message()
 def test_test_preview_has_signal_layout_but_is_explicitly_synthetic(self):
  self.pair();self.alerts.test_message();text=self.sends()[0]['text']
  self.assertIn('TEST',text);self.assertIn('ليس إشارة تداول',text);self.assertIn('اصطناعي',text);self.assertIn('BUY',text);self.assertIn(':00',text);self.assertNotIn('RSI',text);self.assertNotIn('DO_NOT_SEND',text);self.assertFalse(self.alerts.enabled);self.assertFalse(self.alerts.sent)
 def test_disable_and_close_prevent_future_delivery(self):
  self.activate();self.alerts.settings(False,False);self.alerts.poll_once();self.assertFalse(self.sends());self.alerts.close();self.assertIsNone(self.alerts.api)
 def test_settings_and_unpaired_enable_are_strict(self):
  with self.assertRaisesRegex(TelegramError,'pair_required'):self.alerts.settings(True,False)
  with self.assertRaisesRegex(TelegramError,'invalid_settings'):self.alerts.settings('true',False)
 def test_private_destination_is_exact_and_api_does_not_set_parse_mode(self):
  self.activate();self.alerts.poll_once();body=self.sends()[0];self.assertEqual(body['chat_id'],7654321);self.assertNotIn('parse_mode',body);self.assertNotIn('token',body)
 def test_verified_channel_mirrors_signal_without_replacing_private_destination(self):
  self.activate();status=self.alerts.configure_channel('https://t.me/Sniper_Pro_Signals')
  self.assertTrue(status['channel']['configured']);self.assertFalse(status['channel']['enabled'])
  self.alerts.channel_settings(True);self.alerts.poll_once()
  bodies=self.sends();self.assertEqual([body['chat_id'] for body in bodies],[7654321,-1002408640])
  self.assertEqual(bodies[0]['text'],bodies[1]['text']);self.assertNotIn(FAKE_TOKEN,(Path(self.temp.name)/'channel-destination.json').read_text())
  public=json.dumps(self.alerts.status());self.assertNotIn('-1002408640',public);self.assertNotIn(FAKE_TOKEN,public)
 def test_channel_requires_post_permission_and_test_is_explicit(self):
  self.pair();self.alerts.configure_channel('@Sniper_Pro_Signals');self.alerts.test_channel()
  self.assertIn('TEST CHANNEL',self.sends()[-1]['text']);self.assertFalse(self.alerts.channel_status()['enabled'])
  original=self.api.call
  def denied(method,body):
   if method=='getChatMember':return {'status':'member'}
   return original(method,body)
  self.api.call=denied
  with self.assertRaisesRegex(TelegramError,'admin_required'):self.alerts.configure_channel('@Sniper_Pro_Signals')
 def test_channel_reuses_photo_accepted_by_telegram(self):
  self.activate()
  self.alerts.configure_channel('@Sniper_Pro_Signals')
  self.alerts.channel_settings(True)
  file_id='telegram_photo_valid_ID_123'
  photo=b'\x89PNG\r\n\x1a\nfixture'
  original=self.api.call
  def accepts_photo(method,body):
   result=original(method,body)
   return dict(result,photo=[{'file_id':file_id}]) if method=='sendPhoto' else result
  self.api.call=accepts_photo
  self.alerts._send('fixture signal',photo)
  sends=[body for method,body in self.api.calls if method=='sendPhoto']
  self.assertEqual([body['photo'] for body in sends],[photo,file_id])
  self.assertEqual(self.alerts.channel_status()['state'],'telegram_channel_api_accepted')
 def test_channel_failure_does_not_cancel_private_signal(self):
  self.activate();self.alerts.configure_channel('@Sniper_Pro_Signals');self.alerts.channel_settings(True);original=self.api.call
  def channel_fails(method,body):
   if method in ('sendMessage','sendPhoto') and body.get('chat_id')==-1002408640:raise TelegramError('telegram_forbidden')
   return original(method,body)
  self.api.call=channel_fails;self.alerts.poll_once()
  self.assertEqual(len(self.sends()),1);self.assertEqual(self.sends()[0]['chat_id'],7654321)
  self.assertTrue(self.alerts.enabled);self.assertFalse(self.alerts.channel_status()['enabled'])
 def test_rate_limited_channel_retries_only_that_destination_before_entry(self):
  self.activate()
  self.alerts.outcomes=OutcomeBook(Path(self.temp.name))
  self.value['snapshot']['planned_entry_at']=(STAMP+timedelta(seconds=60)).isoformat()
  self.value['snapshot']['alert_policy']={'entry_policy':'next_minute','duration_seconds':60}
  self.alerts.configure_channel('@Sniper_Pro_Signals');self.alerts.channel_settings(True)
  original=self.api.call
  attempts=[]
  def throttle_once(method,body):
   if method=='sendMessage' and body['chat_id']<0:
    attempts.append(dict(body))
    if len(attempts)==1:raise TelegramError('telegram_rate_limited',4)
   return original(method,body)
  self.api.call=throttle_once
  self.alerts.poll_once()
  row=self.alerts.outcomes.rows[0]
  self.assertIsNone(row['channel_message_id'])
  self.assertEqual(row['bot_accepted_at'],(STAMP+timedelta(seconds=2)).isoformat())
  self.assertIsNone(row['channel_accepted_at'])
  self.alerts.poll_once()
  self.assertEqual(len(attempts),1)
  self.clock+=5
  self.alerts.poll_once()
  self.alerts.poll_once()
  self.assertEqual(attempts,[attempts[0],attempts[0]])
  self.assertEqual(len([s for s in self.sends() if s['chat_id']>0]),1)
  self.assertEqual(row['channel_message_id'],42)
  self.assertEqual(row['channel_accepted_at'],(STAMP+timedelta(seconds=7)).isoformat())
  self.assertEqual(OutcomeBook(Path(self.temp.name)).rows[0]['channel_delivery'],{'state':'api_accepted'})

 def test_uncertain_or_expired_channel_delivery_is_never_replayed(self):
  self.activate()
  self.alerts.outcomes=OutcomeBook(Path(self.temp.name))
  snapshot=self.value['snapshot']
  snapshot.update(planned_entry_at=(STAMP+timedelta(seconds=60)).isoformat(),
                  alert_policy={'entry_policy':'next_minute','duration_seconds':60})
  self.alerts.configure_channel('@Sniper_Pro_Signals');self.alerts.channel_settings(True)
  original=self.api.call
  attempts=[]
  def channel_times_out(method,body):
   if method=='sendMessage' and body['chat_id']<0:
    attempts.append(body)
    raise TelegramError('telegram_delivery_unknown')
   return original(method,body)
  self.api.call=channel_times_out
  self.alerts.poll_once()
  row=self.alerts.outcomes.rows[0]
  self.assertEqual(row['channel_delivery'],{'state':'telegram_delivery_unknown'})
  self.clock+=10
  self.alerts.poll_once()
  self.assertEqual(len(attempts),1)
  row['channel_delivery']={'state':'telegram_rate_limited','retry_at':EPOCH+53,
                           'chat_id':-1002408640,'photo_file_id':None}
  self.clock=EPOCH+54
  self.alerts.poll_once()
  self.assertEqual(len(attempts),1)
  self.assertEqual(row['channel_delivery'],{'state':'expired'})
 def test_background_worker_sends_without_a_browser_poll_or_manual_send(self):
  delivered=Event();original=self.api.call
  def call(method,body):
   result=original(method,body)
   if method=='sendMessage':delivered.set()
   return result
  self.api.call=call;self.alerts.background=True;self.activate()
  self.assertTrue(delivered.wait(4),'background worker never processed the new closed-bar fixture')
  self.assertEqual(len(self.sends()),1)

class TransportTests(unittest.TestCase):
 def test_token_and_methods_are_allowlisted(self):
  for token in ('abc','https://bad.invalid','123456:short',FAKE_TOKEN+'/getMe'):
   with self.assertRaises(TelegramError):TelegramAPI(token)
  with self.assertRaisesRegex(TelegramError,'method_rejected'):TelegramAPI(FAKE_TOKEN).call('deleteWebhook',{})
 def test_transport_post_target_and_sanitized_errors(self):
  api=TelegramAPI(FAKE_TOKEN)
  with patch.object(api._opener,'open',return_value=BytesIO(b'{"ok":true,"result":{"message_id":1}}')) as opened:
   self.assertEqual(api.call('sendMessage',{'text':'fixture','chat_id':1})['message_id'],1);request=opened.call_args.args[0];self.assertEqual(request.get_method(),'POST');self.assertTrue(request.full_url.startswith('https://api.telegram.org/bot'));self.assertEqual(opened.call_args.kwargs['timeout'],8)
  with patch.object(api._opener,'open',return_value=BytesIO(json.dumps({'ok':False,'error_code':401,'description':FAKE_TOKEN}).encode())):
   with self.assertRaises(TelegramError) as raised:api.call('getMe',{})
   self.assertNotIn(FAKE_TOKEN,str(raised.exception));self.assertEqual(raised.exception.code,'telegram_unauthorized')
 def test_redirect_is_never_followed(self):
  with self.assertRaisesRegex(TelegramError,'redirect_rejected'):NoRedirect().redirect_request(None,None,None,None,None,None)
 def test_only_specific_matching_edit_error_means_the_result_already_exists(self):
  api=TelegramAPI(FAKE_TOKEN)
  for method,description,expected in (
   ('editMessageText','Bad Request: message is not modified: same content','telegram_message_unchanged'),
   ('editMessageCaption','Bad Request: message to edit not found','telegram_bad_request'),
   ('sendMessage','Bad Request: message is not modified','telegram_bad_request'),
  ):
   reply={'ok':False,'error_code':400,'description':description}
   with patch.object(api._opener,'open',return_value=BytesIO(json.dumps(reply).encode())):
    with self.assertRaises(TelegramError) as raised:api.call(method,{})
    self.assertEqual(raised.exception.code,expected)

class TelegramHTTP(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.state=BotState(self.temp.name);self.api=FakeAPI();self.state.telegram.api_factory=lambda _:self.api;self.server=make_server(self.state,0);self.port=self.server.server_address[1];self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True);self.thread.start()
 def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join(3);self.state.close();self.temp.cleanup()
 def request(self,route,body,authorized=True):
  conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5);origin=f'http://127.0.0.1:{self.port}';headers={'Content-Type':'application/json','Origin':origin,'X-Local-Token':self.state.token if authorized else 'x'*64}
  try:
   conn.request('POST','/api/telegram/'+route,json.dumps(body),headers);r=conn.getresponse();return r.status,json.loads(r.read())
  finally:conn.close()
 def test_all_settings_and_status_require_local_session(self):
  for route in ('status','connect','pair','settings','test','disconnect','channel/verify','channel/settings','channel/test'):self.assertEqual(self.request(route,{},False)[0],403)
  self.assertFalse(self.api.calls)
 def test_http_connect_redacts_secret_and_extra_fields_are_rejected(self):
  status,v=self.request('connect',{'token':FAKE_TOKEN});self.assertEqual(status,200);self.assertTrue(v['configured']);self.assertNotIn(FAKE_TOKEN,json.dumps(v));self.assertFalse(v['enabled']);self.assertEqual(self.request('settings',{'enabled':True,'include_abstentions':False})[0],400);self.assertEqual(self.request('status',{'token':FAKE_TOKEN})[0],400)
 def test_disconnect_forgets_credentials_and_never_sends(self):
  self.request('connect',{'token':FAKE_TOKEN});status,v=self.request('disconnect',{});self.assertEqual(status,200);self.assertFalse(v['configured']);self.assertFalse(v['paired']);self.assertEqual([m for m,_ in self.api.calls],['getMe'])
 def test_http_channel_verify_enable_and_test(self):
  _,connected=self.request('connect',{'token':FAKE_TOKEN});code=connected['pair_command'].split()[-1]
  self.api.updates=[{'message':{'chat':{'type':'private','id':7654321},'from':{'id':7654321,'is_bot':False},'date':int(self.state.telegram.clock()),'text':'/start '+code}}]
  self.assertEqual(self.request('pair',{})[0],200)
  status,value=self.request('channel/verify',{'channel':'https://t.me/Sniper_Pro_Signals'});self.assertEqual(status,200);self.assertTrue(value['channel']['configured'])
  self.assertTrue(self.request('channel/settings',{'enabled':True})[1]['channel']['enabled'])
  self.assertEqual(self.request('channel/test',{})[0],200)
if __name__=='__main__':unittest.main()
