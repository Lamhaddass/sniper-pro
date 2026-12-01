"""Validated analysis engine and Telegram Bot 1 signal delivery preferences."""
import json
from pathlib import Path
from threading import RLock

ENGINES = ('manual', 'ai-auto')
DELIVERY_MODES = ('shadow', 'demo', 'live')
DEFAULTS = {'engine': 'manual', 'delivery_mode': 'shadow', 'live_approved': False}


class AnalysisPreferences:
    def __init__(self, root):
        self.path = Path(root) / 'analysis-preferences.json'
        self.lock = RLock()
        self.value = dict(DEFAULTS)
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            self.value = self.validate(raw, current=DEFAULTS, loading=True)
        except (OSError, ValueError, TypeError):
            pass

    @staticmethod
    def validate(value, *, current=None, loading=False):
        if not isinstance(value, dict):
            raise ValueError('invalid_analysis_preferences')
        allowed_keys = {'engine', 'delivery_mode', 'live_approved'}
        if not value or not set(value).issubset(allowed_keys):
            raise ValueError('invalid_analysis_preferences')
        base = dict(current or DEFAULTS)
        engine = value.get('engine', base['engine'])
        if engine not in ENGINES:
            raise ValueError('invalid_analysis_preferences')
        delivery_mode = value.get('delivery_mode', base['delivery_mode'])
        if delivery_mode not in DELIVERY_MODES:
            raise ValueError('invalid_delivery_mode')
        live_approved = value.get('live_approved', base['live_approved'])
        if type(live_approved) is not bool:
            raise ValueError('invalid_analysis_preferences')
        if delivery_mode == 'live' and not live_approved:
            if loading:
                delivery_mode = 'shadow'
            else:
                raise ValueError('live_delivery_approval_required')
        return {
            'engine': engine,
            'delivery_mode': delivery_mode,
            'live_approved': live_approved,
        }

    def get(self):
        with self.lock:
            return dict(self.value)

    def set(self, value):
        with self.lock:
            merged = self.validate(value, current=self.value)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix('.tmp')
            temp.write_text(json.dumps(merged), encoding='utf-8')
            temp.replace(self.path)
            self.value = merged
            return self.get()
