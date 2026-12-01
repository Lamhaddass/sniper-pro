"""Synthetic fixtures only; no Telegram, broker, credentials or performance claims."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
import http.client,json,tempfile,unittest,importlib.util
from localbot.signal_presentation import DEFAULTS,validate_presentation,card_model,caption,broker_markup,display_zone,pillow_image_status,render_card,CardCache
from localbot.telegram_alerts import TelegramAPI,TelegramError
import test_telegram as fixtures
FAKE_TOKEN,STAMP,EPOCH=fixtures.FAKE_TOKEN,fixtures.STAMP,fixtures.EPOCH

LINK='https://broker-qx.pro/sign-up/?lid=2408640'
PREFS=dict(DEFAULTS,broker_url=LINK)
HAS_PIL=pillow_image_status()=='available' and importlib.util.find_spec('PIL') is not None

def sample(period=60,vote='UP',stamp=STAMP,bars=1):
    return {'asset':'EUR/USD (OTC)','available_at':stamp.isoformat(),'assumptions':{'step_seconds':period,'expiry_bars':bars},'decision':{'vote':vote},'signal_id':'a'*64,
            'agents':[{'agent':'technical','evidence':{'ema_fast':1.2,'ema_slow':1.1,'rsi':62.4,'macd_histogram':.0002,'atr':.0012}}]}

class PresentationTests(unittest.TestCase):
    def test_caption_uses_explicit_entry_expiry_and_hhmm_without_seconds(self):
        import re
        model=card_model(sample(),PREFS,STAMP,False);text=caption(model,PREFS)
        self.assertIn('الدخول 14:00',text);self.assertIn('الانتهاء 14:01',text);self.assertIsNone(re.search(r'\b\d{2}:\d{2}:\d{2}\b',text))
        self.assertEqual(datetime.fromisoformat(model['entry_reference_at_utc']).second,0)
    def test_caption_matches_the_compact_requested_spacing(self):
        model=card_model(sample(),PREFS,STAMP,False)
        self.assertEqual(caption(model,PREFS),'''🤖 SNIPER PRO · Quotex AI Signals
⚠️ تنتهي الصلاحية خلال دقيقة واحدة
💰 EUR/USD (OTC) ➖ الدخول 14:00 BUY 🟩

🕘 الانتهاء 14:01
♻️ 1.ª GALE ×2 ⟶ الانتهاء 14:02''')
    def test_exact_affiliate_preserved_and_no_markup_when_blank(self):
        self.assertEqual(validate_presentation(PREFS)['broker_url'],LINK)
        self.assertEqual(broker_markup(PREFS)['inline_keyboard'][0][0]['url'],LINK)
        self.assertIsNone(broker_markup(DEFAULTS))
    def test_invalid_links_settings_and_secrets_rejected(self):
        for link in ['http://broker-qx.pro/', 'https://broker-qx.pro.evil.invalid/', 'https://user:password@broker-qx.pro/', 'https://broker-qx.pro:444/', 'https://broker-qx.pro/#fragment', 'https://broker-qx.pro/\n', 'javascript:alert(1)', [],None]:
            with self.subTest(link=link),self.assertRaises(ValueError):validate_presentation(dict(PREFS,broker_url=link))
        for prefs in [dict(PREFS,token=FAKE_TOKEN),dict(PREFS,photos_enabled='yes'),dict(PREFS,timezone='Europe/Paris')]:
            with self.assertRaises(ValueError):validate_presentation(prefs)
    def test_morocco_iana_2026e_rules_are_dynamic(self):
        zone=display_zone('Africa/Casablanca')
        # Bundled IANA 2026e: DST ends permanently on 20 September 2026.
        for stamp,hours in [(datetime(2026,7,1,tzinfo=timezone.utc),1),(STAMP,0),(datetime(2026,3,1,tzinfo=timezone.utc),0)]:
            self.assertEqual(stamp.astimezone(zone).utcoffset(),timedelta(hours=hours))
    def test_duration_uses_expiry_bars_and_actual_timeframe(self):
        for period,bars,label in [(60,1,'1M'),(300,1,'5M'),(60,5,'5M'),(3600,1,'1H')]:
            model=card_model(sample(period,bars=bars),PREFS,STAMP+timedelta(seconds=2))
            self.assertEqual(model['timeframe'],label)
            self.assertEqual(datetime.fromisoformat(model['expiry_reference_at_utc'])-datetime.fromisoformat(model['entry_reference_at_utc']),timedelta(seconds=period*bars))
            self.assertEqual(model['reference_age_seconds'],2)
            self.assertEqual(model['entry_reference_at_utc'],STAMP.isoformat())
    def test_midnight_rollover_and_conditional_gales(self):
        model=card_model(sample(300,stamp=STAMP.replace(hour=23,minute=59)),PREFS,STAMP.replace(hour=23,minute=59,second=3))
        text=caption(model,PREFS)
        self.assertEqual(model['expiry_date'],'2026-10-29');self.assertIn('2026-10-29',text)
        self.assertIn('23:59',text);self.assertIn('1.ª GALE ×2',text);self.assertNotIn('2.ª GALE ×3',text);self.assertNotIn('الدخول المرجعي',text)
        self.assertNotIn('probability',text);self.assertLessEqual(len(text.encode('utf-16-le'))//2,1024)
    def test_all_directions_actual_asset_and_missing_indicators(self):
        for vote,side in [('UP','BUY'),('DOWN','SELL'),('ABSTAIN','WAIT')]:
            s=sample(vote=vote);s['asset']='CAD/CHF (OTC)';s['agents']=[]
            model=card_model(s,PREFS,STAMP,test=True);text=caption(model,PREFS)
            self.assertIn('CAD/CHF (OTC)',text);self.assertIn(side,text);self.assertIn('TEST',text);self.assertNotIn('EMA',text);self.assertNotIn('ATR',text)
            if vote=='ABSTAIN':self.assertEqual(model['entry_reference'],'--:--');self.assertIn('لا يوجد دخول',text)
        s=sample();s['asset']='<script>'
        with self.assertRaises(ValueError):card_model(s,PREFS,STAMP)
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_png_is_deterministic_distinct_and_bounded(self):
        from PIL import Image
        first=render_card(card_model(sample(),PREFS,STAMP,True));second=render_card(card_model(sample(300),PREFS,STAMP,True))
        self.assertTrue(first.startswith(b'\x89PNG\r\n\x1a\n'));self.assertNotEqual(first,second);self.assertLess(len(first),2_000_000)
        self.assertEqual(Image.open(BytesIO(first)).size,(1200,675));self.assertEqual(first,render_card(card_model(sample(),PREFS,STAMP,True)))
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_photo_does_not_depend_on_times_or_indicators(self):
        first=sample();other=sample(stamp=STAMP+timedelta(hours=2));other['agents'][0]['evidence']['rsi']=33
        self.assertEqual(render_card(card_model(first,PREFS,STAMP,True)),render_card(card_model(other,PREFS,STAMP+timedelta(hours=2),True)))
        with tempfile.TemporaryDirectory() as temp:
            cache=CardCache(temp)
            self.assertEqual(cache.get(card_model(first,PREFS,STAMP,True)),cache.get(card_model(other,PREFS,STAMP+timedelta(hours=2),True)))
            self.assertEqual(len(list(Path(temp).glob('*.png'))),1)
    def test_cache_retention_does_not_delete_other_files(self):
        with tempfile.TemporaryDirectory() as temp:
            cache=CardCache(temp);root=Path(temp);(root/'keep.png').write_bytes(b'keep')
            for n in range(35):(root/(format(n,'064x')+'.png')).write_bytes(b'old')
            model=card_model(sample(),PREFS,STAMP,True)
            with patch('localbot.signal_presentation.render_card',return_value=b'new') as render:
                self.assertEqual(cache.get(model),b'new');self.assertEqual(cache.get(model),b'new');self.assertEqual(render.call_count,1)
            self.assertEqual(len(list(root.glob('*.png'))),33);self.assertEqual((root/'keep.png').read_bytes(),b'keep')
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_png_cache_distinguishes_real_and_demo_labels_for_same_signal(self):
        with tempfile.TemporaryDirectory() as temp:
            cache=CardCache(temp);signal=sample()
            signal['data']={'workspace_binding':{'account_mode':'real'}}
            real=card_model(signal,PREFS,STAMP)
            signal['data']['workspace_binding']['account_mode']='demo'
            demo=card_model(signal,PREFS,STAMP)
            self.assertNotEqual(cache.get(real),cache.get(demo))
            self.assertEqual(len(list(Path(temp).glob('*.png'))),2)
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_send_photo_multipart_preserves_exact_url_and_fixed_target(self):
        api=TelegramAPI(FAKE_TOKEN);photo=render_card(card_model(sample(),PREFS,STAMP,True))
        with patch.object(api._opener,'open',return_value=BytesIO(b'{"ok":true,"result":{"message_id":1}}')) as opened:
            api.call('sendPhoto',{'chat_id':7,'photo':photo,'caption':'TEST synthetic','reply_markup':broker_markup(PREFS)})
            request=opened.call_args.args[0]
            self.assertEqual(request.full_url,'https://api.telegram.org/bot'+FAKE_TOKEN+'/sendPhoto');self.assertIn('multipart/form-data',request.headers['Content-type'])
            self.assertIn(photo,request.data);self.assertIn(LINK.encode(),request.data);self.assertNotIn(FAKE_TOKEN.encode(),request.data)
        for photo in [b'not a PNG','https://evil.invalid/photo.png',b'\x89PNG\r\n\x1a\n'+b'a'*2_000_000]:
            with self.assertRaisesRegex(TelegramError,'invalid_photo'):api.call('sendPhoto',{'photo':photo})

class PhotoIntegrationTests(unittest.TestCase):
    setUp=fixtures.TelegramTests.setUp
    pair=fixtures.TelegramTests.pair
    activate=fixtures.TelegramTests.activate
    sends=fixtures.TelegramTests.sends
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_photo_contains_same_signal_values_and_button_and_deduplicates(self):
        self.alerts.set_presentation(PREFS);self.activate();self.alerts.poll_once();self.alerts.poll_once()
        sends=[b for m,b in self.api.calls if m=='sendPhoto'];self.assertEqual(len(sends),1)
        self.assertIn('تنتهي الصلاحية خلال دقيقة واحدة',sends[0]['caption']);self.assertIn('14:00',sends[0]['caption']);self.assertEqual(sends[0]['reply_markup'],broker_markup(PREFS))
        self.assertTrue(sends[0]['photo'].startswith(b'\x89PNG'));self.assertNotIn('DO_NOT_SEND',sends[0]['caption'])
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_preview_and_test_do_not_enable_or_mark_a_bar(self):
        self.assertTrue(self.alerts.preview_card(300).startswith(b'\x89PNG'));self.assertFalse(self.api.calls)
        self.pair();self.alerts.set_presentation(PREFS);self.alerts.test_message(300)
        body=[b for m,b in self.api.calls if m=='sendPhoto'][0]
        self.assertIn('تنتهي الصلاحية خلال 5 دقائق',body['caption']);self.assertIn('TEST',body['caption']);self.assertFalse(self.alerts.sent);self.assertFalse(self.alerts.enabled)
        for value in [True,1,3600,'300']:
            with self.assertRaises(TelegramError):self.alerts.preview_card(value)
    def test_preferences_persist_without_credentials_or_enabling(self):
        self.pair();self.alerts.set_presentation(PREFS)
        text=(Path(self.temp.name)/'presentation.json').read_text(encoding='utf-8')
        self.assertEqual(json.loads(text),PREFS);self.assertNotIn(FAKE_TOKEN,text);self.assertNotIn('7654321',text)
        from localbot.telegram_alerts import TelegramAlerts
        other=TelegramAlerts(lambda:{},self.temp.name,background=False);self.addCleanup(other.close)
        self.assertEqual(other.presentation,PREFS);self.assertIsNone(other.api);self.assertFalse(other.enabled)
    def test_missing_pillow_falls_back_but_still_checks_age(self):
        self.alerts.set_presentation(PREFS);self.activate()
        with patch.object(self.alerts.card_cache,'get',side_effect=ValueError('telegram_pillow_missing')):self.alerts.poll_once()
        self.assertEqual(len(self.sends()),1);self.assertEqual(self.alerts.last,'telegram_api_accepted_text_fallback')
    def test_vulnerable_pillow_is_not_used_to_render_and_alert_falls_back(self):
        self.alerts.set_presentation(PREFS);self.activate()
        self.alerts.card_cache=CardCache(Path(self.temp.name)/'cards')
        with patch('importlib.metadata.version',return_value='12.3.0'):
            with self.assertRaisesRegex(ValueError,'telegram_pillow_upgrade_required'):
                render_card(card_model(sample(),PREFS,STAMP,True))
            self.alerts.poll_once()
        self.assertEqual(len(self.sends()),1)
        self.assertEqual(self.alerts.last,'telegram_api_accepted_text_fallback')
    def test_slow_render_cannot_send_expired_reading(self):
        self.alerts.set_presentation(PREFS);self.activate()
        def slow(_):self.clock+=61;return b'\x89PNG\r\n\x1a\n'
        with patch.object(self.alerts.card_cache,'get',side_effect=slow):self.alerts.poll_once()
        self.assertFalse(any(m.startswith('send') for m,_ in self.api.calls));self.assertEqual(self.alerts.last,'telegram_signal_expired')
        self.assertEqual(len(self.alerts.sent),1)
    def test_renew_pair_only_for_verified_unpaired_bot(self):
        with self.assertRaises(TelegramError):self.alerts.renew_pair()
        self.alerts.connect(FAKE_TOKEN);old=self.alerts.code;self.clock+=301;self.alerts.renew_pair();self.assertNotEqual(self.alerts.code,old)
        self.pair()
        with self.assertRaises(TelegramError):self.alerts.renew_pair()

class PhotoHTTPTests(unittest.TestCase):
    setUp=fixtures.TelegramHTTP.setUp
    tearDown=fixtures.TelegramHTTP.tearDown
    request=fixtures.TelegramHTTP.request
    @unittest.skipUnless(HAS_PIL,'Optional photo tests require requirements-images.txt')
    def test_preview_is_protected_local_png_without_pair_or_send(self):
        self.assertEqual(self.request('card-preview',{'period_seconds':60},False)[0],403)
        self.assertEqual(self.request('presentation',PREFS,False)[0],403)
        self.assertEqual(self.request('renew-pair',{},False)[0],403)
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5);origin=f'http://127.0.0.1:{self.port}'
        try:
            conn.request('POST','/api/telegram/card-preview',json.dumps({'period_seconds':300}),{'Origin':origin,'X-Local-Token':self.state.token,'Content-Type':'application/json'})
            response=conn.getresponse();self.assertEqual(response.status,200);self.assertEqual(response.getheader('Content-Type'),'image/png');self.assertTrue(response.read().startswith(b'\x89PNG'));self.assertIn("img-src 'self' blob:",response.getheader('Content-Security-Policy'))
        finally:conn.close()
        self.assertFalse(self.api.calls)

if __name__=='__main__':unittest.main()
