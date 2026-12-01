from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock

from localbot.outcomes import OutcomeBook
from localbot.telegram_alerts import TelegramAlerts, TelegramError
from test_entry_stability import ENTRY, NOW, candidate


def setup_alert(tmp_path, api, *, lead=7.4):
    snapshot, view = candidate()
    snapshot.update(signal_id='entry-cancel-fixture', available_at=NOW.isoformat(),
                    assumptions={'step_seconds': 60})
    from localbot.entry_stability import stability_trial
    snapshot['entry_stability_study'] = stability_trial(snapshot,view,NOW)
    book = OutcomeBook(tmp_path)
    book.add(snapshot, 101, 'profile', 777, 'Original', False, None, NOW,
             channel_message_id=202, channel_chat_id=-999, recipient_chat_id=123)
    now = ENTRY-timedelta(seconds=lead)
    source = dict(view, price_feed_connected=True, snapshot=snapshot,
                  entry_movement={'last_at':now.timestamp()-1, 'range_atr':.5571,
                                  'reversals':6, 'efficiency':.2911})
    alerts = TelegramAlerts(lambda:source,tmp_path,clock=lambda:now.timestamp(),background=False,outcomes=book)
    alerts.api=api
    alerts.profile_id='profile'
    alerts.bot_id=777
    alerts.chat_id=123
    alerts.channel={'bot_id':777,'chat_id':-999,'enabled':True}
    return alerts, book, source, now


def test_usdmxn_style_recheck_replies_separately_in_parallel_and_persists(tmp_path):
    both=Barrier(2,timeout=2)
    def send(method, body, *, timeout):
        assert method=='sendMessage'
        assert 0<timeout<=2.5
        assert 'لا تدخل' in body['text'] and all(g in body['text'] for g in ('GALE 1','04:22')) and 'GALE 2' not in body['text']
        both.wait()
        return {'message_id':abs(body['chat_id'])+200}
    api=Mock()
    api.call.side_effect=send
    alerts,book,source,now=setup_alert(tmp_path,api)
    alerts._settle(source)
    assert {call.args[1]['reply_parameters']['message_id'] for call in api.call.call_args_list}=={101,202}
    row=book.rows[0]
    assert row['caption']=='Original'
    assert row['annotation_state']==row['channel_annotation_state']=='entry_cancelled'
    assert set(book.public()['rows'][0]['entry_cancellation'].values())=={'api_accepted'}
    alerts.outcomes=OutcomeBook(tmp_path)
    alerts._settle(source)
    assert api.call.call_count==2


def test_weak_stale_late_and_wrong_chart_checks_do_not_send(tmp_path):
    api=Mock()
    alerts,_,source,now=setup_alert(tmp_path,api)
    movement=dict(source['entry_movement'])
    for changes in ({'reversals':2},{'efficiency':.39},{'last_at':now.timestamp()-4}):
        alerts._cancel_unstable_entry([dict(source,entry_movement=movement|changes)],now)
    wrong=dict(source,chart=dict(source['chart'],context_id='other'))
    wrong['snapshot']={**source['snapshot'],'data':{
        **source['snapshot']['data'],'workspace_binding':wrong['chart']}}
    alerts._cancel_unstable_entry([wrong],now)
    alerts._cancel_unstable_entry([source],ENTRY-timedelta(seconds=1))
    alerts._cancel_unstable_entry([source],ENTRY)
    api.call.assert_not_called()


def test_channel_failure_is_not_recorded_as_cancelled_or_retried(tmp_path):
    api=Mock()
    def send(_method,body,**_kwargs):
        if body['chat_id']==-999:
            raise TelegramError('telegram_delivery_unknown')
        return {'message_id':313}
    api.call.side_effect=send
    alerts,book,source,_=setup_alert(tmp_path,api)
    alerts._settle(source)
    row=book.rows[0]
    assert row['annotation_state']=='entry_cancelled'
    assert row['channel_annotation_state']=='pending'
    assert row['entry_cancellation']['destinations']['channel']['state']=='telegram_delivery_unknown'
    alerts._settle(source)
    assert api.call.call_count==2


def test_sensor_keeps_measuring_after_a_live_notice_and_rejects_duplicate_ticks(tmp_path):
    api=Mock()
    api.call.return_value={'message_id':313}
    alerts,book,source,now=setup_alert(tmp_path,api)
    time=[now]
    alerts.clock=lambda:time[0].timestamp()
    alerts._settle(source)
    time[0]+=timedelta(seconds=1)
    alerts._settle(source)  # same tick
    assert api.call.call_count==2
    assert alerts.entry_sensor_traces[book.rows[0]['id']]['observations']==1
    assert not alerts.entry_sensor_traces[book.rows[0]['id']]['shadow_repeated']
    source['entry_movement']['last_at']=time[0].timestamp()
    alerts._settle(source)
    time[0]=ENTRY
    alerts._settle(source)
    saved=OutcomeBook(tmp_path).rows[0]['entry_sensor_study']
    assert saved['observations']==saved['triggers']==2
    assert saved['shadow_repeated'] is True
    assert api.call.call_count==2


def test_disabling_notice_is_durable_and_keeps_shadow_measurements(tmp_path):
    api=Mock()
    alerts,book,source,now=setup_alert(tmp_path,api)
    assert alerts.entry_cancellation_settings({'enabled':False})=={'enabled':False}
    restarted=TelegramAlerts(lambda:source,tmp_path,background=False,outcomes=book)
    assert restarted.status()['entry_cancellation_enabled'] is False
    time=[now]
    alerts.clock=lambda:time[0].timestamp()
    alerts._settle(source)
    time[0]+=timedelta(seconds=1.5)
    source['entry_movement']['last_at']=time[0].timestamp()
    alerts._settle(source)
    time[0]=ENTRY
    alerts._settle(source)
    api.call.assert_not_called()
    row=OutcomeBook(tmp_path).rows[0]
    assert 'entry_cancellation' not in row
    assert row['annotation_state']=='pending'
    trace=row['entry_sensor_study']
    assert trace['live_notice_enabled'] is False
    assert trace['shadow_repeated'] is True
