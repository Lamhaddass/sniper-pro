"""Closed-bar hypothesis, simulator parity, causality and explicit limitations."""

from contextlib import redirect_stderr,redirect_stdout
from dataclasses import replace
from decimal import Decimal as D
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from experiments.momentum import ARMS,compare,main,write_result
from experiments.momentum_agent import MomentumAgent,MomentumConfig,add_momentum_features,filter_decision
from experiments.simulator import replay
from sniper.__main__ import generate
from sniper.engine import Config,load_csv
from sniper.intelligence import ABSTAIN,AgentConfig,AgentResult,RiskGateAgent,build_features
from sniper.walkforward import WalkConfig,simulate_agents
from test_engine import candles


class MomentumUnit(unittest.TestCase):
    def test_known_displacement_roc_both_directions_and_exact_threshold(self):
        agent=MomentumAgent()
        up=agent.evaluate({'close':101.,'momentum_reference_close':100.,'atr':2.})
        down=agent.evaluate({'close':99.,'momentum_reference_close':100.,'atr':2.})
        self.assertEqual(up.vote,'UP')
        self.assertEqual(down.vote,'DOWN')
        self.assertEqual(up.evidence['displacement_atr'],.5)
        self.assertAlmostEqual(up.evidence['rate_of_change_percent'],1.)
        self.assertIn('not a calibrated',up.score_semantics)

    def test_missing_small_flat_invalid_and_zero_atr_abstain(self):
        agent=MomentumAgent()
        for f in ({},{'close':100.,'momentum_reference_close':100.,'atr':1.},
                  {'close':100.01,'momentum_reference_close':100.,'atr':1.},
                  {'close':101.,'momentum_reference_close':100.,'atr':0.},
                  {'close':float('nan'),'momentum_reference_close':100.,'atr':1.}):
            with self.subTest(frame=f):
                result=agent.evaluate(f)
                self.assertEqual(result.vote,ABSTAIN)
                json.dumps(result.json(),allow_nan=False)

    def test_config_rejects_invalid_or_boolean_inputs(self):
        for config in (MomentumConfig(0),MomentumConfig(True),MomentumConfig(3,0),MomentumConfig(3,float('inf')),MomentumConfig(3,True)):
            with self.subTest(config=config),self.assertRaises(ValueError):
                config.validate()

    def test_reference_uses_only_current_or_previous_completed_history(self):
        data=candles([100,101,102,103,104])
        source=[{'index':i,'close':float(c.close)} for i,c in enumerate(data)]
        actual=add_momentum_features(data,source)
        self.assertEqual([f['momentum_reference_close'] for f in actual],[None,None,None,100.,101.])
        self.assertNotIn('momentum_reference_close',source[-1])
        self.assertEqual(add_momentum_features(data[:4],source[:4]),actual[:4])

    def test_filter_cannot_override_base_abstention_or_inflate_support(self):
        up=AgentResult('base','UP',.6,('fixture',),{})
        m=AgentResult('momentum','UP',1.,('fixture',),{})
        result=filter_decision(up,m)
        self.assertEqual((result.vote,result.score),('UP',.6))
        self.assertEqual(filter_decision(replace(up,vote=ABSTAIN),m).vote,ABSTAIN)
        self.assertEqual(filter_decision(up,replace(m,vote='DOWN')).vote,ABSTAIN)
        self.assertEqual(filter_decision(up,replace(m,vote=ABSTAIN)).vote,ABSTAIN)


class MomentumIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'test.csv'
            generate(path,700,7)
            cls.data,sha=load_csv(path,60)
        cls.meta={'kind':'synthetic','source':'test fixture seed7; not market data','sha256':sha,'filename':'test.csv'}
        cls.cfg,cls.ac,cls.wc=Config(),AgentConfig(),WalkConfig(120,150,5,.2)
        cls.frames=add_momentum_features(cls.data,build_features(cls.data))
        cls.provenance={'run_id':'fixture','data_sha256':sha,'config_sha256':'fixture','code_sha256':'fixture'}

    def test_experimental_replay_without_filter_matches_frozen_core_exactly(self):
        for h,fee,adverse in ((1,'0','0'),(3,'.03','.1')):
            cfg=replace(self.cfg,expiry_bars=h,fee=D(fee),adverse_bps=D(adverse))
            control=simulate_agents(self.data,self.frames,cfg,self.ac,126,560,self.provenance,'fixture')
            candidate=replay(self.data,self.frames,cfg,self.ac,126,560,self.provenance,'fixture')
            self.assertEqual(control,candidate)

    def test_control_uses_frozen_policy_and_same_windows(self):
        report=compare(self.data,self.cfg,self.ac,self.wc,data=self.meta)
        for fold in report['walk_forward']+[report['final_holdout']]:
            p=dict(report['provenance'],run_id='fixture')
            original,_=simulate_agents(self.data,self.frames,self.cfg,self.ac,fold['test_start'],fold['test_end_exclusive'],p,fold['id'])
            for key,value in original.items():
                actual=fold['control_v03'][key]
                if key=='ledger':
                    actual=[{k:v for k,v in t.items() if k!='signal_id'} for t in actual]
                    value=[{k:v for k,v in t.items() if k!='signal_id'} for t in value]
                self.assertEqual(actual,value)

    def test_future_mutation_cannot_change_earlier_signal_evidence(self):
        boundary=250
        changed=self.data[:boundary]+[replace(c,open=c.open*2,high=c.high*2,low=c.low*2,close=c.close*2) for c in self.data[boundary:]]
        changed_frames=add_momentum_features(changed,build_features(changed))
        _,first=replay(self.data,self.frames,self.cfg,self.ac,126,560,self.provenance,'fixture',MomentumConfig())
        _,second=replay(changed,changed_frames,self.cfg,self.ac,126,560,self.provenance,'fixture',MomentumConfig())
        self.assertEqual([r for r in first if r['signal_index']<boundary],[r for r in second if r['signal_index']<boundary])

    def test_filtered_arm_replays_risk_instead_of_filtering_control_ledger(self):
        data=candles(range(100,80,-1))
        frames=[{'index':i,'close':float(c.close),'high':float(c.high),'low':float(c.low),'atr':1.,
                 'momentum_reference_close':float(c.close)+(1 if i==0 else -1)} for i,c in enumerate(data)]
        ac=replace(self.ac,max_loss_streak=1,cooldown_bars=3)
        def forced(f,cfg,ac,state,*args):
            risk=RiskGateAgent(ac).evaluate(f,cfg,state)
            vote='UP' if risk.vote=='ALLOW' else ABSTAIN
            return [risk,AgentResult('decision',vote,.5 if vote=='UP' else 0,('fixture',),{})]
        with patch('sniper.walkforward.local_agents',side_effect=forced),patch('experiments.simulator.local_agents',side_effect=forced):
            control,_=simulate_agents(data,frames,self.cfg,ac,1,len(data),self.provenance,'fixture')
            filtered,_=replay(data,frames,self.cfg,ac,1,len(data),self.provenance,'fixture',MomentumConfig())
        self.assertEqual(control['ledger'][0]['signal_index'],0)
        self.assertNotIn(1,{t['signal_index'] for t in control['ledger']})
        self.assertEqual(filtered['ledger'][0]['signal_index'],1)

    def test_both_arms_risk_state_has_only_settled_outcomes(self):
        cfg=replace(self.cfg,expiry_bars=4)
        report=compare(self.data,cfg,self.ac,self.wc,data=self.meta)
        for fold in report['walk_forward']+[report['final_holdout']]:
            for arm in ARMS:
                for log in report['signal_logs'][arm]:
                    if log['fold']!=fold['id']:
                        continue
                    risk=next(a for a in log['agents'] if a['agent']=='risk_gate')
                    known=[t for t in fold[arm]['ledger'] if t['exit_index']<=log['signal_index']]
                    expected=cfg.initial_balance+sum((D(t['pnl_units']) for t in known),D(0))
                    self.assertEqual(D(risk['evidence']['balance_units']),expected)

    def test_full_report_ids_audit_join_and_no_overwrite(self):
        report=compare(self.data,self.cfg,self.ac,self.wc,data=self.meta)
        all_ids=[]
        for arm in ARMS:
            audit={l['signal_id']:l for l in report['signal_logs'][arm]}
            all_ids.extend(audit)
            for fold in report['walk_forward']+[report['final_holdout']]:
                for trade in fold[arm]['ledger']:
                    self.assertEqual(audit[trade['signal_id']]['simulation_status'],'SIMULATED')
        self.assertEqual(len(all_ids),len(set(all_ids)))
        with tempfile.TemporaryDirectory() as root:
            out=Path(root)/'result'
            write_result(report,out)
            with self.assertRaises(FileExistsError):
                write_result(report,out)
            parsed=json.loads((out/'report.json').read_text())
            self.assertEqual(parsed['mode'],'OFFLINE_EXPERIMENT_ONLY')

    def test_ml_or_missing_provenance_fail_closed(self):
        with self.assertRaises(ValueError):
            compare(self.data,self.cfg,self.ac,replace(self.wc,ml_enabled=True),data=self.meta)
        with self.assertRaises(ValueError):
            compare(self.data)

    def test_repeat_runs_are_identical_and_holdout_is_separate(self):
        a=compare(self.data,self.cfg,self.ac,self.wc,data=self.meta)
        b=compare(self.data,self.cfg,self.ac,self.wc,data=self.meta)
        self.assertEqual(a,b)
        self.assertLessEqual(a['walk_forward'][-1]['test_end_exclusive'],a['final_holdout']['test_start'])

    def test_cli_offline_success_no_overwrite_and_url_rejection(self):
        with tempfile.TemporaryDirectory() as root,redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            root=Path(root)
            sample=root/'bars.csv'
            generate(sample,500,7)
            args=['--csv',str(sample),'--kind','synthetic','--source','synthetic fixture','--out',str(root/'result')]
            with patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')),patch('socket.create_connection',side_effect=AssertionError('network forbidden')):
                self.assertEqual(main(args),0)
                self.assertEqual(main(args),2)
                args[1]='https://example.com/data.csv'
                self.assertEqual(main(args),2)


if __name__=='__main__':
    unittest.main()
