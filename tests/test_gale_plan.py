"""Synthetic conditional schedules: no broker or Telegram calls."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import unittest
from sniper.engine import Candle
from localbot.gale_plan import plan,simulate
from localbot.telegram_alerts import eligible
import test_telegram as fixtures

ENTRY=datetime(2026,10,28,20,22,tzinfo=timezone.utc)

def bars_for(outcomes,vote='UP'):
    bars=[]
    for i,outcome in enumerate(outcomes):
        op=Decimal(100);cl=op if outcome=='refund' else op+(Decimal(1) if (outcome=='win')==(vote=='UP') else Decimal(-1))
        bars.append(Candle(ENTRY+timedelta(minutes=i),op,max(op,cl),min(op,cl),cl))
    return bars

class GaleTests(unittest.TestCase):
    def test_one_five_eight_minute_schedule_and_original_stake_multipliers(self):
        for minutes in (1,5,8):
            stages=plan(ENTRY,minutes*60,'UP')
            self.assertEqual([s['multiplier'] for s in stages],[1,2])
            for i,s in enumerate(stages):
                self.assertEqual(datetime.fromisoformat(s['entry_at']),ENTRY+timedelta(minutes=i*minutes))
                self.assertEqual(datetime.fromisoformat(s['expiry_at']),ENTRY+timedelta(minutes=(i+1)*minutes))
                self.assertEqual(s['vote'],'UP');self.assertTrue(s['expiry_at'].endswith(':00+00:00'))
                self.assertEqual(s['condition'],'initial_signal' if i==0 else 'previous_stage_loss')
    def test_legacy_plan_preserves_existing_three_stage_rows(self):
        self.assertEqual([row['multiplier'] for row in plan(ENTRY,60,'UP',legacy=True)],[1,2,3])
    def test_unaligned_times_are_rejected_instead_of_rounding_real_data(self):
        for stamp,duration in [(ENTRY.replace(second=3),60),(ENTRY.replace(microsecond=1),60),(ENTRY,61),(ENTRY,True),(ENTRY.replace(tzinfo=None),60)]:
            with self.assertRaises(ValueError):plan(stamp,duration,'UP')
        self.assertEqual(plan(ENTRY,60,'ABSTAIN'),[])
    def test_stops_after_first_win_and_only_losses_advance_same_direction(self):
        for vote in ('UP','DOWN'):
            for outcomes,net,stakes in [(['win'],'0.80',['1']),(['loss','win'],'0.60',['1','2']),(['loss','loss','win'],'-3',['1','2']),(['loss','loss'],'-3',['1','2'])]:
                result=simulate(ENTRY,60,vote,bars_for(outcomes,vote),60,ENTRY+timedelta(minutes=4))
                self.assertEqual(Decimal(result['net']),Decimal(net));self.assertEqual([row['stake'] for row in result['ledger']],stakes)
                self.assertTrue(all(row['vote']==vote for row in result['ledger']));self.assertEqual(result['maximum_stake_loss'],'3');self.assertFalse(result['execution_enabled'])
    def test_refund_does_not_trigger_next_gale(self):
        result=simulate(ENTRY,60,'UP',bars_for(['loss','refund','win']),60,ENTRY+timedelta(minutes=4))
        self.assertEqual(len(result['ledger']),2);self.assertEqual(result['state'],'refund');self.assertEqual(Decimal(result['net']),-1)
    def test_no_forming_future_or_missing_bar_is_settled(self):
        bars=bars_for(['loss','loss','win'])
        result=simulate(ENTRY,60,'UP',bars,60,ENTRY+timedelta(seconds=119))
        self.assertEqual(len(result['ledger']),1);self.assertEqual(result['state'],'pending')
        result=simulate(ENTRY,60,'UP',[bars[0],bars[2]],60,ENTRY+timedelta(minutes=4))
        self.assertEqual(len(result['ledger']),1);self.assertEqual(result['state'],'missing_data')
        result=simulate(ENTRY,180,'UP',bars,60,ENTRY+timedelta(minutes=2))
        self.assertEqual(result['ledger'],[])
    def test_late_or_subminute_live_signals_are_not_retimed_and_sent(self):
        base=fixtures.view();now=fixtures.STAMP+timedelta(seconds=2)
        self.assertIsNotNone(eligible(base,now,fixtures.EPOCH-1,False))
        self.assertIsNone(eligible(base,fixtures.STAMP+timedelta(seconds=10),fixtures.EPOCH-1,False))
        self.assertIsNone(eligible(fixtures.view(stamp=fixtures.STAMP.replace(second=2)),now,fixtures.EPOCH-1,False))
        self.assertIsNone(eligible(fixtures.view(period=30),now,fixtures.EPOCH-1,False))

if __name__=='__main__':unittest.main()
