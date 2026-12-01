from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import tempfile,unittest,json
from localbot.chart_binding import ChartBinding
from localbot.live_feed import LiveFeed

NOW=datetime(2026,10,28,12,0,2,tzinfo=timezone.utc)
class BrowserFeedTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.binding=ChartBinding();self.context={'state':'observed','asset':'EUR/USD','otc':True,'step_seconds':60,'account_mode':'demo','page_origin':'https://quotex.com'}
  self.chart=self.binding.update(self.context,NOW);self.feed=LiveFeed(self.binding,Path(self.temp.name))
  end=int(NOW.timestamp())//60*60
  self.payload={'state':'ready','context_id':self.chart['context_id'],'symbol':'EURUSD_otc','period':60,'last_tick':NOW.timestamp()-0.1,'event':'history/list/v2','schema':'v2_time_open_close_high_low','adapter_sha256':'a'*64,'bars':[{'time':end-(80-i)*60,'open':1+i*.0001,'high':1.002+i*.0001,'low':.998+i*.0001,'close':1.0002+i*.0001} for i in range(80)]}
 def view(self,now=NOW):return self.feed.overlay(self.binding.summary([],now),now)
 def test_received_closed_bars_reach_deterministic_agents_with_real_observation_label(self):
  self.feed.update(self.payload,NOW);v=self.view();s=v['snapshot'];self.assertTrue(v['price_feed_connected']);self.assertEqual(s['bars'],80);self.assertEqual(s['data']['kind'],'quotex-browser-observed');self.assertFalse(s['data']['capture']['synthetic']);self.assertFalse(v['actionable']);self.assertFalse(v['execution_enabled']);self.assertFalse(s['data']['provenance_verified']);self.assertEqual(len(s['agents']),5);self.assertIsNone(s['model']);self.assertIn('not read from',s['data']['capture']['payout_basis'])
 def test_heartbeat_does_not_recompute_or_duplicate_signal_logs(self):
  self.feed.update(self.payload,NOW);self.assertFalse(self.feed.update(self.payload,NOW)['recomputed']);self.assertEqual(len((Path(self.temp.name)/'signals.jsonl').read_text(encoding='utf-8').splitlines()),1)
 def test_ready_chart_updates_live_price_without_reanalyzing_closed_candles(self):
  self.feed.update(self.payload,NOW)
  signal=self.view()['snapshot']['signal_id']
  start=int(NOW.timestamp())//60*60
  preview=dict(self.payload,last_price=1.2,forming={'time':start,'open':1,'high':1.2,'low':1,'close':1.2})
  self.assertFalse(self.feed.update(preview,NOW)['recomputed'])
  view=self.view()
  self.assertEqual(view['raw_source']['last_price'],1.2)
  self.assertEqual(view['live']['close'],1.2)
  self.assertFalse(view['live']['used_for_signal'])
  self.assertEqual(view['snapshot']['signal_id'],signal)
  self.assertEqual(len((Path(self.temp.name)/'signals.jsonl').read_text(encoding='utf-8').splitlines()),1)
  self.binding.update(dict(self.context,asset='USD/JPY'),NOW)
  self.assertIsNone(self.view()['live'])
  self.assertFalse(self.view()['raw_price_connected'])
 def test_forming_future_duplicate_gapped_or_bad_prices_fail_and_hide_previous_result(self):
  for change in ('forming','duplicate','gap','nan','ohlc','boolean'):
   self.feed.update(self.payload,NOW);bad=deepcopy(self.payload)
   if change=='forming':bad['bars'][-1]['time']+=60
   elif change=='duplicate':bad['bars'][-1]['time']-=60
   elif change=='gap':bad['bars'].pop(20)
   elif change=='nan':bad['bars'][-1]['close']='NaN'
   elif change=='ohlc':bad['bars'][-1]['low']=5
   else:bad['bars'][-1]['close']=True
   with self.subTest(change=change),self.assertRaises(ValueError):self.feed.update(bad,NOW)
   self.assertIsNone(self.view()['snapshot'])
 def test_otc_timeframe_schema_and_auth_fields_cannot_be_guessed(self):
  for changes in ({'symbol':'EURUSD'},{'period':300},{'schema':'guessed'},{'token':'secret'},{'adapter_sha256':'bad'}):
   with self.subTest(changes=changes),self.assertRaises(ValueError):self.feed.update(dict(self.payload,**changes),NOW)
 def test_quote_silence_hides_result_even_if_chart_heartbeat_keeps_working(self):
  self.feed.update(self.payload,NOW);later=NOW+timedelta(seconds=11);self.binding.update(self.context,NOW+timedelta(seconds=6));self.binding.update(self.context,later);self.assertIsNone(self.view(later)['snapshot']);self.assertEqual(self.view(later)['state'],'browser_feed_stale')
 def test_missing_and_future_market_ticks_clear_prices_until_a_valid_reconnect(self):
  self.feed.update(self.payload,NOW)
  for tick in (None,NOW.timestamp()+4,float('inf')):
   with self.assertRaisesRegex(ValueError,'browser_feed_stale'):
    self.feed.update(dict(self.payload,last_tick=tick),NOW)
   view=self.view();self.assertFalse(view['raw_price_connected']);self.assertEqual(view['feed']['error'],'browser_feed_stale')
  self.feed.update(self.payload,NOW);self.assertTrue(self.view()['raw_price_connected'])
 def test_asset_interval_change_hides_previous_result(self):
  self.feed.update(self.payload,NOW);self.binding.update(dict(self.context,asset='USD/JPY'),NOW);self.assertEqual(self.view()['state'],'chart_changed');self.assertIsNone(self.view()['snapshot'])
 def test_unknown_or_real_account_never_accepts_candles(self):
  for mode in ('real','unknown'):
   chart=self.binding.update(dict(self.context,account_mode=mode),NOW)
   with self.assertRaisesRegex(ValueError,'demo_required'):self.feed.update(dict(self.payload,context_id=chart['context_id']),NOW)
 def test_stale_tick_or_stale_completed_bar_is_rejected(self):
  with self.assertRaisesRegex(ValueError,'stale'):self.feed.update(dict(self.payload,last_tick=NOW.timestamp()-12),NOW)
  old=deepcopy(self.payload)
  for b in old['bars']:b['time']-=600
  with self.assertRaisesRegex(ValueError,'stale'):self.feed.update(old,NOW)
 def test_receiver_waiting_or_closed_immediately_abstains(self):
  self.feed.update(self.payload,NOW);self.feed.update(dict(self.payload,state='waiting',bars=[]),NOW);self.assertIsNone(self.view()['snapshot']);self.assertFalse(self.view()['price_feed_connected'])
 def test_tick_preview_validates_visible_pair_and_never_reaches_analysis(self):
  payload=dict(self.payload,state='observing',event='observed_ticks',schema='tick_ohlc',bars=[],last_price=1.23)
  self.assertEqual(self.feed.update(payload,NOW)['state'],'browser_tick_observation')
  view=self.view()
  self.assertTrue(view['raw_price_connected'])
  self.assertFalse(view['price_feed_connected'])
  self.assertIsNone(view['snapshot'])
  self.assertEqual(view['raw_source']['last_price'],1.23)
  self.assertEqual(view['raw_source']['data']['kind'],'quotex-tick-observed')
  self.assertFalse((Path(self.temp.name)/'signals.jsonl').exists())
  self.feed.update(dict(payload,bars=self.payload['bars'][-1:]),NOW)
  self.assertEqual(len(self.view()['observed_chart']),1)
  with self.assertRaisesRegex(ValueError,'chart_binding_mismatch'):
   self.feed.update(dict(payload,symbol='USDJPY'),NOW)
  self.assertFalse(self.view()['raw_price_connected'])
 def test_tick_preview_exposes_unfinished_candle_only_in_its_own_window(self):
  from datetime import timedelta
  start=int(NOW.timestamp())//60*60
  ingested=NOW+timedelta(seconds=57)
  self.binding.update(self.context,ingested)
  payload=dict(self.payload,state='observing',event='observed_ticks',schema='tick_ohlc',bars=[],last_price=1.2,
               context_id=self.binding.view(ingested)['context_id'],last_tick=ingested.timestamp(),
               forming={'time':start,'open':1,'high':1.2,'low':1,'close':1.2})
  self.feed.update(payload,ingested)
  self.assertEqual(self.view(ingested)['live']['close'],1.2)
  self.assertFalse(self.view(ingested)['live']['used_for_signal'])
  self.assertEqual(self.view(ingested)['observed_chart'],[])
  self.assertIsNone(self.view(ingested+timedelta(seconds=2))['live'])
  with self.assertRaisesRegex(ValueError,'invalid_forming_observation'):
   self.feed.update(dict(payload,last_price=1.25),ingested)
 def test_historical_candles_can_display_through_a_gap_without_live_analysis(self):
  bars=[dict(row,time=row['time']-3600) for row in self.payload['bars'][-3::2]]
  payload=dict(self.payload,state='history_only',bars=bars,last_tick=None,last_price=None)
  self.assertEqual(self.feed.update(payload,NOW)['state'],'browser_history_observation')
  view=self.view()
  self.assertTrue(view['raw_price_connected'])
  self.assertEqual(len(view['observed_chart']),2)
  self.assertEqual(view['raw_source']['data']['kind'],'quotex-history-observed')
  self.assertIsNone(view['raw_source']['last_price'])
  self.assertIsNone(view['snapshot'])
  self.assertFalse(view['price_feed_connected'])
  self.assertFalse((Path(self.temp.name)/'signals.jsonl').exists())
  self.binding.update(dict(self.context,asset='USD/JPY'),NOW)
  self.assertFalse(self.view()['raw_price_connected'])
 def test_unavailable_page_with_retained_metadata_is_not_an_observed_chart(self):
  self.feed.update(self.payload,NOW);chart=self.binding.update(dict(self.context,state='unavailable'),NOW)
  self.assertEqual(self.view()['state'],'chart_unavailable');self.assertIsNone(self.view()['snapshot'])
  with self.assertRaisesRegex(ValueError,'chart_unavailable'):self.feed.update(dict(self.payload,context_id=chart['context_id']),NOW)
 def test_latest_evidence_and_provenance_are_saved_without_account_data(self):
  self.feed.update(self.payload,NOW);s=json.loads((Path(self.temp.name)/'latest.json').read_text(encoding='utf-8'));self.assertEqual(s['data']['capture']['adapter_sha256'],'a'*64);self.assertEqual(len(s['provenance']['input_sha256']),64);self.assertNotIn('ssid',json.dumps(s))
if __name__=='__main__':unittest.main()
