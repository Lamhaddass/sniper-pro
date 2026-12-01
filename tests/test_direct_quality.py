from datetime import datetime, timedelta, timezone

from localbot.direct_quality import direct_quality_trial
from localbot.strategy_learning import BASIS, daily_report, observed_cycle


NOW=datetime(2026,11,29,5,58,tzinfo=timezone.utc)


def signal(momentum='DOWN',m2='rejected_level',m3='unconfirmed_break'):
    return {
        'planned_entry_at':(NOW+timedelta(minutes=1)).isoformat(),
        'alert_policy':{'version':'1.2-balanced-fast','analysis_mode':'indicators',
                        'duration_seconds':60,'entry_policy':'next_minute'},
        'data':{'kind':'quotex-browser-observed','capture':{'synthetic':False},
                'workspace_binding':{'account_mode':'real','step_seconds':60}},
        'decision':{'vote':'UP','evidence':{'momentum':{'vote':momentum},
                    'timeframe_confirmation':{'frames':{
                        '120':{'state':'observed','relation':m2},
                        '180':{'state':'observed','relation':m3},
                        '300':{'state':'observed','relation':'aligned'},
                    }}}},
    }


def test_audusd_momentum_and_intermediate_conflict_gets_a_shadow_wait():
    before=direct_quality_trial(signal(),NOW)
    assert before['decision']=='wait'
    assert before['momentum']=='DOWN'
    assert before['intermediate_relations']=={'120':'rejected_level','180':'unconfirmed_break'}
    assert direct_quality_trial(signal(momentum='UP'),NOW)['decision']=='keep'
    assert direct_quality_trial(signal(m2='neutral',m3='aligned'),NOW)['decision']=='keep'
    assert direct_quality_trial(signal(),NOW+timedelta(minutes=1)) is None


def test_missing_middle_evidence_is_not_counted_as_a_pass():
    value=signal(m2='neutral',m3='aligned')
    value['decision']['evidence']['timeframe_confirmation']['frames']['180']={'state':'warming_up'}
    assert direct_quality_trial(value,NOW)['decision']=='insufficient'


def test_report_never_counts_gale_recovery_as_direct_win():
    value=signal()
    wait=direct_quality_trial(value,NOW)
    keep=direct_quality_trial(signal('UP'),NOW)
    row=dict(entry_at=value['planned_entry_at'],asset='AUD/USD (OTC)',duration_seconds=60,
             message_id=12,source_account_mode='real',source_kind='quotex-browser-observed',
             basis=BASIS,state='WIN')
    cohort=[
        observed_cycle(dict(row,id='hold',direct_quality_study=wait,stages=[
            {'stage':0,'state':'LOSS'},{'stage':1,'state':'LOSS'},{'stage':2,'state':'WIN'}])),
        observed_cycle(dict(row,id='pass',direct_quality_study=keep,stages=[{'stage':0,'state':'WIN'}])),
        observed_cycle(dict(row,id='old',stages=[{'stage':0,'state':'WIN'}])),
    ]
    report=daily_report(int(NOW.timestamp())//86400*86400,cohort,0)['direct_quality_study']
    assert report['counts']=={'wait':1,'keep':1,'insufficient':0}
    assert report['baseline']['win_rate']==.5
    assert report['keep']['win_rate']==1
    assert report['wait']['loss']==1
    assert report['evidence']=='insufficient'
