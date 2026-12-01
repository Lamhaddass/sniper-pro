"""Validated local presentation preferences; no secrets or executable content."""
import json
from pathlib import Path
from threading import RLock
LANGUAGES=('ar','en','fr','es','pt','de','it')
class UIPreferences:
    def __init__(self,root):
        self.path=Path(root)/'ui-preferences.json';self.lock=RLock();self.value={'language':'ar','theme':'dark'}
        try:self.value=self.validate(json.loads(self.path.read_text(encoding='utf-8')))
        except (OSError,ValueError,TypeError):pass
    @staticmethod
    def validate(value):
        if not isinstance(value,dict) or set(value)!={'language','theme'} or value['language'] not in LANGUAGES or value['theme'] not in ('dark','light'):raise ValueError('invalid_ui_preferences')
        return dict(value)
    def get(self):
        with self.lock:return dict(self.value)
    def set(self,value):
        value=self.validate(value)
        with self.lock:
            self.path.parent.mkdir(parents=True,exist_ok=True);temp=self.path.with_suffix('.tmp');temp.write_text(json.dumps(value),encoding='utf-8');temp.replace(self.path);self.value=value;return self.get()
