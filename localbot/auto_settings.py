"""Versioned paper settings and decimal amounts. No broker or execution authority."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP

LEGACY_KEYS = {'mode','capital','stake','duration_seconds','max_entries','runtime_seconds','pair_mode','pair','loss_stop_percent','reserve_cycle'}
COUNTS = (0,1,5,10,20,30,40,50,60,70,80,90,100)
RUNTIMES = (0,1800)+tuple(range(3600,86401,3600))+(172800,259200,432000,604800)
DEFAULT_AUTO = {'mode':'paper_demo','capital':'1000','stake':'1','duration_seconds':60,'max_entries':10,'runtime_seconds':1800,'pair_mode':'auto','pair':'','loss_stop_percent':'70','reserve_cycle':False,
                'amount_mode':'fixed','capital_percent':'1','min_stake':'1','max_stake':'1000','gale_levels':0,'gale_amount_mode':'multipliers','gale1_multiplier':'2','gale2_multiplier':'3','gale1_amount':'2','gale2_amount':'3','recovery_target':'0'}

def decimal_value(value, low, high, error='auto_invalid_money'):
    if type(value) not in (str,int,float,Decimal): raise ValueError(error)
    try:
        result=Decimal(str(value))
        if not result.is_finite() or not Decimal(str(low))<=result<=Decimal(str(high)) or result!=result.quantize(Decimal('.01')): raise ValueError(error)
        return result
    except (InvalidOperation,ValueError): raise ValueError(error) from None

def money(value,low=1,high=1000): return decimal_value(value,low,high)

def validate_auto(value, *, allow_legacy=False):
    import re
    if not isinstance(value,dict) or set(value)!=set(DEFAULT_AUTO): raise ValueError('auto_invalid_config')
    if value['mode'] not in ('paper_demo','paper_local'): raise ValueError('auto_real_execution_unavailable')
    if type(value['duration_seconds']) is not int or value['duration_seconds'] not in (60,300) or type(value['max_entries']) is not int or value['max_entries'] not in COUNTS or type(value['runtime_seconds']) is not int or value['runtime_seconds'] not in RUNTIMES: raise ValueError('auto_invalid_config')
    if type(value['reserve_cycle']) is not bool or value['pair_mode'] not in ('auto','manual'): raise ValueError('auto_invalid_config')
    if not isinstance(value['pair'],str) or value['pair'] and not re.fullmatch(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?',value['pair']) or value['pair_mode']=='manual' and not value['pair']: raise ValueError('auto_invalid_pair')
    allowed_gale_levels = (0, 1, 2) if allow_legacy else (0, 1)
    if value['amount_mode'] not in ('fixed','capital_percent') or value['gale_amount_mode'] not in ('multipliers','fixed','payout_adjusted') or type(value['gale_levels']) is not int or value['gale_levels'] not in allowed_gale_levels: raise ValueError('auto_invalid_config')
    result=deepcopy(value)
    for key in ('stake','min_stake','max_stake','gale1_amount','gale2_amount'): result[key]=str(money(value[key]))
    result['capital']=str(money(value['capital'],1,1000000000))
    result['loss_stop_percent']=str(decimal_value(value['loss_stop_percent'],1,100,'auto_invalid_stop_percent'))
    result['capital_percent']=str(decimal_value(value['capital_percent'],'.01',100,'auto_invalid_amount_percent'))
    for key in ('gale1_multiplier','gale2_multiplier'): result[key]=str(decimal_value(value[key],'.01',1000,'auto_invalid_multiplier'))
    result['recovery_target']=str(money(value['recovery_target'],0,1000))
    low,high=Decimal(result['min_stake']),Decimal(result['max_stake'])
    if low>high or result['amount_mode']=='fixed' and not low<=Decimal(result['stake'])<=high: raise ValueError('auto_amount_bounds')
    if result['gale_amount_mode']=='fixed' and any(not low<=Decimal(result['gale'+str(stage)+'_amount'])<=high for stage in range(1,result['gale_levels']+1)): raise ValueError('auto_amount_bounds')
    return result

def migrate_settings(value):
    """Only file migration accepts the old schema; never turns recovery on implicitly."""
    if isinstance(value,dict) and set(value)==LEGACY_KEYS:
        migrated=dict(DEFAULT_AUTO,**value);migrated['gale_levels']=0
        return validate_auto(migrated),True
    if isinstance(value, dict) and value.get('gale_levels') == 2:
        saved = validate_auto(value, allow_legacy=True)
        return validate_auto(dict(saved, gale_levels=1)), True
    return validate_auto(value),False

def floor_for(reference,loss_percent): return Decimal(str(reference))*(1-Decimal(str(loss_percent))/100)

def capital_view(reference,balance,reserved,loss_percent,latched=False):
    reference=money(reference,1,1000000000);balance=money(balance,0,2000000000);reserved=money(reserved,0,1000)
    percent=decimal_value(loss_percent,1,100,'auto_invalid_stop_percent')
    if reserved>balance: raise ValueError('auto_insufficient_capital')
    equity=balance-reserved;floor=floor_for(reference,percent)
    drawdown=max(Decimal(0),(reference-equity)*100/reference)
    return {'basis':'LOCAL_PAPER_ONLY','reference_basis':'fixed_session_start_capital','equity_basis':'settled_balance_minus_open_reserved_stake_worst_case','reference_capital':str(reference),'balance':str(balance),'reserved':str(reserved),'equity':str(equity),'free_capital':str(equity),'floor':str(floor),'loss_stop_percent':str(percent),'drawdown_percent':str(drawdown),'stop_loss_triggered':bool(latched or drawdown>=percent),'broker_balance_read':False}

def amount_for(config,balance,stage=0,base=None,losses=Decimal(0),payout_bps=None):
    cfg=validate_auto(config)
    if type(stage) is not int or not 0<=stage<=cfg['gale_levels']: raise ValueError('auto_gale_disabled')
    if stage==0:
        amount=Decimal(cfg['stake']) if cfg['amount_mode']=='fixed' else (Decimal(str(balance))*Decimal(cfg['capital_percent'])/100).quantize(Decimal('.01'),rounding=ROUND_DOWN)
    elif cfg['gale_amount_mode']=='fixed': amount=Decimal(cfg['gale'+str(stage)+'_amount'])
    elif cfg['gale_amount_mode']=='multipliers':
        if base is None: raise ValueError('auto_cycle_base_required')
        amount=(Decimal(str(base))*Decimal(cfg['gale'+str(stage)+'_multiplier'])).quantize(Decimal('.01'),rounding=ROUND_UP)
    else:
        if type(payout_bps) is not int or not 7001<=payout_bps<=10000: raise ValueError('payout_unknown_or_below_minimum')
        amount=((Decimal(str(losses))+Decimal(cfg['recovery_target']))*10000/Decimal(payout_bps)).quantize(Decimal('.01'),rounding=ROUND_UP)
    if amount>1000: raise ValueError('auto_stage_amount_limit')
    if not Decimal(cfg['min_stake'])<=amount<=Decimal(cfg['max_stake']): raise ValueError('auto_amount_bounds')
    return amount

def preview(config,payout_bps=None):
    cfg=validate_auto(config);capital=Decimal(cfg['capital']);view=capital_view(capital,capital,0,cfg['loss_stop_percent']);stages=[];losses=Decimal(0);base=None
    for stage in range(cfg['gale_levels']+1):
        try:
            amount=amount_for(cfg,capital-losses,stage,base,losses,payout_bps)
            if stage==0: base=amount
            reason='auto_insufficient_capital' if losses+amount>capital else 'auto_loss_floor' if capital-losses-amount<Decimal(view['floor']) else None
            stages.append({'stage':stage,'amount':str(amount),'cumulative_exposure':str(losses+amount),'within_capital_and_stop':reason is None,'reason':reason});losses+=amount
        except ValueError as exc:
            stages.append({'stage':stage,'amount':None,'cumulative_exposure':None,'within_capital_and_stop':False,'reason':str(exc)});break
    complete=len(stages)==cfg['gale_levels']+1 and all(s['amount'] is not None for s in stages)
    return {'config':cfg,'capital':view,'stages':stages,'maximum_cycle_exposure':str(losses) if complete else None,'cycle_within_capital_and_stop':complete and all(s['within_capital_and_stop'] for s in stages),'payout_bps':payout_bps,'payout_is_winning_probability':False,'execution_enabled':False}
