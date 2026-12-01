"""Reproducible accelerated LOCAL synthetic engine run; never connects to a broker."""
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
from tempfile import TemporaryDirectory
import argparse,json,time
from .auto_paper import AutoPaper
from .auto_settings import DEFAULT_AUTO
from .alert_policy import DEFAULT_POLICY

def run(minutes=120,duration=60):
    start=datetime(2026,10,30,8,0,2,tzinfo=timezone.utc).timestamp();clock=[start];events=[];started=time.monotonic()
    policy=dict(DEFAULT_POLICY,analysis_mode='research',ml_enabled=False,entry_policy='next_minute',watchlist=['*'])
    with TemporaryDirectory(prefix='sniper-local-paper-') as d:
        engine=AutoPaper(lambda:(_ for _ in ()).throw(AssertionError('external provider must not be used')),lambda:policy,None,Path(d),events.append,lambda:clock[0],False)
        try:
            engine.start(dict(DEFAULT_AUTO,mode='paper_local',capital='100',stake='1',duration_seconds=duration,max_entries=0,runtime_seconds=0,gale_levels=0))
            for second in range(minutes*60+duration+70):
                clock[0]=start+second
                if second==minutes*60:engine.stop()
                engine.step()
                if second>=minutes*60 and not engine.active:break
            state=engine.status();engine.stop();closed=[t for t in state['trades'] if t['state'] in ('WIN','LOSS','DRAW')]
            expected=Decimal('100')+sum((Decimal(t['net']) for t in closed),Decimal(0));assert expected==Decimal(state['session']['balance']);assert len({t['id'] for t in closed})==len(closed)
            return {'basis':'LOCAL SYNTHETIC GENERATOR V42 / ACCELERATED SIMULATED CLOCK','synthetic':True,'broker_connected':False,'broker_orders':False,'telegram_transport':'local list only','source':'deterministic sinusoidal mock prices, no real-market observations','policy':state['session']['policy'],'duration_seconds':duration,'requested_simulated_minutes':minutes,'wall_seconds':round(time.monotonic()-started,3),'balance':state['session']['balance'],'net':state['session']['net'],'entries':state['session']['entries'],'closed':len(closed),'directions':sorted({t['vote'] for t in closed}),'results':{r:sum(t['state']==r for t in closed) for r in ('WIN','LOSS','DRAW')},'all_arithmetic_recomputed':True,'unique_trade_ids':True,'events':events,'trades':state['trades'],'active':state['active'],'claim':'Engineering demonstration only; no predictive edge or profit claim.'}
        finally:engine.close()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',required=True);parser.add_argument('--minutes',type=int,default=120);parser.add_argument('--duration',type=int,choices=(60,300),default=60);args=parser.parse_args()
    if not 1<=args.minutes<=1440:parser.error('minutes must be1..1440')
    target=Path(args.out)
    if target.exists():parser.error('choose a new output file; existing reports are preserved')
    result=run(args.minutes,args.duration);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k not in ('trades','events','policy')},indent=2))
if __name__=='__main__':main()
