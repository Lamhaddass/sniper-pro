"""Deterministic virtual capital and synthetic ticks only; never broker orders."""
from copy import deepcopy
from datetime import timedelta,datetime,timezone
from pathlib import Path
from decimal import Decimal
import tempfile,unittest,json
from unittest.mock import patch
from localbot.auto_paper import AutoPaper,DEFAULT_AUTO,validate_auto
import test_telegram as tg
import test_alert_policy as policies

class FakeGuard:
    def __init__(self):self.bps=8000;self.allowed=True
    def check(self,asset,duration=None,now=None):return {'allowed':self.allowed and self.bps>=7001,'reason':'payout_allowed' if self.allowed and self.bps>=7001 else 'payout_below_minimum','quote':{'asset':asset,'duration_seconds':duration or 60,'payout_bps':self.bps}}

class AutoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.now=tg.EPOCH-1;self.v=policies.source();self.v['snapshot']['data']['sha256']='a'*64;self.guard=FakeGuard();self.events=[]
        self.policy=dict(policies.DEFAULT_POLICY,analysis_mode='indicators',watchlist=['*'],ml_enabled=False,entry_policy='next_minute')
        self.engine=AutoPaper(lambda:self.v,lambda:self.policy,self.guard,self.root,self.events.append,lambda:self.now,False);self.addCleanup(self.engine.close)
    def queue(self,**config):
        value=dict(DEFAULT_AUTO,capital='10',stake='1',gale_levels=1);value.update(config);self.engine.start(value);self.now=tg.EPOCH+2;self.engine.step();self.assertEqual(self.engine.active['phase'],'WAITING')
    def tick(self,seconds,price):
        self.now=tg.EPOCH+seconds;self.v['chart']['received_at']=datetime.fromtimestamp(self.now,timezone.utc).isoformat();self.v['feed']['last_tick']=self.now;self.v['live']={'last_tick':self.now,'close':price}
        if self.v.get('snapshot'):self.v['snapshot']['available_at']=datetime.fromtimestamp(int(self.now)//60*60,timezone.utc).isoformat()
        self.engine.step()
    def test_no_open_message_or_capital_debit_before_actual_observed_entry_tick(self):
        self.queue();self.assertFalse(self.events);self.assertEqual(self.engine.session['entries'],0);self.tick(59,10);self.assertFalse(self.events)
        self.tick(61,10);self.assertEqual(self.engine.active['phase'],'OPEN');self.assertEqual(self.engine.status()['reserved'],'1');self.assertEqual(self.engine.status()['free_capital'],'9');self.assertEqual(self.events[0]['kind'],'OPENED');self.assertFalse(self.events[0]['execution_enabled'])
    def test_direct_win_uses_locked_visible_payout_and_keeps_capital_exact(self):
        self.queue();self.guard.bps=9500;self.tick(61,10);self.guard.bps=8000;self.tick(121,11)
        self.assertEqual(self.engine.session['balance'],'10.95');self.assertEqual(self.engine.trades[0]['state'],'WIN');self.assertIsNone(self.engine.active);self.assertEqual([e['kind'] for e in self.events],['OPENED','RESULT'])
    def test_gale_sequence_ends_at_the_second_loss(self):
        self.queue();self.tick(61,10);self.tick(121,9);self.assertEqual(self.engine.active['phase'],'WAITING');self.assertEqual(Decimal(self.engine.active['stake']),2)
        self.tick(122,9);self.tick(181,8);self.assertIsNone(self.engine.active)
        self.assertEqual([t['state'] for t in self.engine.trades],['LOSS','LOSS']);self.assertEqual(Decimal(self.engine.session['net']),Decimal('-3'));self.assertEqual(Decimal(self.engine.session['balance']),Decimal('7'));self.assertEqual(self.engine.session['entries'],2)
    def test_off_while_open_settles_existing_entry_and_never_opens_gale(self):
        self.queue();self.tick(61,10);self.engine.stop();self.assertFalse(self.engine.enabled);self.tick(121,9);self.assertIsNone(self.engine.active);self.assertEqual(len(self.engine.trades),1);self.assertEqual(self.engine.session['state'],'STOPPED')
    def test_off_before_entry_cancels_intent_without_spending_or_counting_a_trade(self):
        self.queue();self.engine.stop();self.tick(61,10);self.assertIsNone(self.engine.active);self.assertFalse(self.events);self.assertEqual(self.engine.session['entries'],0)
    def test_no_parallel_entry_when_another_pair_signals(self):
        self.queue();other=deepcopy(self.v);other['chart']['asset']='USD/JPY';other['chart']['otc']=False;other['snapshot']['asset']='USD/JPY';other['snapshot']['data']['workspace_binding'].update(asset='USD/JPY',otc=False);self.v['watch_views']=[other]
        self.tick(61,10);self.engine.step();self.assertEqual(self.engine.session['entries'],1);self.assertEqual(self.engine.active['asset'],'EUR/USD (OTC)')
    def test_one_entry_limit_includes_gale_and_prevents_recovery_after_first_loss(self):
        self.queue(max_entries=1);self.tick(61,10);self.tick(121,9);self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_entry_limit');self.assertIsNone(self.engine.active)
    def test_seventy_percent_floor_and_projected_loss_never_cross_floor(self):
        self.queue(stake='2',gale_amount_mode='fixed',gale1_amount='5')
        self.tick(61,10);self.tick(121,9);self.tick(122,9);self.tick(181,8)
        self.assertEqual(Decimal(self.engine.session['balance']),3);self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_stop_loss_triggered')
    def test_gale_amount_cannot_exceed_one_thousand_even_if_base_is_legal(self):
        self.queue(capital='10000',stake='501')
        self.tick(61,10);self.tick(121,9);self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_stage_amount_limit');self.assertEqual(self.engine.session['entries'],1)
    def test_missing_entry_never_backfills_an_open_after_the_deadline(self):
        self.queue();self.now=tg.EPOCH+66;self.engine.step();self.assertIsNone(self.engine.active);self.assertFalse(self.events);self.assertEqual(self.engine.session['entries'],0)
    def test_missing_exit_freezes_once_and_retains_reservation_without_guessing_loss(self):
        self.queue();self.tick(61,10);self.now=tg.EPOCH+126;self.v['live']=None;self.engine.step();self.engine.step();self.assertFalse(self.engine.enabled);self.assertEqual(len(self.engine.trades),1);self.assertEqual(self.engine.active['state'],'UNKNOWN');self.assertEqual(self.engine.status()['reserved'],'1')
        with self.assertRaises(ValueError):self.engine.start()
        self.engine.acknowledge_unknown();self.assertIsNone(self.engine.active);self.assertEqual(self.engine.trades[0]['state'],'UNKNOWN')
        with self.assertRaises(ValueError):self.engine.resume()
    def test_payout_below_floor_blocks_before_any_analysis_and_again_at_entry(self):
        self.guard.bps=7000;self.engine.start(dict(DEFAULT_AUTO))
        with patch('localbot.auto_paper.evaluate',side_effect=AssertionError('must not analyze')):self.engine.step()
        self.assertIsNone(self.engine.active);self.guard.bps=8000;self.now=tg.EPOCH+2;self.engine.step();self.guard.bps=7000;self.tick(61,10);self.assertFalse(self.engine.enabled);self.assertFalse(self.events)
    def test_payout_drop_during_open_does_not_prevent_settlement_but_blocks_next_gale(self):
        self.queue();self.tick(61,10);self.guard.bps=6900;self.v['snapshot']=None;self.v['price_feed_connected']=False;self.v['raw_price_connected']=True;self.tick(121,9);self.tick(122,9);self.assertFalse(self.engine.enabled);self.assertEqual(len(self.engine.trades),1);self.assertEqual(self.engine.session['balance'],'9')
    def test_real_account_cannot_supply_entry_or_exit_ticks(self):
        self.queue();self.v['chart']['account_mode']='real';self.tick(61,10);self.assertFalse(self.engine.enabled);self.assertIsNone(self.engine.active);self.assertEqual(self.engine.session['entries'],0)
    def test_manual_pair_selection_never_silently_falls_back_to_another_pair(self):
        self.engine.start(dict(DEFAULT_AUTO,pair_mode='manual',pair='USD/JPY'));self.now=tg.EPOCH+2;self.engine.step();self.assertIsNone(self.engine.active)
    def test_deadline_cancels_new_entries_and_unlimited_config_is_explicit_zero(self):
        self.queue();self.now=tg.EPOCH+1801;self.engine.step();self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_time_limit');self.assertIsNone(self.engine.active)
        self.assertEqual(validate_auto(dict(DEFAULT_AUTO,max_entries=0,runtime_seconds=0))['runtime_seconds'],0)
    def test_whole_cycle_reserve_can_block_before_any_entry(self):
        self.engine.start(dict(DEFAULT_AUTO,capital='10',stake='4',gale_levels=1,reserve_cycle=True));self.now=tg.EPOCH+2;self.engine.step();self.assertFalse(self.engine.enabled);self.assertEqual(self.engine.reason,'auto_cycle_reserve');self.assertFalse(self.events)
    def test_restart_restores_ledger_but_never_reenables_execution(self):
        self.queue();self.tick(61,10);self.engine.close();other=AutoPaper(lambda:self.v,lambda:self.policy,self.guard,self.root,clock=lambda:self.now,background=False);self.addCleanup(other.close);self.assertFalse(other.enabled);self.assertEqual(other.active['phase'],'OPEN');self.assertEqual(other.session['entries'],1)
    def test_invalid_real_mode_money_limits_and_config_changes_while_running_are_rejected(self):
        for change in ({'mode':'real'},{'stake':'0.99'},{'stake':'1000.01'},{'stake':'NaN'},{'capital':'0'},{'max_entries':True},{'runtime_seconds':12},{'loss_stop_percent':0},{'pair_mode':'manual','pair':''}):
            with self.assertRaises(ValueError):validate_auto(dict(DEFAULT_AUTO,**change))
        self.queue()
        with self.assertRaises(ValueError):self.engine.configure(DEFAULT_AUTO)
        with self.assertRaises(ValueError):self.engine.start()
    def test_five_minute_position_remains_single_until_expiry(self):
        self.queue(duration_seconds=300);self.tick(61,10);self.tick(121,9);self.assertEqual(self.engine.active['phase'],'OPEN');self.tick(361,11);self.assertEqual(self.engine.trades[0]['state'],'WIN')
