import unittest
from localbot.duration_sync import DurationSync
import test_paper_channel as http_fixture

class DurationTests(unittest.TestCase):
 def setUp(self):self.now=100;self.sync=DurationSync(lambda:self.now)
 def test_only_one_or_five_minutes_and_one_job(self):
  for v in [True,1,5,120,'60',None]:
   with self.assertRaises(ValueError):self.sync.request({'seconds':v})
  j=self.sync.request({'seconds':300});self.assertEqual(j['state'],'queued')
  with self.assertRaisesRegex(ValueError,'busy'):self.sync.request({'seconds':60})
  self.assertEqual(self.sync.claim()['id'],j['id']);self.assertIsNone(self.sync.claim());self.assertEqual(self.sync.finish({'id':j['id'],'state':'complete','reason':'matched'})['state'],'complete')
 def test_cancel_timeout_and_forged_results_fail_closed(self):
  j=self.sync.request({'seconds':60});self.sync.claim();self.sync.cancel()
  with self.assertRaisesRegex(ValueError,'stale'):self.sync.finish({'id':j['id'],'state':'complete','reason':'matched'})
  self.sync.request({'seconds':300});self.now+=25;self.assertIsNone(self.sync.claim());self.assertEqual(self.sync.status()['reason'],'timeout')
  with self.assertRaises(ValueError):self.sync.finish({'id':j['id'],'state':'complete','reason':'expiry_locked'})

class DurationHTTP(unittest.TestCase):
 setUp=http_fixture.AutoHTTP.setUp;tearDown=http_fixture.AutoHTTP.tearDown;post=http_fixture.AutoHTTP.post
 def test_routes_are_protected_and_validate_fields(self):
  self.assertEqual(self.post('/api/workspace/duration-sync/status',{},False)[0],403)
  self.assertEqual(self.post('/api/workspace/duration-sync/request',{'seconds':300,'trade':True})[0],400)
  code,j=self.post('/api/workspace/duration-sync/request',{'seconds':300});self.assertEqual(code,200)
  self.assertEqual(self.post('/api/workspace/duration-sync/cancel',{})[1]['state'],'failed')
 def test_live_signal_gate_blocks_while_settings_are_in_flight(self):
  from unittest.mock import patch
  candidate={'asset':'EUR/USD','assumptions':{'step_seconds':60},'alert_policy':{'duration_seconds':60}}
  with patch.object(self.state.payout_guard,'check',return_value={'allowed':True}):
   self.assertTrue(self.state.live_payout_allowed(candidate));self.post('/api/workspace/duration-sync/request',{'seconds':300});self.assertFalse(self.state.live_payout_allowed(candidate));self.post('/api/workspace/duration-sync/cancel',{});self.assertTrue(self.state.live_payout_allowed(candidate))
 def test_dashboard_job_binds_investment_to_observed_account_and_is_cancelled_by_new_settings(self):
  from localbot.smart_touch import DEFAULT_TOUCH
  context={'state':'observed','asset':'EUR/USD','otc':True,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'}
  chart=self.post('/api/workspace/context',context)[1]['context']
  cfg=dict(DEFAULT_TOUCH,chart_asset='EUR/USD (OTC)',chart_duration_seconds=60,chart_timer_seconds=300,
           amount_mode='percent',percent='5')
  self.assertEqual(self.post('/api/smart-touch/configure',cfg)[0],200)
  request={'apply_chart_settings':True}
  self.assertEqual(self.post('/api/workspace/duration-sync/request',request)[1]['error'],'touch_waiting_account')
  cash={'state':'observed','account_mode':'demo','balance':'100','currency':'USD','basis':'visible_account_badge'}
  self.assertEqual(self.post('/api/workspace/account',{'context_id':chart['context_id'],'observation':cash,'adapter_sha256':'a'*64})[0],200)
  code,job=self.post('/api/workspace/duration-sync/request',request)
  self.assertEqual(code,200)
  self.assertEqual(job['settings']['chart_seconds'],60)
  self.assertEqual(job['seconds'],300)
  self.assertEqual(job['settings']['amount'],'5.00')
  self.assertEqual(job['settings']['account_mode'],'demo')
  self.assertEqual(self.post('/api/smart-touch/configure',dict(cfg,percent='6'))[0],200)
  self.assertEqual(self.post('/api/workspace/duration-sync/status',{})[1]['reason'],'interrupted')

 def test_verified_fields_cannot_pass_when_timer_differs(self):
  settings={'seconds':300,'chart_seconds':60}
  job=self.state.duration_sync.request({'seconds':300},settings=settings)
  self.state.duration_sync.claim()
  fields={'candles':60,'timer':60,'investment_matched':True}
  endpoint='/api/workspace/duration-sync/finish'
  self.assertEqual(self.post(endpoint,{'id':job['id'],'state':'complete','reason':'matched','fields':fields})[0],400)
  code,result=self.post(endpoint,{'id':job['id'],'state':'failed','reason':'expiry_locked','fields':fields})
  self.assertEqual(code,200)
  self.assertEqual(result['fields'],fields)
