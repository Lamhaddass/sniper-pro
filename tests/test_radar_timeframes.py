from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from localbot.radar_learning import RadarLearning
from localbot.market_opportunities import scan_opportunities
from localbot.radar_timeframes import confirm_minute_signal, radar_timeframes
from localbot.telegram_alerts import TelegramAlerts, eligible
from test_outcomes import START


def test_chart_trade_waits_for_shallow_late_break_with_neutral_m3_and_m5():
    source,view,now=minute_signal()
    source['alert_policy']['version']='1.2-balanced-fast'
    frames={'60':{'source_close':int(now.timestamp())//60*60,'relation':'aligned',
                   'entry_timing':{'state':'neutral','direction':'ABSTAIN',
                                   'travel_to_range':4.739,'break_to_range':.217}},
            '180':{'state':'observed','relation':'neutral'},
            '300':{'state':'observed','relation':'neutral'}}
    with patch('localbot.radar_timeframes.radar_timeframes',return_value=frames):
        rejected=confirm_minute_signal(source,view,now)['decision']
        assert rejected['vote']=='ABSTAIN'
        assert rejected['evidence']['timeframe_confirmation']['cause']=='late_extension'
        frames['300']['state']='warming_up'
        assert confirm_minute_signal(source,view,now)['decision']['vote']=='UP'


@pytest.mark.parametrize('scope', [None, 'radar'])
def test_same_range_rule_for_chart_and_radar_requires_fresh_opposition_and_no_candle_support(scope):
    source, view, now = minute_signal()
    source['alert_policy'].update(version='1.2-balanced-fast', analysis_mode='indicators')
    source['data']['workspace_binding']['source_scope'] = scope
    evidence = source['decision']['evidence']
    evidence.update(market_regime={'state':'RANGE_OR_UNCLEAR'},
                    candle={'vote':'ABSTAIN'}, pattern={'vote':'ABSTAIN'})
    close = int(now.timestamp())//60*60
    frames = {
        '60': {'source_close':close, 'relation':'aligned',
               'entry_timing':{'state':'neutral','direction':'ABSTAIN'}},
        '300': {'state':'observed','relation':'neutral'},
        **{str(period):{'state':'observed','relation':'opposed','source_close':close//period*period}
           for period in (120,180)},
    }
    with patch('localbot.radar_timeframes.radar_timeframes',return_value=frames):
        decision = confirm_minute_signal(source,view,now)['decision']
        assert decision['vote']=='ABSTAIN'
        assert decision['evidence']['timeframe_confirmation']['cause']=='range_with_opposing_m2_m3'
        evidence['candle']['vote']='UP'
        assert confirm_minute_signal(source,view,now)['decision']['vote']=='UP'
        evidence['candle']['vote']='ABSTAIN'
        frames['180']['source_close']-=180
        assert confirm_minute_signal(source,view,now)['decision']['vote']=='UP'


def test_chart_trade_records_the_shallow_breakout_study_without_blocking_a_signal():
    source, view, now = minute_signal()
    source['alert_policy'].update(version='1.2-balanced-fast', analysis_mode='indicators')
    source['decision']['evidence'].update(candle={'vote':'UP'},
        pattern={'vote':'UP','reasons':['resistance_breakout']})
    close = int(now.timestamp())//60*60
    timing = {'state':'neutral','direction':'ABSTAIN','travel_to_range':4.95,'break_to_range':.225}
    frames = {'60':{'source_close':close,'relation':'aligned','entry_timing':timing},
              '300':{'state':'observed','relation':'aligned'}}
    with patch('localbot.radar_timeframes.radar_timeframes',return_value=frames):
        decision = confirm_minute_signal(source,view,now)['decision']
        assert decision['vote']=='UP'
        assert decision['evidence']['chart_breakout_study']=='extended_shallow_breakout'
        timing['break_to_range']=1.058
        deep = confirm_minute_signal(source,view,now)['decision']
        assert deep['vote']=='UP'
        assert 'chart_breakout_study' not in deep['evidence']


def market(count, step=60):
    bars=[]
    for i in range(count):
        price=100+i*.035
        bars.append({'time':(START+timedelta(seconds=i*step)).isoformat(),'open':price,
                     'high':price+.07,'low':price-.02,'close':price+.04})
    chart={'context_id':'ctx','step_seconds':step,'asset':'USD/COP','otc':True,'fresh':True,
           'account_mode':'real','page_origin':'https://quotex.com'}
    source={'asset':'USD/COP (OTC)','chart':bars,
            'data':{'kind':'quotex-browser-observed','capture':{'synthetic':False},'workspace_binding':dict(chart)}}
    return source,{'chart':chart,'raw_source':source,'observed_chart':bars}


def test_five_minute_context_requires_complete_groups_and_ignores_forming_candles():
    source,view=market(71)
    now=START+timedelta(minutes=70,seconds=2)
    result=radar_timeframes(source,view,now,'DOWN')
    assert set(result)=={'60','120','180','300'}
    assert result['300']['relation'] in ('opposed','near_level')
    assert result['300']['source_close']==now.timestamp()-2
    view['observed_chart'][-1]['high']=99999
    assert radar_timeframes(source,view,now,'DOWN')==result
    view['observed_chart'].pop(68)
    assert radar_timeframes(source,view,now,'DOWN')['300']['state']=='warming_up'


def test_radar_study_waits_for_exact_later_bars_and_persists_result(tmp_path):
    _,view=market(65)
    study=RadarLearning(tmp_path/'study.sqlite3')
    decision_at=START+timedelta(minutes=61,seconds=1)
    study.observe(view,{'direction':'UP','radar_reason':'radarReasonTrend'},60,decision_at)
    before=study.summary(decision_at)
    assert before['observations']==1
    assert sum(x['pending'] for x in before['five_minute_contexts'].values())==1
    settled_at=decision_at+timedelta(minutes=2)
    study.observe(view,None,60,settled_at)
    after=RadarLearning(tmp_path/'study.sqlite3').summary(settled_at)
    assert sum(x['win'] for x in after['five_minute_contexts'].values())==1
    assert sum(x['abstain'] for x in after['five_minute_contexts'].values())==1


def test_m5_analysis_uses_closed_m5_and_radar_learning_settles_exact_next_bar(tmp_path):
    source,view=market(72,step=300)
    close=START+timedelta(minutes=350)
    now=close+timedelta(seconds=1)
    frames=radar_timeframes(source,view,now,'UP')
    assert frames['300']['source_close']==close.timestamp()
    assert 'entry_timing' in frames['300']
    assert frames['600']['state']==frames['900']['state']==frames['1800']['state']=='observed'
    study=RadarLearning(tmp_path/'study.sqlite3')
    study.observe(view,{'direction':'UP','source_close':close.timestamp()},300,now)
    assert sum(x['pending'] for x in study.summary(now)['five_minute_contexts'].values())==1
    later=now+timedelta(minutes=10)
    study.observe(view,None,300,later)
    assert sum(x['win'] for x in study.summary(later)['five_minute_contexts'].values())==1


def test_radar_stores_strategy_reference_independently_of_live_observations(tmp_path):
    path = tmp_path / 'study.sqlite3'
    study = RadarLearning(path)
    assert study.summary(START)['strategy_references'] == []
    source, view = market(65)
    now = START + timedelta(minutes=61, seconds=1)
    study.observe(view, None, 60, now)
    policy = {'policy_id': 'reference-policy', 'version': '1.2-balanced-fast',
              'duration_seconds': 60, 'entry_policy': 'next_minute'}
    common = {'basis': 'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS',
              'source_kind': 'quotex-browser-observed', 'manually_resolved': False,
              'message_id': 1, 'policy': policy}
    rows = [
        dict(common, signal_id='a', source_scope='radar', entry_at=START.isoformat(),
             state='WIN', stages=[{'state': 'LOSS'}, {'state': 'WIN'}]),
        dict(common, signal_id='b', entry_at=(START + timedelta(minutes=1)).isoformat(),
             state='UNKNOWN', stages=[{'state': 'UNKNOWN'}]),
    ]
    saved = study.record_strategy_reference(rows, now.isoformat())
    assert saved['direct'] == {'WIN': 0, 'LOSS': 1, 'DRAW': 0, 'UNKNOWN': 1, 'PENDING': 0}
    assert saved['final'] == {'WIN': 1, 'LOSS': 0, 'DRAW': 0, 'UNKNOWN': 1, 'PENDING': 0}
    assert saved['gale_wins'] == {'gale_1': 1, 'gale_2': 0}
    assert saved['sources'] == {'radar': 1, 'chart_trade': 1}
    repeated_row = dict(rows[1], state='WIN', stages=[{'state': 'WIN'}])
    assert study.record_strategy_reference([rows[0], repeated_row], now.isoformat()) == saved
    summary = RadarLearning(path).summary(now)
    assert summary['observations'] == 1
    assert summary['strategy_references'] == [saved]
    with pytest.raises(ValueError, match='mixed_strategy_reference_policy'):
        study.record_strategy_reference([rows[0], dict(rows[1], policy={})], now.isoformat())
    with pytest.raises(ValueError, match='invalid_strategy_reference_cohort'):
        study.record_strategy_reference([dict(rows[0], manually_resolved=True)], now.isoformat())


def minute_signal(count=70):
    source,view=market(count)
    closed=START+timedelta(minutes=count)
    view['chart'].update(state='observed',received_at=(closed+timedelta(seconds=2)).isoformat())
    source.update(available_at=closed.isoformat(),assumptions={'step_seconds':60},signal_id='a'*64,
                  alert_policy={'duration_seconds':60,'entry_policy':'next_minute'},
                  decision={'vote':'UP','reasons':[], 'evidence':{'selected_indicator_votes':{}}})
    source['data']['sha256']='b'*64
    view.update(state='browser_candles_analysis',price_feed_connected=True,snapshot=source,
                feed={'last_tick':(closed+timedelta(seconds=2)).timestamp()})
    return source,view,closed+timedelta(seconds=2)


def reject_at_resistance(view):
    for i,(opening,high,low,close) in enumerate([
        (102.45,102.56,102.38,102.5),(102.5,102.53,102.37,102.4),
        (102.4,102.43,102.26,102.29),(102.29,102.32,102.13,102.15),
        (102.15,102.18,101.94,102.03),
    ]):
        view['observed_chart'][65+i].update(open=opening,high=high,low=low,close=close)


def test_one_minute_confirmation_blocks_rejection_missing_bars_and_wrong_account():
    source,view,now=minute_signal()
    assert confirm_minute_signal(source,view,now)['decision']['vote']=='UP'
    reject_at_resistance(view)
    blocked=confirm_minute_signal(source,view,now)
    assert blocked['decision']['vote']=='ABSTAIN'
    reason=blocked['decision']['evidence']['timeframe_confirmation']
    assert (reason['frame'],reason['cause'])==('300','rejected_level')
    assert eligible(dict(view,snapshot=blocked),now,0,True) is None
    view['observed_chart'].pop(66)
    assert confirm_minute_signal(source,view,now)['decision']['evidence']['timeframe_confirmation']['cause']=='waiting'
    view['chart']['account_mode']='demo'
    assert confirm_minute_signal(source,view,now)['decision']['evidence']['timeframe_confirmation']['frames']=={}


def test_verified_m1_can_send_with_m5_still_warming_up():
    source,view,now=minute_signal(45)
    result=confirm_minute_signal(source,view,now)
    confirmation=result['decision']['evidence']['timeframe_confirmation']
    assert confirmation['frames']['300']['state']=='warming_up'
    assert confirmation['state']=='confirmed'
    assert confirmation['frame']=='60'
    assert result['decision']['vote']=='UP'
    assert eligible(dict(view,snapshot=result),now,0,False) is not None


def gbpaud_replay():
    source,view,_=minute_signal()
    # Broker-observed GBP/AUD (OTC), 08:20 through 08:36 UTC.
    start=datetime.fromisoformat('2026-11-28T08:20:00+00:00')
    prices=[
        (1.96739,1.96776,1.96729,1.96772),(1.96772,1.96787,1.96744,1.96761),
        (1.96761,1.96812,1.96755,1.96769),(1.96769,1.96806,1.96769,1.96789),
        (1.96789,1.96844,1.96780,1.96844),(1.96846,1.96887,1.96846,1.96875),
        (1.96878,1.96919,1.96878,1.96900),(1.96890,1.96928,1.96889,1.96917),
        (1.96917,1.96928,1.96883,1.96883),(1.96881,1.96893,1.96841,1.96844),
        (1.96844,1.96844,1.96781,1.96784),(1.96783,1.96802,1.96770,1.96781),
        (1.96781,1.96802,1.96764,1.96793),(1.96793,1.96818,1.96766,1.96783),
        (1.96783,1.96783,1.96736,1.96754),(1.96754,1.96757,1.96725,1.96747),
        (1.96747,1.96776,1.96745,1.96769),
    ]
    rows=[dict(time=(start+timedelta(minutes=i)).isoformat(),open=o,high=h,low=l,close=c)
          for i,(o,h,l,c) in enumerate(prices)]
    chart=view['chart']
    chart['asset']='GBP/AUD'
    source.update(asset='GBP/AUD (OTC)',chart=rows)
    source['data']['workspace_binding']['asset']='GBP/AUD'
    view['observed_chart']=rows
    return source,view,start


def test_gbpaud_marks_earlier_watch_and_blocks_late_weak_break():
    source,view,start=gbpaud_replay()
    watch_at=start+timedelta(minutes=10)
    source.update(available_at=watch_at.isoformat(),decision={'vote':'ABSTAIN','reasons':[]})
    first=confirm_minute_signal(source,view,watch_at)['decision']
    assert first['vote']=='ABSTAIN'
    assert first['evidence']['entry_timing']['state']=='fresh_impulse'
    assert first['evidence']['entry_timing']['direction']=='DOWN'
    # A forming or later candle cannot change the early reading.
    view['observed_chart'][10]['high']=9999
    assert confirm_minute_signal(source,view,watch_at)['decision']==first
    view['observed_chart'][10]['high']=1.96844
    late_at=start+timedelta(minutes=15)
    source.update(available_at=late_at.isoformat(),decision={'vote':'DOWN','reasons':[]})
    blocked=confirm_minute_signal(source,view,late_at)['decision']
    assert blocked['vote']=='ABSTAIN'
    assert blocked['evidence']['timeframe_confirmation']['cause']=='late_extension'
    # A decisive close with a short lower wick remains eligible for confirmation.
    view['observed_chart'][14]['close']=1.96742
    assert confirm_minute_signal(source,view,late_at)['decision']['vote']=='DOWN'


def test_radar_surfaces_early_impulse_as_review_when_engine_has_no_direction():
    source,market,start=gbpaud_replay()
    now=start+timedelta(minutes=10)
    market['feed']['last_tick']=now.timestamp()
    forecast={'state':'ready','direction':'NEUTRAL','id':'early','score':0,
              'source_close':now.timestamp(),'expires_at':now.timestamp()+60,
              'agents':{'trend':{},'regime':{'state':'weak_trend'}}}
    adapter=SimpleNamespace(analyze=lambda *_:{'60':forecast})
    payout=SimpleNamespace(check=lambda *_:{'allowed':True,'reason':'payout_allowed','quote':{'payout_bps':8500}})
    view={'chart':{**market['chart'],'asset':'EUR/USD'},'watch_views':[market]}
    policy={'duration_seconds':60,'watchlist':['*']}
    rows=scan_opportunities(view,policy,adapter,payout,now,radar=True)['opportunities']
    assert [(row['state'],row['direction'],row['radar_reason']) for row in rows]==[
        ('review','DOWN','radarReasonEarlyImpulse')]


def test_manual_auto_and_presend_share_the_one_minute_guard(tmp_path):
    source,view,now=minute_signal()
    engine=['manual']
    bot=TelegramAlerts(lambda:view,tmp_path,clock=lambda:now.timestamp(),background=False,
                       analysis_prefs_provider=lambda:{'engine':engine[0]})
    bot.policy_active=source['alert_policy']
    bot.timeframe_confirmation=confirm_minute_signal
    bot.ai_trading=SimpleNamespace(evaluate=lambda *_:source)
    try:
        with patch('localbot.telegram_alerts.evaluate_policy',return_value=source):
            original=bot.evaluate_source(source,view,now)
            assert original['decision']['vote']=='UP'
            assert bot._source_still_eligible(original,('ctx','real'))
            reject_at_resistance(view)
            assert bot.evaluate_source(source,view,now)['decision']['vote']=='ABSTAIN'
            engine[0]='ai-auto'
            assert bot.evaluate_source(source,view,now)['decision']['vote']=='ABSTAIN'
            assert not bot._source_still_eligible(original,('ctx','real'))
    finally:bot.close()
