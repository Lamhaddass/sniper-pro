from datetime import timedelta
import json
from pathlib import Path
from unittest.mock import patch

from localbot.outcome_followup import OutcomeFollowup
from localbot.outcomes import OutcomeBook
from localbot.market_opportunities import RADAR_FILTER_VERSION, OpportunityMonitor, radar_coverage, radar_setup
from localbot.telegram_alerts import TelegramAlerts
from test_outcomes import START, snapshot
from test_outcome_followup import MAIN, alerts_for, evidence
from test_telegram import EPOCH, FakeAPI, view


def test_coverage_requires_recent_counts_for_the_same_radar_scope(tmp_path):
    path=tmp_path/'radar-coverage.json'
    report=dict(eligible=12,scanned=6,failed=2,catalog_complete=False,duration_seconds=60,
                account_mode='real',updated_at=START.timestamp())
    path.write_text(json.dumps(report),encoding='utf-8')
    assert radar_coverage(path,START,60,'real')==report
    assert radar_coverage(path,START,300,'real') is None
    assert radar_coverage(path,START,60,'demo') is None
    assert radar_coverage(path,START+timedelta(seconds=20),60,'real') is None
    path.write_text(json.dumps(dict(report,failed=True)),encoding='utf-8')
    assert radar_coverage(path,START,60,'real') is None


def test_radar_keeps_three_ranked_distinct_pairs_then_promotes_the_next_when_one_ages_out(tmp_path):
    radar=OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    radar.settings({'enabled':True})
    policy={'duration_seconds':60,'watchlist':['*']}
    chart={**MAIN,'fresh':True}
    radar.recent_scope=('demo',60,('*',))
    since=START.timestamp()
    def item(id, asset, priority, detected):
        return {'id':id,'asset':asset,'period_seconds':60,'radar_priority':priority,
                'score':50,'detected_at':detected,'expires_at':since+120,
                'source_close':detected,'state':'review'}
    radar.recent.update((row['id'],row) for row in [
        item('aging','USD/ARS (OTC)',3,since-170),
        item('next','EUR/USD (OTC)',2,since),
        item('old-nzd','NZD/CAD (OTC)',3,since-20),
        item('new-nzd','NZD/CAD (OTC)',2,since),
        item('reserve','USD/COP (OTC)',1,since),
    ])
    first=radar.scan({'chart':chart},policy,None,START)
    assert first['radar_shortlist'] is True
    assert [row['id'] for row in first['recent']]==['aging','next','new-nzd']
    after=radar.scan({'chart':chart},policy,None,START+timedelta(seconds=10))
    assert [row['id'] for row in after['recent']]==['next','new-nzd','reserve']
    assert 'aging' not in radar.recent


def test_radar_prioritizes_aligned_trend_and_support_rejection_over_choppy_movement():
    agents={'regime':{'state':'strong_uptrend'},'volatility':{'state':'normal','atr':1},
            'price_action':{'body_fraction':.6,'low':100,'lower_wick':.4},
            'structure':{'support':100,'resistance':105},'trend':{'score':.5},
            'momentum':{'macd_score':.6}}
    forecast={'direction':'UP','reference_price':100.8,'agents':agents}
    assert radar_setup(forecast)==(3,'radarReasonTrend')
    agents['regime']['state']='weak_trend'
    assert radar_setup(forecast)==(2,'radarReasonSupport')
    agents['price_action']['low']=102
    assert radar_setup(forecast) is None
    agents['regime'].update(state='strong_uptrend',choppy=True)
    assert radar_setup(forecast) is None


def test_radar_breakout_waits_for_confirmation_and_explains_selection():
    forecast={'direction':'UP','reference_price':106,'agents':{
        'regime':{'state':'breakout'},'volatility':{'state':'normal','atr':1},
        'price_action':{'body_fraction':.7},'structure':{'breakout':1,'resistance':105},
        'trend':{'score':.8},'momentum':{'macd_score':.6}}}
    assert radar_setup(forecast) is None
    forecast['agents']['structure']['confirmed_breakout']=1
    assert radar_setup(forecast)==(3,'radarReasonBreakout')


def test_radar_prefers_confirmed_ema_pullback_and_skips_extended_or_opposed_moves():
    trend={'score':.7,'moving_average':{'direction':'UP','state':'pullback'}}
    forecast={'direction':'UP','reference_price':101,'agents':{
        'trend':trend,'regime':{'state':'strong_uptrend'},'volatility':{'state':'normal','atr':1},
        'price_action':{'body_fraction':.55},'momentum':{'macd_score':.5},
        'structure':{'support':98,'resistance':105}}}
    assert radar_setup(forecast)==(3,'radarReasonEMAPullback')
    trend['moving_average']['state']='extended'
    assert radar_setup(forecast) is None
    trend['moving_average'].update(state='aligned',direction='DOWN')
    assert radar_setup(forecast) is None


def test_radar_checks_80_percent_and_matching_duration_before_reading_candles(tmp_path):
    radar=OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    radar.settings({'enabled':True})
    policy={'duration_seconds':60,'watchlist':['*']}
    context={k:v for k,v in MAIN.items() if k!='fresh'}
    payload={'id':radar.id,'state':'observed','context':context,'market':{'state':'waiting'},
             'payout':{'adapter_sha256':'a'*64,
                       'quote':{'asset':'CAD/CHF (OTC)','duration_seconds':60,'payout_bps':7999,
                                'basis':'visible_selected_asset_and_duration'}}}
    assert radar.request({'pairs':[]},policy,context)['minimum_payout_bps']==8000
    with patch.object(radar.feed,'update') as update:
        assert radar.observe(payload, START, primary=context, policy=policy)=={'accepted':False}
        assert radar.state=='radar_payout_wait'
        payload['payout']['quote'].update(payout_bps=8000,duration_seconds=300)
        assert radar.observe(payload, START, primary=context, policy=policy)=={'accepted':False}
        update.assert_not_called()
        payload['payout']['quote']['duration_seconds']=60
        assert radar.observe(payload, START, primary=context, policy=policy)=={'accepted':True}
        assert radar.state=='observed'
        update.assert_called_once()
        payload['payout']['quote']['payout_bps']=7400
        assert radar.observe(payload, START, primary=context, policy=policy)=={'accepted':False}
        assert radar.source_view(START) is None


def test_failed_radar_picker_pauses_delivery_and_keeps_the_same_observed_pair(tmp_path):
    radar=OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    radar.settings({'enabled':True})
    context={k:v for k,v in MAIN.items() if k!='fresh'}
    policy={'duration_seconds':60,'watchlist':['*']}
    payload={'id':radar.id,'state':'observed','context':context,'market':{'state':'waiting'},
             'payout':{'adapter_sha256':'a'*64,
                       'quote':{'asset':'CAD/CHF (OTC)','duration_seconds':60,'payout_bps':8000,
                                'basis':'visible_selected_asset_and_duration'}}}
    with patch.object(radar.feed,'update'):
        assert radar.observe(payload,START,primary=context,policy=policy)['accepted']
        original=radar.binding.view(START)['context_id']
        later=START+timedelta(seconds=4)
        assert radar.observe({'id':radar.id,'state':'selecting'},later)['accepted']
        assert radar.source_view(later) is None
        assert radar.observe(payload,later,primary=context,policy=policy)['accepted']
        assert radar.binding.view(later)['context_id']==original


def test_radar_dispatch_revalidates_its_own_context_with_primary_unavailable(tmp_path):
    market = view()
    market['snapshot']['data']['workspace_binding']['source_scope'] = 'radar'
    market['snapshot']['decision']['evidence'] = {'selected_indicator_votes': {}}
    api = FakeAPI()
    policy = {'duration_seconds': 60, 'watchlist': ['*']}
    book = OutcomeBook(tmp_path)
    radar = OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    radar.settings({'enabled':True})
    alerts = TelegramAlerts(lambda: {}, tmp_path, clock=lambda:EPOCH+2, background=False,
                             outcomes=book, radar_provider=lambda:market,
                             live_guard=lambda s:s['data']['workspace_binding']['source_scope']=='radar')
    try:
        alerts.api=api
        alerts.chat_id=123
        alerts.profile_id='demo'
        alerts.bot_id=999
        alerts.enabled=True
        alerts.enabled_at=EPOCH-1
        alerts.policy_active=policy
        alerts.radar_delivered=radar.record_delivery
        alerts.radar_review=lambda *_:{'version':RADAR_FILTER_VERSION,'selected':False,'reason':'setup_unconfirmed'}
        alerts.evaluate_source=lambda source, _view, _now:dict(source,alert_policy=policy)
        alerts.presentation={'photos_enabled':False,'timezone':'UTC','broker_url':''}
        alerts.poll_once()
        alerts.poll_once()
        assert sum(method=='sendMessage' for method,_ in api.calls)==1
        assert len(book.rows)==1 and book.rows[0]['source_scope']=='radar'
        assert book.rows[0]['bot_accepted_at'] is not None
        assert book.radar_comparison(RADAR_FILTER_VERSION)['current']['signals']==1
        assert book.radar_comparison(RADAR_FILTER_VERSION)['proposed']['signals']==0
        assert list(radar.recent.values())[0]['telegram_sent'] is True
    finally:alerts.close()


def test_forward_comparison_counts_direct_loss_even_when_gale_won(tmp_path):
    book=OutcomeBook(tmp_path)
    for name, selected, direct in [('a',True,'WIN'),('b',False,'LOSS'),('c',True,'DRAW')]:
        s=snapshot(signal=name)
        s['data']['workspace_binding']={'source_scope':'radar'}
        book.add(s,len(book.rows)+1,'p',123,'Original',False,None,START,
                 radar_review={'version':RADAR_FILTER_VERSION,'selected':selected})
        book.rows[-1]['stages'][0]['state']=direct
        if name=='b':
            book.rows[-1]['stages'][1]['state']='WIN'
            book.rows[-1]['state']='WIN'
    report=book.radar_comparison(RADAR_FILTER_VERSION)
    assert report['current']=={'signals':3,'win':1,'loss':1,'draw':1,'pending':0,'unknown':0}
    assert report['proposed']=={'signals':2,'win':1,'loss':0,'draw':1,'pending':0,'unknown':0}


def test_simultaneous_eligible_chart_alert_can_take_priority_for_direct_confirmation(tmp_path):
    chart=view()
    radar=view()
    radar['chart']['asset']='USD/JPY'
    radar['snapshot']['asset']='USD/JPY (OTC)'
    radar['snapshot']['data']['workspace_binding'].update(asset='USD/JPY',source_scope='radar')
    for market in (chart,radar):
        market['snapshot']['decision']['evidence']={'selected_indicator_votes':{},
                'candle':{'vote':'UP'},'momentum':{'vote':'UP' if market is chart else 'DOWN'}}
    api=FakeAPI()
    policy={'duration_seconds':60,'watchlist':['*']}
    book=OutcomeBook(tmp_path)
    alerts=TelegramAlerts(lambda:chart,tmp_path,clock=lambda:EPOCH+2,background=False,
                          outcomes=book,radar_provider=lambda:radar,live_guard=lambda _:True,
                          serial_signals=True)
    alerts.api=api
    alerts.chat_id=123
    alerts.profile_id='demo'
    alerts.bot_id=999
    alerts.enabled=True
    alerts.enabled_at=EPOCH-1
    alerts.policy_active=policy
    alerts.presentation={'photos_enabled':False,'timezone':'UTC','broker_url':''}
    alerts.evaluate_source=lambda source,_view,_now,_policy=None:dict(source,alert_policy=policy)
    try:
        alerts.poll_once()
        assert len(book.rows)==1
        assert book.rows[0]['asset']==chart['snapshot']['asset']
        assert book.rows[0]['source_scope'] is None
    finally:alerts.close()


def test_shadow_ranking_ignores_stronger_card_when_quote_is_stale(tmp_path):
    radar=OpportunityMonitor(tmp_path/'radar',source_scope='radar')
    now=START+timedelta(seconds=2)
    t=START.timestamp()
    s=snapshot()
    s['data']['workspace_binding']={'account_mode':'demo'}
    radar.recent_scope=('demo',60,('*',))
    radar.recent['better']={'id':'better','asset':'USD/ARS (OTC)','period_seconds':60,'state':'qualified',
                           'radar_priority':3,'score':90,'detected_at':t,'source_close':t,
                           'observed_at':t+1,'payout_checked_at':t+1,'expires_at':t+60}
    forecast={'state':'ready','id':'current','direction':'UP','score':50,
              'created_at':t,'source_close':t,'expires_at':t+60,
              'agents':{'regime':{'state':'strong_uptrend'},'trend':{'score':.5},
                        'price_action':{'body_fraction':.6},'momentum':{'macd_score':.5}}}
    with patch.object(radar.analyzer,'analyze',return_value={'60':forecast}), patch(
            'localbot.market_opportunities.radar_timeframes',return_value={'300':{'state':'observed','relation':'aligned'}}):
        assert radar.review_delivery(s,{},now)['reason']=='stronger_fresh_candidate'
        assert radar.review_delivery(s,{},now+timedelta(seconds=11))['selected'] is True


def test_pending_radar_result_cannot_use_main_partition_even_in_same_mode(tmp_path):
    book=OutcomeBook(tmp_path)
    s=snapshot()
    s['asset']='GBP/NZD (OTC)'
    s['data']['workspace_binding']={'account_mode':'demo','page_origin':MAIN['page_origin'],'source_scope':'radar'}
    book.add(s,31,'p',123,'Original',False,None,START-timedelta(seconds=40))
    now=[START+timedelta(seconds=62)]
    alerts,_=alerts_for(tmp_path,now,book)
    try:
        assert OutcomeFollowup(alerts).request(MAIN,now[0]) is None
        monitor=OutcomeFollowup(alerts,source_scope='radar')
        job=monitor.request(MAIN,now[0])
        assert monitor.observe(evidence(job,[(1,2)]),MAIN,now[0])['accepted']
        assert book.rows[0]['state']=='WIN'
    finally:alerts.close()


def test_outcome_write_retries_a_transient_windows_replace_lock(tmp_path):
    book=OutcomeBook(tmp_path)
    replace=Path.replace
    attempts=[]
    def intermittent(path,target):
        attempts.append(target)
        if len(attempts)==1:raise PermissionError('fixture')
        return replace(path,target)
    with patch.object(type(tmp_path),'replace',intermittent):
        book.save()
    assert attempts==[book.path,book.path]
    assert OutcomeBook(tmp_path).error is None
