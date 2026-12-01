"""Integrated engine/crash probes: synthetic observations only; no broker or real Telegram."""
import unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from threading import Event,Thread
import time
from localbot.auto_paper import AutoPaper
from localbot.auto_settings import DEFAULT_AUTO
from localbot.paper_source import LocalSyntheticSource
import test_auto_paper as base
import test_telegram as tg

class EngineTests(unittest.TestCase):
 setUp=base.AutoTests.setUp
 queue=base.AutoTests.queue
 tick=base.AutoTests.tick
 def restart(self):
  self.engine.close();self.engine=AutoPaper(lambda:self.v,lambda:self.policy,self.guard,self.root,self.events.append,lambda:self.now,False);self.addCleanup(self.engine.close)
 def test_reserve_commit_before_engine_checkpoint_recovers_same_observed_entry(self):
  self.queue();original=self.engine.ledger.reserve
  def crash(*args,**kwargs):original(*args,**kwargs);raise RuntimeError('crash after reserve commit')
  with patch.object(self.engine.ledger,'reserve',side_effect=crash):
   with self.assertRaises(RuntimeError):self.tick(61,10)
  self.restart();self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.session['state'],'SETTLING');self.assertEqual(self.engine.session['entries'],1);self.assertEqual(Decimal(self.engine.active['entry_price']),10);self.assertEqual(self.engine.active['entry_observed_at'],datetime.fromtimestamp(tg.EPOCH+61,timezone.utc).isoformat())
  self.tick(121,9);self.engine.step();self.assertEqual(Decimal(self.engine.session['balance']),9);self.assertEqual(len(self.engine.trades),1);self.assertEqual(len({t['id'] for t in self.engine.trades}),1)
 def test_phase_one_duplicate_loss_cut_is_fixed_by_authoritative_ledger(self):
  self.queue();self.tick(61,10);original=self.engine.ledger.settle
  def crash(*args,**kwargs):original(*args,**kwargs);raise RuntimeError('crash after settlement commit')
  with patch.object(self.engine.ledger,'settle',side_effect=crash):
   with self.assertRaises(RuntimeError):self.tick(121,9)
  self.restart();self.assertFalse(self.engine.enabled);self.assertIsNone(self.engine.active)
  for _ in range(4):self.engine.step()
  self.assertEqual(Decimal(self.engine.session['balance']),9);self.assertEqual(len(self.engine.trades),1);self.assertEqual(self.engine.session['entries'],1)
  self.assertEqual([e['kind'] for e in self.events],['OPENED','RESULT'])
 def test_engine_checkpoint_failure_after_settlement_cannot_debit_twice(self):
  self.queue();self.tick(61,10)
  with patch.object(self.engine,'save',side_effect=OSError('engine checkpoint unavailable')):
   with self.assertRaises(OSError):self.tick(121,9)
  self.restart();self.engine.step();self.assertEqual(Decimal(self.engine.session['balance']),9);self.assertEqual(self.engine.ledger.status()['settlement_count'],1)
 def test_process_owner_lock_rejects_second_engine_on_same_state(self):
  second=AutoPaper(lambda:self.v,lambda:self.policy,self.guard,self.root,background=False);self.addCleanup(second.close);self.assertFalse(second.execution_ready);self.assertTrue(second.storage_error)
  with self.assertRaises(ValueError):second.start(DEFAULT_AUTO)
 def test_concurrent_steps_keep_one_entry_and_one_settlement(self):
  self.queue(gale_levels=0);self.now=tg.EPOCH+61;self.v['live']={'last_tick':self.now,'close':10}
  with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:self.engine.step(),range(16)))
  self.assertEqual(self.engine.session['entries'],1);self.tick(121,9)
  with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:self.engine.step(),range(16)))
  self.assertEqual(self.engine.session['entries'],1);self.assertEqual(Decimal(self.engine.session['balance']),9)
 def test_gale_rechecks_market_and_stops_sequence_on_opposite_evidence(self):
  self.queue();self.tick(61,10);self.tick(121,9);self.v['snapshot']['agents'][0]['evidence'].update(ema_fast=.9,ema_slow=1,rsi=40,macd_histogram=-.1);self.tick(122,9)
  self.assertIsNone(self.engine.active);self.assertEqual(self.engine.reason,'auto_gale_market_changed');self.assertEqual(self.engine.session['entries'],1)
 def test_recovery_amount_recomputed_at_entry_payout_and_locked(self):
  self.queue(gale_amount_mode='payout_adjusted');self.tick(61,10);self.guard.bps=8500;self.tick(121,9);self.assertEqual(Decimal(self.engine.active['stake']),Decimal('1.18'));self.guard.bps=8000;self.tick(122,9)
  self.assertEqual(Decimal(self.engine.active['stake']),Decimal('1.25'));self.assertEqual(self.engine.active['payout_bps'],8000);self.tick(181,10);self.assertEqual(Decimal(self.engine.session['balance']),10)
 def test_emergency_stop_cancels_pending_and_settles_open_without_recovery(self):
  self.queue();self.tick(61,10);self.engine.emergency_stop();self.tick(121,9);self.assertFalse(self.engine.enabled);self.assertIsNone(self.engine.active);self.assertEqual(self.engine.reason,'auto_emergency_stop');self.assertEqual(self.engine.session['entries'],1);self.assertTrue(any(e['kind']=='EMERGENCY_STOP' for e in self.engine.events))
 def test_custom_stop_includes_exposure_and_requires_manual_reactivation(self):
  self.queue(capital='100',stake='5',loss_stop_percent='5');self.tick(61,10);self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_stop_loss_triggered');self.assertTrue(self.engine.ledger.status()['stop_loss_triggered']);self.tick(121,11);self.assertFalse(self.engine.enabled);self.engine.resume();self.assertTrue(self.engine.enabled);self.assertEqual(Decimal(self.engine.session['initial_capital']),100)
 def test_changed_settings_cannot_reset_session_reference_on_resume(self):
  self.queue();self.engine.stop();self.engine.configure(dict(self.engine.config,capital='10000'))
  with self.assertRaises(ValueError):self.engine.resume()
  self.assertEqual(Decimal(self.engine.session['initial_capital']),10)
 def test_unknown_remains_reserved_and_archived_without_guessed_result(self):
  self.queue();self.tick(61,10);self.now=tg.EPOCH+126;self.v['live']=None;self.engine.step();self.restart();self.engine.step();self.assertEqual(self.engine.active['state'],'UNKNOWN');self.assertEqual(self.engine.status()['reserved'],'1');self.assertEqual(self.engine.ledger.status()['settlement_count'],0);self.engine.acknowledge_unknown();self.restart();self.assertIsNone(self.engine.active);self.assertEqual(self.engine.trades[0]['state'],'UNKNOWN')
 def test_pending_intent_is_cancelled_on_restart_no_retrospective_entry(self):
  self.queue();self.restart();self.assertEqual(self.engine.session['state'],'STOPPED');self.tick(61,10);self.assertIsNone(self.engine.active);self.assertEqual(self.engine.session['entries'],0)
 def test_ambiguous_local_notification_is_not_replayed_after_restart(self):
  self.queue();self.engine.notify=lambda _:(_ for _ in ()).throw(RuntimeError('unknown transport outcome'));self.tick(61,10);self.assertEqual(self.engine.events[-1]['state'],'notification_unknown');self.restart();self.engine.step();self.assertEqual(self.events,[])
 def test_closed_receipt_context_survives_state_cache_loss(self):
  self.queue();self.tick(61,10);self.tick(121,11);identity=self.engine.trades[0]['id'];self.restart();self.assertEqual(self.engine.trades[0]['id'],identity);self.assertEqual(Decimal(self.engine.trades[0]['net']),Decimal('.80'));self.assertEqual(self.engine.trades[0]['exit_price'],'11')
 def test_down_signal_opens_and_lower_exit_is_win(self):
  self.v['snapshot']['agents'][0]['evidence'].update(ema_fast=.9,ema_slow=1,rsi=40,macd_histogram=-.1)
  self.queue(gale_levels=0);self.assertEqual(self.engine.active['vote'],'DOWN');self.tick(61,10);self.tick(121,9)
  self.assertEqual(self.engine.trades[0]['state'],'WIN');self.assertEqual(Decimal(self.engine.session['balance']),Decimal('10.80'))
 def test_stop_during_slow_source_prevents_reserved_entry(self):
  self.queue();entered=Event();release=Event()
  def slow():entered.set();release.wait(3);return self.v
  self.engine.provider=slow;self.now=tg.EPOCH+61;self.v['live']={'last_tick':self.now,'close':10}
  worker=Thread(target=self.engine.step);worker.start();self.assertTrue(entered.wait(2));stopper=Thread(target=self.engine.emergency_stop);stopper.start()
  deadline=time.monotonic()+2
  while self.engine.enabled and time.monotonic()<deadline:time.sleep(.005)
  self.assertFalse(self.engine.enabled);release.set();worker.join(3);stopper.join(3)
  self.assertFalse(worker.is_alive());self.assertFalse(stopper.is_alive());self.assertEqual(self.engine.session['entries'],0);self.assertIsNone(self.engine.active)
 def test_start_checkpoint_failure_disables_engine_and_blocks_further_entries(self):
  with patch.object(self.engine,'save',side_effect=OSError('disk full')):
   with self.assertRaisesRegex(ValueError,'auto_storage_write_failed'):self.engine.start(DEFAULT_AUTO)
  self.assertFalse(self.engine.enabled);self.assertFalse(self.engine.execution_ready);self.engine.step();self.assertIsNone(self.engine.active)
 def test_resume_checkpoint_failure_is_off_and_stale_end_is_removed(self):
  self.queue();self.engine.stop();self.assertIn('ended_at',self.engine.session)
  with patch.object(self.engine,'save',side_effect=OSError('disk full')):
   with self.assertRaisesRegex(ValueError,'auto_storage_write_failed'):self.engine.resume()
  self.assertFalse(self.engine.enabled);self.assertFalse(self.engine.execution_ready);self.assertNotIn('ended_at',self.engine.session)
 def test_corrupt_receipt_context_fails_closed_without_rewriting_ledger(self):
  self.queue();self.tick(61,10);p=self.engine.ledger.path;self.engine.close();state=json.loads(p.read_text());state['reserved']['context'].pop('entry_price');p.write_text(json.dumps(state));before=p.read_bytes()
  self.restart();self.assertFalse(self.engine.execution_ready);self.assertEqual(self.engine.reason,'auto_storage_invalid');self.assertEqual(p.read_bytes(),before)
 def test_current_session_cannot_be_resumed_while_enabled(self):
  self.engine.start(DEFAULT_AUTO)
  with self.assertRaisesRegex(ValueError,'auto_stop_before_configure'):self.engine.resume()
  self.assertFalse(self.engine.status()['can_resume'])
 def test_closed_result_inconsistent_with_recorded_prices_is_rejected(self):
  self.queue();self.tick(61,10);self.tick(121,11);p=self.engine.ledger.path;self.engine.close();state=json.loads(p.read_text());next(iter(state['settlements'].values()))['context']['exit_price']='9';p.write_text(json.dumps(state))
  self.restart();self.assertFalse(self.engine.execution_ready);self.assertEqual(self.engine.reason,'auto_storage_invalid')

class LocalSourceTests(unittest.TestCase):
 def test_local_data_and_payout_are_explicit_synthetic_and_causal(self):
  s=LocalSyntheticSource();cfg=dict(DEFAULT_AUTO,mode='paper_local');now=tg.EPOCH+2;view=s.view(now,cfg);self.assertEqual(view['snapshot']['data']['kind'],'synthetic');self.assertTrue(view['snapshot']['data']['capture']['synthetic']);self.assertEqual(view['chart']['account_mode'],'paper_local');self.assertEqual(s.quote('EUR/USD',60,now)['quote']['basis'],'LOCAL_SYNTHETIC_SIMULATOR_CONTRACT');self.assertLessEqual(datetime.fromisoformat(view['snapshot']['available_at']).timestamp(),now);self.assertEqual(view['snapshot'],s.view(now+.1,cfg)['snapshot'])
 def test_real_browser_provider_not_touched_in_local_mode(self):
  with tempfile.TemporaryDirectory() as d:
   engine=AutoPaper(lambda:(_ for _ in ()).throw(AssertionError('must not read broker')),lambda:dict(base.policies.DEFAULT_POLICY,analysis_mode='indicators'),None,Path(d),clock=lambda:tg.EPOCH+2,background=False)
   try:engine.start(dict(DEFAULT_AUTO,mode='paper_local'));engine.step();self.assertEqual(engine.session['source_kind'],'LOCAL_SYNTHETIC');self.assertFalse(engine.status()['broker_execution_enabled'])
   finally:engine.close()
