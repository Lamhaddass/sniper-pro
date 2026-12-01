from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from localbot.ai_trading import AITrading, ForecastHistory, closed_bars, forecast, moving_average_context
from localbot.telegram_alerts import eligible
from localbot.ai_trading_replay import direct_result

END=1_790_000_100


def fixture(period=60,count=300):
    end=END//period*period
    chart={'asset':'GBP/JPY','otc':True,'account_mode':'demo','context_id':'ctx',
           'page_origin':'https://quotex.com','fresh':True,'step_seconds':period}
    rows=[]
    for i in range(count):
        start=end-(count-i)*period
        price=100+i*.05
        rows.append(dict(time=datetime.fromtimestamp(start,timezone.utc).isoformat(),
                         open=price,high=price+.06,low=price-.01,close=price+.05))
    source={'asset':'GBP/JPY (OTC)','data':{'kind':'quotex-browser-observed',
            'capture':{'synthetic':False},'workspace_binding':dict(chart)},
            'assumptions':{'step_seconds':period},'chart':rows}
    view={'chart':chart,'observed_chart':rows,'price_feed_connected':True,'feed':{'last_tick':end}}
    return source,view,datetime.fromtimestamp(end+2,timezone.utc)


class TradingTests(unittest.TestCase):
    def test_moving_average_context_distinguishes_pullback_extension_and_loss_of_alignment(self):
        features={'atr':1,'ema':{'ema9':101.5,'ema21':101,'ema50':100.5},
                  'ema_series':{'ema9':[[0,101.2]]*4,'ema21':[[0,100.85]]*4},
                  'slopes':{'ema50':.025}}
        pulled=moving_average_context((0,101.25,102.1,101.05,101.85),features)
        self.assertEqual((pulled['state'],pulled['direction']),('pullback','UP'))
        self.assertEqual(pulled['slope_atr'],{'ema9':.1,'ema21':.05,'ema50':.025})
        aligned=moving_average_context((0,101.9,102.3,101.8,102.1),features)
        self.assertEqual(aligned['state'],'aligned')
        extended=moving_average_context((0,103.4,104.2,103.3,104),features)
        self.assertEqual(extended['state'],'extended')
        failed=moving_average_context((0,101.9,102,100.8,100.9),features)
        self.assertEqual((failed['state'],failed['direction']),('transition','NEUTRAL'))
        features['ema']={'ema9':101.1,'ema21':101,'ema50':100.95}
        self.assertEqual(moving_average_context((0,101,101.1,100.95,101.05),features)['state'],'compressed')
        features.update(ema={'ema9':100.5,'ema21':101,'ema50':101.5},
                        ema_series={'ema9':[[0,100.8]]*4,'ema21':[[0,101.15]]*4},
                        slopes={'ema50':-.025})
        bearish=moving_average_context((0,100.75,100.95,99.9,100.15),features)
        self.assertEqual((bearish['state'],bearish['direction']),('pullback','DOWN'))

    def test_breakout_confirmation_only_uses_two_closed_candles_beyond_the_previous_range(self):
        bars=[(i*60,100+i%2*.1,101,99,100+(i+1)%2*.1) for i in range(55)]
        first=bars[:-1]+[(54*60,100,103,99.9,102)]
        assert forecast(first,60)['agents']['structure']['confirmed_breakout']==0
        second=first+[(55*60,102,103.3,100.9,102.5)]
        assert forecast(second,60)['agents']['structure']['confirmed_breakout']==1
        rejected=first+[(55*60,102,103.3,100,100.4)]
        assert forecast(rejected,60)['agents']['structure']['confirmed_breakout']==0

    def test_direct_replay_uses_the_delayed_entry_candle_and_respects_the_fold(self):
        indexed={60:(100,104,99,103),120:(103,103,100,101)}
        self.assertEqual(direct_result(indexed,60,60,180,'UP'),'loss')
        self.assertEqual(direct_result(indexed,60,60,180,'DOWN'),'win')
        self.assertIsNone(direct_result(indexed,60,60,179,'UP'))
        self.assertIsNone(direct_result(indexed,60,300,420,'DOWN'))

    def test_aud_jpy_six_alternating_closed_candles_block_an_alert(self):
        source, view, now = fixture()
        latest = source['chart'][-6:]
        values = [(102.741,102.736),(102.736,102.740),(102.740,102.730),
                  (102.730,102.734),(102.734,102.677),(102.677,102.689)]
        for bar,(opening,closing) in zip(latest,values):
            bar.update(open=opening,high=max(opening,closing)+.02,low=min(opening,closing)-.02,close=closing)
        source['available_at']=datetime.fromtimestamp(int(now.timestamp())//60*60,timezone.utc).isoformat()
        result=AITrading().evaluate(source,view,now,{'duration_seconds':60})
        self.assertEqual(result['decision']['reasons'],['ai_trading_choppy_market'])
        self.assertEqual(result['decision']['evidence']['body_flips_6'],5)
        self.assertEqual(result['decision']['vote'],'ABSTAIN')

    def test_m1_m5_reuse_history_without_mixing_and_expire_on_stale_tick(self):
        engine=AITrading();source,view,now=fixture()
        contexts=engine.analyze(source,view,now)
        m1,m5=contexts['60'],contexts['300']
        self.assertEqual((m1['state'],m5['state']),('ready','ready'))
        self.assertEqual(m5['source_basis'],'aggregated_m1')
        self.assertNotEqual(m1['id'],m5['id'])
        self.assertEqual([p['time']-m5['source_close'] for p in m5['points']],[300,600,900])
        view['chart']['otc']=False
        self.assertEqual(engine.analyze(source,view,now)['60']['reason'],'chart_mismatch')
        view['chart']['otc']=True
        view['feed']['last_tick']-=15
        self.assertEqual(engine.analyze(source,view,now)['300']['reason'],'stale_data')

    def test_native_m5_does_not_fabricate_m1(self):
        source,view,now=fixture(300,60)
        contexts=AITrading().analyze(source,view,now)
        self.assertEqual(contexts['300']['source_basis'],'native')
        self.assertEqual(contexts['60']['reason'],'native_lower_timeframe_required')

    def test_missing_minute_blocks_latest_m5_bucket(self):
        source,view,now=fixture()
        view['observed_chart'].pop(-3)
        self.assertEqual(AITrading().analyze(source,view,now)['300']['state'],'warming_up')

    def test_flat_inputs_are_finite_and_trajectory_is_neutral(self):
        bars=closed_bars({t:(100,100,100,100) for t in range(0,3600,60)},60,60,3600)
        result=forecast(bars,60)
        self.assertEqual(result['direction'],'NEUTRAL')
        self.assertEqual(result['indicators']['adx'],0)
        self.assertTrue(all(point['close']==100 and point['low']<100<point['high'] for point in result['points']))

    def test_history_is_deduplicated_and_unaligned_forecasts_abstain(self):
        source,view,now=fixture()
        with TemporaryDirectory() as folder:
            path=Path(folder)/'history.sqlite'
            for _ in range(2):
                evaluated=AITrading(ForecastHistory(path)).evaluate(source,view,now,{'duration_seconds':60})
                self.assertIsNone(eligible(dict(view,state='browser_candles_analysis',snapshot=evaluated),now,0,False))
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM forecasts').fetchone()[0],2)
