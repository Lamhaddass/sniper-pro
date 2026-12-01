import unittest,tempfile,json,time
from pathlib import Path
from types import SimpleNamespace
from threading import Thread,Event
from localbot.paper_channel import PaperChannel,event_text
from localbot.telegram_alerts import TelegramError
import test_telegram as fixture

def event(kind='OPENED'):
    return {'kind':kind,'at':'2026-10-30T08:01:01+00:00','session_id':'s','capital':'1000','basis':'PAPER_OBSERVED_TICKS_NOT_BROKER_ORDERS','execution_enabled':False,'trade':{'id':'a'*24,'stage':0,'asset':'EUR/USD (OTC)','vote':'UP','stake':'1','entry_at':'2026-10-30T08:01:00+00:00','expiry_at':'2026-10-30T08:02:00+00:00','entry_price':'1.1','payout_bps':8000,'state':'WIN','exit_price':'1.2','net':'.8'}}
class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.now=1000;self.channel=PaperChannel(self.root,lambda:SimpleNamespace(bot_id=999999),clock=lambda:self.now,background=False);self.addCleanup(self.channel.close);self.fake=fixture.FakeAPI()
    def ready(self):
        t=self.channel.telegram;t.api=self.fake;t.chat_id=7654321;t.profile_id='p'*32;t.bot_id=123456
    def test_unconfigured_events_are_logged_but_never_replayed_after_later_pairing(self):
        self.channel.emit(event());self.ready();self.channel.step();self.assertFalse(self.fake.calls);self.assertEqual(self.channel.rows[0]['state'],'not_configured')
    def test_separate_paper_message_then_result_updates_same_message(self):
        self.ready();self.channel.emit(event());self.channel.step();self.channel.emit(event('RESULT'));self.channel.step();self.assertEqual([m for m,b in self.fake.calls],['sendMessage','editMessageText']);self.assertEqual(self.fake.calls[1][1]['message_id'],42)
        self.assertIn('AUTO PAPER',self.fake.calls[0][1]['text']);self.assertIn('ليست صفقة منفذة',self.fake.calls[0][1]['text']);self.assertIn('WIN ✅',self.fake.calls[1][1]['text']);self.assertEqual(self.channel.rows[-1]['state'],'api_accepted')
        saved=self.channel.path.read_text(encoding='utf-8');self.assertNotIn(fixture.FAKE_TOKEN,saved);self.assertNotIn('7654321',saved)
    def test_unknown_send_is_never_retried_or_claimed_delivered(self):
        self.ready();self.fake.fail=TelegramError('telegram_delivery_unknown');self.channel.emit(event());self.channel.step();self.channel.step();self.assertEqual(len(self.fake.calls),1);self.assertEqual(self.channel.rows[0]['state'],'telegram_delivery_unknown')
    def test_changed_profile_or_expired_event_cannot_reach_a_different_recipient(self):
        self.ready();self.channel.emit(event());self.channel.telegram.profile_id='z'*32;self.channel.step();self.assertFalse(self.fake.calls);self.assertEqual(self.channel.rows[0]['state'],'original_profile_required')
        self.channel.emit(event());self.now+=301;self.channel.step();self.assertFalse(self.fake.calls);self.assertEqual(self.channel.rows[-1]['state'],'expired_no_backlog')
    def test_telegram_network_delay_does_not_block_the_price_ledger_publish(self):
        self.ready();entered=Event();release=Event();original=self.fake.call
        def slow(method,body):entered.set();release.wait(3);return original(method,body)
        self.fake.call=slow;self.channel.emit(event());thread=Thread(target=self.channel.step);thread.start();self.assertTrue(entered.wait(1));before=time.monotonic();self.channel.emit(event('RESULT'));elapsed=time.monotonic()-before;release.set();thread.join(4);self.assertLess(elapsed,.5)

class AutoHTTP(unittest.TestCase):
    setUp=fixture.TelegramHTTP.setUp
    tearDown=fixture.TelegramHTTP.tearDown
    def post(self,route,body,auth=True):
        import http.client
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5);h={'Origin':f'http://127.0.0.1:{self.port}','Content-Type':'application/json'}
        if auth:h['X-Local-Token']=self.state.token
        c.request('POST',route,json.dumps(body),h);r=c.getresponse();v=json.loads(r.read());status=r.status;c.close();return status,v
    def test_paper_routes_cannot_restart_the_removed_engine(self):
        self.assertEqual(self.post('/api/auto-paper/start',{},False)[0],403)
        for action in ('status','start','stop','resume','configure','preview','emergency-stop'):
            self.assertEqual(self.post('/api/auto-paper/'+action,{})[0],404)
        self.assertFalse((self.state.root/'auto-paper').exists())

    def test_legacy_paper_telegram_routes_are_unavailable(self):
        for action in ('connect','status','pair','test'):
            self.assertEqual(self.post('/api/auto-paper/telegram/'+action,{})[0],404)
        self.assertFalse((self.state.root/'auto-telegram').exists())
        self.assertEqual(self.post('/api/auto-trade/telegram/status',{})[0],200)
