import unittest
import time
from datetime import datetime,timedelta,timezone
from threading import Event,Thread
from localbot.pair_switch import PairSwitch
import test_paper_channel as http_fixture

class PairSwitchTests(unittest.TestCase):
 def setUp(self):self.now=100;self.switch=PairSwitch(lambda:{'pairs':['EUR/USD','EUR/USD (OTC)','USD/JPY']},lambda:self.now)
 def test_exact_catalog_name_only_and_one_job(self):
  for bad in ['EURUSD','EUR/USD otc','GBP/USD','BUY',None]:
   with self.subTest(bad=bad),self.assertRaises(ValueError):self.switch.request({'asset':bad})
  job=self.switch.request({'asset':'EUR/USD (OTC)'});self.assertEqual(job['state'],'queued')
  with self.assertRaisesRegex(ValueError,'busy'):self.switch.request({'asset':'USD/JPY'})
  claimed=self.switch.claim();self.assertEqual(claimed['asset'],'EUR/USD (OTC)');self.assertIsNone(self.switch.claim())
  self.assertEqual(self.switch.finish({'id':job['id'],'state':'complete','reason':'selected'})['state'],'complete')
 def test_automatic_unknown_current_flag_is_explicit(self):
  job=self.switch.request({'asset':'USD/JPY'},allow_unrecognized_current=True)
  self.assertTrue(job['allow_unrecognized_current'])
 def test_cancel_and_timeout_prevent_late_success(self):
  job=self.switch.request({'asset':'EUR/USD'});self.switch.claim();self.switch.cancel()
  with self.assertRaisesRegex(ValueError,'stale'):self.switch.finish({'id':job['id'],'state':'complete','reason':'selected'})
  self.switch.request({'asset':'USD/JPY'});self.now+=25;self.assertIsNone(self.switch.claim());self.assertEqual(self.switch.status()['reason'],'timeout')
 def test_forged_completion_and_extra_fields_rejected(self):
  job=self.switch.request({'asset':'EUR/USD'});self.switch.claim()
  for payload in ({'id':job['id'],'state':'complete','reason':'not_found'},{'id':job['id'],'state':'complete','reason':'selected','order':True}):
   with self.assertRaises(ValueError):self.switch.finish(payload)

class PairSwitchHTTP(unittest.TestCase):
 setUp=http_fixture.AutoHTTP.setUp;tearDown=http_fixture.AutoHTTP.tearDown;post=http_fixture.AutoHTTP.post
 def test_routes_require_local_token_and_reject_unobserved_assets(self):
  self.assertEqual(self.post('/api/workspace/pair-switch/status',{},False)[0],403)
  self.assertEqual(self.post('/api/workspace/pair-switch/request',{'asset':'EUR/USD'})[0],400)
  self.assertEqual(self.post('/api/workspace/pair-switch/status',{})[1]['state'],'idle')

 def prepare_radar_rotation(self, accepted=True):
  self.post('/api/workspace/signal-rotation',{'enabled':True})
  self.state.market_watch.catalog.update(('EUR/USD','USD/JPY'))
  chart=self.state.chart_binding.update({'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,
                                   'account_mode':'demo','page_origin':'https://quotex.com'})
  self.state.telegram.policy_active={'duration_seconds':60,'watchlist':['*']}
  self.state.radar_open=True
  self.state.radar.settings({'enabled':True})
  tg=self.state.telegram
  tg.bot_id=123
  now=datetime.now(timezone.utc)
  self.state.payout_guard.update({'context_id':chart['context_id'],'adapter_sha256':'a'*64,
                                  'quote':{'asset':'EUR/USD','duration_seconds':60,'payout_bps':8000,
                                           'basis':'visible_selected_asset_and_duration'}},now)
  if accepted:
   minute=now.replace(second=0,microsecond=0)
   entry=minute+timedelta(minutes=2 if now.second>=56 else 1)
   source={'signal_id':'radar-signal','asset':'USD/JPY','decision':{'vote':'UP'},
           'available_at':minute.isoformat(),'planned_entry_at':entry.isoformat(),
           'assumptions':{'step_seconds':60},'data':{'kind':'quotex-browser-observed',
             'workspace_binding':{'source_scope':'radar','account_mode':'demo','page_origin':'https://quotex.com'}}}
   tg.outcomes.add(source,10,tg.profile_id,tg.bot_id,'Signal',False,None,now-timedelta(seconds=15))

 def test_radar_promotes_once_even_with_its_own_telegram_cycle(self):
  self.prepare_radar_rotation()
  self.state.market_watch.catalog.discard('USD/JPY')
  self.state.radar_catalog=['USD/JPY']
  tg=self.state.telegram
  tg.enabled=True
  tg.signal_window=lambda now:{'state':'alert_waiting_direct','cycle_id':'radar'}
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  self.assertEqual((job['rotation_from'],job['asset']),('EUR/USD','USD/JPY'))
  self.assertEqual(job['radar_expires_at'],datetime.fromisoformat(tg.outcomes.rows[0]['entry_at']).timestamp())
  self.assertTrue(self.state.foreground_radar_switching())
  self.post('/api/workspace/pair-switch/finish',{'id':job['id'],'state':'complete','reason':'selected'})
  self.assertFalse(self.state.foreground_radar_switching())
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])

 def test_foreground_pair_holds_for_entry_and_its_pending_result(self):
  self.prepare_radar_rotation()
  tg=self.state.telegram
  tg.enabled=True
  tg.bot_id=123
  now=datetime.now(timezone.utc)
  deadline=(now+timedelta(minutes=1)).isoformat()
  row={'id':'main','source_scope':None,'source_kind':'quotex-browser-observed','asset':'EUR/USD','signal_id':'s','message_id':13,
                           'source_account_mode':'demo','source_page_origin':'https://quotex.com',
                           'accepted_at':(now-timedelta(seconds=1)).isoformat(),'entry_at':deadline,
                           'profile_id':tg.profile_id,'bot_id':tg.bot_id,'state':'PENDING',
                           'stages':[{'stage':0,'state':'PENDING','entry_at':now.isoformat(),
                                      'expiry_at':deadline}]}
  tg.outcomes.rows.append(row)
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.assertEqual(self.state.signal_rotation.status()['state'],'waiting_signal_entry')
  row['entry_at']=(now-timedelta(seconds=1)).isoformat()
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.assertEqual(self.state.signal_rotation.status()['state'],'waiting_signal_outcome')
  row['state']='WIN'
  self.assertEqual(self.post('/api/workspace/pair-switch/claim',{})[1]['job']['asset'],'USD/JPY')

 def test_gale_outcome_does_not_freeze_chart_rotation(self):
  self.prepare_radar_rotation(accepted=False)
  tg=self.state.telegram
  tg.enabled=True
  tg.signal_window=lambda now:{'state':'alert_waiting_gale','cycle_id':'other'}
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.state.signal_rotation.since=time.time()-200
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  self.assertEqual(job['asset'],'USD/JPY')
  self.assertNotIn('radar_expires_at',job)

 def test_telegram_worker_lock_does_not_freeze_the_rotation_timer(self):
  self.prepare_radar_rotation(accepted=False)
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.state.signal_rotation.since=time.time()-200
  ready,release=Event(),Event()
  def worker():
   with self.state.telegram.lock:
    ready.set()
    release.wait(5)
  thread=Thread(target=worker)
  thread.start()
  try:
   self.assertTrue(ready.wait(2))
   job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
   self.assertEqual(job['asset'],'USD/JPY')
  finally:
   release.set()
   thread.join()

 def test_radar_ignores_expired_or_wrong_account_candidates(self):
  self.prepare_radar_rotation()
  self.state.telegram.enabled=True
  self.state.telegram.signal_window=lambda now:{'state':'alert_waiting_direct','cycle_id':'radar'}
  row=self.state.telegram.outcomes.rows[-1]
  row['source_account_mode']='real'
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  row['source_account_mode']='demo'
  row['entry_at']=(datetime.now(timezone.utc)-timedelta(seconds=10)).isoformat()
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])

 def test_radar_preview_alone_cannot_replace_chart_trade(self):
  self.prepare_radar_rotation(accepted=False)
  tg=self.state.telegram
  tg.enabled=True
  tg.signal_window=lambda now:{'state':'alert_waiting_direct','cycle_id':'radar'}
  self.state.radar.recent['preview']={'asset':'USD/JPY','state':'qualified','telegram_sent':False}
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])

 def test_desktop_claim_rotates_and_turning_off_withdraws_automatic_job(self):
  self.assertEqual(self.post('/api/workspace/signal-rotation',{'enabled':True},False)[0],403)
  self.assertTrue(self.post('/api/workspace/signal-rotation',{'enabled':True})[1]['enabled'])
  # Pair scanning is an independent dashboard setting. It must remain active
  # while Telegram delivery is paused or after a local service restart.
  self.state.telegram.enabled=False
  self.state.telegram.policy_active={'duration_seconds':60,'watchlist':['EUR/USD','USD/JPY']}
  self.state.telegram.pair_diagnostics['EUR/USD']={'state':'alert_abstained','abstain_streak':2}
  self.state.market_watch.catalog.update(('EUR/USD','USD/JPY','CAD/CHF'))
  context={'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,
           'account_mode':'demo','page_origin':'https://quotex.com'}
  chart=self.state.chart_binding.update(context)
  self.state.payout_guard.update({'context_id':chart['context_id'],'adapter_sha256':'a'*64,'quote':{'asset':'EUR/USD','duration_seconds':60,'payout_bps':8000,'basis':'visible_selected_asset_and_duration'}},datetime.now(timezone.utc))
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.state.signal_rotation.since=time.time()-80
  self.assertIsNone(self.post('/api/workspace/pair-switch/claim',{})[1]['job'])
  self.state.signal_rotation.since=time.time()-200
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  self.assertEqual((job['asset'],job['rotation_from']),('USD/JPY','EUR/USD'))
  self.assertFalse(self.post('/api/workspace/signal-rotation',{'enabled':False})[1]['enabled'])
  self.assertEqual(self.post('/api/workspace/pair-switch/status',{})[1]['reason'],'interrupted')

 def test_failed_automatic_target_is_temporarily_skipped(self):
  self.post('/api/workspace/signal-rotation',{'enabled':True})
  self.state.telegram.enabled=True
  self.state.telegram.policy_active={'duration_seconds':60,'watchlist':['EUR/USD','USD/JPY']}
  self.state.telegram.pair_diagnostics['EUR/USD']={'state':'alert_abstained','abstain_streak':2}
  self.state.market_watch.catalog.update(('EUR/USD','USD/JPY'))
  chart=self.state.chart_binding.update({'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,
                                   'account_mode':'demo','page_origin':'https://quotex.com'})
  self.state.payout_guard.update({'context_id':chart['context_id'],'adapter_sha256':'a'*64,'quote':{'asset':'EUR/USD','duration_seconds':60,'payout_bps':8000,'basis':'visible_selected_asset_and_duration'}},datetime.now(timezone.utc))
  self.post('/api/workspace/pair-switch/claim',{})
  self.state.signal_rotation.since=time.time()-200
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  result=self.post('/api/workspace/pair-switch/finish',{'id':job['id'],'state':'failed','reason':'unavailable'})[1]
  self.assertEqual(result['asset'],'USD/JPY')
  self.assertEqual(self.state.signal_rotation.status()['temporarily_skipped'],1)

 def test_unrecognized_visible_asset_rotates_to_catalog_pair_immediately(self):
  self.post('/api/workspace/signal-rotation',{'enabled':True})
  self.state.telegram.policy_active={'duration_seconds':60,'watchlist':['EUR/USD','USD/JPY']}
  self.state.market_watch.catalog.update(('EUR/USD','USD/JPY'))
  self.state.chart_binding.update({'state':'observed','asset':None,'otc':None,'step_seconds':60,
                                   'account_mode':'demo','page_origin':'https://quotex.com'})
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  self.assertIn(job['asset'],('EUR/USD','USD/JPY'))
  self.assertTrue(job['allow_unrecognized_current'])

 def test_full_loss_gate_forces_rotation_without_abstain_wait(self):
  self.post('/api/workspace/signal-rotation',{'enabled':True})
  self.state.telegram.enabled=True;self.state.telegram.policy_active={'duration_seconds':60,'watchlist':['EUR/USD','USD/JPY']}
  self.state.telegram.signal_window=lambda now:{'state':'alert_rotate_after_loss','asset':'EUR/USD'}
  self.state.market_watch.catalog.update(('EUR/USD','USD/JPY'))
  chart=self.state.chart_binding.update({'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'})
  self.state.payout_guard.update({'context_id':chart['context_id'],'adapter_sha256':'a'*64,'quote':{'asset':'EUR/USD','duration_seconds':60,'payout_bps':8000,'basis':'visible_selected_asset_and_duration'}},datetime.now(timezone.utc))
  job=self.post('/api/workspace/pair-switch/claim',{})[1]['job']
  self.assertEqual((job['asset'],job['rotation_from']),('USD/JPY','EUR/USD'))
