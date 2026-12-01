from datetime import timedelta
from hashlib import sha256

import pytest

from localbot.outcome_followup import LEASE_SECONDS, PREFETCH_SECONDS, OutcomeFollowup
from localbot.outcomes import OutcomeBook
from localbot.telegram_alerts import TelegramAlerts,TelegramError
from test_outcomes import START, observed, snapshot
from test_telegram import FakeAPI


ORIGIN = 'https://quotex.com'
MAIN = {'fresh': True, 'state': 'observed', 'asset': 'CAD/CHF', 'otc': True,
        'page_origin': ORIGIN, 'account_mode': 'demo', 'step_seconds': 60}


def add(book, asset, message, signal, duration=60):
    s = snapshot(signal=signal)
    s['asset'] = asset
    s['alert_policy']['duration_seconds'] = duration
    s['data']['workspace_binding'] = {'page_origin': ORIGIN, 'account_mode': 'demo'}
    book.add(s, message, 'p', 123, asset, True, None, START-timedelta(seconds=40),
             recipient_chat_id=999, channel_message_id=message+100, channel_chat_id=-10024)


def evidence(job, prices, period=60):
    name, otc = job['asset'].split(' ')[0], job['asset'].endswith(' (OTC)')
    return {'id': job['id'], 'context': {**{k:v for k,v in MAIN.items() if k!='fresh'},
                 'asset': name, 'otc': otc, 'step_seconds': period},
            'market': {'period': period, 'symbol': name.replace('/', '')+('_otc' if otc else ''),
                       'event': 'history/list/v2', 'schema': 'v2_time_open_close_high_low',
                       'adapter_sha256': 'a'*64,
                       'bars': [{'time': job['start']+i*period, 'open': o, 'high': max(o,c),
                                 'low': min(o,c), 'close': c} for i,(o,c) in enumerate(prices)]}}


def alerts_for(root, now, book):
    class EditingAPI(FakeAPI):
        def call(self, method, body):
            result=super().call(method, body)
            return {'message_id': body['message_id']} if method.startswith('editMessage') else result

    api=EditingAPI()
    alerts=TelegramAlerts(lambda: {'chart': MAIN}, root/'alerts', lambda _: api,
                          lambda: now[0].timestamp(), False, outcomes=book)
    alerts.api=api
    alerts.bot_id=123
    alerts.profile_id='p'
    alerts.chat_id=999
    alerts.channel={'bot_id':123,'chat_id':-10024,'enabled':True}
    return alerts, api


def test_two_background_pairs_update_their_original_private_and_channel_messages_after_restart(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book, 'GBP/NZD (OTC)', 31, 'a')
    add(book, 'USD/JPY (OTC)', 32, 'b')
    reopened=OutcomeBook(tmp_path)
    now=[START+timedelta(seconds=62)]
    alerts,api=alerts_for(tmp_path, now, reopened)
    try:
        follow=OutcomeFollowup(alerts)
        a=follow.request(MAIN,now[0])
        assert a['asset']=='GBP/NZD (OTC)'
        assert follow.observe(evidence(a,[(2,1)]), MAIN,now[0])=={'accepted':True}
        alerts.poll_once()
        b=follow.request(MAIN,now[0])
        assert b['asset']=='USD/JPY (OTC)'
        assert follow.observe(evidence(b,[(1,1)]), MAIN,now[0])=={'accepted':True}
        alerts.poll_once()
        now[0]=START+timedelta(seconds=122)
        gale=follow.request(MAIN,now[0])
        assert gale['asset']==a['asset'] and gale['start']==a['end']
        assert follow.observe(evidence(gale,[(1,2)]),MAIN,now[0])=={'accepted':True}
        for _ in range(2):alerts.poll_once()
        assert [r['state'] for r in reopened.rows]==['WIN','DRAW']
        assert reopened.rows[0]['net_units']=='0.60'
        assert [r['state'] for r in OutcomeBook(tmp_path).rows]==['WIN','DRAW']
        captions={(body['chat_id'],body['message_id']):body['caption'] for method,body in api.calls}
        assert set(captions)=={(999,31),(999,32),(-10024,131),(-10024,132)}
        assert 'GALE 1 ×2 · WIN' in captions[(999,31)] and 'GALE 1 ×2 · WIN' in captions[(-10024,131)]
        assert 'DRAW' in captions[(999,32)] and 'DRAW' in captions[(-10024,132)]
        assert len(api.calls)==6
        assert MAIN['asset']=='CAD/CHF'
    finally:alerts.close()


def test_backfill_validates_scope_and_all_five_bars_then_recovers_unconfirmed_stage(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'GBP/NZD (OTC)',31,'a',300)
    now=[START+timedelta(seconds=1021)]
    book.advance([],now[0])
    assert book.rows[0]['state']=='UNKNOWN'
    alerts,_=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        job=follow.request(MAIN,now[0])
        assert follow.observe(evidence(job,[(1,2)]*5),dict(MAIN,account_mode='real'),now[0])=={'accepted':False}
        data=evidence(job,[(1,2)]*5)
        data['context']['page_origin']='https://qxbroker.com'
        with pytest.raises(ValueError,match='outcome_chart_mismatch'):
            follow.observe(data,MAIN,now[0])
        with pytest.raises(ValueError,match='incomplete_outcome_history'):
            follow.observe(evidence(job,[(1,2)]*4),MAIN,now[0])
        assert book.rows[0]['state']=='UNKNOWN'
        assert follow.observe(evidence(job,[(1,2)]*5),MAIN,now[0])['accepted']
        assert book.rows[0]['state']=='WIN'
        assert follow.observe(evidence(job,[(2,1)]*5),MAIN,now[0])=={'accepted':False}
        assert book.rows[0]['state']=='WIN'
    finally:alerts.close()


def test_expired_assignment_gives_other_pending_pair_a_turn(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'GBP/NZD (OTC)',31,'a')
    add(book,'USD/JPY (OTC)',32,'b')
    now=[START+timedelta(seconds=62)]
    alerts,_=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        first=follow.request(MAIN,now[0])
        now[0]+=timedelta(seconds=LEASE_SECONDS)
        assert follow.observe(evidence(first,[(1,2)]),MAIN,now[0])=={'accepted':False}
        assert follow.request(MAIN,now[0])['asset']=='USD/JPY (OTC)'
        assert all(row['state']=='PENDING' for row in book.rows)
    finally:alerts.close()


def test_automatic_archive_recovers_exact_twelve_hour_old_candle_after_restart(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    add(book,'GBP/NZD (OTC)',31,'archive')
    now=[START+timedelta(hours=12)]
    book.advance([],now[0])
    book=OutcomeBook(tmp_path,broker_history_only=True)
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        job=follow.request(MAIN,now[0])
        assert job['archived'] is True
        assert follow.observe(evidence(job,[(1,2)]),MAIN,now[0])['accepted']
        alerts.poll_once()
        assert book.rows[0]['state']=='WIN'
        assert {(b['chat_id'],b['message_id']) for _,b in api.calls}=={(999,31),(-10024,131)}
        assert follow.request(MAIN,now[0]) is None
    finally:alerts.close()


def test_review_uses_latest_ten_and_rechecks_at_five_minutes(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    for n in range(11):
        add(book,'GBP/NZD (OTC)',31+n,chr(ord('a')+n))
    now=START+timedelta(hours=12)
    first=book.review_recent(now,'p',123)
    assert first['status']['checked']==10
    assert first['status']['interval_seconds']==300
    assert book.rows[0]['id'] not in first['recent_ids']
    assert first['status']['unknown']==0
    book.advance([],now)
    assert book.review_recent(now+timedelta(seconds=299),'p',123) is first
    later=book.review_recent(now+timedelta(minutes=5),'p',123)
    assert later['status']['unknown']==10
    assert book.rows[0]['id'] in later['archive_ids']


def test_periodic_review_retries_transient_failure_on_original_channel_message(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'EUR/GBP (OTC)',31,'receipt')
    now=[START+timedelta(seconds=62)]
    market=observed([(1,2)])
    market['chart']['page_origin']=ORIGIN
    assert book.advance([market],now[0])
    row=book.rows[0]
    version=sha256(book.annotation(row).encode()).hexdigest()
    row.update(annotation_state='api_accepted',annotated_version=version,
               channel_annotation_state='telegram_delivery_unknown',channel_edit_version=version,
               channel_edit_attempts=3,channel_edit_after=0,
               channel_edit_review_retry_at=now[0].timestamp())
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        alerts.poll_once()
        assert api.calls==[]
        now[0]+=timedelta(seconds=299)
        alerts.poll_once()
        assert api.calls==[]
        now[0]+=timedelta(seconds=1)
        alerts.poll_once()
        assert [(body['chat_id'],body['message_id']) for _,body in api.calls]==[(-10024,131)]
        assert row['channel_annotated_version']==version
    finally:alerts.close()


def test_verified_outcome_is_edited_even_if_the_analysis_source_fails(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    add(book,'EUR/GBP (OTC)',31,'edit-during-outage')
    now=[START+timedelta(seconds=62)]
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        job=follow.request(MAIN,now[0])
        assert follow.observe(evidence(job,[(1,2)]),MAIN,now[0])['accepted']
        def unavailable():
            raise OSError('temporary analysis failure')
        alerts.provider=unavailable
        alerts.poll_once()
        row=book.rows[0]
        assert {(body['chat_id'],body['message_id']) for _,body in api.calls}=={(999,31),(-10024,131)}
        assert row['direct_edit_accepted_at']==row['channel_direct_edit_accepted_at']==now[0].isoformat()
    finally:alerts.close()


def test_new_pending_stage_preempts_an_automatic_archive(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    add(book,'GBP/NZD (OTC)',31,'older')
    now=[START+timedelta(hours=12)]
    book.advance([],now[0])
    alerts,_=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        archived=follow.request(MAIN,now[0])
        assert archived['archived']
        recent=snapshot(signal='recent')
        recent['asset']='USD/JPY (OTC)'
        entry=now[0]-timedelta(seconds=60)
        recent['planned_entry_at']=entry.isoformat()
        recent['available_at']=(entry-timedelta(seconds=60)).isoformat()
        recent['data']['workspace_binding']={'page_origin':ORIGIN,'account_mode':'demo'}
        book.add(recent,32,'p',123,'recent',True,None,entry-timedelta(seconds=40))
        live=follow.request(MAIN,now[0])
        assert live['asset']=='USD/JPY (OTC)' and 'archived' not in live
        assert follow.observe(evidence(archived,[(1,2)]),MAIN,now[0])=={'accepted':False}
    finally:alerts.close()


def test_radar_archive_uses_own_worker_and_does_not_hold_scanning(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    add(book,'GBP/NZD (OTC)',31,'radar-archive')
    row=book.rows[0]
    row['source_scope']='radar'
    now=[START+timedelta(hours=12)]
    book.advance([],now[0])
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        live=OutcomeFollowup(alerts,source_scope='radar',work='live')
        old=OutcomeFollowup(alerts,source_scope='radar',work='archive')
        assert live.request(MAIN,now[0]) is None
        job=old.request(MAIN,now[0])
        assert old.observe(evidence(job,[(1,2)]),MAIN,now[0])['accepted']
        assert alerts.radar_pair_hold(MAIN,now[0]) is None
        alerts.poll_once()
        assert {(b['chat_id'],b['message_id']) for _,b in api.calls}=={(999,31),(-10024,131)}
    finally:alerts.close()

def test_prefetch_keeps_signal_pending_until_exact_expiry_then_edits_both_messages(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'GBP/NZD (OTC)',31,'current')
    now=[START+timedelta(seconds=60-PREFETCH_SECONDS-1)]
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        assert follow.request(MAIN,now[0]) is None
        now[0]+=timedelta(seconds=1)
        job=follow.request(MAIN,now[0])
        finished=evidence(job,[(1,2)])
        assert follow.observe(finished,MAIN,now[0])=={'accepted':False}
        assert book.rows[0]['state']=='PENDING'
        now[0]=START+timedelta(seconds=60)
        assert follow.request(MAIN,now[0])['id']==job['id']
        assert follow.observe(finished,MAIN,now[0])=={'accepted':True}
        alerts.poll_once()
        assert book.rows[0]['state']=='WIN'
        assert {(body['chat_id'],body['message_id']) for _,body in api.calls}=={(999,31),(-10024,131)}
    finally:alerts.close()

def test_radar_keeps_delivered_pair_through_gale_and_until_both_edits_are_accepted(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'GBP/NZD (OTC)',31,'radar')
    row=book.rows[0]
    row['source_scope']='radar'
    now=[START-timedelta(seconds=5)]
    alerts,api=alerts_for(tmp_path,now,book)
    follow=OutcomeFollowup(alerts,source_scope='radar')
    try:
        assert alerts.radar_pair_hold(MAIN)['asset']=='GBP/NZD (OTC)'
        assert follow.request(MAIN,now[0],cycle_id=row['id']) is None
        now[0]=START+timedelta(seconds=61)
        direct=follow.request(MAIN,now[0],cycle_id=row['id'])
        assert follow.observe(evidence(direct,[(2,1)]),MAIN,now[0])['accepted']
        alerts.poll_once()
        assert row['stages'][0]['state']=='LOSS'
        assert alerts.radar_pair_hold(MAIN)['kind']=='outcome'
        now[0]=START+timedelta(seconds=121)
        gale=follow.request(MAIN,now[0],cycle_id=row['id'])
        assert follow.observe(evidence(gale,[(1,2)]),MAIN,now[0])['accepted']
        assert alerts.radar_pair_hold(MAIN)['kind']=='edits'
        original=api.call
        def fail_channel_once(method,body):
            if body['chat_id']<0:raise TelegramError('telegram_delivery_unknown')
            return original(method,body)
        api.call=fail_channel_once
        alerts.poll_once()
        assert row['state']=='WIN'
        assert alerts.radar_pair_hold(MAIN)['kind']=='edits'
        api.call=original
        now[0]+=timedelta(seconds=30)
        alerts.poll_once()
        assert row['annotated_version']==row['channel_annotated_version']
        assert alerts.radar_pair_hold(MAIN) is None
    finally:alerts.close()


def test_repairing_the_bot_never_retargets_a_private_result_edit(tmp_path):
    book=OutcomeBook(tmp_path)
    add(book,'GBP/NZD (OTC)',31,'a')
    now=[START+timedelta(seconds=62)]
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        follow=OutcomeFollowup(alerts)
        job=follow.request(MAIN,now[0])
        assert follow.observe(evidence(job,[(1,2)]),MAIN,now[0])['accepted']
        alerts.chat_id=1000
        alerts.poll_once()
        assert [(body['chat_id'],body['message_id']) for _,body in api.calls]==[(-10024,131)]
        alerts.chat_id=999
        alerts.poll_once()
        assert [(body['chat_id'],body['message_id']) for _,body in api.calls]==[(-10024,131),(999,31)]
    finally:alerts.close()


def test_strict_settlement_ignores_provisional_close_and_waits_for_broker_history(tmp_path):
    book=OutcomeBook(tmp_path,broker_history_only=True)
    add(book,'AUD/USD (OTC)',31,'history')
    book.rows[0]['vote']='DOWN'
    now=[START+timedelta(seconds=61)]
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        provisional=observed([(.63818,.63826)])
        provisional['snapshot']['asset']='AUD/USD (OTC)'
        provisional['chart']['page_origin']=ORIGIN
        assert OutcomeBook.bars(provisional)[0]=='AUD/USD (OTC)'
        book.advance([provisional],now[0])
        assert book.rows[0]['state']=='PENDING'
        assert not api.calls
        follow=OutcomeFollowup(alerts)
        job=follow.request(MAIN,now[0])
        assert follow.observe(evidence(job,[(.63818,.63809)]),MAIN,now[0])['accepted']
        row=book.rows[0]
        assert row['state']=='WIN'
        assert row['stages'][0]['settlement_evidence']=='broker_closed_history'
        assert row['stages'][0]['exit_price']=='0.63809'
    finally:alerts.close()


def test_reconciliation_replaces_legacy_direct_loss_and_edits_same_destinations(tmp_path):
    book=OutcomeBook(tmp_path)
    signal=snapshot(vote='DOWN',signal='reconcile')
    signal['asset']='AUD/USD (OTC)'
    signal['data']['workspace_binding']={'page_origin':ORIGIN,'account_mode':'demo'}
    book.add(signal,31,'p',123,'original SELL',True,None,START-timedelta(seconds=40),
             recipient_chat_id=999,channel_message_id=131,channel_chat_id=-10024)
    row=book.rows[0]
    from localbot.gale_plan import plan
    row['stages']=[dict(stage,state='PENDING') for stage in plan(START,60,'DOWN',legacy=True)]
    row['state']='WIN'
    row['net_units']='0.60'
    row['stages'][0].update(state='LOSS',entry_price='0.63818',exit_price='0.63826')
    row['stages'][1].update(state='WIN',entry_price='0.63809',exit_price='0.63807')
    row['stages'][2]['state']='SKIPPED'
    now=[START+timedelta(seconds=181)]
    alerts,api=alerts_for(tmp_path,now,book)
    try:
        alerts.poll_once()
        assert all('GALE 1' in body['caption'] for method,body in api.calls)
        follow=OutcomeFollowup(alerts)
        follow.request_correction(row['id'],now[0])
        job=follow.request(MAIN,now[0])
        with pytest.raises(ValueError,match='incomplete_outcome_history'):
            follow.observe(evidence(job,[(.63818,.63809)]),MAIN,now[0])
        assert row['stages'][0]['state']=='LOSS'
        quotes=[(.63818,.63809),(.63809,.63807),(.63807,.63820)]
        assert follow.observe(evidence(job,quotes),MAIN,now[0])['accepted']
        assert not follow.observe(evidence(job,quotes),MAIN,now[0])['accepted']
        alerts.poll_once()
        assert [stage['state'] for stage in row['stages']]==['WIN','SKIPPED','SKIPPED']
        assert row['net_units']=='0.80'
        assert row['settlement_reconciliation']['previous_stages'][0]['exit_price']=='0.63826'
        assert {(b['chat_id'],b['message_id']) for _,b in api.calls[-2:]}=={(999,31),(-10024,131)}
        assert all('DIRECT · WIN' in b['caption'] and 'GALE 1 ×2 · WIN' not in b['caption'] for _,b in api.calls[-2:])
    finally:alerts.close()
