"""Settings and LOCAL PAPER accounting only. No broker orders or real Telegram."""
import json,tempfile,unittest,os
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch
from localbot.auto_settings import DEFAULT_AUTO,validate_auto,migrate_settings,LEGACY_KEYS,amount_for,capital_view,preview
from localbot.paper_capital import PaperCapital
from localbot.auto_paper import AutoPaper

class SettingsTests(unittest.TestCase):
 def test_loss_percent_full_range_and_custom_decimals_have_no_hidden_twenty_or_seventy_floor(self):
  for percent in ('1','5','20','30','70','99.99','100','7.25'):
   c=validate_auto(dict(DEFAULT_AUTO,loss_stop_percent=percent));v=capital_view(100,100,0,c['loss_stop_percent']);self.assertEqual(Decimal(v['floor']),100-Decimal(percent))
  for value in ('0','100.01','NaN','Infinity',True,None,'1.001'):
   with self.assertRaises(ValueError):validate_auto(dict(DEFAULT_AUTO,loss_stop_percent=value))
 def test_default_recovery_off_and_only_one_optional_level(self):
  self.assertEqual(DEFAULT_AUTO['gale_levels'],0)
  for level in (0,1):self.assertEqual(validate_auto(dict(DEFAULT_AUTO,gale_levels=level))['gale_levels'],level)
  for level in (-1,2,3,True,'2'):
   with self.assertRaises(ValueError):validate_auto(dict(DEFAULT_AUTO,gale_levels=level))
 def test_amount_bounds_reject_not_silently_clamp(self):
  for changes in ({'stake':'.99'},{'stake':'1000.01'},{'stake':'NaN'},{'min_stake':'5','max_stake':'4'},{'min_stake':'2','stake':'1'}):
   with self.assertRaises(ValueError):validate_auto(dict(DEFAULT_AUTO,**changes))
  cfg=dict(DEFAULT_AUTO,amount_mode='capital_percent',capital_percent='2.55');self.assertEqual(amount_for(cfg,'100.25'),Decimal('2.55'))
  with self.assertRaises(ValueError):amount_for(cfg,'7.47')
 def test_custom_fixed_gale_and_original_base_multipliers(self):
  cfg=dict(DEFAULT_AUTO,gale_levels=1,gale1_multiplier='2.5');self.assertEqual(amount_for(cfg,90,1,base=4),10)
  cfg.update(gale_amount_mode='fixed',gale1_amount='7.25');self.assertEqual(amount_for(cfg,90,1,base=4),Decimal('7.25'))
  with self.assertRaises(ValueError):amount_for(dict(DEFAULT_AUTO),100,1,base=1)
 def test_payout_adjusted_recovery_rounds_up_to_cent_and_obeys_limits(self):
  cfg=dict(DEFAULT_AUTO,gale_levels=1,gale_amount_mode='payout_adjusted',recovery_target='1')
  self.assertEqual(amount_for(cfg,90,1,base=5,losses=5,payout_bps=8000),Decimal('7.50'))
  for payout in (None,6999,True):
   with self.assertRaises(ValueError):amount_for(cfg,90,1,base=5,losses=5,payout_bps=payout)
  with self.assertRaises(ValueError):amount_for(dict(cfg,max_stake='10'),90,1,base=5,losses=20,payout_bps=8000)
 def test_preview_total_exposure_and_unknown_payout_remain_explicit(self):
  cfg=dict(DEFAULT_AUTO,capital='100',stake='5',gale_levels=1);v=preview(cfg,8000);self.assertEqual(Decimal(v['maximum_cycle_exposure']),15);self.assertTrue(v['cycle_within_capital_and_stop']);self.assertFalse(v['execution_enabled'])
  v=preview(dict(cfg,gale_amount_mode='payout_adjusted'));self.assertIsNone(v['maximum_cycle_exposure']);self.assertEqual(v['stages'][1]['reason'],'payout_unknown_or_below_minimum')
 def test_legacy_migration_preserves_owner_values_but_never_enables_gale(self):
  legacy={k:DEFAULT_AUTO[k] for k in LEGACY_KEYS};legacy.update(loss_stop_percent=70,capital='7.47',stake='1');cfg,migrated=migrate_settings(legacy);self.assertTrue(migrated);self.assertEqual(cfg['capital'],'7.47');self.assertEqual(cfg['loss_stop_percent'],'70');self.assertEqual(cfg['gale_levels'],0)
  with self.assertRaises(ValueError):validate_auto(legacy)
 def test_migration_caps_a_saved_second_gale(self):
  cfg,migrated=migrate_settings(dict(DEFAULT_AUTO,gale_levels=2,stake='5'))
  self.assertTrue(migrated);self.assertEqual(cfg['gale_levels'],1);self.assertEqual(cfg['stake'],'5')
 def test_migration_keeps_history_and_exact_backup_then_persists_custom_config(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);legacy={k:DEFAULT_AUTO[k] for k in LEGACY_KEYS};blob=json.dumps({'version':1,'config':legacy,'session':None,'active':None,'trades':[{'historical':'preserved'}],'seen':['kept']}).encode();(root/'state.json').write_bytes(blob)
   engine=AutoPaper(lambda:{},lambda:{},None,root,background=False)
   try:engine.configure(dict(engine.config,loss_stop_percent='12.50'));self.assertEqual(next(root.glob('state.legacy-*.json')).read_bytes(),blob)
   finally:engine.close()
   other=AutoPaper(lambda:{},lambda:{},None,root,background=False)
   try:self.assertEqual(other.config['loss_stop_percent'],'12.50');self.assertEqual(other.trades,[{'historical':'preserved'}]);self.assertFalse(other.enabled);self.assertTrue(other.execution_ready);self.assertEqual(other.seen,['kept'])
   finally:other.close()

 def test_failed_settings_replace_rolls_back_memory_and_preserves_disk(self):
  with tempfile.TemporaryDirectory() as d:
   engine=AutoPaper(lambda:{},lambda:{},None,Path(d),background=False);engine.configure(DEFAULT_AUTO);old=engine.path.read_bytes()
   with patch('localbot.auto_paper.os.replace',side_effect=OSError('simulated write failure')):
    with self.assertRaises(ValueError):engine.configure(dict(engine.config,loss_stop_percent='5'))
   self.assertEqual(engine.path.read_bytes(),old);self.assertEqual(engine.config['loss_stop_percent'],'70');engine.close()

class LedgerTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'capital.json';self.config=dict(DEFAULT_AUTO,capital='10',loss_stop_percent='100');self.ledger=PaperCapital(self.path,self.config)
 def test_one_reservation_at_a_time_and_insufficient_balance(self):
  self.ledger.reserve('one','1',8000);self.assertEqual(Decimal(self.ledger.status()['equity']),9);self.ledger.reserve('one','1',8000)
  with self.assertRaises(ValueError):self.ledger.reserve('two','1',8000)
  self.assertEqual(self.ledger.status()['settlement_count'],0)
 def test_payout_missing_below_seventy_and_invalid_result_cannot_write(self):
  for payout in (None,6999,True):
   with self.assertRaises(ValueError):self.ledger.reserve('x','1',payout)
  self.ledger.reserve('x','1',8000);before=self.path.read_bytes()
  with self.assertRaises(ValueError):self.ledger.settle('x','UNKNOWN')
  self.assertEqual(self.path.read_bytes(),before)
 def test_locked_payout_cash_rounding_and_each_result(self):
  self.ledger.reserve('win','1',8050);row=self.ledger.settle('win','WIN');self.assertEqual(Decimal(row['net']),Decimal('.81'));self.ledger.reserve('draw','1',8000);self.ledger.settle('draw','DRAW');self.ledger.reserve('loss','1',8000);self.ledger.settle('loss','LOSS');self.assertEqual(Decimal(self.ledger.status()['balance']),Decimal('9.81'))
 def test_duplicate_settlement_is_idempotent_across_restart_and_conflict_rejected(self):
  self.ledger.reserve('one','1',8000);self.ledger.settle('one','LOSS');other=PaperCapital(self.path,self.config);result=other.settle('one','LOSS');self.assertTrue(result['duplicate']);self.assertEqual(Decimal(other.status()['balance']),9);self.assertEqual(other.status()['settlement_count'],1)
  with self.assertRaises(ValueError):other.settle('one','WIN')
  with self.assertRaises(ValueError):other.reserve('one','1',8000)
 def test_failure_before_atomic_replace_keeps_old_file_and_memory(self):
  self.ledger.reserve('one','1',8000);before=self.path.read_bytes()
  with patch('localbot.paper_capital.os.replace',side_effect=OSError('injected before commit')):
   with self.assertRaises(OSError):self.ledger.settle('one','LOSS')
  self.assertEqual(self.path.read_bytes(),before);self.assertEqual(Decimal(self.ledger.status()['balance']),10)
  other=PaperCapital(self.path,self.config);other.settle('one','LOSS');self.assertEqual(Decimal(other.status()['balance']),9)
 def test_crash_after_atomic_replace_recovers_one_settlement(self):
  self.ledger.reserve('one','1',8000);real_replace=os.replace
  def committed_then_crash(a,b):real_replace(a,b);raise RuntimeError('simulated process termination after commit')
  with patch('localbot.paper_capital.os.replace',side_effect=committed_then_crash):
   with self.assertRaises(RuntimeError):self.ledger.settle('one','LOSS')
  other=PaperCapital(self.path,self.config);self.assertTrue(other.settle('one','LOSS')['duplicate']);self.assertEqual(Decimal(other.status()['balance']),9);self.assertEqual(other.status()['settlement_count'],1)
 def test_drawdown_includes_active_exposure_and_reference_never_tracks_peak(self):
  cfg=dict(self.config,loss_stop_percent='20');ledger=PaperCapital(Path(self.temp.name)/'exposure.json',cfg);v=ledger.reserve('one','2',8000);self.assertTrue(v['stop_loss_triggered']);self.assertEqual(Decimal(v['drawdown_percent']),20);ledger.settle('one','WIN');self.assertTrue(ledger.status()['manual_reactivation_required']);self.assertEqual(ledger.status()['reference_capital'],'10');ledger.reactivate();self.assertFalse(ledger.status()['stop_loss_triggered'])
 def test_one_and_hundred_percent_boundaries_and_no_new_reference_on_restart(self):
  cfg=dict(self.config,capital='100',loss_stop_percent='1');ledger=PaperCapital(Path(self.temp.name)/'one.json',cfg);self.assertTrue(ledger.reserve('one','1',8000)['stop_loss_triggered']);ledger.settle('one','LOSS')
  with self.assertRaises(ValueError):ledger.reactivate()
  other=PaperCapital(ledger.path,dict(cfg,capital='1000'));self.assertEqual(other.status()['reference_capital'],'100')
  self.ledger.reserve('all','10',8000);self.ledger.settle('all','LOSS');self.assertEqual(Decimal(self.ledger.status()['balance']),0);self.assertTrue(self.ledger.status()['stop_loss_triggered'])
 def test_projected_crossing_rejected_without_extra_loss_percentage(self):
  cfg=dict(self.config,capital='100',loss_stop_percent='5');ledger=PaperCapital(Path(self.temp.name)/'floor.json',cfg)
  with self.assertRaises(ValueError):ledger.reserve('too-much','5.01',8000)
  self.assertEqual(ledger.status()['settlement_count'],0);self.assertIsNone(ledger.status()['active']);self.assertFalse(ledger.status()['stop_loss_triggered'])
 def test_foreign_real_namespace_and_tampered_capital_fail_closed(self):
  saved=json.loads(self.path.read_text());saved['account_type']='REAL';self.path.write_text(json.dumps(saved))
  with self.assertRaises(ValueError):PaperCapital(self.path,self.config)
  saved['account_type']='LOCAL_PAPER';saved['balance']='999';self.path.write_text(json.dumps(saved))
  with self.assertRaises(ValueError):PaperCapital(self.path,self.config)

 def test_concurrent_duplicate_delivery_debits_once(self):
  from concurrent.futures import ThreadPoolExecutor
  self.ledger.reserve('one','1',8000)
  with ThreadPoolExecutor(max_workers=8) as executor:results=list(executor.map(lambda _:self.ledger.settle('one','LOSS'),range(20)))
  self.assertEqual(sum(not row['duplicate'] for row in results),1);self.assertEqual(self.ledger.status()['settlement_count'],1);self.assertEqual(Decimal(self.ledger.status()['balance']),9)
