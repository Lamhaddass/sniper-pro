"""Count/time delivery contracts on synthetic prices and fake Telegram only."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from threading import Event,Thread
from unittest.mock import patch
import json,tempfile,time,unittest
from localbot.signal_session import SignalSession,validate_delivery
from localbot.telegram_alerts import TelegramAlerts,TelegramError
from localbot.signal_presentation import caption
from localbot.outcomes import OutcomeBook
import test_telegram as fixture
import test_alert_policy as policies

class SessionBookTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.now=1000.;self.book=SignalSession(self.root,lambda:self.now);self.policy=dict(policies.DEFAULT_POLICY,watchlist=['*']);self.identity='f'*64
 def start(self,count=5,runtime=0):return self.book.start(self.policy,{'max_signals':count,'runtime_seconds':runtime},self.identity)
 def test_validation_is_strict_and_unlimited_is_explicit(self):
  for value in ({'max_signals':True,'runtime_seconds':0},{'max_signals':-1,'runtime_seconds':0},{'max_signals':101,'runtime_seconds':0},{'max_signals':5,'runtime_seconds':1},{'max_signals':5,'runtime_seconds':True},{'max_signals':0,'runtime_seconds':0,'token':'notallowed'}):
   with self.assertRaises(ValueError):validate_delivery(value)
  self.assertEqual(validate_delivery({'max_signals':0,'runtime_seconds':0}),{'max_signals':0,'runtime_seconds':0});self.assertFalse(list(self.root.iterdir()))
 def test_capacity_reserved_before_delivery_and_receipts_are_idempotent(self):
  self.start(1);self.book.reserve('a'*64);self.assertEqual(self.book.status()['session']['counts']['used'],1)
  with self.assertRaises(ValueError):self.book.reserve('b'*64)
  self.book.finish('a'*64,'accepted',1);self.book.finish('a'*64,'accepted',1);s=self.book.status()['session'];self.assertEqual(s['counts']['accepted'],1);self.assertEqual(s['state'],'LIMIT_REACHED')
  with self.assertRaises(ValueError):self.book.finish('a'*64,'rejected')
 def test_confirmed_rejection_releases_slot_and_unknown_consumes_it(self):
  self.start(1);self.book.reserve('a'*64);self.book.finish('a'*64,'rejected');self.assertEqual(self.book.status()['session']['remaining_count'],1);self.book.reserve('b'*64);self.book.finish('b'*64,'unknown');self.assertEqual(self.book.status()['session']['remaining_count'],0)
 def test_pending_restart_is_unknown_and_never_a_fresh_slot(self):
  self.start(1);self.book.reserve('a'*64);other=SignalSession(self.root,lambda:self.now);s=other.status()['session'];self.assertEqual(s['counts']['unknown'],1);self.assertEqual(s['state'],'LIMIT_REACHED')
  with self.assertRaises(ValueError):other.resume(self.policy,{'max_signals':1,'runtime_seconds':0},self.identity)
 def test_pause_resume_preserves_original_deadline_count_and_id(self):
  self.start(5,1800);self.book.reserve('a'*64);self.book.finish('a'*64,'accepted',9);before=self.book.status()['session'];self.book.pause();self.now+=100;self.book.resume(self.policy,before['config'],self.identity);after=self.book.status()['session'];self.assertEqual((before['id'],before['deadline'],before['counts']),(after['id'],after['deadline'],after['counts']));self.assertEqual(after['remaining_seconds'],1700)
 def test_time_limit_and_changed_policy_or_destination_cannot_be_resumed(self):
  self.start(5,1800);self.book.pause()
  for policy,identity in [(dict(self.policy,indicators=['EMA']),'f'*64),(self.policy,'e'*64)]:
   with self.assertRaises(ValueError):self.book.resume(policy,{'max_signals':5,'runtime_seconds':1800},identity)
  self.now+=1800
  with self.assertRaises(ValueError):self.book.resume(self.policy,{'max_signals':5,'runtime_seconds':1800},self.identity)
  self.assertEqual(self.book.status()['session']['state'],'TIME_REACHED')
 def test_new_session_archives_previous_counts_without_erasing_history(self):
  old=self.start()['session']['id'];self.book.reserve('a'*64);self.book.finish('a'*64,'accepted',3);self.book.pause();self.start(20);archived=json.loads((self.root/'signal-sessions'/(old+'.json')).read_text());self.assertEqual(archived['session']['counts']['accepted'],1);self.assertNotEqual(self.book.status()['session']['id'],old)
 def test_invalid_or_failed_storage_blocks_without_overwriting_old_bytes(self):
  self.start();before=self.book.path.read_bytes()
  with patch('localbot.signal_session.os.replace',side_effect=OSError('disk full')):
   with self.assertRaises(ValueError):self.book.reserve('a'*64)
  self.assertFalse(self.book.status()['ready']);self.assertEqual(self.book.path.read_bytes(),before);self.book.path.write_text('{bad');other=SignalSession(self.root);self.assertFalse(other.status()['ready']);self.assertEqual(other.path.read_text(),'{bad')

class DeliveryIntegration(unittest.TestCase):
 setUp=fixture.TelegramTests.setUp
 pair=fixture.TelegramTests.pair
 sends=fixture.TelegramTests.sends
 def policy(self):return dict(policies.DEFAULT_POLICY,watchlist=['*'],analysis_mode='indicators',entry_policy='next_minute',ml_enabled=False)
 def control(self,count=5,runtime=0,new=True):return self.alerts.confirm_session({'policy':self.policy(),'delivery':{'max_signals':count,'runtime_seconds':runtime},'new_session':new})
 def start(self,count=5,runtime=0):self.pair();self.value=policies.source();self.control(count,runtime)
 def tick(self,index,prices=()):
  self.clock=fixture.EPOCH+index*60+2;self.value=policies.source(fixture.STAMP+timedelta(minutes=index));self.value['snapshot']['signal_id']=f'{index+1:064x}';self.value['snapshot']['data']['sha256']='a'*64
  self.value['snapshot']['chart']=[
   {'time':(fixture.STAMP+timedelta(minutes=i)).isoformat(),'open':op,'close':cl,
    'low':min(op,cl),'high':max(op,cl)} for i,(op,cl) in enumerate(prices,1)]
  self.alerts.poll_once()
 def test_serial_direct_win_waits_one_bar_before_next_eligible_signal(self):
  self.alerts.outcomes=OutcomeBook(Path(self.temp.name));self.alerts.serial_signals=True
  self.start(0)
  self.tick(0);self.tick(1)
  self.assertEqual(len(self.sends()),1)
  self.assertEqual(self.alerts.status()['diagnostic']['state'],'alert_waiting_direct')
  self.tick(2,[(1,2)])
  self.assertEqual(len(self.sends()),1)
  self.assertEqual(self.alerts.status()['diagnostic']['state'],'alert_post_win_cooldown')
  self.tick(3,[(1,2)])
  self.assertEqual(len(self.sends()),2)
  self.assertEqual(self.alerts.outcomes.rows[0]['stages'][0]['state'],'WIN')
 def test_serial_direct_loss_closes_cycle_immediately_on_gale_one_win(self):
  self.alerts.outcomes=OutcomeBook(Path(self.temp.name));self.alerts.serial_signals=True
  self.start(0)
  self.tick(0);self.tick(1);self.tick(2,[(2,1)]);self.tick(3,[(2,1),(1,2)])
  self.assertEqual(self.alerts.outcomes.rows[0]['stages'][1]['state'],'WIN')
  self.assertEqual(len(self.alerts.outcomes.rows[0]['stages']),2)
  self.assertEqual(self.alerts.outcomes.rows[0]['state'],'WIN')
  self.assertEqual(len(self.sends()),2)
 def test_full_loss_blocks_same_pair_and_requests_rotation_before_next_signal(self):
  self.alerts.outcomes=OutcomeBook(Path(self.temp.name));self.alerts.serial_signals=True
  self.start(0);self.tick(0);self.tick(1);self.tick(2,[(2,1)]);self.tick(3,[(2,1),(2,1)])
  self.assertEqual(len(self.sends()),1);self.assertEqual(self.alerts.outcomes.rows[0]['state'],'LOSS')
  self.assertEqual(self.alerts.status()['diagnostic']['state'],'alert_rotate_after_loss')
 def test_every_requested_finite_limit_stops_exactly_and_has_no_extra_send(self):
  self.pair()
  for count in (1,5,10,20,30,40,50,60,70,80,90,100):
   with self.subTest(limit=count):
    self.clock+=60;self.control(count);start=int((self.clock-fixture.EPOCH)//60)+1;prior=len(self.sends())
    for i in range(start,start+count+2):self.tick(i)
    s=self.alerts.status();self.assertEqual(len(self.sends())-prior,count);self.assertEqual(s['delivery']['session']['counts']['accepted'],count);self.assertFalse(s['enabled']);self.assertEqual(s['delivery']['session']['state'],'LIMIT_REACHED')
 def test_unlimited_sends_beyond_one_hundred_until_manual_off(self):
  self.start(0)
  for i in range(120):self.tick(i)
  self.assertEqual(len(self.sends()),120);self.assertTrue(self.alerts.enabled);self.assertIsNone(self.alerts.status()['delivery']['session']['remaining_count']);self.alerts.settings(False,False);self.tick(120);self.assertEqual(len(self.sends()),120)
 def test_pause_resume_keeps_count_and_an_explicit_new_session_resets_it(self):
  self.start();self.tick(0);self.tick(1);old=self.alerts.status()['delivery']['session']['id'];self.alerts.settings(False,False);self.clock+=20;self.control(new=False);self.tick(2);s=self.alerts.status()['delivery']['session'];self.assertEqual(s['id'],old);self.assertEqual(s['counts']['accepted'],3);self.alerts.settings(False,False);self.control(new=True);self.assertEqual(self.alerts.status()['delivery']['session']['counts']['accepted'],0)
 def test_session_time_expires_even_when_no_prices_arrive(self):
  self.start(0,1800);self.clock+=1800;self.value={};self.alerts.poll_once();s=self.alerts.status();self.assertFalse(s['enabled']);self.assertEqual(s['delivery']['session']['state'],'TIME_REACHED');self.assertFalse(self.sends())
 def test_test_messages_and_legacy_ten_batch_do_not_consume_or_limit_new_session(self):
  self.pair();self.alerts.outcomes=OutcomeBook(Path(self.temp.name));self.alerts.arm_batch(1);self.control(5);self.alerts.test_message()
  for i in range(3):self.tick(i)
  s=self.alerts.status();self.assertEqual(s['delivery']['session']['counts']['accepted'],3);self.assertEqual(len(self.sends()),4);self.assertTrue(s['enabled']);self.assertEqual(s['outcomes']['stats']['signals'],3);self.assertEqual(len(self.alerts.outcomes.batch['ids']),0)
 def test_ambiguous_transport_consumes_capacity_and_is_not_retried(self):
  self.start(1);self.api.fail=TelegramError('telegram_delivery_unknown');self.tick(0);self.tick(0);s=self.alerts.status();self.assertEqual(len(self.sends()),1);self.assertEqual(s['delivery']['session']['counts']['unknown'],1);self.assertFalse(s['enabled'])
  self.api.fail=None
  with self.assertRaises(TelegramError):self.control(1,new=False)
 def test_rate_rejection_releases_capacity_for_a_later_fresh_bar(self):
  self.start(1);self.api.fail=TelegramError('telegram_rate_limited',1);self.tick(0);self.api.fail=None;self.tick(1);s=self.alerts.status()['delivery']['session'];self.assertEqual(s['counts']['accepted'],1);self.assertEqual(s['counts']['rejected'],1);self.assertEqual(s['counts']['used'],1)
 def test_unlimited_session_continues_after_timeout_without_resending_the_same_signal(self):
  self.start(0,0);self.api.fail=TelegramError('telegram_delivery_unknown');self.tick(0)
  self.assertTrue(self.alerts.status()['enabled'])
  self.api.fail=None;self.tick(0);self.assertEqual(len(self.sends()),1)
  self.tick(1);s=self.alerts.status()['delivery']['session']
  self.assertEqual(s['state'],'RUNNING')
  self.assertEqual((s['counts']['unknown'],s['counts']['accepted']),(1,1))
 def test_off_during_inflight_request_prevents_second_pair_send(self):
  self.start(5);self.clock=fixture.EPOCH+2;self.value=policies.source();other=deepcopy(self.value);other['chart']['asset']='USD/JPY';other['snapshot']['asset']='USD/JPY (OTC)';other['snapshot']['data']['workspace_binding']['asset']='USD/JPY';self.value['watch_views']=[other];entered=Event();release=Event();original=self.api.call
  def blocked(method,body):
   if method=='sendMessage':entered.set();release.wait(3)
   return original(method,body)
  self.api.call=blocked;worker=Thread(target=self.alerts.poll_once);worker.start();self.assertTrue(entered.wait(2));stopper=Thread(target=lambda:self.alerts.settings(False,False));stopper.start();deadline=time.monotonic()+2
  while self.alerts.enabled and time.monotonic()<deadline:time.sleep(.005)
  self.assertFalse(self.alerts.enabled);release.set();worker.join(3);stopper.join(3);self.assertEqual(len(self.sends()),1);self.assertEqual(self.alerts.status()['delivery']['session']['counts']['accepted'],1)
 def test_storage_failure_before_send_disables_and_real_or_stale_sources_never_send(self):
  self.start()
  with patch('localbot.signal_session.os.replace',side_effect=OSError('disk full')):self.tick(0)
  self.assertFalse(self.sends());self.assertFalse(self.alerts.enabled);self.assertFalse(self.alerts.status()['delivery']['ready'])
 def test_final_send_rechecks_deadline_after_rendering(self):
  self.start(5,1800);original=caption
  def late(*args):self.clock+=1800;return original(*args)
  with patch('localbot.signal_presentation.caption',side_effect=late):self.tick(0)
  self.assertFalse(self.sends());self.assertFalse(self.alerts.status()['enabled']);self.assertEqual(self.alerts.status()['delivery']['session']['counts']['accepted'],0)
 def test_saved_state_contains_no_key_or_plaintext_chat_id(self):
  self.start();self.tick(0);text=(Path(self.temp.name)/'signal-control.json').read_text();self.assertNotIn(fixture.FAKE_TOKEN,text);self.assertNotIn('7654321',text)
 def test_managed_session_does_not_relax_account_binding_stale_or_synthetic_source_guards(self):
  self.start();self.clock=fixture.EPOCH+2;base=policies.source()
  for field,value in [('account_mode','real'),('account_mode','unknown'),('fresh',False)]:
   self.value=deepcopy(base);self.value['chart'][field]=value;self.alerts.poll_once()
  self.value=deepcopy(base);self.value['snapshot']['data']['kind']='synthetic';self.alerts.poll_once();self.assertFalse(self.sends());self.assertEqual(self.alerts.status()['delivery']['session']['counts']['used'],0)
 def test_real_observed_account_with_matching_binding_and_verified_signal_sends_once(self):
  self.start();self.clock=fixture.EPOCH+2
  self.value['chart']['account_mode']='real'
  self.value['snapshot']['data']['workspace_binding']['account_mode']='real'
  self.alerts.poll_once();self.alerts.poll_once()
  self.assertEqual(len(self.sends()),1)
  self.assertIn('SNIPER PRO · Quotex AI Signals',self.sends()[0]['text'])
  self.assertEqual(self.alerts.status()['delivery']['session']['counts']['accepted'],1)
 def test_feed_expired_during_caption_render_never_reaches_transport(self):
	  self.start()
	  def late(*args):
	   self.clock+=11
	   self.alerts.last='telegram_source_changed_or_stale'
	   return None
	  with patch.object(self.alerts,'_source_still_eligible',side_effect=late):self.tick(0)
	  self.assertFalse(self.sends())
	  self.assertEqual(self.alerts.last,'telegram_source_changed_or_stale')
	  self.assertEqual(self.alerts.status()['delivery']['session']['counts']['used'],0)
 def test_feed_expired_during_final_payout_verification_never_reaches_transport(self):
  self.start();checks=[]
  def payout(_):
   checks.append(self.clock)
   if len(checks)==2:self.clock+=11
   return True
  self.alerts.live_guard=payout
  self.tick(0)
  self.assertEqual(len(checks),2)
  self.assertFalse(self.sends())
  self.assertEqual(self.alerts.last,'telegram_source_changed_or_stale')
 def test_account_switch_during_render_blocks_even_when_new_source_is_fresh(self):
	  self.start()
	  def switch(*args):
	   self.value=deepcopy(self.value)
	   self.value['chart']['account_mode']='real'
	   self.value['snapshot']['data']['workspace_binding']['account_mode']='real'
	   self.alerts.last='telegram_source_changed_or_stale'
	   return False
	  with patch.object(self.alerts,'_source_still_eligible',side_effect=switch):self.tick(0)
	  self.assertFalse(self.sends())
	  self.assertEqual(self.alerts.last,'telegram_source_changed_or_stale')
 def test_accepted_message_then_storage_failure_recovers_as_consumed_unknown(self):
  self.start(1);original=self.alerts.signal_control._write
  def fail_after_accept(path,value):
   if value['session']['counts']['accepted']:raise OSError('after remote accepted')
   return original(path,value)
  with patch.object(self.alerts.signal_control,'_write',side_effect=fail_after_accept):self.tick(0)
  self.assertEqual(len(self.sends()),1);self.assertFalse(self.alerts.enabled);other=SignalSession(self.temp.name,lambda:self.clock);s=other.status()['session'];self.assertEqual(s['counts']['unknown'],1);self.assertEqual(s['remaining_count'],0)
 def test_off_during_render_never_calls_transport_or_counts_an_accepted_send(self):
	  self.start()
	  def cancelled(*args):self.alerts.settings(False,False);raise TelegramError('telegram_source_changed_or_stale')
	  with patch.object(self.alerts,'_source_still_eligible',side_effect=cancelled):self.tick(0)
	  self.assertFalse(self.sends());s=self.alerts.status()['delivery']['session'];self.assertEqual(s['counts']['accepted'],0);self.assertEqual(s['remaining_count'],5)
 def test_restart_keeps_session_and_count_off_until_manual_resume(self):
  self.start();self.tick(0);self.tick(1);identity=self.alerts.status()['delivery']['session']['id'];self.alerts.close();self.alerts=TelegramAlerts(lambda:self.value,self.temp.name,lambda _:self.api,lambda:self.clock,False);self.addCleanup(self.alerts.close);self.assertFalse(self.alerts.enabled);self.pair();self.clock+=1;self.control(new=False);self.tick(2);s=self.alerts.status()['delivery']['session'];self.assertEqual(s['id'],identity);self.assertEqual(s['counts']['accepted'],3)
 def test_manual_resume_after_uncertain_send_keeps_its_slot_consumed(self):
  self.start(5);self.api.fail=TelegramError('telegram_delivery_unknown');self.tick(0);self.api.fail=None;identity=self.alerts.status()['delivery']['session']['id'];self.control(new=False);self.tick(1);s=self.alerts.status()['delivery']['session'];self.assertEqual(s['id'],identity);self.assertEqual(s['counts']['unknown'],1);self.assertEqual(s['counts']['accepted'],1);self.assertEqual(s['remaining_count'],3)

class SessionHTTP(unittest.TestCase):
 setUp=fixture.TelegramHTTP.setUp
 tearDown=fixture.TelegramHTTP.tearDown
 request=fixture.TelegramHTTP.request
 def test_new_controls_are_protected_strict_and_require_pairing(self):
  body={'policy':policies.DEFAULT_POLICY,'delivery':{'max_signals':20,'runtime_seconds':1800},'new_session':True};self.assertEqual(self.request('confirm-session',body,False)[0],403);self.assertEqual(self.request('confirm-session',body)[0],400);self.assertEqual(self.request('confirm-session',dict(body,token='x'))[0],400);self.assertFalse(self.api.calls)
 def test_configured_limit_reaches_original_bot_and_pause_preserves_session(self):
  self.request('connect',{'token':fixture.FAKE_TOKEN});tg=self.state.telegram;tg.chat_id=7654321;body={'policy':policies.DEFAULT_POLICY,'delivery':{'max_signals':50,'runtime_seconds':3600},'new_session':True};code,s=self.request('confirm-session',body);self.assertEqual(code,200);self.assertTrue(s['enabled']);identity=s['delivery']['session']['id'];self.request('settings',{'enabled':False,'include_abstentions':False});body['new_session']=False;code,s=self.request('confirm-session',body);self.assertEqual(code,200);self.assertEqual(s['delivery']['session']['id'],identity);self.assertEqual(s['delivery']['session']['config']['max_signals'],50);self.assertNotIn(fixture.FAKE_TOKEN,json.dumps(s))
