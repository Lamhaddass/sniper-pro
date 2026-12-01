import json,tempfile,unittest,re
from pathlib import Path
from localbot.ui_preferences import UIPreferences,LANGUAGES
from localbot.server import ASSETS
import test_telegram as fixture

class PreferencesTests(unittest.TestCase):
 def test_all_languages_and_themes_restore_and_invalid_values_do_not_overwrite(self):
  with tempfile.TemporaryDirectory() as root:
   p=UIPreferences(root)
   for language in LANGUAGES:
    for theme in ('dark','light'):
     value={'language':language,'theme':theme};self.assertEqual(p.set(value),value);self.assertEqual(UIPreferences(root).get(),value)
   before=p.path.read_bytes()
   for value in ({'language':'xx','theme':'dark'},{'language':'en','theme':'script'},{'language':'ar','theme':'dark','token':'x'},[],None):
    with self.assertRaises(ValueError):p.set(value)
   self.assertEqual(p.path.read_bytes(),before)
 def test_every_catalog_has_identical_keys_and_no_arabic_in_non_arabic_translations(self):
  data=json.loads((ASSETS/'locales.json').read_text(encoding='utf-8'));self.assertEqual(set(data),set(LANGUAGES))
  for language,messages in data.items():
   self.assertEqual(set(messages),set(data['ar']));self.assertTrue(all(isinstance(v,str) and v.strip() for v in messages.values()))
   if language!='ar':self.assertFalse(re.search('[\u0600-\u06ff]',' '.join(messages.values())))
  html=(ASSETS/'index.html').read_text(encoding='utf-8');keys=re.findall(r'data-i18n(?:-aria)?="([^"]+)"',html);self.assertFalse(set(keys)-set(data['ar']))
  for text in ('ديالك','ماشي','كين','بغيت','كتحتاج','غادي'):self.assertNotIn(text,' '.join(data['ar'].values()))

class PreferencesHTTP(unittest.TestCase):
 setUp=fixture.TelegramHTTP.setUp
 tearDown=fixture.TelegramHTTP.tearDown
 def test_preferences_write_requires_local_session_and_assets_are_exact_allowlist(self):
  import http.client
  def request(method,path,data=None,auth=True):
   conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=5);headers={'Origin':f'http://127.0.0.1:{self.port}','Content-Type':'application/json'}
   if auth:headers['X-Local-Token']=self.state.token
   conn.request(method,path,json.dumps(data) if data is not None else None,headers);r=conn.getresponse();body=r.read();code=r.status;conn.close();return code,body
  self.assertEqual(request('POST','/api/ui/preferences',{'language':'fr','theme':'light'},False)[0],403)
  self.assertEqual(request('POST','/api/ui/preferences',{'language':'fr','theme':'light'})[0],200)
  self.assertEqual(json.loads(request('GET','/api/ui/preferences')[1]),{'language':'fr','theme':'light'})
  for path in ('/assets/locales.json','/assets/sniper-logo.png'):self.assertEqual(request('GET',path)[0],200)
  self.assertEqual(request('GET','/assets/../telegram_vault.py')[0],404)
 def test_arm_batch_requires_pair_and_session(self):
  self.assertEqual(self.request('arm-batch',{'limit':10,'payout':'.8','pause_after':True},False)[0],403)
  self.assertEqual(self.request('arm-batch',{'limit':10,'payout':'.8','pause_after':True})[0],400)
 request=fixture.TelegramHTTP.request
