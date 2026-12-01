"""Synthetic fixtures for causal research, pair identity and future-entry alerts."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import unittest
from sniper.engine import Candle,load_csv
from localbot.market_intelligence import analyze,five_minute_context
from localbot.alert_policy import evaluate,validate_policy,DEFAULT_POLICY
from localbot.signal_presentation import card_model,DEFAULTS
from localbot.telegram_alerts import eligible
from localbot.market_watch import MarketWatch
import test_live_feed as feeds
import test_alert_policy as policies
import test_telegram as telegram

ROOT=Path(__file__).resolve().parents[1]
CONFIG=dict(DEFAULT_POLICY,analysis_mode='research',watchlist=['*'],entry_policy='next_minute',ml_enabled=False)

class IntelligenceTests(unittest.TestCase):
    def test_five_minute_context_uses_only_complete_contiguous_matching_bars(self):
        end=datetime(2026,11,26,6,20,tzinfo=timezone.utc)
        rows=[{'time':(end-timedelta(minutes=5-i)).isoformat(),'open':'1.0','close':'1.1'} for i in range(5)]
        snapshot={'available_at':end.isoformat(),'assumptions':{'step_seconds':60},'chart':rows}
        self.assertEqual(five_minute_context(snapshot)['vote'],'UP')
        snapshot['chart']=rows[:-1]
        self.assertEqual(five_minute_context(snapshot)['state'],'unavailable')
        snapshot['chart']=rows+[rows[0]]
        self.assertEqual(five_minute_context(snapshot)['state'],'unavailable')
    @classmethod
    def setUpClass(cls):cls.candles=load_csv(ROOT/'data/synthetic-seed42.csv',60)[0][:220]
    def test_model_training_labels_and_scaler_stay_before_live_and_holdout(self):
        now=self.candles[-1].timestamp+timedelta(minutes=1);value=analyze(self.candles,60,now)
        self.assertEqual(value['basis'],'completed_observed_ohlc_only');self.assertFalse(value['future_candle_known'])
        for model in value['models'].values():
            self.assertIsNotNone(model['training']);t=model['training']['training']
            self.assertLess(t['last_label_exit_index'],t['fit_end_exclusive']);self.assertLess(t['fit_end_exclusive']+5,len(self.candles)-1)
            self.assertEqual(t['entry_delay_bars'],2);self.assertEqual(t['scaler_fit'],'training_prefix_only');self.assertFalse(t['calibrated'])
            self.assertFalse(model['validation']['edge_demonstrated'])
    def test_forming_data_rejected_and_fixed_prefix_does_not_read_appended_future(self):
        now=self.candles[-1].timestamp+timedelta(minutes=1)
        with self.assertRaisesRegex(ValueError,'forming'):analyze(self.candles,60,now-timedelta(seconds=1))
        before=analyze(self.candles,60,now)
        extended=self.candles+[Candle(now,Decimal('999'),Decimal('1000'),Decimal('998'),Decimal('999'))]
        self.assertEqual(before,analyze(extended[:-1],60,now))
    def test_wick_rejection_is_structured_and_no_probability_is_invented(self):
        candles=list(self.candles);previous=candles[-1];c=previous.close
        candles[-1]=Candle(previous.timestamp,c,c+Decimal('.0025'),c-Decimal('.009'),c+Decimal('.002'))
        value=analyze(candles,60,candles[-1].timestamp+timedelta(minutes=1))
        self.assertIn('lower_wick_rejection',value['pattern']['reasons']);self.assertEqual(value['pattern']['vote'],'UP');self.assertTrue(value['not_a_winning_probability'])
    def test_richer_decision_requires_candle_or_momentum_beyond_indicator_vote(self):
        s=policies.source()['snapshot'];s['intelligence']={'recent_bar':{'vote':'UP','body_fraction':.5},'pattern':{'vote':'ABSTAIN'},'trend':{'vote':'UP'},'momentum':{'vote':'DOWN'},'regime':{'state':'RANGE_OR_UNCLEAR'},'models':{}}
        self.assertEqual(evaluate(s,CONFIG)['decision']['vote'],'ABSTAIN')
        s['intelligence']['momentum']['vote']='UP';result=evaluate(s,CONFIG)
        self.assertEqual(result['decision']['vote'],'UP');self.assertEqual(result['decision']['evidence']['research']['agreeing_factors'],2)
        self.assertEqual(datetime.fromisoformat(result['planned_entry_at']),telegram.STAMP+timedelta(minutes=1))
    def test_ml_is_explicit_and_can_veto_without_claiming_calibration(self):
        s=policies.source()['snapshot'];s['intelligence']={'recent_bar':{'vote':'UP','body_fraction':.5},'pattern':{'vote':'UP'},'trend':{'vote':'UP'},'momentum':{'vote':'UP'},'regime':{},'models':{'60':{'vote':'DOWN'}}}
        self.assertEqual(evaluate(s,CONFIG)['decision']['vote'],'UP');self.assertIn('research_ml_not_aligned',evaluate(s,dict(CONFIG,ml_enabled=True))['decision']['reasons'])
        with self.assertRaises(ValueError):validate_policy(dict(CONFIG,analysis_mode='indicators',ml_enabled=True))
    def test_recent_closed_candle_must_confirm_direction_and_not_be_doji(self):
        s=policies.source()['snapshot'];s['intelligence']={'recent_bar':{'vote':'UP','body_fraction':.5},'pattern':{'vote':'ABSTAIN'},'trend':{'vote':'UP'},'momentum':{'vote':'UP'}}
        self.assertEqual(evaluate(s,CONFIG)['decision']['vote'],'UP')
        for recent in [{'vote':'DOWN','body_fraction':.7},{'vote':'UP','body_fraction':.01},{'vote':'ABSTAIN','body_fraction':0},{}]:
            s['intelligence']['recent_bar']=recent;self.assertIn('research_recent_candle_not_confirmed',evaluate(s,CONFIG)['decision']['reasons'])
    def test_research_buy_sell_mapping_and_minute_schedule_are_symmetric(self):
        for vote,side in [('UP','BUY'),('DOWN','SELL')]:
            s=policies.source()['snapshot']
            if vote=='DOWN':s['agents'][0]['evidence'].update(ema_fast=1.,ema_slow=1.1,rsi=40,macd_histogram=-.01)
            s['intelligence']={'recent_bar':{'vote':vote,'body_fraction':.5},'pattern':{'vote':'ABSTAIN'},'trend':{'vote':vote},'momentum':{'vote':vote}}
            result=evaluate(s,CONFIG);model=card_model(result,DEFAULTS,telegram.STAMP)
            self.assertEqual(result['decision']['vote'],vote);self.assertEqual(model['side'],side)
            self.assertEqual(model['entry_reference'],'14:01');self.assertEqual(model['expiry_reference'],'14:02')
    def test_ml_fit_does_not_change_when_only_later_holdout_prices_change(self):
        now=self.candles[-1].timestamp+timedelta(minutes=1);before=analyze(self.candles,60,now)
        changed=list(self.candles)
        for i in range(len(changed)-20,len(changed)):
            c=changed[i];changed[i]=Candle(c.timestamp,c.open*2,c.high*2,c.low*2,c.close*2)
        after=analyze(changed,60,now)
        for duration in ('60','300'):self.assertEqual(before['models'][duration]['training'],after['models'][duration]['training'])
    def test_protocol_replay_uses_next_minute_and_keeps_labels_before_each_fold(self):
        from localbot.live_research import replay
        value=replay(load_csv(ROOT/'data/synthetic-seed42.csv',60)[0][:420],300)
        self.assertFalse(value['delivery_and_fills_verified']);self.assertFalse(value['edge_demonstrated'])
        self.assertEqual(value['entry_delay_bars'],2)
        for fold in value['folds']:
            if fold['ml_training']:self.assertLess(fold['ml_training']['last_label_exit_index'],fold['start']-5)
            for rows in fold['trades'].values():
                for row in rows:
                    self.assertEqual(row['entry_index'],row['signal_index']+2);self.assertEqual(row['exit_index'],row['entry_index']+4)
                    self.assertLess(row['exit_index'],fold['end_exclusive'])
    def test_pair_selection_and_otc_identity_are_exact(self):
        for watch in [['EUR/USD'],['USD/JPY (OTC)']]:self.assertIn('alert_pair_not_selected',evaluate(policies.source()['snapshot'],dict(CONFIG,watchlist=watch))['decision']['reasons'])
        self.assertNotIn('alert_pair_not_selected',evaluate(policies.source()['snapshot'],dict(CONFIG,watchlist=['EUR/USD (OTC)']))['decision']['reasons'])
        for watch in [[],['EURUSD'],['*','EUR/USD'],['EUR/USD','EUR/USD'],[True]]:
            with self.assertRaises(ValueError):validate_policy(dict(CONFIG,watchlist=watch))
    def test_next_minute_entry_is_future_aligned_and_short_lead_is_rejected(self):
        v=policies.source();v['snapshot']=evaluate(v['snapshot'],dict(CONFIG,analysis_mode='indicators'))
        now=telegram.STAMP+timedelta(seconds=20);v['chart']['received_at']=now.isoformat();v['feed']['last_tick']=now.timestamp()
        self.assertIsNotNone(eligible(v,now,telegram.EPOCH-1,False))
        model=card_model(v['snapshot'],DEFAULTS,now);self.assertEqual(model['entry_reference'],'14:01');self.assertEqual(model['expiry_reference'],'14:02')
        too_late=telegram.STAMP+timedelta(seconds=51);v['chart']['received_at']=too_late.isoformat();v['feed']['last_tick']=too_late.timestamp()
        self.assertIsNone(eligible(v,too_late,telegram.EPOCH-1,False))
        bad=deepcopy(v['snapshot']);bad['planned_entry_at']=(telegram.STAMP+timedelta(minutes=2)).isoformat()
        with self.assertRaises(ValueError):card_model(bad,DEFAULTS,now)

class WatchTests(unittest.TestCase):
    setUp=feeds.BrowserFeedTests.setUp
    def batch(self):
        book=dict(self.payload);book.pop('adapter_sha256');book['live']={'time':int(feeds.NOW.timestamp())//60*60,'open':1.01,'high':1.012,'low':1.009,'close':1.011,'last_tick':feeds.NOW.timestamp()-.1,'complete_open_observed':False}
        return {'context_id':self.chart['context_id'],'books':[book],'catalog':['EUR/USD (OTC)','USD/JPY'],'adapter_sha256':'a'*64}
    def test_two_received_pairs_are_isolated_and_forming_price_never_enters_decision(self):
        watch=MarketWatch(self.binding,Path(self.temp.name)/'watch');batch=self.batch();other=deepcopy(batch['books'][0]);other['symbol']='USDJPY';batch['books'].append(other)
        watch.update(batch,feeds.NOW);views=watch.views(feeds.NOW);self.assertEqual(len(views),2);self.assertTrue(all(v['price_feed_connected'] for v in views))
        ids={v['snapshot']['asset']:v['snapshot']['signal_id'] for v in views};self.assertNotEqual(ids['EUR/USD (OTC)'],ids['USD/JPY'])
        for v in views:self.assertFalse(v['live']['used_for_signal']);self.assertEqual(v['snapshot']['data']['binding_mode'],'passive_pair_stream')
        batch['books'][0]['live']['close']=1.0115;watch.update(batch,feeds.NOW);self.assertEqual(ids,{v['snapshot']['asset']:v['snapshot']['signal_id'] for v in watch.views(feeds.NOW)})
    def test_loss_of_stream_or_account_switch_invalidates_all_cached_views(self):
        watch=MarketWatch(self.binding,Path(self.temp.name)/'watch');batch=self.batch();watch.update(batch,feeds.NOW)
        watch.update(dict(batch,books=[]),feeds.NOW);self.assertTrue(all(not v['price_feed_connected'] for v in watch.views(feeds.NOW)))
        watch.update(batch,feeds.NOW);self.binding.update(dict(self.context,account_mode='real'),feeds.NOW)
        self.assertTrue(all(not v['price_feed_connected'] for v in watch.views(feeds.NOW)))
        with self.assertRaises(ValueError):watch.update(batch,feeds.NOW)
    def test_new_real_context_accepts_only_a_matching_passive_feed(self):
        watch=MarketWatch(self.binding,Path(self.temp.name)/'watch');batch=self.batch()
        watch.update(batch,feeds.NOW)
        chart=self.binding.update(dict(self.context,account_mode='real'),feeds.NOW)
        with self.assertRaises(ValueError):watch.update(batch,feeds.NOW)
        watch.update(dict(batch,context_id=chart['context_id']),feeds.NOW)
        view=watch.views(feeds.NOW)[0]
        self.assertTrue(view['price_feed_connected'])
        self.assertEqual(view['chart']['account_mode'],'real')
        self.assertEqual(view['snapshot']['data']['workspace_binding']['account_mode'],'real')
    def test_stale_unknown_extra_fields_or_invalid_partial_fail_closed(self):
        for change in ['identity','extra','partial','stale']:
            watch=MarketWatch(self.binding,Path(self.temp.name)/change);batch=self.batch();watch.update(batch,feeds.NOW);bad=deepcopy(batch)
            if change=='identity':bad['context_id']='x'*64
            elif change=='extra':bad['books'][0]['session']='NEVER_STORE'
            elif change=='partial':bad['books'][0]['live']['high']=.1
            else:bad['books'][0]['last_tick']-=15
            with self.assertRaises(ValueError):watch.update(bad,feeds.NOW)
            self.assertTrue(all(not v['price_feed_connected'] for v in watch.views(feeds.NOW)))
    def test_inventory_never_claims_all_broker_pairs_are_received(self):
        watch=MarketWatch(self.binding,Path(self.temp.name)/'watch');watch.update(self.batch(),feeds.NOW);inventory=watch.inventory()
        self.assertIn('USD/JPY',inventory['pairs']);self.assertFalse(inventory['all_broker_pairs_verified']);self.assertEqual(sum(v['price_feed_connected'] for v in watch.views(feeds.NOW)),1)
    def test_catalog_names_cannot_create_prices_when_demo_badge_is_covered(self):
        watch=MarketWatch(self.binding,Path(self.temp.name)/'watch');self.binding.update(dict(self.context,account_mode='unknown'),feeds.NOW)
        watch.observe_pairs({'pairs':['EUR/USD (OTC)','USD/JPY'],'adapter_sha256':'a'*64})
        self.assertEqual(len(watch.inventory()['pairs']),2);self.assertEqual(watch.views(feeds.NOW),[])
        for names in [['bad'],['EUR/USD',True]]:
            with self.assertRaises(ValueError):watch.observe_pairs({'pairs':names,'adapter_sha256':'a'*64})

if __name__=='__main__':unittest.main()
