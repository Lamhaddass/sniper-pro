"""Synthetic protocol fixtures only: no broker connection or trade execution."""
from copy import deepcopy
from datetime import timedelta,datetime,timezone
from pathlib import Path
import json,tempfile,unittest
from localbot.alert_policy import DEFAULT_POLICY
from localbot.chart_binding import ChartBinding
from localbot.payout_guard import PayoutGuard
from localbot.live_feed import LiveFeed
from localbot.smart_touch import DEFAULT_TOUCH,SmartTouch,validate_touch
import test_live_feed as feeds
import test_paper_channel as http_fixture

class TouchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.now=feeds.NOW.timestamp();self.binding=ChartBinding()
        self.context={'state':'observed','asset':'EUR/USD','otc':True,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'}
        self.chart=self.binding.update(self.context,feeds.NOW);self.guard=PayoutGuard(self.binding,account_modes=('demo','real'))
        self.policy=dict(DEFAULT_POLICY,entry_policy='next_minute',watchlist=['*'])
        self.view={'chart':self.chart,'price_feed_connected':True,'snapshot':{'asset':'EUR/USD (OTC)','available_at':feeds.NOW.replace(second=0).isoformat(),'signal_id':'a'*64,
          'data':{'kind':'quotex-browser-observed','sha256':'b'*64,'capture':{'synthetic':False},'workspace_binding':dict(self.chart)},
          'agents':[{'agent':'technical','evidence':{'ema_fast':1.2,'ema_slow':1.1,'rsi':60,'macd_histogram':.1}},{'agent':'risk_gate','vote':'ALLOW'}]}}
        self.touch=SmartTouch(self.root,self.binding,lambda:self.view,lambda:self.policy,self.guard,clock=lambda:self.now)
        self.observe();self.quote()
    def stamp(self):return datetime.fromtimestamp(self.now,timezone.utc)
    def observe(self,balance='100.00',mode='demo'):
        return self.touch.update_account({'context_id':self.chart['context_id'],'adapter_sha256':'c'*64,'observation':{'state':'observed','balance':balance,'currency':'$','account_mode':mode,'basis':'visible_account_badge'}})
    def quote(self,bps=8000):
        self.guard.update({'context_id':self.chart['context_id'],'adapter_sha256':'d'*64,'quote':{'asset':'EUR/USD (OTC)','duration_seconds':self.policy['duration_seconds'],'payout_bps':bps,'basis':'visible_selected_asset_and_duration'}},self.stamp())
    def enable(self,**kwargs):return self.touch.configure(dict(DEFAULT_TOUCH,preparation_enabled=True,**kwargs))
    def running(self):
        s=self.enable();self.touch.request(s['plan']['id']);return self.touch.claim()
    def arm(self,mode='demo',**limits):
        self.enable(account_mode=mode,chart_asset='EUR/USD (OTC)',chart_duration_seconds=60)
        return self.touch.arm_preparation(dict({'account_mode':mode,'max_preparations':1,'freshness_seconds':10},**limits))
    def new_signal(self,identity='b',mode='demo'):
        self.now+=1
        self.chart=self.binding.update(self.context,self.stamp())
        self.view['chart']=self.chart
        self.view['snapshot'].update(available_at=self.stamp().isoformat(),signal_id=identity*64)
        self.view['snapshot']['data']['workspace_binding']=dict(self.chart)
        self.observe(mode=mode)
        self.quote()
    def test_armed_preparation_only_uses_new_signals_and_counts_once(self):
        self.assertEqual(self.arm()['controller']['state'],'ARMED')
        self.assertIsNone(self.touch.claim())
        self.new_signal()
        job=self.touch.claim()
        self.assertTrue(job['armed'])
        self.assertFalse(job['plan']['broker_execution_enabled'])
        state=self.touch.finish({'id':job['id'],'state':'prepared','reason':'touch_fields_prepared'})
        self.assertEqual([event['state'] for event in state['controller']['activity']],
                         ['ARMED','SIGNAL_APPROVED','PREPARING','READY'])
        self.assertIsNone(self.touch.claim())
        self.new_signal('c')
        self.assertIsNone(self.touch.claim())
        self.assertTrue(self.touch.status()['controller']['limit_reached'])
    def test_arm_requires_matching_account_and_disarms_on_switch_or_stop(self):
        with self.assertRaisesRegex(ValueError,'account_mismatch'):
            self.arm('real')
        self.context['account_mode']='real'
        self.new_signal(mode='real')
        self.assertEqual(self.arm('real')['controller']['state'],'ARMED')
        self.new_signal('c',mode='real')
        self.assertIsNotNone(self.touch.claim())
        self.context['account_mode']='demo'
        self.new_signal('d')
        self.assertIsNone(self.touch.claim())
        state=self.touch.status()
        self.assertEqual(state['controller']['state'],'DISARMED')
        self.assertEqual(state['job']['state'],'blocked')
        self.arm()
        self.assertEqual(self.touch.stop()['controller']['state'],'DISARMED')
        self.assertIsNone(self.touch.claim())
    def test_armed_job_fails_closed_when_the_signal_age_limit_is_reached(self):
        self.arm(freshness_seconds=2)
        self.new_signal()
        job=self.touch.claim()
        self.now+=2
        self.observe()
        self.quote()
        self.assertEqual(self.touch.status()['job']['state'],'blocked')
        self.assertIsNone(self.touch.approved_notification())
        with self.assertRaisesRegex(ValueError,'stale_request'):
            self.touch.finish({'id':job['id'],'state':'prepared','reason':'touch_fields_prepared'})
    def test_default_is_off_and_capabilities_never_claim_execution(self):
        s=self.touch.status();self.assertFalse(s['can_prepare']);self.assertIsNone(s['job']);self.assertFalse(s['capabilities']['broker_order_execution']);self.assertFalse(s['capabilities']['automatic_execution'])
    def test_explicit_confirmation_is_required_for_each_plan(self):
        self.enable();self.assertIsNone(self.touch.claim());s=self.touch.status();self.touch.request(s['plan']['id']);j=self.touch.claim();self.assertEqual(j['state'],'running');self.assertFalse(j['plan']['broker_execution_enabled'])
    def test_automatic_choice_is_saved_but_cannot_be_armed_or_queue_work(self):
        self.touch.configure(dict(DEFAULT_TOUCH,execution_mode='automatic'))
        self.assertEqual(self.touch.status()['reason'],'touch_automatic_unavailable');self.assertIsNone(self.touch.claim())
        with self.assertRaisesRegex(ValueError,'automatic_unavailable'):self.touch.configure(dict(DEFAULT_TOUCH,execution_mode='automatic',preparation_enabled=True))
        with self.assertRaisesRegex(ValueError,'automatic_unavailable'):self.touch.request('x')
    def test_unknown_keys_nonfinite_and_bad_bounds_rejected(self):
        for changes in ({'secret':'x'},{'amount':'NaN'},{'amount':'0'},{'amount':'1001'},{'percent':'0'},{'min_amount':'5','max_amount':'4'},{'preparation_enabled':1}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):validate_touch(dict(DEFAULT_TOUCH,**changes))
    def test_percent_is_floored_to_cents_without_silent_minimum_increase(self):
        self.observe('101.99');s=self.enable(amount_mode='percent',percent='3');self.assertEqual(s['plan']['amount'],'3.05')
        self.observe('7.47');s=self.touch.status();self.assertIsNone(s['plan']);self.assertEqual(s['reason'],'touch_amount_bounds');self.assertEqual(s['amount_preview']['amount'],'0.22')
    def test_amount_must_fit_displayed_balance(self):
        s=self.enable(amount='101');self.assertEqual(s['reason'],'touch_insufficient_balance');self.assertFalse(s['can_prepare'])
    def test_dashboard_requires_the_selected_asset_and_candle_period(self):
        for asset,seconds in [('USD/JPY',60),('EUR/USD (OTC)',300)]:
            with self.subTest(asset=asset,seconds=seconds):
                status=self.enable(chart_asset=asset,chart_duration_seconds=seconds)
                self.assertEqual(status['reason'],'touch_chart_mismatch')
                self.assertFalse(status['can_prepare'])
        status=self.enable(chart_asset='EUR/USD (OTC)',chart_duration_seconds=60,amount='2.50')
        self.assertEqual(status['plan']['amount'],'2.50')
        self.assertEqual(status['plan']['duration_seconds'],60)
    def test_freshness_expiry_clears_cash_and_plan(self):
        self.enable();self.now+=5;self.binding.update(self.context,self.stamp());self.assertIsNone(self.touch.status()['account']);self.assertFalse(self.touch.status()['can_prepare'])
    def test_missing_or_invalid_cash_invalidates_prior_observation(self):
        with self.assertRaises(ValueError):self.observe('NaN')
        self.assertIsNone(self.touch.status()['account']);self.observe();self.touch.update_account({'context_id':self.chart['context_id'],'adapter_sha256':'c'*64,'observation':None});self.assertIsNone(self.touch.status()['account'])
    def test_changed_balance_invalidates_queued_plan(self):
        s=self.enable();self.touch.request(s['plan']['id']);self.observe('99');self.assertIsNone(self.touch.claim());self.assertEqual(self.touch.status()['job']['state'],'blocked')
    def test_context_change_invalidates_cash(self):
        self.enable();self.binding.update(dict(self.context,asset='USD/JPY'),self.stamp());self.assertFalse(self.touch.status()['can_prepare'])
    def test_selected_account_is_a_check_not_an_account_switch(self):
        s=self.enable(account_mode='real');self.assertEqual(s['reason'],'touch_account_mismatch');self.assertFalse(s['can_prepare']);self.assertEqual(self.binding.view(self.stamp())['account_mode'],'demo')
    def test_explicit_real_observation_is_read_only(self):
        self.context['account_mode']='real';self.chart=self.binding.update(self.context,self.stamp());self.view['chart']=self.chart;self.view['snapshot']['data']['workspace_binding']=dict(self.chart);self.observe(mode='real');self.quote()
        s=self.enable(account_mode='real');self.assertEqual(s['plan']['account_mode'],'real');self.assertFalse(s['plan']['broker_execution_enabled'])
        self.assertIsNone(self.touch.claim())
        self.touch.request(s['plan']['id'])
        self.binding.update(dict(self.context,account_mode='demo'),self.stamp())
        self.assertIsNone(self.touch.claim())
        self.assertEqual(self.touch.status()['job']['state'],'blocked')
    def test_payout_below_seventy_and_expired_quote_abstain(self):
        self.quote(7000);self.assertEqual(self.enable()['reason'],'payout_below_minimum')
        self.quote(8000);self.assertTrue(self.touch.status()['can_prepare'])
        self.quote();self.now+=5;self.binding.update(self.context,self.stamp());self.observe();self.assertEqual(self.touch.status()['reason'],'payout_stale')
    def test_balanced_indicator_vote_can_prepare_but_risk_veto_abstains(self):
        self.view['snapshot']['agents'][0]['evidence']['macd_histogram']=-.1;self.assertEqual(self.enable()['reason'],'touch_plan_ready')
        self.view['snapshot']['agents'][-1]['vote']='BLOCK';self.assertEqual(self.enable()['reason'],'touch_waiting_signal')
        self.assertIsNone(self.touch.status()['plan'])
    def test_unverified_synthetic_source_is_not_live_observation(self):
        self.view['snapshot']['data']['capture']['synthetic']=True;self.assertFalse(self.enable()['can_prepare'])
    def test_too_late_for_preparation_abstains(self):
        for seconds in (10,10,10,10,9):
            self.now+=seconds;self.binding.update(self.context,self.stamp())
        self.observe();self.quote();self.assertEqual(self.enable()['reason'],'touch_signal_expired')
    def test_pair_selection_enforced(self):
        self.policy['watchlist']=['USD/JPY'];self.assertEqual(self.enable()['reason'],'touch_pair_not_selected')
    def test_stop_cancels_running_job_and_persists_off(self):
        self.running();s=self.touch.stop();self.assertEqual(s['job'],None);self.assertFalse(s['config']['preparation_enabled']);self.assertIsNone(self.touch.claim());self.assertFalse(json.loads((self.root/'settings.json').read_text())['preparation_enabled'])
    def test_finished_job_is_prepared_never_opened_and_no_duplicate_preparation(self):
        j=self.running();s=self.touch.finish({'id':j['id'],'state':'prepared','reason':'touch_fields_prepared'});self.assertEqual(s['job']['state'],'prepared')
        with self.assertRaisesRegex(ValueError,'already_prepared'):self.touch.request(s['plan']['id'])
        with self.assertRaisesRegex(ValueError,'invalid_result'):self.touch.finish({'id':j['id'],'state':'opened','reason':'touch_fields_prepared'})
    def test_finish_revalidates_account_and_rejects_late_receipts(self):
        j=self.running();self.observe('90');s=self.touch.finish({'id':j['id'],'state':'prepared','reason':'touch_fields_prepared'});self.assertEqual(s['job']['state'],'blocked')
        with self.assertRaisesRegex(ValueError,'stale_request'):self.touch.finish({'id':j['id'],'state':'prepared','reason':'touch_fields_prepared'})
    def test_restart_preserves_preferences_but_does_not_restore_cash_jobs_or_on(self):
        self.enable(amount='3');other=SmartTouch(self.root,self.binding,lambda:self.view,lambda:self.policy,self.guard,clock=lambda:self.now);s=other.status();self.assertEqual(s['config']['amount'],'3');self.assertFalse(s['config']['preparation_enabled']);self.assertIsNone(s['account']);self.assertIsNone(s['job'])
    def test_preparation_times_out(self):
        self.running();self.now+=15;self.assertEqual(self.touch.status()['job']['state'],'blocked')
    def test_earlier_preferences_migrate_to_demo_off_and_automatic_always_restarts_off(self):
        legacy=dict(DEFAULT_TOUCH,execution_mode='automatic',preparation_enabled=True);legacy.pop('account_mode');self.root.mkdir(exist_ok=True);(self.root/'settings.json').write_text(json.dumps(legacy))
        other=SmartTouch(self.root,self.binding,lambda:self.view,lambda:self.policy,self.guard,clock=lambda:self.now);s=other.status();self.assertIsNone(s['error']);self.assertEqual(s['config']['account_mode'],'demo');self.assertFalse(s['config']['preparation_enabled']);self.assertIsNone(other.claim())

class TouchHTTP(unittest.TestCase):
    setUp=http_fixture.AutoHTTP.setUp
    tearDown=http_fixture.AutoHTTP.tearDown
    post=http_fixture.AutoHTTP.post
    def test_another_service_cannot_bind_the_same_port(self):
        from localbot.server import make_server
        with self.assertRaises(OSError):make_server(self.state,self.port)
    def test_arming_is_a_protected_route_and_rejects_extra_fields(self):
        request={'account_mode':'demo','max_preparations':1,'freshness_seconds':10}
        self.assertEqual(self.post('/api/smart-touch/arm',request,False)[0],403)
        code,response=self.post('/api/smart-touch/arm',dict(request,execute=True))
        self.assertEqual((code,response['error']),(400,'touch_invalid_settings'))
        self.assertEqual(self.post('/api/smart-touch/status',{})[1]['controller']['state'],'DISARMED')
    def test_protected_exact_routes_and_automatic_rejection(self):
        self.assertEqual(self.post('/api/smart-touch/status',{},False)[0],403)
        self.assertEqual(self.post('/api/smart-touch/status',{'token':'x'})[0],400)
        code,s=self.post('/api/smart-touch/configure',dict(DEFAULT_TOUCH,execution_mode='automatic',preparation_enabled=True));self.assertEqual(code,400);self.assertEqual(s['error'],'touch_automatic_unavailable')
        code,s=self.post('/api/smart-touch/status',{});self.assertEqual(code,200);self.assertFalse(s['capabilities']['broker_order_execution'])
        self.assertEqual(self.post('/api/smart-touch/claim',{})[1],{'job':None})
        self.assertEqual(self.post('/api/smart-touch/prepare',{})[0],400)
    def test_rejected_account_observation_is_not_retained(self):
        self.assertEqual(self.post('/api/workspace/account',{'balance':'999'})[0],400)
        self.assertIsNone(self.post('/api/smart-touch/status',{})[1]['account'])

    def test_pro_cash_is_session_protected_and_cleared_on_account_switch(self):
        self.assertEqual(self.post('/api/market/overview',{},False)[0],403)
        context={'state':'observed','asset':'EUR/USD','otc':False,'step_seconds':60,'page_origin':'https://quotex.com','account_mode':'real'}
        chart=self.post('/api/workspace/context',context)[1]['context']
        observation={'state':'observed','account_mode':'real','balance':'7.47','currency':'$','basis':'visible_account_badge'}
        self.assertEqual(self.post('/api/workspace/account',{'context_id':chart['context_id'],'observation':observation,'adapter_sha256':'a'*64})[0],200)
        account=self.post('/api/market/overview',{})[1]['account']
        self.assertEqual(account['mode'],'real')
        self.assertEqual((account['cash']['balance'],account['cash']['currency']),('7.47','$'))
        self.post('/api/workspace/context',dict(context,account_mode='demo'))
        self.post('/api/workspace/context',context)
        self.assertIsNone(self.post('/api/market/overview',{})[1]['account']['cash'])

class ExplicitReadOnlyFeed(unittest.TestCase):
    setUp=feeds.BrowserFeedTests.setUp
    def test_real_reading_requires_opt_in_and_retains_no_execution_capability(self):
        c=self.binding.update(dict(self.context,account_mode='real'),feeds.NOW);payload=dict(self.payload,context_id=c['context_id'])
        with self.assertRaisesRegex(ValueError,'demo_required'):self.feed.update(payload,feeds.NOW)
        feed=LiveFeed(self.binding,Path(self.temp.name)/'read-only',account_modes=('demo','real'));feed.update(payload,feeds.NOW);s=feed.overlay(self.binding.summary([],feeds.NOW),feeds.NOW)
        self.assertTrue(s['price_feed_connected']);self.assertFalse(s['execution_enabled']);self.assertEqual(s['snapshot']['data']['workspace_binding']['account_mode'],'real')
