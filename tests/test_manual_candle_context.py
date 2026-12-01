from datetime import datetime, timezone

import pytest

from localbot.manual_candle_context import candle_context
from localbot.radar_timeframes import confirm_minute_signal
from localbot.strategy_learning import BASIS, daily_report, observed_cycle
from test_radar_timeframes import minute_signal


CLOSE = 1800000000


def history(values):
    return [(CLOSE - (len(values)-index)*60, *bar) for index,bar in enumerate(values)]


BASE = [(10, 10.5, 9.5, 10.1), (10.1, 10.6, 9.7, 10)] * 4


@pytest.mark.parametrize('tail,expected', [
    ([(10,10.4,9.8,10.1), (10.1,11.1,10,10.99)], 'fresh_impulse'),
    ([(10,11.4,9.8,11.3), (11.1,11.45,10.58,11.42)], 'confirmed_retest'),
    ([(10,11.4,9.8,11.3), (11.3,11.45,10.1,10.3)], 'failed_breakout'),
    ([(10,10.5,9.8,10.35), (10.35,11.1,10.3,10.4)], 'failed_breakout'),
])
def test_breakout_scenarios_match_buy_and_sell(tail, expected):
    bars = history(BASE+tail)
    up = candle_context(bars,CLOSE,'UP')
    mirrored = [(t,25-o,25-l,25-h,25-c) for t,o,h,l,c in bars]
    down = candle_context(mirrored,CLOSE,'DOWN')
    assert up['setup']==down['setup']==expected
    assert up['level']==pytest.approx(25-down['level'])
    assert up['direction']=='UP' and down['direction']=='DOWN'


def test_waits_for_a_contiguous_closed_window():
    bars = history(BASE+[(10,10.4,9.8,10.1),(10.1,11.1,10,10.99)])
    assert candle_context(bars[:-2]+bars[-1:],CLOSE,'UP') is None
    assert candle_context(bars+[(CLOSE,10,11,9,10.5)],CLOSE,'UP') is None
    assert candle_context(bars,CLOSE+60,'UP') is None


def test_doji_without_direction_does_not_invent_a_buy():
    bars=history(BASE+[(10,10.45,9.75,10.30),(10.3,10.75,9.5,10.3)])
    context=candle_context(bars,CLOSE,'ABSTAIN')
    assert context['direction']=='ABSTAIN'
    assert context['patterns']==['doji']


def test_manual_chart_reads_context_without_changing_the_strategy_vote():
    source,view,now=minute_signal()
    source['alert_policy']['version']='1.2-balanced-fast'
    result=confirm_minute_signal(source,view,now)
    assert result['decision']['vote']=='UP'
    context=result['decision']['evidence']['manual_candle_context']
    assert context['as_of']==int(now.timestamp())//60*60
    source['alert_policy'].pop('version')
    assert 'manual_candle_context' not in confirm_minute_signal(source,view,now)['decision']['evidence']


def test_reports_group_manual_context_by_feed_and_count_direct_only():
    row = {'id':'a', 'message_id':1, 'source_kind':'quotex-browser-observed',
           'basis':BASIS, 'asset':'EUR/JPY (OTC)', 'entry_at':'2026-11-29T13:00:00+00:00',
           'source_account_mode':'real','duration_seconds':60,'state':'WIN',
           'stages':[{'stage':0,'state':'LOSS'},{'stage':1,'state':'WIN'}],
           'manual_candle_context':{'version':'manual-candle-context-1','setup':'failed_breakout'}}
    otc=observed_cycle(row)
    spot=observed_cycle({**row,'asset':'EUR/JPY','id':'b'})
    old=observed_cycle({**row,'id':'c','manual_candle_context':{}})
    day=int(datetime(2026,11,29,tzinfo=timezone.utc).timestamp())
    study=daily_report(day,[otc,spot,old],day)['manual_candle_study']
    assert len(study)==2
    assert {r['otc'] for r in study}=={False,True}
    assert all(r['direct']['loss']==1 and r['direct']['win']==0 for r in study)
