"""Closed-bar momentum hypothesis, explicitly NOT intrabar/tick momentum."""

from dataclasses import dataclass
from math import isfinite

from sniper.intelligence import ABSTAIN, AgentResult


@dataclass(frozen=True)
class MomentumConfig:
    lookback_bars: int = 3
    min_move_atr: float = 0.5

    def validate(self):
        if type(self.lookback_bars) is not int or self.lookback_bars < 1:
            raise ValueError('lookback_bars must be a positive integer')
        if type(self.min_move_atr) not in (int, float) or not isfinite(self.min_move_atr) or self.min_move_atr <= 0:
            raise ValueError('min_move_atr must be finite and positive')


def add_momentum_features(candles, features, config=MomentumConfig()):
    config.validate()
    if len(candles) != len(features):
        raise ValueError('candle and feature lengths differ')
    return [dict(f, momentum_reference_close=float(candles[i-config.lookback_bars].close) if i>=config.lookback_bars else None)
            for i,f in enumerate(features)]


class MomentumAgent:
    def __init__(self, config=MomentumConfig()):
        config.validate()
        self.config = config

    def evaluate(self, frame):
        values = {k:frame.get(k) for k in ('close', 'momentum_reference_close', 'atr')}
        evidence = dict(values, lookback_bars=self.config.lookback_bars, minimum_move_atr=self.config.min_move_atr,
                        measurement='completed-bar close displacement / current causal ATR; not intrabar data')
        if any(v is None for v in values.values()):
            return AgentResult('experimental_momentum', ABSTAIN, 0, ('warmup',), evidence)
        if any(not isinstance(v,(int,float)) or not isfinite(v) for v in values.values()):
            clean = {k:v if isinstance(v,(int,float)) and isfinite(v) else None for k,v in values.items()}
            return AgentResult('experimental_momentum', ABSTAIN, 0, ('invalid_numeric_input',), dict(evidence, **clean))
        if values['close']<=0 or values['momentum_reference_close']<=0 or values['atr']<=0:
            return AgentResult('experimental_momentum', ABSTAIN, 0, ('nonpositive_price_or_atr',), evidence)
        move = (values['close']-values['momentum_reference_close'])/values['atr']
        roc = 100*(values['close']/values['momentum_reference_close']-1)
        if not isfinite(move) or not isfinite(roc):
            return AgentResult('experimental_momentum', ABSTAIN, 0, ('numeric_overflow',), evidence)
        evidence.update(displacement_atr=move, rate_of_change_percent=roc)
        if abs(move) < self.config.min_move_atr:
            return AgentResult('experimental_momentum', ABSTAIN, 0, ('movement_below_fixed_threshold',), evidence)
        return AgentResult('experimental_momentum', 'UP' if move>0 else 'DOWN', min(1.,abs(move)), ('closed_bar_momentum_supported',), evidence)


def filter_decision(base, momentum):
    evidence = {'base_vote':base.vote,'base_reasons':base.reasons,'momentum_vote':momentum.vote,
                'momentum_reasons':momentum.reasons,'score_policy':'original support retained; correlated evidence is not counted twice'}
    if base.vote not in ('UP','DOWN'):
        return AgentResult('experimental_decision', ABSTAIN, 0, ('base_policy_abstained',), evidence)
    if base.vote != momentum.vote:
        return AgentResult('experimental_decision', ABSTAIN, 0, ('momentum_not_aligned',), evidence)
    return AgentResult('experimental_decision', base.vote, base.score, ('base_policy_and_momentum_aligned',), evidence)
