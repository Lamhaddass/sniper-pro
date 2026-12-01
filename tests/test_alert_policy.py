"""Manual alert console: all prices/transports are local synthetic fixtures."""
from copy import deepcopy
from datetime import timedelta,datetime,timezone
from pathlib import Path
import json,unittest
from localbot.alert_policy import DEFAULT_POLICY,validate_policy,evaluate,policy_id
from localbot.telegram_alerts import TelegramAlerts,TelegramError
from localbot.signal_presentation import card_model,DEFAULTS
import test_telegram as fixtures

def source(stamp=fixtures.STAMP,period=60):
    v=fixtures.view('ABSTAIN',stamp,period)
    v['snapshot']['agents']=[{'agent':'technical','vote':'ABSTAIN','evidence':{'ema_fast':1.2,'ema_slow':1.1,'rsi':60,'macd_histogram':.01,'atr':.001}},
        {'agent':'price_action','vote':'ABSTAIN'},{'agent':'market_regime','vote':'ABSTAIN'},{'agent':'risk_gate','vote':'ALLOW'}]
    return v

class PolicyTests(unittest.TestCase):
    def test_range_barrier_with_opposing_momentum_blocks_but_range_alone_does_not(self):
        s=source()['snapshot'];s['chart']=[{'close':'1.0998'}]
        s['intelligence']={'regime':{'state':'RANGE_OR_UNCLEAR'},'trend':{'atr':0.001},
                           'pattern':{'resistance':1.1},'momentum':{'vote':'DOWN'}}
        self.assertIn('alert_range_barrier_counter_momentum',evaluate(s,DEFAULT_POLICY)['decision']['reasons'])
        s['intelligence']['momentum']['vote']='UP'
        self.assertEqual(evaluate(s,DEFAULT_POLICY)['decision']['vote'],'UP')
    def test_opposite_candle_and_momentum_block_both_directions(self):
        for vote,opposite in [('UP','DOWN'),('DOWN','UP')]:
            with self.subTest(vote=vote):
                snapshot=source()['snapshot']
                if vote=='DOWN':
                    snapshot['agents'][0]['evidence'].update(ema_fast=1.0,ema_slow=1.1,rsi=40,macd_histogram=-0.01)
                snapshot['intelligence']={'recent_bar':{'vote':opposite,'body_fraction':0.8},
                                          'momentum':{'vote':opposite},'pattern':{'vote':opposite}}
                result=evaluate(snapshot,DEFAULT_POLICY)
                self.assertEqual(result['decision']['vote'],'ABSTAIN')
                self.assertIn('alert_candle_momentum_conflict',result['decision']['reasons'])
    def test_validation_rejects_empty_unknown_duplicate_or_extra_settings(self):
        for value in [dict(DEFAULT_POLICY,indicators=[]),dict(DEFAULT_POLICY,indicators=['ATR']),dict(DEFAULT_POLICY,indicators=['EMA','EMA']),dict(DEFAULT_POLICY,duration_seconds=True),dict(DEFAULT_POLICY,duration_seconds=120),dict(DEFAULT_POLICY,regime_filter='off'),dict(DEFAULT_POLICY,secret='x')]:
            with self.assertRaises(ValueError):validate_policy(value)
        self.assertEqual(validate_policy(dict(DEFAULT_POLICY,indicators=['MACD','EMA']))['indicators'],['EMA','MACD'])
    def test_selected_policy_retains_baseline_evidence_and_does_not_mutate_it(self):
        s=source()['snapshot'];before=deepcopy(s);result=evaluate(s,DEFAULT_POLICY)
        self.assertEqual(s,before);self.assertEqual(result['baseline_decision']['vote'],'ABSTAIN');self.assertEqual(result['decision']['vote'],'UP')
        self.assertNotEqual(result['signal_id'],s['signal_id']);self.assertEqual(result['alert_policy']['policy_id'],policy_id(DEFAULT_POLICY))
    def test_balanced_mode_uses_two_directional_votes(self):
        s=source()['snapshot'];s['agents'][0]['evidence']['macd_histogram']=-.02
        self.assertEqual(evaluate(s,dict(DEFAULT_POLICY,indicators=['EMA']))['decision']['vote'],'UP')
        self.assertEqual(evaluate(s,DEFAULT_POLICY)['decision']['vote'],'UP')
    def test_optional_filters_are_explicit_and_risk_is_always_enforced(self):
        s=source()['snapshot']
        self.assertEqual(evaluate(s,dict(DEFAULT_POLICY,price_action_filter=True))['decision']['vote'],'UP')
        s['agents'][1]['vote']='DOWN'
        self.assertIn('alert_price_action_not_aligned',evaluate(s,dict(DEFAULT_POLICY,price_action_filter=True))['decision']['reasons'])
        self.assertIn('alert_regime_blocked',evaluate(s,dict(DEFAULT_POLICY,regime_filter=True))['decision']['reasons'])
        s['agents'][-1]['vote']='BLOCK';self.assertIn('alert_risk_blocked',evaluate(s,dict(DEFAULT_POLICY,indicators=['EMA']))['decision']['reasons'])
        s['agents']=s['agents'][:-1];self.assertEqual(evaluate(s,DEFAULT_POLICY)['decision']['vote'],'ABSTAIN')
    def test_missing_nonfinite_flat_and_extreme_selected_values_abstain(self):
        for changes,selected in [({'ema_fast':None},['EMA']),({'ema_fast':float('nan')},['EMA']),({'ema_fast':1.1},['EMA']),({'rsi':50},['RSI']),({'rsi':90},['RSI']),({'macd_histogram':0},['MACD'])]:
            s=source()['snapshot'];s['agents'][0]['evidence'].update(changes)
            self.assertEqual(evaluate(s,dict(DEFAULT_POLICY,indicators=selected))['decision']['vote'],'ABSTAIN')
    def test_down_direction_and_exact_expiry_independent_of_chart_timeframe(self):
        for period,duration in [(60,300),(300,60)]:
            s=source(period=period)['snapshot'];s['agents'][0]['evidence'].update(ema_fast=1.,rsi=40,macd_histogram=-.01)
            result=evaluate(s,dict(DEFAULT_POLICY,duration_seconds=duration));m=card_model(result,DEFAULTS,fixtures.STAMP)
            self.assertEqual(result['decision']['vote'],'DOWN');self.assertEqual(m['duration_seconds'],duration);self.assertEqual(result['assumptions']['step_seconds'],period)
            self.assertEqual(datetime.fromisoformat(m['expiry_reference_at_utc'])-fixtures.STAMP,timedelta(seconds=duration))

class ConsoleIntegration(unittest.TestCase):
    setUp=fixtures.TelegramTests.setUp
    pair=fixtures.TelegramTests.pair
    sends=fixtures.TelegramTests.sends
    def test_confirmation_requires_pair_and_persists_only_public_settings(self):
        with self.assertRaises(TelegramError):self.alerts.confirm_policy(DEFAULT_POLICY)
        self.pair();status=self.alerts.confirm_policy(DEFAULT_POLICY);self.assertTrue(status['enabled']);self.assertTrue(status['alert_confirmed'])
        text=(Path(self.temp.name)/'alert-policy.json').read_text();self.assertNotIn(fixtures.FAKE_TOKEN,text);self.assertNotIn('7654321',text)
        other=TelegramAlerts(lambda:{},self.temp.name,background=False);self.addCleanup(other.close)
        self.assertEqual(other.policy_config,validate_policy(DEFAULT_POLICY));self.assertIsNone(other.policy_active);self.assertFalse(other.enabled);self.assertIsNone(other.api)
    def test_5m_confirmation_sends_from_new_1m_bar_once_and_diagnoses(self):
        self.value=source();self.pair();self.alerts.confirm_policy(dict(DEFAULT_POLICY,duration_seconds=300));self.clock=fixtures.EPOCH+2
        self.alerts.poll_once();self.alerts.poll_once();self.assertEqual(len(self.sends()),1);self.assertIn('تنتهي الصلاحية خلال 5 دقائق',self.sends()[0]['text']);self.assertIn('14:05',self.sends()[0]['text'])
        counters=self.alerts.status()['counters'];self.assertEqual(counters,{'checked_bars':1,'directional':1,'abstained':0,'attempted':1,'accepted':1})
        self.assertEqual(self.value['snapshot']['decision']['vote'],'ABSTAIN')
        log=(Path(self.temp.name)/'alert-events.jsonl').read_text(encoding='utf-8');events=[json.loads(line) for line in log.splitlines()]
        self.assertEqual([e['event'] for e in events],['checked','attempt','accepted']);self.assertEqual(events[-1]['policy']['duration_seconds'],300)
        self.assertEqual(events[-1]['baseline_vote'],'ABSTAIN');self.assertNotIn(fixtures.FAKE_TOKEN,log);self.assertNotIn('7654321',log)
    def test_no_backlog_on_confirmation_or_reconfirmation(self):
        self.value=source();self.pair();self.clock=fixtures.EPOCH+2;self.alerts.confirm_policy(DEFAULT_POLICY);self.alerts.poll_once();self.assertFalse(self.sends());self.assertEqual(self.alerts.diagnostic['state'],'alert_waiting_next_bar')
        self.alerts.confirm_policy(dict(DEFAULT_POLICY,indicators=['EMA']));self.alerts.poll_once();self.assertFalse(self.sends())
        self.clock=fixtures.EPOCH+62;self.value=source(fixtures.STAMP+timedelta(minutes=1));self.alerts.poll_once();self.assertEqual(len(self.sends()),1)
    def test_invalid_confirmation_cannot_replace_active_configuration(self):
        self.pair();self.alerts.confirm_policy(DEFAULT_POLICY)
        with self.assertRaises(TelegramError):self.alerts.confirm_policy(dict(DEFAULT_POLICY,indicators=[]))
        self.assertTrue(self.alerts.enabled);self.assertEqual(self.alerts.policy_active,validate_policy(DEFAULT_POLICY))
    def test_abstention_late_source_loss_and_pause_are_visible_and_do_not_send(self):
        self.value=source();self.pair();self.alerts.confirm_policy(dict(DEFAULT_POLICY,regime_filter=True));self.clock=fixtures.EPOCH+2;self.alerts.poll_once()
        self.assertEqual(self.alerts.diagnostic['state'],'alert_abstained');self.assertEqual(self.alerts.counters['abstained'],1);self.assertFalse(self.sends())
        self.clock=fixtures.EPOCH+59;self.alerts.confirm_policy(DEFAULT_POLICY);self.clock=fixtures.EPOCH+72;self.value=source(fixtures.STAMP+timedelta(minutes=1));self.alerts.poll_once();self.assertEqual(self.alerts.diagnostic['state'],'alert_too_late');self.assertFalse(self.sends())
        self.value={'state':'browser_feed_stale','price_feed_connected':False};self.alerts.poll_once();self.assertEqual(self.alerts.diagnostic['state'],'alert_waiting_source')
        self.alerts.settings(False,False);self.value=source();self.alerts.poll_once();self.assertFalse(self.sends())
    def test_test_message_never_increments_live_counters_or_confirms_policy(self):
        self.pair();self.alerts.test_message();self.assertFalse(self.alerts.status()['alert_confirmed']);self.assertTrue(all(v==0 for v in self.alerts.counters.values()))

class ConsoleHTTP(unittest.TestCase):
    setUp=fixtures.TelegramHTTP.setUp
    tearDown=fixtures.TelegramHTTP.tearDown
    request=fixtures.TelegramHTTP.request
    def test_confirm_endpoint_is_protected_and_unpaired_confirmation_is_rejected(self):
        self.assertEqual(self.request('confirm-policy',DEFAULT_POLICY,False)[0],403)
        self.assertEqual(self.request('confirm-policy',DEFAULT_POLICY)[0],400)
        self.assertFalse(self.api.calls);self.assertFalse(self.state.telegram.enabled)
    def test_authenticated_confirmation_activates_exact_settings_and_pause_works(self):
        _,value=self.request('connect',{'token':fixtures.FAKE_TOKEN})
        self.api.updates=[{'message':{'chat':{'type':'private','id':7654321},'from':{'id':7654321,'is_bot':False},'date':int(self.state.telegram.clock()),'text':value['pair_command']}}]
        self.assertEqual(self.request('pair',{})[0],200)
        self.assertEqual(self.request('settings',{'enabled':True,'include_abstentions':False})[0],400)
        requested=dict(DEFAULT_POLICY,duration_seconds=300,indicators=['EMA'])
        code,value=self.request('confirm-policy',requested);self.assertEqual(code,200);self.assertEqual(value['alert_active'],requested);self.assertTrue(value['enabled'])
        self.assertEqual(self.request('confirm-policy',dict(requested,indicators=[]))[0],400);self.assertEqual(self.state.telegram.policy_active,requested)
        self.assertEqual(self.request('settings',{'enabled':False,'include_abstentions':False})[0],200);self.assertFalse(self.state.telegram.enabled)

if __name__=='__main__':unittest.main()
