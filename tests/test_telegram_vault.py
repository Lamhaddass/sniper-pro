"""Real Windows DPAPI with fake tokens; no Telegram network or real credentials."""
from pathlib import Path
import json,os,tempfile,unittest
from subprocess import CompletedProcess
from unittest.mock import patch
from localbot.telegram_vault import SecretServiceStore,TelegramVault,VaultError,WindowsProtector
from localbot.telegram_alerts import TelegramAlerts,TelegramError
from localbot.alert_policy import DEFAULT_POLICY
import test_telegram as fixture
import test_alert_policy as policies

class SecretServiceTests(unittest.TestCase):
 def test_linux_vault_keeps_profiles_in_the_system_vault_and_passes_secret_only_on_stdin(self):
  with tempfile.TemporaryDirectory() as temporary:
   root=Path(temporary)
   secrets={}
   def command(args,**options):
    scope=args[-1]
    self.assertNotIn(fixture.FAKE_TOKEN,' '.join(args))
    if args[1]=='store':
     secrets[scope]=options['input']
     return CompletedProcess(args,0,b'',b'')
    return CompletedProcess(args,0,secrets[scope],b'') if scope in secrets else CompletedProcess(args,1,b'',b'')
   with patch('localbot.telegram_vault.sys.platform','linux'), patch('localbot.telegram_vault.subprocess.run',side_effect=command):
    vault=TelegramVault(root)
    first=vault.save(fixture.FAKE_TOKEN,'demo_bot',123)
    vault.pair(first['id'],999)
    restored=TelegramVault(root)
    self.assertEqual(restored.get()['chat_id'],999)
    self.assertEqual(restored.public()['storage'],'linux_secret_service')
    self.assertNotIn(fixture.FAKE_TOKEN,json.dumps(restored.public()))
    self.assertEqual(list(root.iterdir()),[])

 def test_keyring_failure_is_not_an_empty_profile_store(self):
  with tempfile.TemporaryDirectory() as temporary:
   root=Path(temporary)
   with (patch('localbot.telegram_vault.sys.platform','linux'),
         patch('localbot.telegram_vault.subprocess.run',return_value=CompletedProcess([],1,b'',b'locked'))):
    vault=TelegramVault(root)
    self.assertEqual(vault.public()['error'],'telegram_vault_unavailable')
    with self.assertRaises(VaultError):vault.save(fixture.FAKE_TOKEN,'demo_bot',123)
    self.assertEqual(list(root.iterdir()),[])

@unittest.skipUnless(os.name=='nt','DPAPI requires Windows; no plaintext fallback')
class VaultTests(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.vault=TelegramVault(self.root/'private')
 def test_encrypted_roundtrip_public_metadata_and_pairing_survive_restart(self):
  profile=self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234,'My demo');self.vault.pair(profile['id'],7654321);raw=self.vault.path.read_bytes()
  self.assertNotIn(fixture.FAKE_TOKEN.encode(),raw);self.assertNotIn(b'7654321',raw)
  other=TelegramVault(self.root/'private');p=other.get();self.assertEqual(p['token'],fixture.FAKE_TOKEN);self.assertEqual(p['chat_id'],7654321)
  public=json.dumps(other.public());self.assertNotIn(fixture.FAKE_TOKEN,public);self.assertNotIn('7654321',public)
 def test_duplicate_key_updates_one_profile_and_preserves_private_pair(self):
  a=self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234);self.vault.pair(a['id'],7654321);b=self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234,'Renamed')
  self.assertEqual(a['id'],b['id']);self.assertEqual(len(self.vault.public()['profiles']),1);self.assertEqual(b['chat_id'],7654321)
 def test_select_delete_and_restart_cannot_recover_deleted_profile(self):
  a=self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234);other_token=fixture.FAKE_TOKEN+'x';b=self.vault.save(other_token,'another_bot',4321)
  self.vault.delete(b['id']);other=TelegramVault(self.root/'private');self.assertIsNone(other.get());self.assertIsNone(other.get(b['id']));self.assertIsNotNone(other.get(a['id']))
  self.assertEqual(list((self.root/'private').iterdir()),[self.vault.path])
 def test_corruption_fails_closed_without_overwriting_evidence(self):
  self.vault.path.parent.mkdir(parents=True);self.vault.path.write_bytes(b'CORRUPT');other=TelegramVault(self.vault.path.parent)
  self.assertEqual(other.public()['error'],'telegram_vault_unavailable')
  with self.assertRaises(VaultError):other.save(fixture.FAKE_TOKEN,'fixture_bot',1234)
  self.assertEqual(self.vault.path.read_bytes(),b'CORRUPT')
 def test_invalid_label_or_identity_and_protection_failure_never_write_plaintext(self):
  for label in [True,fixture.FAKE_TOKEN,'bad\nlabel','x'*51]:
   with self.assertRaises(VaultError):self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234,label)
  with patch.object(self.vault.protector,'seal',side_effect=VaultError('telegram_vault_unavailable')):
   with self.assertRaises(VaultError):self.vault.save(fixture.FAKE_TOKEN,'fixture_bot',1234)
  self.assertFalse(self.vault.path.exists())
 def test_saved_selected_token_and_private_chat_restore_without_key_entry_or_network(self):
  api=fixture.FakeAPI();clock=lambda:fixture.EPOCH
  alerts=TelegramAlerts(lambda:{},self.root,api_factory=lambda _:api,clock=clock,background=False,vault=self.vault);self.addCleanup(alerts.close)
  alerts.connect(fixture.FAKE_TOKEN,'Saved demo');api.updates=[{'message':{'chat':{'type':'private','id':7654321},'from':{'id':7654321,'is_bot':False},'date':int(clock()),'text':'/start '+alerts.code}}];alerts.pair();calls=len(api.calls);alerts.close()
  restored=TelegramAlerts(lambda:{},self.root,api_factory=lambda _:api,clock=clock,background=False,vault=TelegramVault(self.root/'private'));self.addCleanup(restored.close)
  s=restored.status();self.assertTrue(s['configured']);self.assertTrue(s['paired']);self.assertFalse(s['enabled']);self.assertEqual(len(api.calls),calls)
  restored.select_profile(s['profile_id']);self.assertTrue(restored.status()['paired']);self.assertEqual(len(api.calls),calls+1)
  restored.delete_profile(s['profile_id']);self.assertFalse(restored.status()['configured']);self.assertFalse(restored.status()['paired'])

class RevisionTests(unittest.TestCase):
 setUp=fixture.TelegramTests.setUp
 pair=fixture.TelegramTests.pair
 sends=fixture.TelegramTests.sends
 def test_waiting_for_the_final_candle_does_not_freeze_a_provisional_abstention(self):
  self.value=policies.source();self.value['snapshot']['data']['sha256']='a'*64
  self.pair();self.alerts.confirm_policy(DEFAULT_POLICY)
  self.clock=fixture.EPOCH+2
  def waiting(snapshot, _view, _now):
   return {**snapshot,'decision':{'vote':'ABSTAIN','evidence':{'timeframe_confirmation':{
       'state':'blocked','cause':'waiting','candidate':'UP'}}}}
  self.alerts.timeframe_confirmation=waiting
  self.alerts.poll_once()
  self.assertEqual(self.alerts.diagnostic['state'],'alert_waiting_complete_bar')
  self.assertFalse(self.alerts._decision_cache)
  self.alerts.timeframe_confirmation=None
  self.value['snapshot']['data']['sha256']='b'*64
  self.clock+=1;self.alerts.poll_once()
  self.assertEqual(len(self.sends()),1)

 def test_abstention_cannot_flip_to_signal_on_a_revised_version_of_the_same_bar(self):
  self.value=policies.source();self.value['snapshot']['data']['sha256']='a'*64;self.value['snapshot']['agents'][0]['evidence'].update(macd_histogram=-1,rsi=50)
  self.pair();self.alerts.confirm_policy(DEFAULT_POLICY);self.clock=fixture.EPOCH+2;self.alerts.poll_once();self.assertFalse(self.sends())
  self.value['snapshot']['agents'][0]['evidence']['macd_histogram']=1;self.value['snapshot']['data']['sha256']='b'*64;self.clock+=2;self.alerts.poll_once()
  self.assertFalse(self.sends());self.assertEqual(self.alerts.diagnostic['state'],'alert_source_revised')
  self.value=policies.source(fixture.STAMP+fixture.timedelta(minutes=1));self.clock=fixture.EPOCH+62;self.alerts.poll_once();self.assertEqual(len(self.sends()),1)
 def test_same_direction_revised_ohlc_is_blocked_and_same_version_repeat_is_deduplicated(self):
  self.value=policies.source();self.value['snapshot']['data']['sha256']='a'*64;self.pair();self.alerts.confirm_policy(DEFAULT_POLICY);self.clock=fixture.EPOCH+2;self.alerts.poll_once();self.assertEqual(len(self.sends()),1)
  self.value['snapshot']['data']['sha256']='b'*64;self.alerts.poll_once();self.assertEqual(self.alerts.diagnostic['state'],'alert_source_revised');self.assertEqual(len(self.sends()),1)

class ProfileHTTP(unittest.TestCase):
 setUp=fixture.TelegramHTTP.setUp
 tearDown=fixture.TelegramHTTP.tearDown
 request=fixture.TelegramHTTP.request
 def test_profile_selection_deletion_require_local_session_and_never_return_key(self):
  code,s=self.request('connect',{'token':fixture.FAKE_TOKEN,'label':'Test demo'});self.assertEqual(code,200);profile=s['profile_id'];self.assertIsNotNone(profile)
  self.assertNotIn(fixture.FAKE_TOKEN,json.dumps(s));self.assertEqual(self.request('delete-profile',{'id':profile},False)[0],403)
  self.assertEqual(self.request('select-profile',{'id':profile})[0],200)
  code,s=self.request('delete-profile',{'id':profile});self.assertEqual(code,200);self.assertFalse(s['configured']);self.assertEqual(s['saved_profiles']['profiles'],[])
  self.assertEqual(self.request('select-profile',{'id':profile})[0],400)
