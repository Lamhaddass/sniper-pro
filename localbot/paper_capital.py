"""Atomic, idempotent capital accounting for LOCAL PAPER only; no trade execution."""
from copy import deepcopy
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
from threading import RLock
import json,os,re
from .auto_settings import validate_auto,capital_view,money

class PaperCapital:
    def __init__(self,path,config):
        self.path=Path(path);self.lock=RLock();cfg=validate_auto(config, allow_legacy=self.path.exists())
        if self.path.exists():
            try:state=json.loads(self.path.read_text(encoding='utf-8'));self._validate(state)
            except (ValueError,KeyError,TypeError,ArithmeticError):raise ValueError('auto_storage_invalid') from None
            self.state=state
        else:
            state={'version':1,'account_type':'LOCAL_PAPER','config':cfg,'reference_capital':cfg['capital'],'balance':cfg['capital'],'reserved':None,'settlements':{},'stop_loss_latched':False}
            self._commit(state)

    @staticmethod
    def _validate(state):
        if not isinstance(state,dict) or set(state)!={'version','account_type','config','reference_capital','balance','reserved','settlements','stop_loss_latched'} or type(state['version']) is not int or state['version']!=1 or state['account_type']!='LOCAL_PAPER' or type(state['stop_loss_latched']) is not bool: raise ValueError('auto_storage_invalid')
        cfg=validate_auto(state['config'], allow_legacy=True);money(state['reference_capital'],1,1000000000);money(state['balance'],0,2000000000)
        if state['reference_capital']!=cfg['capital'] or not isinstance(state['settlements'],dict): raise ValueError('auto_storage_invalid')
        expected=Decimal(state['reference_capital'])
        for identity,row in state['settlements'].items():
            if not isinstance(row,dict) or set(row)-{'context'}!={'trade_id','amount','payout_bps','result','net','capital_after'} or 'context' in row and not isinstance(row['context'],dict) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',identity) or row.get('trade_id')!=identity or row.get('result') not in ('WIN','LOSS','DRAW'): raise ValueError('auto_storage_invalid')
            amount=money(row['amount']);bps=row['payout_bps']
            if type(bps) is not int or not 7000<=bps<=10000: raise ValueError('auto_storage_invalid')
            profit=(amount*Decimal(bps)/10000).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if row['result']=='WIN' else -amount if row['result']=='LOSS' else Decimal(0)
            if Decimal(row['net'])!=profit: raise ValueError('auto_storage_invalid')
            expected+=profit
            if expected!=Decimal(row['capital_after']):raise ValueError('auto_storage_invalid')
        if expected!=Decimal(state['balance']): raise ValueError('auto_storage_invalid')
        active=state['reserved']
        if active:
            if not isinstance(active,dict) or set(active)-{'context'}!={'trade_id','amount','payout_bps'} or 'context' in active and not isinstance(active['context'],dict) or not isinstance(active['trade_id'],str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',active['trade_id']) or active['trade_id'] in state['settlements'] or type(active.get('payout_bps')) is not int or not 7000<=active['payout_bps']<=10000: raise ValueError('auto_storage_invalid')
            money(active['amount']);self_view=capital_view(state['reference_capital'],state['balance'],active['amount'],cfg['loss_stop_percent'])
        else: self_view=capital_view(state['reference_capital'],state['balance'],0,cfg['loss_stop_percent'])
        if self_view['stop_loss_triggered'] and not state['stop_loss_latched']: raise ValueError('auto_storage_invalid')

    def _commit(self,state):
        self._validate(state);self.path.parent.mkdir(parents=True,exist_ok=True);temporary=self.path.with_suffix('.tmp')
        with temporary.open('w',encoding='utf-8') as handle:
            json.dump(state,handle,ensure_ascii=False,allow_nan=False);handle.flush();os.fsync(handle.fileno())
        os.replace(temporary,self.path)
        self.state=deepcopy(state)

    def status(self):
        with self.lock:
            s=self.state;reserved=s['reserved'];view=capital_view(s['reference_capital'],s['balance'],reserved['amount'] if reserved else 0,s['config']['loss_stop_percent'],s['stop_loss_latched'])
            return dict(view,account_type='LOCAL_PAPER',active=deepcopy(reserved),settlement_count=len(s['settlements']),manual_reactivation_required=s['stop_loss_latched'],broker_execution_enabled=False)

    def reserve(self,trade_id,amount,payout_bps,context=None):
        with self.lock:
            if not isinstance(trade_id,str) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',trade_id): raise ValueError('auto_invalid_trade_id')
            if type(payout_bps) is not int or not 7001<=payout_bps<=10000: raise ValueError('payout_unknown_or_below_minimum')
            amount=money(amount);s=self.state;cfg=s['config'];active=s['reserved']
            reservation={'trade_id':trade_id,'amount':str(amount),'payout_bps':payout_bps}
            if context is not None:
                if not isinstance(context,dict):raise ValueError('auto_invalid_context')
                reservation['context']=deepcopy(context)
            if active:
                if active==reservation:return self.status()
                raise ValueError('auto_position_unresolved')
            if trade_id in s['settlements']:raise ValueError('auto_already_settled')
            if s['stop_loss_latched']:raise ValueError('auto_stop_loss_triggered')
            if not Decimal(cfg['min_stake'])<=amount<=Decimal(cfg['max_stake']):raise ValueError('auto_amount_bounds')
            if amount>Decimal(s['balance']):raise ValueError('auto_insufficient_capital')
            view=capital_view(s['reference_capital'],s['balance'],amount,cfg['loss_stop_percent'])
            if Decimal(view['equity'])<Decimal(view['floor']):raise ValueError('auto_loss_floor')
            next_state=deepcopy(s);next_state['reserved']=reservation;next_state['stop_loss_latched']=view['stop_loss_triggered'];self._commit(next_state);return self.status()

    def settle(self,trade_id,result,context_updates=None):
        with self.lock:
            s=self.state
            if result not in ('WIN','LOSS','DRAW'):raise ValueError('auto_invalid_settlement')
            prior=s['settlements'].get(trade_id)
            if prior:
                if prior['result']!=result:raise ValueError('auto_settlement_conflict')
                return dict(deepcopy(prior),duplicate=True)
            active=s['reserved']
            if not active or active['trade_id']!=trade_id:raise ValueError('auto_unknown_trade')
            stake=Decimal(active['amount']);profit=(stake*Decimal(active['payout_bps'])/10000).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if result=='WIN' else -stake if result=='LOSS' else Decimal(0)
            next_state=deepcopy(s);next_state['balance']=str(Decimal(s['balance'])+profit)
            row=dict(active,result=result,net=str(profit),capital_after=next_state['balance']);next_state['settlements'][trade_id]=row;next_state['reserved']=None
            if context_updates is not None:
                if not isinstance(context_updates,dict):raise ValueError('auto_invalid_context')
                row['context']=dict(row.get('context',{}),**deepcopy(context_updates))
            view=capital_view(s['reference_capital'],next_state['balance'],0,s['config']['loss_stop_percent'],s['stop_loss_latched']);next_state['stop_loss_latched']=view['stop_loss_triggered']
            self._commit(next_state);return dict(deepcopy(row),duplicate=False)

    def mark_unknown(self,trade_id):
        with self.lock:
            active=self.state['reserved']
            if not active or active['trade_id']!=trade_id:raise ValueError('auto_unknown_trade')
            state=deepcopy(self.state);state['reserved'].setdefault('context',{})['state']='UNKNOWN';self._commit(state)
            return self.status()

    def reactivate(self):
        with self.lock:
            s=self.state
            if s['reserved']:raise ValueError('auto_position_unresolved')
            if capital_view(s['reference_capital'],s['balance'],0,s['config']['loss_stop_percent'])['stop_loss_triggered']:raise ValueError('auto_stop_loss_triggered')
            next_state=deepcopy(s);next_state['stop_loss_latched']=False;self._commit(next_state);return self.status()
