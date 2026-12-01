from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

import pytest

from localbot.entry_timing_study import LIVE_ENTRY_GUARD_VERSION, advance_timing_trial, timing_trial
from localbot.radar_learning import RadarLearning
from localbot.market_opportunities import OpportunityMonitor
from localbot.outcomes import OutcomeBook
from localbot.strategy_learning import BASIS, StrategyLearning
from localbot.telegram_alerts import TelegramAlerts
from test_telegram import FakeAPI, view


SOURCE = datetime(2026, 11, 29, 2, 51, tzinfo=timezone.utc)
STAMP = int(SOURCE.timestamp())
DAY = STAMP//86400*86400


def case():
    chart = dict(state='observed', fresh=True, context_id='radar-gbpcad', asset='GBP/CAD', otc=True,
                 step_seconds=60, account_mode='real', page_origin='https://quotex.com')
    snapshot = {
        'asset': 'GBP/CAD (OTC)', 'signal_id': 'example-radar', 'available_at': SOURCE.isoformat(),
        'planned_entry_at': (SOURCE+timedelta(minutes=1)).isoformat(), 'decision': {'vote':'DOWN'},
        'alert_policy': {'version':'1.2-balanced-fast','analysis_mode':'indicators',
                         'entry_policy':'next_minute','duration_seconds':60,'watchlist':['*']},
        'data': {'kind':'quotex-browser-observed','capture':{'synthetic':False},
                 'workspace_binding':dict(chart,source_scope='radar')},
    }
    review = {'reason':'setup_unconfirmed','timeframes':{'60':{
        'source_close':STAMP,'relation':'aligned','support':1.83769,'resistance':1.84097,
        'entry_timing':{'travel_to_range':4.086,'break_to_range':.311},
    }}}
    return snapshot,review,chart


def test_gbpcad_shape_waits_without_using_a_future_candle_or_other_engine():
    snapshot,review,_=case()
    trial=timing_trial(snapshot,review,SOURCE+timedelta(seconds=2))
    assert trial['decision']=='wait'
    assert trial['original_entry']==STAMP+60
    assert timing_trial(snapshot,dict(review,reason='radarReasonTrend'),SOURCE)['decision']=='keep'
    snapshot['alert_policy']['analysis_mode']='research'
    assert timing_trial(snapshot,review,SOURCE) is None


@pytest.mark.parametrize('travel,depth,signal_reason,period,relation,expected',[
    (4.95,.225,'radarReasonBreakout',120,'aligned','extended_shallow_breakout'),
    (2.02,.092,'setup_unconfirmed',120,'unconfirmed_break','shallow_breakout_without_confirmation'),
    (2.578,.122,'setup_unconfirmed',180,'unconfirmed_break','shallow_breakout_without_confirmation'),
    (4.71,1.058,'setup_unconfirmed',120,'unconfirmed_break',None),
    (2.02,.092,'setup_unconfirmed',120,'aligned',None),
])
def test_shallow_breakout_uses_direction_and_fresh_intermediate_context(
        travel, depth, signal_reason, period, relation, expected):
    snapshot,review,_=case()
    snapshot['decision']['evidence']={
        'candle':{'vote':'DOWN'},
        'pattern':{'vote':'DOWN','reasons':['support_breakdown']},
    }
    review['reason']=signal_reason
    review['timeframes']['60']['entry_timing']={'travel_to_range':travel,'break_to_range':depth}
    review['timeframes'][str(period)]={'state':'observed','relation':relation,
                                      'source_close':STAMP//period*period}
    trial=timing_trial(snapshot,review,SOURCE)
    assert trial['hold_reason']==expected
    assert trial['decision']==('wait' if expected else 'keep')
    assert trial['guard_version']==LIVE_ENTRY_GUARD_VERSION
    if travel<2.75:
        review['timeframes'][str(period)]['source_close']-=period
        assert timing_trial(snapshot,review,SOURCE)['decision']=='keep'
    snapshot['decision']['evidence']['candle']['vote']='UP'
    assert timing_trial(snapshot,review,SOURCE)['decision']=='keep'


@pytest.mark.parametrize('retest,expected',[
    ((1.8374,1.8380,1.8372,1.8379),'rejected'),
    ((1.8375,1.8376,1.8371,1.8372),'expired'),
    ((1.8376,1.8377,1.8372,1.8373),'reconfirmed'),
])
def test_retest_waits_for_closed_candle_and_never_uses_late_history_to_confirm(retest,expected):
    snapshot,review,_=case()
    trial=timing_trial(snapshot,review,SOURCE)
    bars={STAMP:retest}
    assert advance_timing_trial(trial,'waiting',bars,STAMP+59)==('waiting',None)
    assert advance_timing_trial(trial,'waiting',bars,STAMP+61)==(expected,None)
    assert advance_timing_trial(trial,'waiting',bars,STAMP+120)==('unobserved_retest',None)


def test_retest_scores_only_the_new_entry_after_that_candle_closes():
    snapshot,review,_=case()
    trial=timing_trial(snapshot,review,SOURCE)
    bars={
        STAMP:(1.8376,1.8377,1.8372,1.8373),
        STAMP+60:(1.8374,1.8382,1.8373,1.8381),
        STAMP+120:(1.8380,1.8381,1.8372,1.8373),
    }
    assert advance_timing_trial(trial,'reconfirmed',bars,STAMP+179)==('reconfirmed',None)
    assert advance_timing_trial(trial,'reconfirmed',bars,STAMP+180)==('reconfirmed','win')
    assert advance_timing_trial(trial,'reconfirmed',{},STAMP+299)==('reconfirmed',None)
    assert advance_timing_trial(trial,'reconfirmed',{},STAMP+300)==('reconfirmed','unknown')


def test_learning_persists_actual_comparison_and_forward_retest_separately(tmp_path):
    snapshot,review,chart=case()
    trial=timing_trial(snapshot,review,SOURCE)
    path=tmp_path/'study.sqlite3'
    RadarLearning(path).record_timing_trial(snapshot,trial)
    radar=RadarLearning(path)
    radar.record_timing_trial(snapshot,trial)
    snapshot['chart']=[dict(time=SOURCE.isoformat(),open=1.8374,high=1.8380,low=1.8372,close=1.8379)]
    current=SOURCE+timedelta(seconds=62)
    radar.observe({'chart':chart,'raw_source':snapshot},None,60,current)
    assert radar.timing_followups(current)=={str(DAY):{'rejected':1}}

    ledger=tmp_path/'outcomes.json'
    common=dict(asset=snapshot['asset'],source_kind='quotex-browser-observed',basis=BASIS,
                message_id=10,entry_at=snapshot['planned_entry_at'],duration_seconds=60,
                source_scope='radar',source_account_mode='real',policy=snapshot['alert_policy'],
                state='LOSS',stages=[{'stage':i,'state':'LOSS'} for i in range(3)])
    ledger.write_text(json.dumps({'version':1,'rows':[
        dict(common,id='enrolled',radar_review={'entry_timing_study':trial}),
        dict(common,id='historical-without-prospective-trial'),
    ]}),encoding='utf-8')
    learner=StrategyLearning(tmp_path/'learning.sqlite3',ledger,background=False)
    learner.refresh(current)
    report=learner.status()['current']['entry_timing_study']
    assert report['sample']==1
    assert report['wait']['direct']['loss']==1
    assert report['wait']['gale_2']['loss']==1
    assert report['keep']['direct']['loss']==0


@pytest.mark.parametrize('stretch,disputed,holds',[(4.086,False,True),(2.1,False,False),(2.02,True,True)])
def test_live_radar_holds_only_the_retest_case_before_telegram_delivery(tmp_path,stretch,disputed,holds):
    snapshot,review,chart=case()
    review['timeframes']['60']['entry_timing']['travel_to_range']=stretch
    market=view(vote='DOWN',stamp=SOURCE)
    chart.update(received_at=market['chart']['received_at'])
    decision={**market['snapshot']['decision'],'evidence':{'selected_indicator_votes':{},
              'momentum':{'vote':'UP'},'timeframe_confirmation':{'frames':{
                  '120':{'state':'observed','relation':'rejected_level'},
                  '180':{'state':'observed','relation':'neutral'}}}}}
    if disputed:
        review['timeframes']['120']={'state':'observed','relation':'unconfirmed_break',
                                    'source_close':STAMP//120*120}
        decision['evidence'].update(candle={'vote':'DOWN'},
                                    pattern={'vote':'DOWN','reasons':['support_breakdown']})
    market.update(chart=chart,snapshot={**market['snapshot'],**snapshot,'decision':decision})
    book=OutcomeBook(tmp_path)
    radar=OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    radar.settings({'enabled':True})
    api=FakeAPI()
    primary={**market,'snapshot':{**market['snapshot'],'data':{**snapshot['data'],
             'workspace_binding':{**chart}}}} if holds else {}
    alerts=TelegramAlerts(lambda:primary,tmp_path,clock=lambda:STAMP+2,background=False,outcomes=book,
                          radar_provider=lambda:market,live_guard=lambda _:True)
    try:
        alerts.api=api;alerts.chat_id=123;alerts.bot_id=999;alerts.profile_id='fixture'
        alerts.enabled=True;alerts.enabled_at=STAMP-1;alerts.policy_active=snapshot['alert_policy']
        alerts.radar_review=radar.review_delivery;alerts.radar_delivered=radar.record_delivery
        alerts.radar_timing_held=radar.record_held_timing
        alerts.evaluate_source=lambda source,_view,_now:source
        alerts.presentation={'photos_enabled':False,'timezone':'UTC','broker_url':''}
        with (patch.object(radar.analyzer,'analyze',return_value={}),
              patch('localbot.market_opportunities.radar_timeframes',return_value={**review['timeframes'],'300':{}})):
            alerts.poll_once()
            alerts.poll_once()
        assert sum(method=='sendMessage' for method,_ in api.calls)==(0 if holds else 1)
        if holds:
            assert book.rows==[]
            assert alerts.diagnostic['reasons']==['radar_entry_wait_retest']
            assert radar.learning.timing_followups(SOURCE)=={str(DAY):{
                'waiting':1,'held_before_send':1,'held_original_pending':1}}
            bars=[dict(time=(SOURCE+timedelta(seconds=i*60)).isoformat(),open=o,high=h,low=l,close=c)
                  for i,(o,h,l,c) in enumerate([(1.8374,1.8380,1.8372,1.8379),(1.8378,1.8380,1.8372,1.8373)])]
            evidence={'chart':chart,'raw_source':{**market['snapshot'],'chart':bars}}
            radar.learning.observe(evidence,None,60,SOURCE+timedelta(seconds=65))
            cutoff=SOURCE+timedelta(seconds=121)
            radar.learning.observe(evidence,None,60,cutoff)
            assert radar.learning.timing_followups(cutoff)=={str(DAY):{
                'rejected':1,'held_before_send':1,'held_original_win':1}}
        else:
            assert book.rows[0]['radar_review']['entry_timing_study']['decision']=='keep'
            assert book.rows[0]['entry_guard_version']==LIVE_ENTRY_GUARD_VERSION
            assert book.rows[0]['direct_quality_study']['decision']=='wait'
            assert radar.learning.timing_followups(SOURCE)=={}
    finally:
        alerts.close()
