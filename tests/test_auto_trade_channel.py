"""Dual Telegram routing over synthetic market fixtures and a local fake transport."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from localbot.auto_trade_channel import AutoTradeChannel
from localbot.signal_presentation import DEFAULTS
from localbot.telegram_alerts import TelegramAlerts, TelegramError
import test_paper_channel as paper
import test_smart_touch as touch
import test_telegram as telegram


BOT2_TOKEN='654321:LOCAL_FIXTURE_SECOND_BOT_TOKEN_000000'


class SecondAPI(telegram.FakeAPI):
    def call(self,method,body):
        if method=='getMe':
            self.calls.append((method,{}))
            return {'id':654321,'is_bot':True,'username':'LocalAutoTradeBot'}
        return super().call(method,body)


class ApprovedNotifications(unittest.TestCase):
    setUp=touch.TouchTests.setUp
    stamp=touch.TouchTests.stamp
    observe=touch.TouchTests.observe
    quote=touch.TouchTests.quote
    enable=touch.TouchTests.enable
    arm=touch.TouchTests.arm
    new_signal=touch.TouchTests.new_signal

    def channel(self,presentation=None):
        fake=SecondAPI()
        presentation=presentation if presentation is not None else dict(DEFAULTS,photos_enabled=False)
        channel=AutoTradeChannel(self.root/'bot2',self.touch,lambda bot_id:bot_id==654321,
                                 presentation_provider=lambda:presentation,
                                 clock=lambda:self.now,background=False,api_factory=lambda _:fake)
        self.addCleanup(channel.close)
        tg=channel.telegram
        tg.api,tg.bot_id,tg.chat_id,tg.profile_id=fake,654321,8000002,'a'*32
        return channel,fake

    def approve(self,mode='demo'):
        self.now+=.01
        if mode=='real':
            self.context['account_mode']='real'
            self.chart=self.binding.update(self.context,self.stamp())
            self.view['chart']=self.chart
            self.view['snapshot']['data']['workspace_binding']=dict(self.chart)
            self.observe(mode='real')
            self.quote()
        state=self.enable(account_mode=mode)
        return self.touch.request(state['plan']['id'])

    def test_real_approval_is_the_only_signal_and_deduplicates_on_restart(self):
        channel,fake=self.channel()
        channel.settings(True)
        self.enable()
        channel.step()
        self.assertEqual(fake.calls,[])
        approved=self.approve('real')['job']['plan']
        channel.step()
        channel.step()
        self.assertEqual([method for method,_ in fake.calls],['sendMessage'])
        msg=fake.calls[0][1]['text']
        for evidence in ('EUR/USD (OTC)','BUY','SNIPER PRO · Quotex AI Signals','Chart 1M · Africa/Casablanca','🕘 الانتهاء 12:02',
                         approved['signal_id'],'APPROVED FOR PREPARATION · EXECUTION DISABLED'):
            self.assertIn(evidence,msg)
        self.assertNotIn('100.00',msg)
        restarted,sink=self.channel()
        self.assertFalse(restarted.status()['enabled'])
        restarted.settings(True)
        self.approve('real')
        restarted.step()
        self.assertEqual(sink.calls,[])
        stored=(Path(self.root)/'bot2/attempts.sqlite3').read_bytes()
        for secret in (BOT2_TOKEN,'8000002',approved['signal_id']):
            self.assertNotIn(secret.encode(),stored)

    def test_5m_preparation_has_the_5m_photo_and_caption_even_on_1m_chart(self):
        prefs=dict(DEFAULTS,photos_enabled=True,broker_url='https://broker-qx.pro/sign-up/?lid=fixture')
        channel,fake=self.channel(prefs)
        channel.settings(True)
        self.policy['duration_seconds']=300
        self.quote()
        self.approve()
        with patch.object(channel.telegram.card_cache,'get',return_value=b'fixture-photo') as render:
            channel.step()
            channel.step()
        self.assertEqual(render.call_args.args[0]['timeframe'],'5M')
        self.assertEqual(render.call_args.args[0]['chart_timeframe'],'1M')
        [(method,payload)]=fake.calls
        self.assertEqual((method,payload['chat_id']),('sendPhoto',8000002))
        self.assertIn('تنتهي الصلاحية خلال 5 دقائق',payload['caption'])
        self.assertIn('🕘 الانتهاء 12:06',payload['caption'])
        self.assertIn('APPROVED FOR PREPARATION · EXECUTION DISABLED',payload['caption'])
        self.assertEqual(payload['reply_markup']['inline_keyboard'][0][0]['url'],prefs['broker_url'])

    def test_samples_use_both_timeframes_and_current_shared_preferences(self):
        prefs=dict(DEFAULTS,photos_enabled=True)
        channel,fake=self.channel(prefs)
        with patch.object(channel.telegram.card_cache,'get',return_value=b'fixture-photo') as render:
            self.assertTrue(channel.test_message(60)['last_delivery']['photo'])
            self.now+=11
            prefs['timezone']='UTC'
            self.assertTrue(channel.test_message(300)['last_delivery']['photo'])
        self.assertEqual([c.args[0]['timeframe'] for c in render.call_args_list],['1M','5M'])
        self.assertEqual([c.args[0]['timezone'] for c in render.call_args_list],['Africa/Casablanca','UTC'])
        self.assertTrue(all(m=='sendPhoto' and 'TEST · SNIPER PRO AUTO TRADE' in b['caption'] for m,b in fake.calls))
        self.now+=11
        with patch.object(channel.telegram.card_cache,'get',side_effect=ValueError('telegram_pillow_missing')):
            response=channel.test_message(300)
        self.assertEqual(response['last_delivery']['state'],'telegram_api_accepted_text_fallback')
        self.assertEqual(fake.calls[-1][0],'sendMessage')

    def test_expiry_during_render_drops_the_preparation_instead_of_sending_it(self):
        channel,fake=self.channel(dict(DEFAULTS,photos_enabled=True))
        channel.settings(True)
        self.approve()
        def delayed(_model):
            self.now+=60
            return b'fixture-photo'
        with patch.object(channel.telegram.card_cache,'get',side_effect=delayed):
            channel.step()
        self.assertEqual(fake.calls,[])

    def test_bot2_off_and_workflow_off_suppress_notifications_and_no_backfill(self):
        channel,fake=self.channel()
        self.approve()
        channel.step()
        self.now+=1
        channel.settings(True)
        channel.step()
        self.touch.stop()
        self.assertTrue(channel.status()['enabled'])
        self.assertFalse(channel.status()['notifications_active'])
        channel.step()
        self.assertEqual(fake.calls,[])

    def test_account_bound_preparation_uses_bot2_without_claiming_execution(self):
        channel,fake=self.channel()
        channel.settings(True)
        self.enable()
        channel.step()
        self.assertEqual(fake.calls,[])
        job=self.approve()
        channel.step()
        channel.step()
        self.assertEqual([method for method,_ in fake.calls],['sendMessage'])
        text=fake.calls[0][1]['text']
        self.assertIn(job['plan']['signal_id'],text)
        self.assertIn('1 $',text)
        self.assertIn('APPROVED FOR PREPARATION · EXECUTION DISABLED',text)
        self.assertNotIn('ORDER_CONFIRMED',text)
        self.touch.stop()
        self.assertFalse(channel.status()['notifications_active'])

    def test_account_switch_between_reservation_and_dispatch_blocks_old_plan(self):
        channel,fake=self.channel()
        channel.settings(True)
        self.approve()
        reserve=channel._reserve
        def changed(notice):
            result=reserve(notice)
            self.binding.update(dict(self.context,account_mode='real'),self.stamp())
            return result
        with patch.object(channel,'_reserve',side_effect=changed):
            channel.step()
        self.assertEqual(fake.calls,[])

    def test_expiry_or_turning_off_during_reservation_stops_dispatch(self):
        for reason in ('off','expired'):
            with self.subTest(reason=reason):
                channel,fake=self.channel()
                channel.settings(True)
                self.approve()
                def changed(_):
                    if reason=='expired':self.now+=60
                    else:channel.settings(False)
                    return True
                with patch.object(channel,'_reserve',side_effect=changed):
                    channel.step()
                self.assertEqual(fake.calls,[])

    def test_delivery_unknown_is_not_retried_and_storage_failure_disables(self):
        channel,fake=self.channel()
        channel.settings(True)
        self.approve()
        fake.fail=TelegramError('telegram_delivery_unknown')
        channel.step()
        channel.step()
        self.assertEqual(len(fake.calls),1)
        self.assertEqual(channel.status()['last_delivery']['state'],'telegram_delivery_unknown')
        with patch.object(channel,'_reserve',side_effect=OSError('fixture')):
            channel.step()
        self.assertFalse(channel.status()['enabled'])
        self.assertEqual(channel.status()['last_delivery']['state'],'auto_trade_notification_storage_failed')

    def test_bot1_dispatch_continues_while_bot2_is_off(self):
        channel,second=self.channel()
        first_transport=telegram.FakeAPI()
        clock=[telegram.EPOCH-1]
        first=TelegramAlerts(lambda:telegram.view(),self.root/'first',api_factory=lambda _:first_transport,
                             clock=lambda:clock[0],background=False)
        self.addCleanup(first.close)
        first.presentation['photos_enabled']=False
        first.connect(telegram.FAKE_TOKEN)
        first_transport.updates=[{'message':{'chat':{'type':'private','id':8000001},
                                             'from':{'id':8000001,'is_bot':False},'date':int(clock[0]),
                                             'text':'/start '+first.code}}]
        first.pair()
        first.settings(True,False)
        channel.settings(True)
        channel.settings(False)
        clock[0]=telegram.EPOCH+2
        first.poll_once()
        channel.step()
        messages=[body for method,body in first_transport.calls if method=='sendMessage']
        self.assertEqual(len(messages),1)
        self.assertEqual(messages[0]['chat_id'],8000001)
        self.assertIn('AI Signals',messages[0]['text'])
        self.assertEqual(second.calls,[])


class SeparateBotHTTP(unittest.TestCase):
    setUp=telegram.TelegramHTTP.setUp
    tearDown=telegram.TelegramHTTP.tearDown
    post=paper.AutoHTTP.post

    def bot2(self,action,body=None,auth=True):
        return self.post('/api/auto-trade/telegram/'+action,{} if body is None else body,auth)

    def test_verify_pair_and_test_are_independent_from_an_active_bot1(self):
        code,_=self.post('/api/telegram/connect',{'token':telegram.FAKE_TOKEN})
        self.assertEqual(code,200)
        first=self.state.telegram
        first.set_presentation(dict(DEFAULTS,photos_enabled=False))
        first.chat_id=7654321
        first.enabled=True
        old_vault=first.vault.path.read_bytes()
        saved=(first.bot_id,first.chat_id,first.profile_id,first.api)
        second=SecondAPI()
        tg=self.state.auto_trade_channel.telegram
        tg.api_factory=lambda _:second
        self.assertEqual(self.bot2('verify',{'token':telegram.FAKE_TOKEN})[1]['error'],'telegram_separate_bot_required')
        self.assertEqual(second.calls,[])
        tg.api_factory=lambda _:telegram.FakeAPI()
        self.assertEqual(self.bot2('verify',{'token':BOT2_TOKEN})[1]['error'],'telegram_separate_bot_required')
        self.assertFalse(tg.vault.path.exists())
        tg.api_factory=lambda _:second
        self.assertEqual(self.bot2('test')[0],400)
        status,response=self.bot2('verify',{'token':BOT2_TOKEN})
        self.assertEqual(status,200)
        self.assertNotIn(BOT2_TOKEN,json.dumps(response))
        self.assertFalse(response['paired'])
        code=response['pair_command']
        message={'chat':{'type':'group','id':8000002},'from':{'id':8000002,'is_bot':False},
                 'text':code,'date':int(tg.clock())}
        second.updates=[{'message':message}]
        self.assertEqual(self.bot2('pair')[0],400)
        message['chat']['type']='private'
        self.assertTrue(self.bot2('pair')[1]['paired'])
        self.assertTrue(self.bot2('settings',{'enabled':True})[1]['enabled'])
        self.assertFalse(self.bot2('status')[1]['notifications_active'])
        self.assertFalse(self.bot2('settings',{'enabled':False})[1]['enabled'])
        self.assertEqual(self.bot2('test',{'period_seconds':120})[0],400)
        self.assertEqual(self.bot2('test',{'period_seconds':300})[0],200)
        self.assertIn('TEST · SNIPER PRO AUTO TRADE',second.calls[-1][1]['text'])
        self.assertEqual(second.calls[-1][1]['chat_id'],8000002)
        self.assertEqual(first.vault.path.read_bytes(),old_vault)
        self.assertNotEqual(tg.vault.path,first.vault.path)
        self.assertNotIn(BOT2_TOKEN.encode(),tg.vault.path.read_bytes())
        self.assertEqual((first.bot_id,first.chat_id,first.profile_id,first.api),saved)
        self.assertTrue(first.enabled)
        self.assertEqual([call for call,_ in self.api.calls],['getMe'])
        self.assertEqual(self.post('/api/telegram/connect',{'token':BOT2_TOKEN})[1]['error'],'telegram_separate_bot_required')
        self.assertTrue(first.enabled)

    def test_dormant_bot1_identity_is_reserved_and_no_execution_or_signal_routes_exist(self):
        first=self.state.telegram
        first.vault.save(telegram.FAKE_TOKEN,'SavedFirstBot',123456)
        self.assertIsNone(first.bot_id)
        self.assertEqual(self.bot2('verify',{'token':telegram.FAKE_TOKEN})[1]['error'],'telegram_separate_bot_required')
        self.assertEqual(self.bot2('status',auth=False)[0],403)
        for action in ('confirm-session','signal','execution','result'):
            self.assertEqual(self.bot2(action)[1]['error'],'auto_channel_command_rejected')
        self.assertEqual(self.post('/api/auto-paper/start',{})[0],404)
        self.assertFalse(self.bot2('status')[1]['execution_enabled'])
