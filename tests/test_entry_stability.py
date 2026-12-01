from datetime import datetime, timedelta, timezone

from localbot.entry_stability import sampled_movement, stability_trial
from localbot.outcomes import OutcomeBook
from localbot.strategy_learning import BASIS, daily_report, observed_cycle


NOW=datetime(2026,11,29,4,21,1,tzinfo=timezone.utc)
ENTRY=NOW.replace(minute=22,second=0)


def candidate():
    chart=dict(state='observed',fresh=True,context_id='cadchf',asset='CAD/CHF',otc=True,
               step_seconds=60,account_mode='real',page_origin='https://quotex.com')
    snapshot={'asset':'CAD/CHF (OTC)','planned_entry_at':ENTRY.isoformat(),
              'alert_policy':{'version':'1.2-balanced-fast','analysis_mode':'indicators',
                              'entry_policy':'next_minute','duration_seconds':60},
              'data':{'kind':'quotex-browser-observed','capture':{'synthetic':False},'workspace_binding':dict(chart)},
              'decision':{'vote':'UP','evidence':{'market_regime':{'state':'RANGE_OR_UNCLEAR'},
                          'timeframe_confirmation':{'frames':{'180':{'relation':'opposed'}}}}},
              'intelligence':{'trend':{'separation_atr':.068}}}
    return snapshot,{'chart':chart}


def test_cadchf_pre_entry_conflict_marks_wait_without_inventing_intra_minute_path():
    snapshot,view=candidate()
    trial=stability_trial(snapshot,view,NOW)
    assert trial['decision']=='wait'
    assert trial['reasons']==['mixed_timeframes_in_range']
    assert trial['movement'] is None
    assert trial['original_entry']==ENTRY.isoformat()
    assert stability_trial(snapshot,view,ENTRY) is None
    assert stability_trial(snapshot,{'chart':dict(view['chart'],context_id='new')},NOW) is None


def test_rapid_sampled_reversals_are_distinct_from_steady_direction():
    now=NOW.timestamp()
    samples=[(now-12+i*2,p) for i,p in enumerate((1,1.0006,.9998,1.0006,.9999,1.0006,1))]
    movement=sampled_movement(samples,now,.001)
    assert movement['reversals']==5
    assert movement['range_atr']==.8
    assert movement['efficiency']==0
    snapshot,view=candidate()
    snapshot['decision']['evidence']['market_regime']['state']='TREND'
    assert stability_trial(snapshot,dict(view,entry_movement=movement),NOW)['reasons']==['rapid_price_reversals']
    trend=sampled_movement([(t,1+i*.00012) for i,(t,_) in enumerate(samples)],now,.001)
    assert stability_trial(snapshot,dict(view,entry_movement=trend),NOW)['decision']=='keep'
    assert stability_trial(snapshot,dict(view,entry_movement=movement),NOW+timedelta(seconds=4))['decision']=='insufficient'


def test_missing_or_disconnected_samples_do_not_supply_reversal_evidence():
    now=NOW.timestamp()
    assert sampled_movement([(now-i,1) for i in range(6,-1,-1)],now,.001) is None
    assert sampled_movement([(now-i,1) for i in (18,17,16,3,2,1,0)],now,.001) is None


def test_near_two_levels_study_requires_current_frames_and_presend_whipsaw():
    snapshot,view=candidate()
    close=int(NOW.timestamp())//60*60
    frames={'60':{'source_close':close},
            **{str(p):{'state':'observed','source_close':close//p*p,'relation':'near_level'}
               for p in (120,180)}}
    snapshot['decision']['evidence']['timeframe_confirmation']['frames']=frames
    view['entry_movement']={'last_at':NOW.timestamp(), 'range_atr':.58,'reversals':2,'efficiency':.23}
    assert stability_trial(snapshot,view,NOW)['wait_near_two_levels']
    frames['180']['source_close']-=180
    assert not stability_trial(snapshot,view,NOW)['wait_near_two_levels']


def test_stability_report_keeps_draw_distinct_from_win_or_loss():
    snapshot,view=candidate()
    trial=stability_trial(snapshot,view,NOW)
    row=dict(id='study',asset=snapshot['asset'],entry_at=ENTRY.isoformat(),duration_seconds=60,
             state='DRAW',stages=[{'stage':0,'state':'DRAW'}],source_kind='quotex-browser-observed',
             basis=BASIS,message_id=1,entry_stability_study=trial)
    report=daily_report(int(NOW.timestamp())//86400*86400,[observed_cycle(row)],0)['entry_stability_study']
    assert report['counts']=={'keep':0,'wait':1,'insufficient':0}
    assert report['wait']['direct']['draw']==1
    assert report['wait']['direct']['loss']==0


def test_recheck_is_saved_only_before_entry_and_for_the_same_market(tmp_path):
    snapshot,view=candidate()
    snapshot.update(signal_id='test-recheck',available_at=NOW.isoformat(),assumptions={'step_seconds':60})
    snapshot['decision']['evidence']['market_regime']['state']='TREND'
    snapshot['entry_stability_study']=stability_trial(snapshot,view,NOW)
    assert snapshot['entry_stability_study']['decision']=='insufficient'
    book=OutcomeBook(tmp_path)
    book.add(snapshot,1,'profile',2,'Original',False,None,NOW)
    near=ENTRY-timedelta(seconds=4)
    movement={'last_at':near.timestamp(),'range_atr':.8,'reversals':5,'efficiency':.1}
    current=dict(view,price_feed_connected=True,snapshot=snapshot,entry_movement=movement)
    assert book.advance([dict(current,chart=dict(view['chart'],account_mode='demo'))],near) is False
    assert book.advance([current],near) is True
    row=OutcomeBook(tmp_path).rows[0]
    assert row['entry_stability_study']['recheck']['decision']=='wait'
    assert row['entry_stability_study']['recheck']['seconds_before_entry']==4
    assert row['state']=='PENDING'
    assert observed_cycle(row)['entry_stability_study']=='wait'
