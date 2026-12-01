"""Local, short-lived visible trade evidence. Does not authorize broker actions."""
from copy import deepcopy
from datetime import datetime
import re
from threading import Lock

from .chart_binding import utcnow


PAIR = re.compile(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?')
TIME = re.compile(r'\d{2,3}:[0-5]\d:[0-5]\d')
AMOUNT = re.compile(r'(?:[+-]?(?:\d{1,3}(?:[ ,.]\d{3})+|\d{1,9})(?:[.,]\d{1,2})? ?(?:[$€£]|USD|EUR|GBP)|[$€£] ?[+-]?\d{1,9}(?:[.,]\d{1,2})?)')
TRADE_ID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
CLOSED_AT = re.compile(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?')
FIELDS = {'asset':PAIR,'duration':TIME,'stake':AMOUNT,'shown_amount':AMOUNT}


class TradeObservation:
    def __init__(self,binding,clock=utcnow):
        self.binding=binding
        self.clock=clock
        self.lock=Lock()
        self.current=None

    def update(self,value):
        with self.lock:
            self.current=None
            if not isinstance(value,dict) or set(value)!={'context_id','state','rows'}:
                raise ValueError('invalid_trade_observation')
            state=value['state']
            if state not in ('observed','panel_closed','no_visible_rows','unverified'):
                raise ValueError('invalid_trade_observation')
            now=self.clock()
            chart=self.binding.view(now)
            if not self._bound(chart,value['context_id']):
                return {'state':'waiting_for_account'}
            rows=value['rows']
            if not isinstance(rows,list) or len(rows)>15 or bool(rows)!=(state=='observed'):
                raise ValueError('invalid_trade_observation')
            normalized=[self._row(row) for row in rows]
            self.current={'state':state,'rows':normalized,'context_id':chart['context_id'],'at':now}
            return {'state':state}

    @staticmethod
    def _bound(chart,context_id):
        return bool(chart and chart['fresh'] and chart['state']=='observed' and chart['context_id']==context_id
                    and chart['account_mode'] in ('real','demo'))

    @staticmethod
    def _row(row):
        if not isinstance(row,dict) or set(row)!=set(FIELDS)|{'trade_id','closed_at'}:
            raise ValueError('invalid_trade_observation')
        if any(not isinstance(row[key],str) or len(row[key])>44 or not pattern.fullmatch(row[key])
               for key,pattern in FIELDS.items()):
            raise ValueError('invalid_trade_observation')
        identity,closed=row['trade_id'],row['closed_at']
        if identity is not None or closed is not None:
            if not isinstance(identity,str) or not TRADE_ID.fullmatch(identity) or not isinstance(closed,str) or not CLOSED_AT.fullmatch(closed):
                raise ValueError('invalid_trade_observation')
            datetime.fromisoformat(closed)
        return dict(row,status='closed' if identity else 'visible')

    def status(self):
        now=self.clock()
        chart=self.binding.view(now)
        result={'state':'waiting_for_account','account_mode':'unknown','rows':[],'observed_at':None}
        if self._bound(chart,(chart or {}).get('context_id')):
            result.update(state='waiting',account_mode=chart['account_mode'])
            with self.lock:
                current=self.current
                if current and self._bound(chart,current['context_id']) and 0<=(now-current['at']).total_seconds()<10:
                    result.update(state=current['state'],rows=deepcopy(current['rows']),observed_at=current['at'].isoformat())
        return result
