"""Synthetic OHLC and fake Telegram; these are never presented as live trades."""
import json,tempfile,unittest
from hashlib import sha256
from pathlib import Path
from datetime import datetime,timezone,timedelta
from localbot.outcomes import OutcomeBook
from localbot.gale_plan import plan
from localbot.telegram_alerts import TelegramAlerts
import test_telegram as telegram

START=datetime(2026,10,29,8,tzinfo=timezone.utc)
def snapshot(vote='UP',signal='a'):
    return {'signal_id':signal*64,'asset':'EUR/GBP (OTC)','available_at':(START-timedelta(minutes=1)).isoformat(),'planned_entry_at':START.isoformat(),'decision':{'vote':vote},'assumptions':{'step_seconds':60},'alert_policy':{'duration_seconds':60},'data':{'kind':'quotex-browser-observed','sha256':'b'*64}}
def observed(prices,period=60):
    bars=[{'time':(START+timedelta(seconds=i*period)).isoformat(),'open':str(op),'high':str(max(op,cl)),'low':str(min(op,cl)),'close':str(cl)} for i,(op,cl) in enumerate(prices)]
    return {'price_feed_connected':True,'chart':{'fresh':True,'account_mode':'demo'},'snapshot':{'asset':'EUR/GBP (OTC)','assumptions':{'step_seconds':period},'data':{'kind':'quotex-browser-observed','sha256':'b'*64,'capture':{'synthetic':False}},'chart':bars}}

class OutcomeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.book=OutcomeBook(self.root)
    def add(self,vote='UP',signal='a',profile='p'):
        self.book.add(snapshot(vote,signal),42,profile,123,'Original',True,None,START-timedelta(seconds=56));return self.book.rows[-1]
    def test_direct_win_and_pending_stage_are_never_decided_early(self):
        r=self.add();v=observed([(1,2)])
        self.book.advance([v],START+timedelta(seconds=59));self.assertEqual(r['state'],'PENDING')
        self.book.advance([v],START+timedelta(seconds=61));self.assertEqual(r['state'],'WIN');self.assertEqual(r['net_units'],'0.80');self.assertEqual([s['state'] for s in r['stages']],['WIN','SKIPPED'])
    def test_foreground_hold_is_bounded_and_follows_the_first_pending_stage(self):
        row=self.add()
        chart={'account_mode':'demo','page_origin':'https://quotex.com'}
        row['source_page_origin']=chart['page_origin']
        def hold(seconds,asset=row['asset']):
            return self.book.chart_outcome_hold('p',123,None,chart,asset,START+timedelta(seconds=seconds))
        self.assertEqual(hold(89),(START+timedelta(seconds=90)).timestamp())
        self.assertIsNone(hold(90))
        self.assertIsNone(hold(30,'GBP/JPY'))
        view=observed([(2,1)])
        view['chart'].update(chart)
        self.book.advance([view],START+timedelta(seconds=61))
        self.assertEqual(hold(125),(START+timedelta(seconds=150)).timestamp())
        row['source_scope']='radar'
        self.assertIsNone(hold(125))
    def test_gale1_win_preserves_first_loss_and_uses_original_stake(self):
        r=self.add();self.book.advance([observed([(2,1),(1,2)])],START+timedelta(minutes=2,seconds=2))
        self.assertEqual([s['state'] for s in r['stages']],['LOSS','WIN']);self.assertEqual(r['net_units'],'0.60');self.assertIn('DIRECT · LOSS ❌',self.book.annotation(r));self.assertIn('GALE 1 ×2 · WIN ✅',self.book.annotation(r))
    def test_legacy_gale2_win_can_still_have_negative_group_net(self):
        r=self.add();r['stages']=[dict(stage,state='PENDING') for stage in plan(START,60,'UP',legacy=True)]
        self.book.advance([observed([(2,1),(2,1),(1,2)])],START+timedelta(minutes=3,seconds=2))
        self.assertEqual(r['state'],'WIN');self.assertEqual([s['state'] for s in r['stages']],['LOSS','LOSS','WIN']);self.assertEqual(r['net_units'],'-0.60')
    def test_two_losses_end_signal_and_release_the_next_entry_for_both_durations(self):
        for minutes in (1,5):
            self.book=OutcomeBook(self.root/str(minutes))
            signal=snapshot('DOWN');signal['alert_policy']['duration_seconds']=minutes*60
            self.book.add(signal,42,'p',123,'Original',True,None,START-timedelta(seconds=56))
            row=self.book.rows[0]
            now=START+timedelta(minutes=2*minutes,seconds=2)
            bars=observed([(1,2)]*(2*minutes))
            self.book.advance([bars],now-timedelta(seconds=3))
            self.assertEqual([s['state'] for s in row['stages']],['LOSS','PENDING'])
            self.book.advance([bars],now)
            self.assertEqual([s['state'] for s in row['stages']],['LOSS','LOSS'])
            self.assertEqual(row['state'],'LOSS')
            self.assertEqual(row['net_units'],'-3')
            self.assertIsNone(self.book.signal_window('p',123,now))
    def test_missing_bars_hold_the_window_without_claiming_that_any_entry_won(self):
        row=self.add()
        self.book.advance([],START+timedelta(seconds=61))
        self.assertEqual(self.book.signal_window('p',123,START+timedelta(seconds=61))['state'],'alert_waiting_gale')
        self.assertIsNone(self.book.signal_window('other',123,START+timedelta(seconds=61)))
        self.assertIsNone(self.book.signal_window('p',123,START+timedelta(minutes=3)))
        self.assertNotEqual(row['state'],'WIN')
    def test_equal_price_is_draw_and_stops_without_assuming_win(self):
        r=self.add();self.book.advance([observed([(1,1)])],START+timedelta(minutes=1,seconds=2));self.assertEqual(r['state'],'DRAW');self.assertEqual(r['net_units'],'0')
    def test_five_minute_expiry_needs_all_five_completed_minute_bars(self):
        s=snapshot();s['alert_policy']['duration_seconds']=300;self.book.add(s,42,'p',123,'Original',True,None,START-timedelta(seconds=56));r=self.book.rows[-1]
        v=observed([(1,1.1),(1.1,1.2),(1.2,1.3),(1.3,1.4),(1.4,1.5)])
        self.book.advance([v],START+timedelta(minutes=4,seconds=59));self.assertEqual(r['state'],'PENDING')
        self.book.advance([v],START+timedelta(minutes=5,seconds=2));self.assertEqual(r['state'],'WIN');self.assertEqual(r['stages'][0]['entry_price'],'1');self.assertEqual(r['stages'][0]['exit_price'],'1.5')
    def test_missing_stale_real_synthetic_or_wrong_asset_never_becomes_win(self):
        for change in ('missing','stale','real','synthetic','asset'):
            self.book=OutcomeBook(self.root/change);r=self.add();v=observed([(1,2)])
            if change=='missing':v['snapshot']['chart']=[]
            if change=='stale':v['price_feed_connected']=False
            if change=='real':v['chart']['account_mode']='real'
            if change=='synthetic':v['snapshot']['data']['capture']['synthetic']=True
            if change=='asset':v['snapshot']['asset']='EUR/GBP'
            self.book.advance([v],START+timedelta(minutes=1,seconds=2));self.assertEqual(r['state'],'PENDING')
            self.book.advance([v],START+timedelta(minutes=4));self.assertEqual(r['state'],'UNKNOWN')
    def test_result_never_changes_after_later_source_revision(self):
        r=self.add();self.book.advance([observed([(1,2)])],START+timedelta(minutes=1,seconds=2));saved=json.dumps(r,sort_keys=True)
        self.book.advance([observed([(2,1)])],START+timedelta(minutes=1,seconds=3));self.assertEqual(saved,json.dumps(r,sort_keys=True))
    def test_real_observation_cannot_settle_from_demo_and_reports_simulated_outcome(self):
        real=snapshot();real['data']['workspace_binding']={'account_mode':'real'}
        self.book.add(real,42,'p',123,'Original',True,None,START-timedelta(seconds=56))
        row=self.book.rows[-1];view=observed([(1,2)])
        now=START+timedelta(minutes=1,seconds=2)
        self.book.advance([view],now)
        self.assertEqual(row['state'],'PENDING')
        view['chart']['account_mode']='real';view['snapshot']['data']['workspace_binding']={'account_mode':'real'}
        self.book.advance([view],now)
        self.assertEqual(row['state'],'WIN')
        self.assertNotIn('OHLC simulation',self.book.annotation(row))
        self.assertNotIn('net ',self.book.annotation(row))
        self.assertEqual(row['basis'],'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS')
        self.assertFalse(row['execution_enabled'])
    def test_batch_exactly_ten_persists_and_does_not_count_duplicates_or_old_rows(self):
        self.add(signal='old');self.book.arm(START,10,'.8',True)
        for i in range(10):self.add(signal=str(i));self.add(signal=str(i))
        self.assertEqual(len(self.book.batch['ids']),10);self.assertTrue(self.book.should_pause());self.assertFalse(self.book.should_pause());self.assertEqual(self.book.batch['state'],'settling')
        other=OutcomeBook(self.root);self.assertEqual(other.public(),self.book.public());other.advance([observed([(1,2)])],START+timedelta(minutes=1,seconds=2));self.assertEqual(other.batch['state'],'complete');self.assertEqual(other.public()['stats']['direct_wins'],10)
    def test_public_report_never_exposes_profile_message_caption_or_token_fields(self):
        r=self.add();public=json.dumps(self.book.public());self.assertNotIn('profile_id',public);self.assertNotIn('message_id',public);self.assertNotIn('caption',public)
    def test_invalid_configuration_and_corrupt_store_are_preserved(self):
        for limit,payout in ((True,'.8'),(0,'.8'),(10,'NaN'),(10,'0'),(10,'2')):
            with self.assertRaises(ValueError):self.book.arm(START,limit,payout)
        self.book.path.write_text('broken');other=OutcomeBook(self.root)
        with self.assertRaises(ValueError):other.arm(START)
        self.assertEqual(self.book.path.read_text(),'broken')

class AnnotationTests(unittest.TestCase):
    setUp=OutcomeTests.setUp
    add=OutcomeTests.add
    def test_legacy_bad_request_rechecks_only_the_original_unconfirmed_message(self):
        row=self.add()
        now=START+timedelta(minutes=1,seconds=2)
        view=observed([(1,2)])
        self.book.advance([view],now)
        version=sha256(self.book.annotation(row).encode()).hexdigest()
        row.update(channel_message_id=43,channel_chat_id=-1002408640,
                   channel_annotated_version=version,channel_annotation_state='api_accepted',
                   annotation_state='telegram_bad_request',edit_version=version,edit_attempts=3,edit_after=0)
        api=telegram.FakeAPI()
        api.fail=telegram.TelegramError('telegram_message_unchanged')
        alerts=TelegramAlerts(lambda:view,self.root/'alerts',lambda _:api,lambda:now.timestamp(),False,outcomes=self.book)
        self.addCleanup(alerts.close);alerts.api=api;alerts.bot_id=123;alerts.profile_id='p';alerts.chat_id=999
        alerts.channel={'bot_id':123,'chat_id':-1002408640,'enabled':True}
        alerts.poll_once()
        alerts.poll_once()
        self.assertEqual([(method,body['message_id']) for method,body in api.calls],[('editMessageCaption',42)])
        self.assertEqual(row['annotation_state'],'api_accepted')
        self.assertEqual(row['annotated_version'],version)
    def test_repeated_channel_edit_matches_without_sending_another_message(self):
        row=self.add()
        row.update(channel_message_id=43,channel_chat_id=-1002408640)
        calls=[]
        def send(method,body):
            calls.append((method,body['message_id']))
            if body['message_id']==43:raise telegram.TelegramError('telegram_message_unchanged')
            return {'message_id':body['message_id']}
        alerts=TelegramAlerts(lambda:observed([(1,2)]),self.root/'alerts',
                              clock=lambda:(START+timedelta(minutes=1,seconds=2)).timestamp(),
                              background=False,outcomes=self.book)
        self.addCleanup(alerts.close)
        alerts.api=type('API',(),{'call':staticmethod(send)})()
        alerts.bot_id=123;alerts.profile_id='p';alerts.chat_id=999
        alerts.channel={'bot_id':123,'chat_id':-1002408640,'enabled':True}
        alerts.poll_once()
        alerts.poll_once()
        self.assertEqual(calls,[('editMessageCaption',42),('editMessageCaption',43)])
        self.assertEqual(row['channel_annotation_state'],'api_accepted')
        self.assertEqual(row['channel_annotated_version'],row['annotated_version'])
    def test_no_reversal_message_after_a_losing_candle(self):
        for original,opposite in [('UP','DOWN'),('DOWN','UP')]:
            with self.subTest(original=original):
                self.book.rows=[];row=self.add(vote=original);row['stages'][0]['state']='LOSS'
                row['stages'][0]['expiry_at']=(START+timedelta(seconds=60)).isoformat()
                moment=START+timedelta(seconds=62)
                view=observed([]);view['chart']['fresh']=True
                view['snapshot'].update(available_at=(START+timedelta(seconds=60)).isoformat(),decision={'vote':opposite})
                api=telegram.FakeAPI();alerts=TelegramAlerts(lambda:view,self.root/'alerts',lambda _:api,lambda:moment.timestamp(),False,outcomes=self.book)
                self.addCleanup(alerts.close);alerts.api=api;alerts.bot_id=123;alerts.profile_id='p';alerts.chat_id=999;alerts.enabled=True
                alerts.evaluate_source=lambda snapshot,view,now:snapshot
                alerts._settle(view);alerts._settle(view)
                sends=[body for method,body in api.calls if method=='sendMessage']
                self.assertEqual(sends,[])
                self.assertNotIn('أوقف التكرار',self.book.annotation(row))
    def test_photo_result_updates_exact_original_message_and_preserves_broker_button(self):
        r=self.add();api=telegram.FakeAPI();alerts=TelegramAlerts(lambda:observed([(1,2)]),self.root/'alerts',lambda _:api,lambda:(START+timedelta(minutes=1,seconds=2)).timestamp(),False,outcomes=self.book);self.addCleanup(alerts.close)
        alerts.api=api;alerts.bot_id=123;alerts.profile_id='p';alerts.chat_id=999;alerts.poll_once()
        method,body=api.calls[-1];self.assertEqual(method,'editMessageCaption');self.assertEqual(body['message_id'],42);self.assertEqual(body['chat_id'],999);self.assertIn('WIN ✅',body['caption']);self.assertEqual(r['annotation_state'],'api_accepted')
        alerts.poll_once();self.assertEqual(len(api.calls),1)
    def test_changed_profile_prevents_edit_to_wrong_recipient(self):
        r=self.add();api=telegram.FakeAPI();alerts=TelegramAlerts(lambda:observed([(1,2)]),self.root/'alerts',lambda _:api,lambda:(START+timedelta(minutes=1,seconds=2)).timestamp(),False,outcomes=self.book);self.addCleanup(alerts.close)
        alerts.api=api;alerts.bot_id=123;alerts.profile_id='DIFFERENT';alerts.chat_id=999;alerts.poll_once();self.assertFalse(api.calls);self.assertEqual(r['state'],'WIN');self.assertEqual(r['annotation_state'],'waiting_original_profile')
    def test_result_updates_private_and_original_channel_message_in_same_poll(self):
        r=self.add();r.update(channel_message_id=42,channel_chat_id=-1002408640,channel_annotation_state='pending',channel_annotated_version=None);self.book.save()
        api=telegram.FakeAPI();alerts=TelegramAlerts(lambda:observed([(1,2)]),self.root/'alerts',lambda _:api,lambda:(START+timedelta(minutes=1,seconds=2)).timestamp(),False,outcomes=self.book);self.addCleanup(alerts.close)
        alerts.api=api;alerts.bot_id=123;alerts.profile_id='p';alerts.chat_id=999
        alerts.channel={'version':1,'bot_id':123,'chat_id':-1002408640,'username':'Sniper_Pro_Signals','title':'SNIPER PRO Signals','enabled':True}
        alerts.poll_once();edits=[body for method,body in api.calls if method in ('editMessageCaption','editMessageText')]
        self.assertEqual([body['chat_id'] for body in edits],[999,-1002408640])
        self.assertEqual(r['annotation_state'],'api_accepted');self.assertEqual(r['channel_annotation_state'],'api_accepted')
