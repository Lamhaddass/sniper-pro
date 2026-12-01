from datetime import datetime, timedelta, timezone
import pytest
import sqlite3

from localbot.alert_policy import DEFAULT_POLICY
from localbot.outcome_followup import OutcomeFollowup
from localbot.outcomes import OutcomeBook
from localbot.session_program import SessionProgram, current_window, render_summary, report_parts, result_label
from localbot.signal_presentation import card_model
from localbot.telegram_alerts import TelegramAlerts
from test_outcome_followup import evidence
from test_telegram import FakeAPI, view


def at(hour,minute=0,second=0):
    return datetime(2026,11,29,hour,minute,second,tzinfo=timezone.utc)


def result(i, state='WIN', stages=('WIN',), period=60):
    entry=at(6)+timedelta(minutes=i)
    return {'id':str(i),'asset':'EUR/USD (OTC)','vote':'UP','entry_at':entry.isoformat(),
            'accepted_at':entry.isoformat(),'state':state,'duration_seconds':period,
            'session_program':{'window':current_window(entry).key},
            'stages':[{'state':s} for s in stages]}


def test_windows_switch_at_fixed_morocco_times_and_leave_time_for_completion():
    for h,m,before,after in [(5,0,60,300),(6,0,300,60),(13,0,60,300),(14,0,300,60),(21,0,60,300),(22,0,300,60)]:
        boundary=at(h,m)
        assert current_window(boundary-timedelta(seconds=1)).seconds==before
        assert current_window(boundary).seconds==after
    experiment=current_window(at(13,5))
    assert experiment.fits(at(13,40))
    assert experiment.fits(at(13,45))
    assert not experiment.fits(at(13,50))
    assert not experiment.fits(at(14))


def test_reports_count_confirmed_results_and_exclude_cancellations():
    assert result_label(result(1))=='DIRECT WIN'
    assert result_label(result(2,stages=('LOSS','WIN')))=='GALE WIN'
    assert result_label(result(2,stages=('LOSS','LOSS','WIN')))=='GALE WIN'
    assert result_label(result(3,'LOSS',('LOSS','LOSS')))=='LOSS'
    assert result_label(result(3,'LOSS',('LOSS','LOSS','LOSS')))=='LOSS'
    assert result_label(result(4,'LOSS',('LOSS','LOSS','UNKNOWN'))) is None
    assert result_label({**result(5),'entry_cancellation':{'destinations':{'bot':{'state':'api_accepted'}}}}) is None


def test_reports_show_direct_and_gale_win_counts_in_detail_and_per_duration():
    rows=[result(1),result(2,stages=('LOSS','WIN')),
          result(3,stages=('LOSS','LOSS','WIN'),period=300),
          result(4,'LOSS',('LOSS','LOSS','LOSS')),result(5,'DRAW',('DRAW',))]
    detail=render_summary('Results',at(6),at(7),rows)
    assert detail.count(' — DIRECT WIN')==1
    assert detail.count(' — GALE WIN')==2
    assert '✅ 3 WIN' in detail and '🎯 1 DIRECT WIN' in detail and '♻️ 2 GALE WIN' in detail
    assert '3 من 4 · نسبة الفوز 75%' in detail
    compact=render_summary('Results',at(6),at(7),rows,detail=False)
    assert '1M · 🎯 1 DIRECT WIN · ♻️ 1 GALE WIN · ❌ 1 LOSS' in compact
    assert '5M · 🎯 0 DIRECT WIN · ♻️ 1 GALE WIN · ❌ 0 LOSS' in compact


def test_clock_reports_include_delivered_signals_before_activation_without_backfilling_batches(tmp_path):
    p=SessionProgram(tmp_path)
    p.settings(True,at(18,52))
    earlier=[]
    for i in range(25):
        stamp=at(14,30)+timedelta(minutes=i)
        earlier.append({**result(i), 'entry_at':stamp.isoformat(),'accepted_at':stamp.isoformat(),'session_program':None})
    later={**result(30,'LOSS',('LOSS','LOSS','LOSS')), 'entry_at':at(20,12).isoformat(),
           'accepted_at':at(20,11).isoformat()}
    reports=[]
    def send(_chat,text):
        reports.append(text)
        return 'api_accepted',11
    p.poll(at(21,1),'paired',[*earlier,later],{'channel':-123},send)
    assert len(reports)==1
    report=reports[0]
    assert '14:00–21:00' in report
    assert '14:30' in report and '20:12' in report
    assert '25 WIN' in report and '1 LOSS' in report
    with sqlite3.connect(tmp_path/'session-program.sqlite3') as db:
        assert db.execute('SELECT message_id, length(body_sha256) FROM reports').fetchone()==(11,64)
        assert db.execute('SELECT COUNT(*) FROM batch').fetchone()==(0,)
    p=SessionProgram(tmp_path)
    p.poll(at(21,2),'paired',[*earlier,later],{'channel':-123},send)
    assert len(reports)==1


def test_large_reports_fit_telegram_limit_and_preserve_every_line():
    text='📊 Session\n'+'\n'.join(f'✅ signal-{i:03} '+('A'*60) for i in range(175))
    parts=report_parts(text)
    assert len(parts)>1
    assert all(len(p.encode('utf-16-le'))//2<=4096 for p in parts)
    for i in range(175):
        assert sum(f'signal-{i:03}' in part for part in parts)==1


def test_open_close_and_12_hour_reports_and_batch_are_durable(tmp_path):
    reports=[]
    def send(destination, text):
        reports.append((destination,text))
        return 'api_accepted'
    destinations={'bot':123,'channel':-123}
    p=SessionProgram(tmp_path)
    p.settings(True, at(5,53))
    p.poll(at(5,55),'paired',[],destinations,send)
    assert len(reports)==2 and all('06:00–13:00' in text for _,text in reports)
    p=SessionProgram(tmp_path)
    p.poll(at(5,56),'paired',[],destinations,send)
    assert len(reports)==2
    rows=[result(i) for i in range(1,20)]+[result(20,'LOSS',('LOSS','LOSS','LOSS')),
                                          result(21,'UNKNOWN',('LOSS','UNKNOWN'))]
    p.poll(at(12,1),'paired',rows,destinations,send)
    assert sum('20 إشارة' in text for _,text in reports)==2
    assert sum('12 ساعة' in text for _,text in reports)==2
    p=SessionProgram(tmp_path)
    p.poll(at(13,1),'paired',rows,destinations,send)
    assert sum('ختام جلسة الصباح' in text for _,text in reports)==2
    assert sum('20 إشارة' in text for _,text in reports)==2
    with sqlite3.connect(tmp_path/'session-program.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM batch').fetchone()==(20,)


def test_consecutive_batches_wait_for_missing_result_and_keep_cursor_on_restart(tmp_path):
    p=SessionProgram(tmp_path)
    p.settings(True,at(6))
    rows=[result(i) for i in range(1,76)]
    scope=f'paired|{p.started.isoformat()}'
    with p._connect() as db:
        db.execute('INSERT INTO batch VALUES (?,?)',(scope,'35'))
    rows[35].update(result(36,'PENDING',('PENDING',)))
    rows[41].update(result(42,stages=('LOSS','WIN')))
    rows[42].update(result(43,'LOSS',('LOSS','LOSS','LOSS')))
    rows[49].update(result(50,'DRAW',('DRAW',)))
    rows[50].update(result(51,'UNKNOWN',('UNKNOWN',)))
    rows[51]['entry_cancellation']={'destinations':{'bot':{'state':'api_accepted'}}}
    rows[37]['entry_at']=at(6,36).isoformat()
    reports=[]
    def send(destination,text):
        reports.append((destination,text))
        return 'api_accepted',len(reports)
    destinations={'bot':123,'channel':-123}
    p.poll(at(7),'paired',rows[:54],destinations,send)
    p.poll(at(7,1),'paired',rows[:56],destinations,send)
    assert reports==[]
    rows[35].update(result(36))
    p.poll(at(7,2),'paired',rows[:56],destinations,send)
    assert len(reports)==2 and reports[0][1]==reports[1][1]
    report=reports[0][1]
    assert '36–55' in report and '56.' not in report
    entries=report.splitlines()[2:22]
    assert [int(line.split('.',1)[0]) for line in entries]==list(range(36,56))
    assert '06:36' in entries[2] and ' — DRAW' in entries[14]
    assert ' — UNKNOWN' in entries[15] and ' — CANCELLED' in entries[16]
    assert '16 من 17' in report
    p=SessionProgram(tmp_path)
    p.poll(at(7,18),'paired',rows,destinations,send)
    assert len(reports)==4 and all('56–75' in text for _,text in reports[-2:])
    with sqlite3.connect(p.db) as db:
        assert db.execute('SELECT position FROM batch_cursor WHERE scope=?',(scope,)).fetchone()==(75,)


def test_scheduled_m5_uses_next_aligned_candle_and_preserves_base_policy(tmp_path):
    stamp=at(13,5)
    now=stamp+timedelta(seconds=2)
    market=view(stamp=stamp,period=300)
    market['snapshot']['agents']=[
        {'agent':'technical','evidence':{'ema_fast':2,'ema_slow':1,'rsi':60,'macd_histogram':.1}},
        {'agent':'risk_gate','vote':'ALLOW'},
    ]
    trader=TelegramAlerts(lambda:market,tmp_path,background=False,
                           analysis_prefs_provider=lambda:{'engine':'manual','delivery_mode':'live','live_approved':True})
    trader.enabled=True
    base={**DEFAULT_POLICY,'entry_policy':'next_minute','analysis_mode':'indicators'}
    trader.policy_active=base
    trader.session_program.settings(True,at(13))
    evaluated=trader.evaluate_source(market['snapshot'],market,now)
    assert trader.policy_active['duration_seconds']==60
    assert evaluated['alert_policy']['duration_seconds']==300
    assert evaluated['session_program']['seconds']==300
    assert evaluated['planned_entry_at']==at(13,10).isoformat()
    model=card_model(evaluated,trader.presentation,now)
    assert model['duration_seconds']==300
    assert model['entry_reference_at_utc']==at(13,10).isoformat()
    assert model['gale_stages'][-1]['expiry_at']==at(13,20).isoformat()
    assert any('تجربة 5M' in s for s in trader._delivery_details(evaluated,trader._analysis_settings()))
    assert trader.effective_policy(at(14))['duration_seconds']==60


def test_scheduled_dispatch_checks_chart_period_and_never_spills_into_next_session(tmp_path):
    stamp=at(13,5)
    now=[stamp.timestamp()+2]
    market=view(stamp=stamp,period=60)
    market['snapshot']['agents']=[
        {'agent':'technical','evidence':{'ema_fast':2,'ema_slow':1,'rsi':60,'macd_histogram':.1}},
        {'agent':'risk_gate','vote':'ALLOW'},
    ]
    trader=TelegramAlerts(lambda:market,tmp_path,clock=lambda:now[0],background=False,
                          analysis_prefs_provider=lambda:{'engine':'manual','delivery_mode':'live','live_approved':True})
    api=FakeAPI()
    trader.api=api
    trader.enabled=True
    trader.bot_id=222
    trader.chat_id=123
    trader.presentation=dict(trader.presentation,photos_enabled=False)
    trader.policy_active={**DEFAULT_POLICY,'entry_policy':'next_minute','analysis_mode':'indicators'}
    trader.session_program.settings(True,at(13))
    parent=(market['chart']['context_id'],'demo')
    trader._poll_view(market,parent)
    assert not api.calls
    market['chart']['step_seconds']=300
    market['snapshot']['data']['workspace_binding']['step_seconds']=300
    market['snapshot']['assumptions']['step_seconds']=300
    trader._poll_view(market,parent)
    assert len(api.calls)==1 and api.calls[0][0]=='sendMessage'
    assert '13:10' in api.calls[0][1]['text'] and 'تجربة 5M' in api.calls[0][1]['text']
    stamp=at(13,45)
    market['snapshot']['available_at']=stamp.isoformat()
    market['chart']['received_at']=(stamp+timedelta(seconds=2)).isoformat()
    market['feed']['last_tick']=stamp.timestamp()+2
    now[0]=stamp.timestamp()+2
    trader._poll_view(market,parent)
    assert len(api.calls)==1


@pytest.mark.parametrize(('language','expiry','result'), [
    ('ar','تنتهي الصلاحية خلال 5 دقائق','DIRECT · WIN'),
    ('es','Válida durante 5 minutos','DIRECT · GANANCIA'),
])
def test_radar_m5_sends_to_both_destinations_and_edits_from_broker_history(tmp_path, language, expiry, result):
    from localbot.ui_preferences import UIPreferences

    prefs=UIPreferences(tmp_path)
    prefs.set({'language':language,'theme':'dark'})
    stamp=at(13,10)
    now=[at(13,10,2)]
    radar=view(stamp=stamp,period=300)
    radar['chart'].update(account_mode='real',page_origin='https://quotex.com')
    radar['snapshot']['data']['workspace_binding'].update(
        account_mode='real',page_origin='https://quotex.com',source_scope='radar')
    radar['snapshot']['agents']=[
        {'agent':'technical','evidence':{'ema_fast':2,'ema_slow':1,'rsi':60,'macd_histogram':.1}},
        {'agent':'risk_gate','vote':'ALLOW'},
    ]
    book=OutcomeBook(tmp_path,broker_history_only=True)
    trader=TelegramAlerts(lambda:{},tmp_path,clock=lambda:now[0].timestamp(),background=False,
                          outcomes=book,radar_provider=lambda:radar,serial_signals=True,
                          language_provider=lambda:prefs.get()['language'],
                          analysis_prefs_provider=lambda:{'engine':'manual','delivery_mode':'live','live_approved':True})
    api=FakeAPI()
    trader.api=api
    trader.enabled=True
    trader.bot_id=222
    trader.profile_id='fixture'
    trader.chat_id=123
    trader.channel={'bot_id':222,'chat_id':-123,'enabled':True}
    trader.presentation=dict(trader.presentation,photos_enabled=False,timezone='UTC')
    trader.policy_active={**DEFAULT_POLICY,'entry_policy':'next_minute','analysis_mode':'indicators','watchlist':['*']}
    trader.session_program.settings(True,at(13))
    trader.poll_once()
    trader.poll_once()
    sends=[body for method,body in api.calls if method=='sendMessage']
    assert {body['chat_id'] for body in sends}=={123,-123}
    assert len(sends)==2 and all('13:15' in body['text'] and expiry in body['text'] for body in sends)
    row,=book.rows
    assert OutcomeBook(tmp_path).rows[0]['telegram_language']==language
    prefs.set({'language':'fr','theme':'dark'})
    assert row['source_scope']=='radar' and row['duration_seconds']==300
    assert trader.radar_pair_hold(radar['chart'])['id']==row['id']
    now[0]=at(13,20,2)
    follow=OutcomeFollowup(trader,source_scope='radar')
    job=follow.request(radar['chart'],now[0])
    history=evidence(job,[(1.0,1.1)],period=300)
    history['context']['account_mode']='real'
    assert follow.observe(history,radar['chart'],now[0])['accepted']
    trader._settle({})
    edits=[body for method,body in api.calls if method=='editMessageText']
    assert {body['chat_id'] for body in edits}=={123,-123}
    assert all(result in body['text'] and expiry in body['text'] for body in edits)
    assert [stage['state'] for stage in row['stages']]==['WIN','SKIPPED']
    now[0]=at(14)
    trader._poll_view(radar,(radar['chart']['context_id'],'real'))
    assert len([body for method,body in api.calls if method=='sendMessage'])==2
