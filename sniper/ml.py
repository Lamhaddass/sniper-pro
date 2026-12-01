"""Optional local nearest-centroid classifier; deliberately not a probability model."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import sqrt

from .intelligence import ABSTAIN, AgentResult


def vector(f):
    keys = ("atr", "ema_fast", "ema_slow", "rsi", "macd_histogram", "efficiency")
    if any(f.get(k) is None for k in keys) or f["atr"] <= 0:
        return None
    return ((f["ema_fast"]-f["ema_slow"])/f["atr"], (f["rsi"]-50)/50,
            f["macd_histogram"]/f["atr"], (f["close"]-f["open"])/f["atr"], f["efficiency"])


@dataclass(frozen=True)
class LocalModel:
    means: tuple
    scales: tuple
    up_centroid: tuple
    down_centroid: tuple
    training: dict
    min_margin: float = 0.15

    def snapshot(self):
        value = asdict(self)
        value["model_sha256"] = sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()
        return value

    def evaluate(self, f):
        ev = {"model_sha256": self.snapshot()["model_sha256"], "training": self.training}
        x = vector(f)
        if f["index"] < self.training["fit_end_exclusive"]:
            return AgentResult("ml", ABSTAIN, 0, ("not_out_of_sample",), ev)
        if x is None:
            return AgentResult("ml", ABSTAIN, 0, ("features_unavailable",), ev)
        scaled = [(v-m)/s for v, m, s in zip(x, self.means, self.scales)]
        up = sqrt(sum((v-c)**2 for v, c in zip(scaled, self.up_centroid)))
        down = sqrt(sum((v-c)**2 for v, c in zip(scaled, self.down_centroid)))
        margin = abs(up-down)/(up+down) if up+down else 0.0
        ev.update(distance_up=up, distance_down=down, distance_margin=margin, minimum_margin=self.min_margin)
        if margin < self.min_margin:
            return AgentResult("ml", ABSTAIN, 0, ("centroid_margin_too_small",), ev)
        return AgentResult("ml", "UP" if up < down else "DOWN", margin, ("nearest_training_centroid",), ev)


def train_local(candles, features, cfg, fit_end_exclusive, min_samples=40):
    """All labels settle strictly BEFORE fit_end_exclusive; ties/ambiguous labels omitted.

    The caller passes only a truncated prefix as defense in depth. No test transforms
    or test labels are used. Hyperparameters are fixed, not selected on evaluation.
    """
    cfg.validate()
    if type(fit_end_exclusive) is not int or not 1 <= fit_end_exclusive <= len(candles) or len(features) != len(candles):
        raise ValueError("invalid training boundary")
    if type(min_samples) is not int or min_samples < 2:
        raise ValueError("min_samples must be >= 2")
    examples = []
    adjustment = cfg.adverse_bps / 10000
    for s in range(fit_end_exclusive-cfg.expiry_bars):
        x = vector(features[s])
        entry, exit_price = candles[s+1].open, candles[s+cfg.expiry_bars].close
        label = "UP" if exit_price > entry*(1+adjustment) else ("DOWN" if exit_price < entry*(1-adjustment) else None)
        if x is not None and label is not None:
            examples.append((s, x, label))
    if len(examples) < min_samples or {e[2] for e in examples} != {"UP", "DOWN"}:
        return None
    dimensions = len(examples[0][1])
    means = tuple(sum(e[1][j] for e in examples)/len(examples) for j in range(dimensions))
    scales = tuple(sqrt(sum((e[1][j]-means[j])**2 for e in examples)/len(examples)) or 1.0 for j in range(dimensions))
    centroids, counts = {}, {}
    for label in ("UP", "DOWN"):
        group = [e for e in examples if e[2] == label]
        counts[label] = len(group)
        centroids[label] = tuple(sum((e[1][j]-means[j])/scales[j] for e in group)/len(group) for j in range(dimensions))
    training = {"algorithm": "standardized-nearest-centroid-v1", "fit_end_exclusive": fit_end_exclusive,
                "first_signal_index": examples[0][0], "last_signal_index": examples[-1][0],
                "last_label_exit_index": examples[-1][0]+cfg.expiry_bars,
                "samples": len(examples), "class_counts": counts, "scaler_fit": "training_examples_only",
                "calibrated": False}
    return LocalModel(means, scales, centroids["UP"], centroids["DOWN"], training)
