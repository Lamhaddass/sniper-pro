"""A local catalogue of observed control types. The catalogue cannot drive actions."""
from copy import deepcopy
from pathlib import Path
import json
from threading import Lock

from .chart_binding import ORIGINS, utcnow

CONTROL_KINDS={'asset_picker','chart_tools','indicators','trades','timeframe','indicator_option','buy','sell','deposit','withdraw'}
VIEW_KINDS={'chart','trades','chart_tools','asset_picker'}


class TouchMemory:
    def __init__(self,binding,path,clock=utcnow):
        self.binding=binding
        self.path=Path(path)
        self.clock=clock
        self.lock=Lock()
        self.enabled=False
        self.views={}
        self.error=None
        try:
            if self.path.is_file():
                if self.path.stat().st_size>32_000:raise ValueError
                saved=json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(saved,dict) or len(saved)>len(ORIGINS)*len(VIEW_KINDS):raise ValueError
                for key,entry in saved.items():
                    if not isinstance(entry,dict) or set(entry)!={'origin','view','controls','visible_count','unknown_count','observed_at'}:
                        raise ValueError
                    if entry['origin'] not in ORIGINS or entry['view'] not in VIEW_KINDS or key!=self._key(entry):
                        raise ValueError
                    self._validate_counts(entry,accumulated=True)
                    if not isinstance(entry['observed_at'],str):raise ValueError
                self.views=saved
        except (OSError,ValueError,TypeError):
            self.error='touch_memory_storage_error'

    @staticmethod
    def _key(entry):
        return entry['origin']+'|'+entry['view']

    @staticmethod
    def _validate_counts(value,*,accumulated=False):
        controls=value['controls']
        visible,unknown=value['visible_count'],value['unknown_count']
        if (not isinstance(controls,list) or len(controls)>len(CONTROL_KINDS) or
                any(not isinstance(c,str) or c not in CONTROL_KINDS for c in controls) or
                type(visible) is not int or type(unknown) is not int or
                not 0<=unknown<=visible<=1253 or (not accumulated and len(set(controls))>visible-unknown)):
            raise ValueError('invalid_touch_memory')

    def status(self):
        with self.lock:
            return {'enabled':self.enabled,'views':deepcopy(list(self.views.values())), 'error':self.error}

    def settings(self,enabled):
        if type(enabled) is not bool:raise ValueError('invalid_touch_memory')
        with self.lock:
            if enabled and self.error:raise ValueError(self.error)
            self.enabled=enabled
        return self.status()

    def observe(self,value):
        if not isinstance(value,dict) or set(value)!={'context_id','view','controls','visible_count','unknown_count'}:
            raise ValueError('invalid_touch_memory')
        if not isinstance(value['view'],str) or value['view'] not in VIEW_KINDS:raise ValueError('invalid_touch_memory')
        self._validate_counts(value)
        with self.lock:
            if not self.enabled:return {'state':'off'}
            now=self.clock()
            chart=self.binding.view(now)
            if (not chart or not chart['fresh'] or chart['state']!='observed' or chart['context_id']!=value['context_id']
                    or chart['account_mode'] not in ('demo','real') or chart['page_origin'] not in ORIGINS):
                return {'state':'waiting_for_account'}
            entry={k:value[k] for k in ('view','visible_count','unknown_count')}
            entry.update(origin=chart['page_origin'],controls=sorted(set(value['controls'])))
            key=self._key(entry)
            old=self.views.get(key)
            if old:entry['controls']=sorted(set(entry['controls'])|set(old['controls']))
            if old and all(old[k]==entry[k] for k in entry):return {'state':'observed'}
            entry['observed_at']=now.isoformat()
            updated={**self.views,key:entry}
            try:
                self.path.parent.mkdir(parents=True,exist_ok=True)
                temp=self.path.with_suffix('.tmp')
                temp.write_text(json.dumps(updated),encoding='utf-8')
                temp.replace(self.path)
            except OSError:
                self.enabled=False
                self.error='touch_memory_storage_error'
                raise ValueError(self.error) from None
            self.views=updated
            return {'state':'observed'}
