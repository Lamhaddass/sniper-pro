"""Loopback-only local UI and bounded asynchronous CSV analysis jobs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import socket
from threading import BoundedSemaphore,Lock,Thread
from urllib.parse import unquote,urlsplit
from uuid import uuid4

from . import __version__
from .analysis import analyze,validate_request
from .workspace import WorkspaceManager
from .chart_binding import ChartBinding
from .live_feed import LiveFeed
from .telegram_alerts import TelegramAlerts,TelegramError
from .radar_timeframes import confirm_minute_signal
from .telegram_vault import TelegramVault
from .market_watch import MarketWatch
from .market_opportunities import RADAR_FILTER_VERSION, OpportunityMonitor, radar_coverage
from .outcomes import OutcomeBook
from .outcome_followup import OutcomeFollowup
from .ui_preferences import UIPreferences
from .analysis_preferences import AnalysisPreferences
from .payout_guard import PayoutGuard
from .auto_trade_channel import AutoTradeChannel
from .visual_mock import VisualMock
from .catalog_refresh import CatalogRefresh
from .pair_switch import PairSwitch
from .signal_rotation import SignalRotation
from .health_monitor import HealthMonitor, delivery_health
from .strategy_learning import StrategyLearning
from .duration_sync import DurationSync
from .smart_touch import SmartTouch
from .trade_observation import TradeObservation
from .touch_memory import TouchMemory

ASSETS=Path(__file__).parent/'assets'
MAX_REQUEST_BYTES=2_100_000
SECURITY_POLICY="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class BotState:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.runs=self.root/'runs'
        self.metadata=self.root/'state'
        self.runs.mkdir(parents=True,exist_ok=True)
        self.metadata.mkdir(parents=True,exist_ok=True)
        self.token=secrets.token_hex(32)
        self.lock=Lock()
        self.slots=BoundedSemaphore(2)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='local-csv-bot')
        self.jobs={}
        self.stopping=False
        self.ui_preferences=UIPreferences(self.root)
        self.analysis_preferences=AnalysisPreferences(self.root)
        self.workspace=WorkspaceManager(self.root)
        self.chart_binding=ChartBinding()
        self.trade_observation=TradeObservation(self.chart_binding)
        self.touch_memory=TouchMemory(self.chart_binding,self.root/'touch-memory.json')
        self.payout_guard=PayoutGuard(self.chart_binding,account_modes=('demo','real'));self.connection_lock=Lock()
        self.live_feed=LiveFeed(self.chart_binding,self.root/'browser-feed',self.payout_guard,account_modes=('demo','real'))
        self.market_watch=MarketWatch(self.chart_binding,self.root/'market-watch',self.payout_guard)
        self.opportunity_monitor=OpportunityMonitor(self.root/'opportunity-monitor')
        self.radar=OpportunityMonitor(self.root/'market-radar',source_scope='radar')
        self.radar_chart=ChartBinding()
        self.radar_catalog=[]
        self.radar_open=False
        self.catalog_refresh=CatalogRefresh()
        self.pair_switch=PairSwitch(self.pair_switch_inventory)
        self.health=HealthMonitor(self.root)
        self.pair_switch.health_event=self.health.observe
        self.signal_rotation=SignalRotation(self.root)
        self.duration_sync=DurationSync()
        self.chart_settings_lock=Lock()
        self.telegram=TelegramAlerts(self.workspace_analysis,self.root/'telegram',vault=TelegramVault(self.root/'telegram/private'),outcomes=OutcomeBook(self.root/'telegram',broker_history_only=True),live_guard=self.live_payout_allowed,serial_signals=True,analysis_prefs_provider=self.analysis_preferences.get,payout_provider=lambda asset,dur:self.payout_guard.check(asset,dur),radar_provider=lambda:self.radar.source_view(datetime.now(timezone.utc)) if self.radar_open else None,
                                     language_provider=lambda:self.ui_preferences.get()['language'])
        from .ai_trading import AITrading,ForecastHistory
        self.outcome_followup=OutcomeFollowup(self.telegram)
        self.radar_followup=OutcomeFollowup(self.telegram,source_scope='radar',work='live')
        self.radar_archive_followup=OutcomeFollowup(self.telegram,source_scope='radar',work='archive')
        self.telegram.radar_delivered=self.radar.record_delivery
        self.telegram.radar_review=self.radar.review_delivery
        self.telegram.radar_timing_held=self.radar.record_held_timing
        self.radar.evaluate_signal=self.telegram.evaluate_source
        self.telegram.health_event=self.health.observe
        self.telegram.foreground_switching=self.foreground_radar_switching
        self.telegram.timeframe_confirmation=confirm_minute_signal
        self.telegram.sync_session_chart=self.sync_session_chart
        self.telegram.ai_trading=AITrading(ForecastHistory(self.root/'ai-trading.sqlite3'))
        self.touch_guard=PayoutGuard(self.chart_binding,account_modes=('demo','real'))
        self.touch_feed=LiveFeed(self.chart_binding,self.root/'smart-touch/feed',self.touch_guard,account_modes=('demo','real'))
        self.smart_touch=SmartTouch(self.root/'smart-touch',self.chart_binding,lambda:self.touch_feed.overlay(self.chart_binding.summary([])),lambda:self.telegram.policy_config,self.touch_guard,timeframe_confirmation=confirm_minute_signal)
        self.auto_trade_channel=AutoTradeChannel(self.root/'auto-trade-telegram',self.smart_touch,
                                               lambda bot_id:self._different_bot(bot_id,self.telegram),
                                               presentation_provider=lambda:self.telegram.presentation,
                                               language_provider=self.telegram.language)
        self.telegram.identity_guard=lambda bot_id:self._different_bot(bot_id,self.auto_trade_channel.telegram)
        self.visual_mock=VisualMock(self.root/'visual-mock')
        from .auto_shadow import AutoShadowMode
        self._shadow_mode = AutoShadowMode(self)
        self.strategy_learning=StrategyLearning(self.root/'strategy-learning.sqlite3',self.telegram.outcomes.path)
        self.telegram.learning_guidance=self.strategy_learning.guidance
        for p in sorted(self.metadata.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:30]:
            if not re.fullmatch(r'[a-f0-9]{32}',p.stem):
                continue
            try:
                job=json.loads(p.read_text(encoding='utf-8'))
                required={'id','status','created_at','asset','kind','result','error'}
                if not isinstance(job,dict) or job.get('id')!=p.stem or not required.issubset(job) or job['status'] not in ('queued','running','complete','failed','interrupted'):
                    continue
                if job.get('status') in ('queued','running'):
                    job.update(status='interrupted',error={'code':'interrupted','detail':''})
                self.jobs[p.stem]=job
            except (ValueError,OSError):
                continue

    def _persist(self,job):
        target=self.metadata/f"{job['id']}.json"
        temp=target.with_suffix('.tmp')
        temp.write_text(json.dumps(job,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        temp.replace(target)

    def submit(self,payload):
        if not isinstance(payload,dict):raise ValueError('request_must_be_object')
        payload=dict(payload);requested=payload.pop('workspace_binding',None)
        cfg,_,data=validate_request(payload)
        binding=self.chart_binding.bind(requested,cfg,data)
        if self.stopping or not self.slots.acquire(blocking=False):
            raise RuntimeError('busy')
        job={'id':uuid4().hex,'status':'queued','created_at':datetime.now(timezone.utc).isoformat(),
             'asset':data['asset'],'kind':data['kind'],'result':None,'error':None}
        if binding:job['workspace_binding']=binding
        try:
            with self.lock:
                self.jobs[job['id']]=job
                self._persist(job)
            self.executor.submit(self._run,job['id'],payload)
        except Exception:
            self.slots.release()
            raise
        return job['id']

    def _run(self,job_id,payload):
        try:
            with self.lock:
                self.jobs[job_id]['status']='running'
                self._persist(self.jobs[job_id])
            binding=self.jobs[job_id].get('workspace_binding')
            result=analyze(payload,self.runs/job_id,binding=binding) if binding else analyze(payload,self.runs/job_id)
            with self.lock:
                self.jobs[job_id].update(status='complete',result=result)
                self._persist(self.jobs[job_id])
        except (ValueError,ArithmeticError) as exc:
            with self.lock:
                self.jobs[job_id].update(status='failed',error={'code':'invalid_data','detail':str(exc)[:500]})
                self._persist(self.jobs[job_id])
        except Exception:
            with self.lock:
                self.jobs[job_id].update(status='failed',error={'code':'processing_failed','detail':''})
                self._persist(self.jobs[job_id])
        finally:
            self.slots.release()

    def get(self,job_id):
        with self.lock:
            value=self.jobs.get(job_id)
            return json.loads(json.dumps(value)) if value else None

    def history(self):
        with self.lock:
            return [{k:job[k] for k in ('id','status','created_at','asset','kind')}
                    for job in sorted(self.jobs.values(),key=lambda j:j['created_at'],reverse=True)[:20]]

    @staticmethod
    def _different_bot(bot_id,*peers):
        return all(bot_id!=peer.bot_id and (not peer.vault or bot_id not in peer.vault.bot_ids()) for peer in peers)

    @staticmethod
    def verify_new_bot_token(telegram,token):
        if isinstance(token,str) and re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{30,100}',token) and telegram.identity_guard:
            if not telegram.identity_guard(int(token.split(':',1)[0])):
                raise TelegramError('telegram_separate_bot_required')

    def close(self):
        self.stopping=True
        self.strategy_learning.close()
        self.visual_mock.close()
        self.auto_trade_channel.close()
        self.telegram.close()
        self.executor.shutdown(wait=True,cancel_futures=False)

    def workspace_analysis(self):
        with self.lock:jobs=list(self.jobs.values())
        now=datetime.now(timezone.utc)
        value=self.live_feed.overlay(self.chart_binding.summary(jobs,now),now);value['watch_views']=self.market_watch.views(now)
        return value

    def strategy_status(self):
        """Expose the same final decision consumed by Telegram and Market Analysis."""
        view=self.workspace_analysis();source=view.get('snapshot');now=datetime.now(timezone.utc)
        policy=self.telegram.policy_active
        if self.analysis_preferences.get().get('engine')=='ai-auto':
            policy=policy or self.telegram.policy_config
        final=self.telegram.evaluate_source(source,view,now,policy) if source and policy else None
        final_analysis=None
        if final:
            intelligence=source.get('intelligence') or {}
            final_analysis={
                'timestamp':now.isoformat(),'asset':final.get('asset'),
                'baseline_decision':source.get('decision'),
                'market_regime':(intelligence.get('regime') or {}).get('state'),
                'decision':final.get('decision'),
                'ai_trading':final.get('ai_trading'),
                'strategy_source':final.get('strategy_source'),
            }
        shadow=self._shadow_mode if hasattr(self,'_shadow_mode') else None
        return {'enabled':self.analysis_preferences.get().get('engine')=='ai-auto',
                'final_analysis':final_analysis,
                'learning_guidance':final.get('learning_guidance') if final else None,
                'shadow_diagnostic':shadow.get_last_analysis() if shadow else None,
                'execution_enabled':False}

    def sync_session_chart(self, seconds, chart):
        if not chart.get('fresh') or chart.get('state')!='observed':
            return
        job=self.duration_sync.status()
        if job.get('state') in ('queued','running') or self.pair_switch.status().get('state') in ('queued','running'):
            return
        if job.get('seconds')==seconds and datetime.now(timezone.utc).timestamp()-job['requested_at']<45:
            return
        quote=self.payout_guard.status().get('quote') or {}
        if chart.get('step_seconds')==seconds and quote.get('duration_seconds')==seconds:
            return
        with self.chart_settings_lock:
            try:self.duration_sync.request({'seconds':seconds})
            except ValueError:pass

    def live_payout_allowed(self,snapshot):
        if (snapshot.get('data',{}).get('workspace_binding') or {}).get('source_scope')=='radar':
            return self.radar_open and self.radar.allows(snapshot,datetime.now(timezone.utc))
        if self.duration_sync.status()['state'] in ('queued','running'):return False
        return self.payout_guard.check(snapshot['asset'],snapshot.get('alert_policy',{}).get('duration_seconds',snapshot['assumptions']['step_seconds']))['allowed']

    def foreground_radar_switching(self):
        job = self.pair_switch.status()
        return job['state'] == 'running' and job.get('radar_expires_at', 0) > datetime.now(timezone.utc).timestamp()

    def pair_switch_inventory(self):
        primary=self.market_watch.inventory()['pairs']
        return {'pairs':tuple(dict.fromkeys([*primary,*self.radar_catalog]))}

    def health_status(self):
        self.pair_switch.status()
        tg=self.telegram
        if tg.lock.acquire(blocking=False):
            try:
                channel=tg.channel_status()
                statuses=[
                    ('bot', bool(tg.api and tg.chat_id), tg.enabled, tg.last),
                    ('channel', channel['configured'], channel['enabled'], channel['state']),
                ]
                for target, configured, enabled, state in statuses:
                    if state in ('telegram_api_accepted', 'telegram_api_accepted_text_fallback',
                                 'telegram_channel_api_accepted', 'telegram_channel_test_accepted'):
                        health='healthy' if enabled else 'paused'
                    elif state in ('telegram_rate_limited', 'telegram_delivery_unknown', 'telegram_invalid_response',
                                   'telegram_bad_request', 'telegram_forbidden', 'telegram_unauthorized',
                                   'telegram_local_error', 'telegram_redirect_rejected'):
                        health=delivery_health(state)
                    else:
                        health='waiting' if enabled else 'paused' if configured else 'unconfigured'
                    self.health.observe(target,health)
            finally:
                tg.lock.release()
        return self.health.snapshot()

    def claim_pair_switch(self):
        with self.chart_settings_lock:
            task=self.pair_switch
            self.signal_rotation.last_poll=datetime.now(timezone.utc).timestamp()
            pending=task.claim()
            if pending:
                if pending.get('rotation_from') and not self.signal_rotation.enabled:
                    task.cancel(rotation_only=True)
                    return None
                return pending
            if not self.signal_rotation.enabled or self.stopping:
                return None
            if task.status()['state']=='running' or self.duration_sync.status()['state'] in ('queued','running'):
                return None
            with self.smart_touch.lock:
                self.smart_touch._expire_job()
                touch=self.smart_touch.job or {}
                if touch.get('state') in ('queued','running'):
                    self.signal_rotation.hold('waiting_touch')
                    return None
            now=datetime.now(timezone.utc)
            chart=self.chart_binding.view(now) or {}
            if not chart.get('fresh') or chart.get('state')!='observed' or chart.get('account_mode') not in ('demo','real'):
                self.signal_rotation.hold('waiting_chart')
                return None
            active=chart['asset']+(' (OTC)' if chart['otc'] else '') if chart.get('asset') else '__UNRECOGNIZED_VISIBLE_ASSET__'
            tg=self.telegram
            policy=tg.effective_policy(now)
            if not policy:
                return None
            diagnostic=dict(tg.pair_diagnostics.get(active,{}))
            force_after_loss=False
            if tg.lock.acquire(blocking=False):
                try:
                    session=tg.signal_control.status()['session']
                    session_id=(session or {}).get('id')
                    entry=tg.outcomes.chart_signal_entry(
                        tg.profile_id,tg.bot_id,session_id,chart,active,now) if not tg.outcomes.error else None
                    if entry:
                        self.signal_rotation.hold('waiting_signal_entry',entry)
                        return None
                    if not tg.outcomes.error:
                        deadline=tg.outcomes.chart_outcome_hold(tg.profile_id,tg.bot_id,session_id,chart,active,now)
                        if deadline:
                            self.signal_rotation.hold('waiting_signal_outcome',deadline)
                            return None
                    if self.radar_open and not tg.outcomes.error:
                        receipt=tg.outcomes.radar_chart_candidate(
                            tg.profile_id,tg.bot_id,session_id,chart,policy,now)
                        candidate=self.signal_rotation.radar_target(
                            [receipt],self.pair_switch_inventory()['pairs'],active,now.timestamp()) if receipt else None
                        if candidate:
                            task.request({'asset':candidate['asset']},rotation_from=active,
                                         duration_seconds=policy['duration_seconds'],
                                         allow_unrecognized_current=not chart.get('asset'),
                                         radar_expires_at=candidate['expires_at'])
                            return task.claim()
                    window=tg.signal_window(now) if tg.enabled else None
                    force_after_loss=bool(window and window.get('state')=='alert_rotate_after_loss')
                finally:
                    tg.lock.release()
            else:
                dispatch=tg.last_dispatch or {}
                if dispatch.get('asset')==active:
                    if dispatch.get('state')=='sending':
                        return None
                    if dispatch.get('state')=='telegram_api_accepted' and dispatch.get('entry_at'):
                        entry=datetime.fromisoformat(dispatch['entry_at'])
                        if now<entry:
                            self.signal_rotation.hold('waiting_signal_entry',entry.timestamp())
                            return None
            expiry=policy['duration_seconds']
            payout='payout_unknown' if force_after_loss or not chart.get('asset') else self.payout_guard.check(active,expiry,now)['reason']
            with self.market_watch.lock:
                price_names={name for (name,period),row in self.market_watch.live.items()
                             if period==chart['step_seconds'] and 0<=now.timestamp()-row['last_tick']<10}
            target=self.signal_rotation.choose(
                now=now.timestamp(),chart=chart,current=active,inventory=self.market_watch.inventory(now)['pairs'],
                watchlist=policy.get('watchlist'),diagnostic=diagnostic,payout=payout,recent_prices=price_names)
            if target:
                task.request({'asset':target},rotation_from=active if chart.get('asset') else None,
                             duration_seconds=expiry,allow_unrecognized_current=not chart.get('asset'))
                return task.claim()
            return None

    def market_overview(self,preview=None):
        now=datetime.now(timezone.utc);value=self.workspace_analysis();config=self.telegram.effective_policy(now)
        if preview is not None:config=preview
        elif not self.telegram.policy_active:config=dict(config,analysis_mode=config.get('analysis_mode','research'),watchlist=config.get('watchlist',['*']),entry_policy=config.get('entry_policy','next_minute'),ml_enabled=config.get('ml_enabled',False))
        selected_chart=value.get('chart') or {}
        selected_market=(selected_chart.get('asset'),selected_chart.get('otc'))
        views=[value]+[view for view in value['watch_views']
                       if ((view.get('chart') or {}).get('asset'),(view.get('chart') or {}).get('otc'))!=selected_market]
        seen=set();pairs=[]
        for view in views:
            s=view.get('snapshot');c=view.get('chart') or {};asset=c.get('asset');name=asset+(' (OTC)' if c.get('otc') else '') if asset else None
            if not name or name in seen:continue
            payout=self.payout_guard.check(name,config['duration_seconds'])
            if not payout['allowed']:s=None
            if s:seen.add(name)
            data=(s or view.get('raw_source') or {}).get('data') or {}
            observed=bool(view.get('raw_price_connected') or view.get('price_feed_connected'))
            kind='unavailable'
            if observed and (data.get('kind')=='synthetic' or (data.get('capture') or {}).get('synthetic') is True):kind='simulated'
            elif observed and data.get('kind')=='quotex-browser-observed' and (data.get('capture') or {}).get('synthetic') is False:kind='broker_observed'
            elif observed and data.get('kind')=='quotex-tick-observed' and (data.get('capture') or {}).get('synthetic') is False:kind='tick_observed'
            elif observed and data.get('kind')=='quotex-history-observed' and (data.get('capture') or {}).get('synthetic') is False:kind='history_observed'
            feed=view.get('feed') or {};capture=data.get('capture') or {}
            last_price=(view.get('raw_source') or {}).get('last_price') if kind in ('broker_observed','tick_observed','history_observed') else None
            provenance={'origin':c.get('page_origin'),'last_tick':feed.get('last_tick') if kind!='history_observed' or last_price is not None else None,'received_at':feed.get('received_at'),'schema':capture.get('schema'),'adapter_sha256':capture.get('adapter_sha256'),'independently_verified':capture.get('independently_verified') is True} if kind!='unavailable' and kind!='simulated' else None
            price_observed=observed and kind!='unavailable' and (kind!='history_observed' or last_price is not None)
            final_snapshot=self.telegram.evaluate_source(s,view,now,config) if s else None
            pairs.append({'asset':name,'connected':view.get('price_feed_connected',False) and payout['allowed'],'price_observed':price_observed,'payout':payout,'chart_period':c.get('step_seconds'),'account_mode':c.get('account_mode') if c.get('fresh') and c.get('state')=='observed' else 'unknown','data_status':kind,
                          'snapshot':final_snapshot,'observed_chart':(view.get('observed_chart') or (s.get('chart',[]) if s else [])) if view.get('raw_price_connected') or s else [],'live':view.get('live') if view.get('raw_price_connected') or s else None,'last_price':last_price,'source_state':view.get('state'),'source_error':feed.get('error'),'price_provenance':provenance})
        from .signal_presentation import card_model
        for pair in pairs:
            try:pair['presentation']=card_model(pair['snapshot'],self.telegram.presentation) if pair['snapshot'] and pair['connected'] else None
            except ValueError:pair['presentation']=None
        distinct={}
        for pair in pairs:
            current=distinct.get(pair['asset'])
            if current is None or (pair['connected'],pair['price_observed'],len(pair['observed_chart']))>(current['connected'],current['price_observed'],len(current['observed_chart'])):
                distinct[pair['asset']]=pair
        inventory=self.market_watch.inventory();inventory['refresh']=self.catalog_refresh.status()
        chart=value.get('chart') or {};observed=chart.get('fresh') and chart.get('state')=='observed' and chart.get('account_mode') in ('demo','real')
        account={'mode':chart['account_mode'],'observed_at':chart['received_at'],'context_id':chart['context_id']} if observed else {'mode':'unknown','observed_at':None,'context_id':None}
        active_pair=chart['asset']+(' (OTC)' if chart['otc'] else '') if observed and chart.get('asset') else None
        response={'inventory':inventory,'pairs':list(distinct.values()),'account':account,'active_pair':active_pair,'rotation':self.signal_rotation.status(),'preview':preview is not None or not self.telegram.policy_active,'active_config':self.telegram.policy_active,'signal_execution':False,'server_time':datetime.now(timezone.utc).isoformat()}
        if preview is None:
            radar_config=self.telegram.effective_policy(now)
            response['market_opportunities']=(self.radar.scan({'chart':self.radar_chart.view(now)},radar_config,self.payout_guard,now)
                if self.radar_open else self.opportunity_monitor.scan(value,config,self.payout_guard,now))
            research_chart = self.radar_chart.view(now) if self.radar_open else chart
            response['market_opportunities']['learning_guidance'] = self.strategy_learning.guidance(
                (research_chart or {}).get('account_mode'), config.get('duration_seconds'))
            if self.radar_open:
                response['market_opportunities']['coverage'] = radar_coverage(
                    self.root/'workspace'/'radar-coverage.json', now, config['duration_seconds'],
                    (research_chart or {}).get('account_mode'))
        return response


class BotHandler(BaseHTTPRequestHandler):
    server_version='LocalCSVBot'

    def log_message(self,*args):
        pass  # No CSV content, source labels, credentials, or token in logs.

    def _host_allowed(self):
        port=self.server.server_address[1]
        return self.headers.get('Host') in (f'127.0.0.1:{port}',f'localhost:{port}')

    def _response(self,status,body,content_type='application/json; charset=utf-8',download=None,report=False):
        if isinstance(body,(dict,list)):
            body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode('utf-8')
        elif isinstance(body,str):
            body=body.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'" if report else SECURITY_POLICY)
        if download:
            self.send_header('Content-Disposition',f'attachment; filename="{download}"')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            pass

    def do_GET(self):
        if not self._host_allowed():
            return self._response(421,{'error':'invalid_host'})
        path=unquote(urlsplit(self.path).path)
        if path=='/':
            html=(ASSETS/'index.html').read_text(encoding='utf-8').replace('__LOCAL_TOKEN__',self.server.bot.token)
            return self._response(200,html,'text/html; charset=utf-8')
        if path=='/visual-mock':
            html=(ASSETS/'visual-mock.html').read_text(encoding='utf-8').replace('__LOCAL_TOKEN__',self.server.bot.token)
            return self._response(200,html,'text/html; charset=utf-8')
        if path=='/assets/visual-recognition.cjs':
            return self._response(200,(ASSETS.parent.parent/'desktop/visual-recognition.cjs').read_bytes(),'text/javascript; charset=utf-8')
        if path in ('/assets/visual-mock.js','/assets/visual-mock.css'):
            filename=path.rsplit('/',1)[-1]
            return self._response(200,(ASSETS/filename).read_bytes(),'text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8')
        if path in ('/assets/app.js','/assets/smart-touch.js','/assets/style.css','/assets/icons.css','/assets/locales.json','/assets/sniper-logo.png'):
            filename=path.rsplit('/',1)[-1]
            kind={'.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.json':'application/json; charset=utf-8','.png':'image/png'}[Path(filename).suffix]
            return self._response(200,(ASSETS/filename).read_bytes(),kind)
        if path=='/api/ui/preferences':return self._response(200,self.server.bot.ui_preferences.get())
        if path=='/api/workspace/analysis-engine':return self._response(200,self.server.bot.analysis_preferences.get())
        if path=='/api/auto/strategy/status':
            return self._response(200,self.server.bot.strategy_status())
        if path=='/api/status':
            return self._response(200,{'version':__version__,'mode':'LOCAL_RESEARCH_READ_ONLY','network_feed':bool(self.server.bot.workspace_analysis().get('price_feed_connected')),'execution_enabled':False,
                                       'jobs':self.server.bot.history(),'stopping':self.server.bot.stopping,'workspace':self.server.bot.workspace.status()})
        if path=='/api/workspace/analysis':
            return self._response(200,self.server.bot.workspace_analysis())
        if path=='/api/workspace/radar/comparison':
            telegram=self.server.bot.telegram
            with telegram.lock:
                comparison=telegram.outcomes.radar_comparison(RADAR_FILTER_VERSION)
            return self._response(200,comparison)
        if path=='/api/workspace/radar/learning':
            try:
                learning=self.server.bot.radar.learning.summary(datetime.now(timezone.utc))
                return self._response(200,{**learning,'signal_reports':self.server.bot.strategy_learning.status()})
            except (OSError,sqlite3.Error):return self._response(503,{'error':'radar_study_unavailable'})
        if path=='/api/workspace/strategy-learning':
            bot=self.server.bot
            report=bot.strategy_learning.status(include_history=True)
            try:report['entry_timing_followups']=bot.radar.learning.timing_followups(datetime.now(timezone.utc))
            except (OSError,sqlite3.Error,ValueError):report['entry_timing_followups']=None
            return self._response(200,report)
        if path=='/api/market/overview':return self._response(200,self.server.bot.market_overview())
        match=re.fullmatch(r'/api/jobs/([a-f0-9]{32})',path)
        if match:
            job=self.server.bot.get(match[1])
            return self._response(200,job) if job else self._response(404,{'error':'not_found'})
        match=re.fullmatch(r'/runs/([a-f0-9]{32})/(snapshot\.json|input\.csv|backtest/(?:report\.html|report\.json|trades\.csv|signals\.jsonl))',path)
        if match:
            job_id,relative=match.groups()
            job=self.server.bot.get(job_id)
            if not job or job['status']!='complete':
                return self._response(404,{'error':'not_found'})
            target=self.server.bot.runs/job_id/relative
            if not target.is_file():
                return self._response(404,{'error':'not_found'})
            is_html=target.suffix=='.html'
            kind='text/html; charset=utf-8' if is_html else ('text/csv; charset=utf-8' if target.suffix=='.csv' else 'application/json; charset=utf-8')
            if target.suffix=='.jsonl':
                kind='application/x-ndjson; charset=utf-8'
            return self._response(200,target.read_bytes(),kind,download=None if is_html else target.name,report=is_html)
        return self._response(404,{'error':'not_found'})

    def do_POST(self):
        if not self._host_allowed():
            self._discard_small_body()
            return self._response(421,{'error':'invalid_host'})
        expected=f"http://{self.headers.get('Host')}"
        token=self.headers.get('X-Local-Token','')
        if self.headers.get('Origin')!=expected or len(token)!=64 or not token.isascii() or not secrets.compare_digest(token,self.server.bot.token):
            self._discard_small_body()
            return self._response(403,{'error':'local_session_required'})
        if self.headers.get('Transfer-Encoding'):
            return self._response(400,{'error':'unsupported_transfer'})
        if self.headers.get('Content-Type','').split(';')[0].strip()!='application/json':
            self._discard_small_body()
            return self._response(415,{'error':'json_required'})
        try:
            length=int(self.headers.get('Content-Length','-1'))
        except ValueError:
            return self._response(400,{'error':'invalid_length'})
        if not 0<=length<=MAX_REQUEST_BYTES:
            return self._response(413,{'error':'request_too_large'})
        try:
            payload=json.loads(self.rfile.read(length).decode('utf-8'))
        except (ValueError,UnicodeDecodeError):
            return self._response(400,{'error':'invalid_json'})
        path=urlsplit(self.path).path
        if path=='/api/workspace/health':
            bot=self.server.bot
            if payload=={}:
                return self._response(200,bot.health_status())
            try:bot.health.desktop(payload)
            except ValueError:return self._response(400,{'error':'invalid_health_observation'})
            return self._response(200,{'accepted':True})
        if path=='/api/market/overview' and payload=={}:
            overview=self.server.bot.market_overview()
            overview['account']['cash']=self.server.bot.smart_touch.observed_balance(overview['account']['context_id'])
            return self._response(200,overview)
        if path=='/api/workspace/trades/status' and payload=={}:
            return self._response(200,self.server.bot.trade_observation.status())
        if path=='/api/workspace/trades':
            try:return self._response(200,self.server.bot.trade_observation.update(payload))
            except (ValueError,TypeError):return self._response(400,{'error':'invalid_trade_observation'})
        if path=='/api/workspace/touch-memory/status' and payload=={}:
            return self._response(200,self.server.bot.touch_memory.status())
        if path in ('/api/workspace/touch-memory/settings','/api/workspace/touch-memory/observe'):
            memory=self.server.bot.touch_memory
            try:
                if path.endswith('/observe'):result=memory.observe(payload)
                elif isinstance(payload,dict) and set(payload)=={'enabled'}:result=memory.settings(payload['enabled'])
                else:raise ValueError('invalid_touch_memory')
            except ValueError as exc:return self._response(400,{'error':str(exc)})
            return self._response(200,result)
        if path in ('/api/workspace/duration-sync/request','/api/workspace/duration-sync/status','/api/workspace/duration-sync/claim','/api/workspace/duration-sync/finish','/api/workspace/duration-sync/cancel'):
            try:
                task=self.server.bot.duration_sync
                if path.endswith('/request'):
                    with self.server.bot.chart_settings_lock:
                        if payload=={'apply_chart_settings':True} and type(payload['apply_chart_settings']) is bool:
                            settings=self.server.bot.smart_touch.chart_settings_request()
                            result=task.request({'seconds':settings['seconds']},settings=settings)
                        else:result=task.request(payload)
                elif path.endswith('/finish'):
                    result=task.finish(payload)
                elif payload!={}:raise ValueError('duration_sync_invalid')
                elif path.endswith('/claim'):result={'job':task.claim()}
                elif path.endswith('/cancel'):result=task.cancel()
                else:result=task.status()
                return self._response(200,result)
            except ValueError as exc:return self._response(400,{'error':str(exc)[:100]})
        if path=='/api/workspace/analysis-engine':
            if not isinstance(payload,dict) or not payload or not set(payload).issubset({'engine','delivery_mode','live_approved'}):
                return self._response(400,{'error':'invalid_analysis_engine_request'})
            try:
                result=self.server.bot.analysis_preferences.set(payload)
                shadow=self.server.bot._shadow_mode
                shadow.disable()
                return self._response(200,result)
            except ValueError as exc:return self._response(400,{'error':str(exc)})
        if path=='/api/workspace/signal-rotation':
            if not isinstance(payload,dict) or set(payload)!={'enabled'}:
                return self._response(400,{'error':'invalid_signal_rotation'})
            bot=self.server.bot
            try:
                with bot.chart_settings_lock:
                    result=bot.signal_rotation.settings(payload['enabled'])
                    if not result['enabled']:bot.pair_switch.cancel(rotation_only=True)
                return self._response(200,result)
            except (ValueError,OSError):
                return self._response(400,{'error':'invalid_signal_rotation'})
        if path in ('/api/workspace/pair-switch/request','/api/workspace/pair-switch/status','/api/workspace/pair-switch/claim','/api/workspace/pair-switch/finish','/api/workspace/pair-switch/cancel'):
            try:
                task=self.server.bot.pair_switch
                if path.endswith('/request'):result=task.request(payload,duration_seconds=(self.server.bot.telegram.policy_active or self.server.bot.telegram.policy_config)['duration_seconds'])
                elif path.endswith('/finish'):
                    result=task.finish(payload)
                    if (result.get('rotation_from') and result['state']=='failed'
                            and result['reason'] in ('unavailable','not_found')):
                        self.server.bot.signal_rotation.mark_failed(result['asset'],datetime.now(timezone.utc).timestamp())
                elif payload!={}:raise ValueError('pair_switch_invalid')
                elif path.endswith('/claim'):result={'job':self.server.bot.claim_pair_switch()}
                elif path.endswith('/cancel'):result=task.cancel()
                else:
                    bot=self.server.bot
                    if not bot.signal_rotation.enabled:task.cancel(rotation_only=True)
                    result=task.status()
                return self._response(200,result)
            except ValueError as exc:return self._response(400,{'error':str(exc)[:100]})
        if path in ('/api/smart-touch/status','/api/smart-touch/configure','/api/smart-touch/arm','/api/smart-touch/prepare','/api/smart-touch/claim','/api/smart-touch/finish','/api/smart-touch/stop','/api/workspace/account'):
            touch=self.server.bot.smart_touch
            try:
                if path=='/api/workspace/account':result=touch.update_account(payload)
                elif path.endswith('/configure'):
                    with self.server.bot.chart_settings_lock:
                        result=touch.configure(payload)
                        self.server.bot.duration_sync.cancel_settings()
                elif path.endswith('/prepare'):
                    if not isinstance(payload,dict) or set(payload)!={'plan_id'}:raise ValueError('touch_invalid_request')
                    with self.server.bot.chart_settings_lock:
                        if self.server.bot.duration_sync.status()['state'] in ('queued','running'):raise ValueError('touch_busy')
                        result=touch.request(payload['plan_id'])
                elif path.endswith('/arm'):
                    with self.server.bot.chart_settings_lock:
                        if self.server.bot.duration_sync.status()['state'] in ('queued','running'):raise ValueError('touch_busy')
                        result=touch.arm_preparation(payload)
                elif path.endswith('/finish'):result=touch.finish(payload)
                elif payload!={}:raise ValueError('touch_invalid_request')
                elif path.endswith('/claim'):
                    with self.server.bot.chart_settings_lock:
                        blocked=self.server.bot.duration_sync.status()['state'] in ('queued','running') or self.server.bot.pair_switch.status()['state'] in ('queued','running')
                        result={'job':None if blocked else touch.claim()}
                elif path.endswith('/stop'):
                    with self.server.bot.chart_settings_lock:
                        result=touch.stop()
                        self.server.bot.duration_sync.cancel_settings()
                else:result=touch.status()
                return self._response(200,result)
            except (ValueError,OSError) as exc:return self._response(400,{'error':str(exc)[:100]})
        if path in ('/api/workspace/catalog/request','/api/workspace/catalog/claim','/api/workspace/catalog/finish'):
            try:
                if path.endswith('/finish'):result=self.server.bot.catalog_refresh.finish(payload)
                elif payload!={}:raise ValueError('invalid_catalog_request')
                elif path.endswith('/request'):result=self.server.bot.catalog_refresh.request()
                else:result={'job':self.server.bot.catalog_refresh.claim(),'inventory':self.server.bot.market_watch.inventory()}
                return self._response(200,result)
            except ValueError as exc:return self._response(400,{'error':str(exc)[:100]})
        if path.startswith('/api/visual-mock/'):
            if path not in {'/api/visual-mock/'+name for name in ('status','start','seek','place','settle','stop')}:return self._response(400,{'error':'visual_invalid_request'})
            try:return self._response(200,self.server.bot.visual_mock.dispatch(path.rsplit('/',1)[-1],payload))
            except (ValueError,OSError) as exc:return self._response(400,{'error':str(exc)[:120]})
        if path=='/api/ui/preferences':
            try:return self._response(200,self.server.bot.ui_preferences.set(payload))
            except ValueError:return self._response(400,{'error':'invalid_ui_preferences'})
        if path=='/api/market/preview':
            from .alert_policy import validate_policy
            try:config=validate_policy(payload)
            except ValueError as exc:return self._response(400,{'error':str(exc)})
            return self._response(200,self.server.bot.market_overview(config))
        if path.startswith('/api/auto-trade/telegram/'):
            bot=self.server.bot
            channel=bot.auto_trade_channel
            action=path.removeprefix('/api/auto-trade/telegram/')
            if not isinstance(payload,dict):return self._response(400,{'error':'telegram_invalid_settings'})
            try:
                if action=='verify' and set(payload)=={'token'}:
                    with bot.connection_lock:
                        bot.verify_new_bot_token(channel.telegram,payload['token'])
                        result=channel.verify(payload['token'])
                elif action=='settings' and set(payload)=={'enabled'}:
                    result=channel.settings(payload['enabled'])
                elif action=='test' and set(payload) in (set(),{'period_seconds'}):
                    result=channel.test_message(payload.get('period_seconds',60))
                elif payload=={} and action in ('pair','renew-pair','status'):
                    if action=='pair':channel.telegram.pair()
                    elif action=='renew-pair':channel.telegram.renew_pair()
                    result=channel.status()
                else:return self._response(400,{'error':'auto_channel_command_rejected'})
            except TelegramError as exc:return self._response(400,{'error':exc.code})
            return self._response(200,result)
        if path.startswith('/api/telegram/'):
            if not isinstance(payload,dict):return self._response(400,{'error':'telegram_invalid_settings'})
            tg=self.server.bot.telegram
            try:
                if path=='/api/telegram/connect' and set(payload) in ({'token'},{'token','label'}):
                    with self.server.bot.connection_lock:
                        self.server.bot.verify_new_bot_token(tg,payload['token'])
                        result=tg.connect(payload['token'],payload.get('label'))
                elif path=='/api/telegram/select-profile' and set(payload)=={'id'}:
                    with self.server.bot.connection_lock:result=tg.select_profile(payload['id'])
                elif path=='/api/telegram/delete-profile' and set(payload)=={'id'}:result=tg.delete_profile(payload['id'])
                elif path=='/api/telegram/arm-batch' and set(payload)=={'limit','payout','pause_after'}:result=tg.arm_batch(**payload)
                elif path=='/api/telegram/settings' and set(payload)=={'enabled','include_abstentions'}:
                    if payload['enabled'] is True and tg.policy_active is None:raise TelegramError('alert_confirmation_required')
                    result=tg.settings(**payload)
                elif path=='/api/telegram/confirm-policy':result=tg.confirm_policy(payload)
                elif path=='/api/telegram/confirm-session':result=tg.confirm_session(payload)
                elif path=='/api/telegram/status' and payload=={}:result=tg.status()
                elif path=='/api/telegram/session-program':result=tg.program_settings(payload)
                elif path=='/api/telegram/entry-cancellation':result=tg.entry_cancellation_settings(payload)
                elif path=='/api/telegram/channel/verify' and set(payload)=={'channel'}:result=tg.configure_channel(payload['channel'])
                elif path=='/api/telegram/channel/settings' and set(payload)=={'enabled'}:result=tg.channel_settings(payload['enabled'])
                elif path=='/api/telegram/channel/test' and payload=={}:result=tg.test_channel()
                elif path=='/api/telegram/presentation':result=tg.set_presentation(payload)
                elif path=='/api/telegram/card-preview' and set(payload)=={'period_seconds'}:return self._response(200,tg.preview_card(payload['period_seconds']),'image/png')
                elif path=='/api/telegram/renew-pair' and payload=={}:result=tg.renew_pair()
                elif path=='/api/telegram/pair' and payload=={}:result=tg.pair()
                elif path=='/api/telegram/test' and payload=={}:result=tg.test_message()
                elif path=='/api/telegram/test' and set(payload)=={'period_seconds'}:result=tg.test_message(payload['period_seconds'])
                elif path=='/api/telegram/disconnect' and payload=={}:
                    tg.settings(False,False)
                    with tg.lock:tg.api=None;tg.chat_id=None;tg.code=None;tg.username=None;tg.bot_id=None
                    result=tg.status()
                elif path=='/api/telegram/resolve-unresolved' and isinstance(payload,dict) and 'cycle_id' in payload:
                    result=tg.resolve_unresolved(payload['cycle_id'],payload.get('resolution','RESOLVED_LOSS'),payload.get('note','manual_recovery'),payload.get('operator','owner'))
                else:return self._response(400,{'error':'telegram_invalid_settings'})
            except TelegramError as exc:return self._response(400,{'error':exc.code})
            return self._response(200,result)
        if path=='/api/workspace/payout':
            errors=[];result=None
            for guard in (self.server.bot.payout_guard,self.server.bot.touch_guard):
                try:
                    value=guard.update(payload)
                    if guard is self.server.bot.payout_guard:result=value
                except ValueError as exc:errors.append(str(exc))
            if errors:return self._response(400,{'error':errors[0]})
            self.server.bot.telegram.notify();return self._response(200,result)
        if path=='/api/workspace/candles':
            touch_result=None
            try:touch_result=self.server.bot.touch_feed.update(payload)
            except ValueError:pass
            try:result=self.server.bot.live_feed.update(payload)
            except ValueError as exc:
                if touch_result is not None:result=dict(touch_result,scope='smart_touch_read_only')
                else:return self._response(400,{'error':str(exc)[:100]})
            if result.get('recomputed'):self.server.bot.telegram.notify()
            return self._response(200,result)
        if path=='/api/workspace/watch':
            try:result=self.server.bot.market_watch.update(payload)
            except ValueError as exc:
                self.server.bot.market_watch.invalidate();return self._response(400,{'error':str(exc)[:100]})
            if result.get('recomputed'):self.server.bot.telegram.notify()
            return self._response(200,result)
        if path=='/api/workspace/pairs':
            try:return self._response(200,self.server.bot.market_watch.observe_pairs(payload))
            except ValueError as exc:return self._response(400,{'error':str(exc)})
        if path in ('/api/workspace/opportunities/settings','/api/workspace/opportunities/observation'):
            bot=self.server.bot
            monitor=bot.radar if bot.radar_open else bot.opportunity_monitor
            try:
                result=(monitor.settings(payload) if path.endswith('/settings') else
                        monitor.observe(payload,primary=bot.chart_binding.view(),policy=bot.telegram.policy_config))
                return self._response(200,result)
            except (ValueError,TypeError):return self._response(400,{'error':'invalid_opportunity_request'})
        if path in ('/api/workspace/radar/open','/api/workspace/radar/plan','/api/workspace/radar/catalog',
                    '/api/workspace/radar/observation','/api/workspace/radar/outcome',
                    '/api/workspace/radar/archive-outcome'):
            bot=self.server.bot
            try:
                if path.endswith('/open') and payload=={}:
                    if not bot.radar_open:
                        bot.radar.settings({'enabled':True})
                        bot.radar_open=True
                    return self._response(200,{'opened':True})
                if bot.radar_open:
                    if path.endswith('/plan'):
                        chart=bot.radar_chart.update(payload)
                        policy=bot.telegram.effective_policy(datetime.now(timezone.utc))
                        inventory={'pairs':bot.radar_catalog or bot.market_watch.inventory()['pairs']}
                        hold=bot.telegram.radar_pair_hold(chart)
                        return self._response(200,{'monitor':bot.radar.request(inventory,policy,chart),
                                                   'hold':hold,'followup':bot.radar_followup.request(
                                                       chart,cycle_id=hold['id'] if hold else None),
                                                   'archive_followup':None if hold else
                                                       bot.radar_archive_followup.request(chart)})
                    if path.endswith('/catalog') and isinstance(payload,dict) and set(payload)=={'pairs'}:
                        bot.radar_catalog=MarketWatch._names(payload['pairs'])
                        return self._response(200,{'accepted':True})
                    if path.endswith('/observation'):
                        chart=bot.radar_chart.view()
                        if (isinstance(payload,dict) and set(payload)=={'id','state'}
                                and payload['id']==bot.radar.id and payload['state']=='selecting'
                                and chart and bot.telegram.radar_pair_hold(chart)):
                            return self._response(200,{'accepted':False,'hold':True})
                        result=bot.radar.observe(payload,primary=chart,
                                                  policy=bot.telegram.effective_policy(datetime.now(timezone.utc)))
                        if result.get('accepted') and payload.get('state')=='observed':bot.telegram.notify()
                        return self._response(200,result)
                    if path.endswith('/outcome'):
                        return self._response(200,bot.radar_followup.observe(payload,bot.radar_chart.view()))
                    if path.endswith('/archive-outcome'):
                        return self._response(200,bot.radar_archive_followup.observe(payload,bot.radar_chart.view()))
            except (ValueError,TypeError):
                return self._response(400,{'error':'invalid_radar_observation'})
            return self._response(400,{'error':'radar_unavailable'})
        if path=='/api/workspace/context':
            try:context=self.server.bot.chart_binding.update(payload)
            except ValueError as exc:return self._response(400,{'error':str(exc)})
            bot=self.server.bot
            monitor=None if bot.radar_open else bot.opportunity_monitor.request(bot.market_watch.inventory(),bot.telegram.policy_config,context)
            return self._response(200,{'context':context,'touch_learning':bot.touch_memory.enabled,
                                      'opportunity_monitor':monitor,'outcome_followup':bot.outcome_followup.request(context)})
        if path=='/api/workspace/outcome-followup':
            bot=self.server.bot
            try:return self._response(200,bot.outcome_followup.observe(payload,bot.chart_binding.view()))
            except ValueError as exc:return self._response(400,{'error':str(exc)})
        if path=='/api/workspace/outcome-correction':
            if (not isinstance(payload,dict) or set(payload)!={'cycle_id','source'}
                    or not isinstance(payload['cycle_id'],str) or not re.fullmatch('[0-9a-f]{24}',payload['cycle_id'])
                    or payload['source'] not in ('chart_trade','radar')):
                return self._response(400,{'error':'outcome_correction_invalid'})
            bot=self.server.bot
            finder=bot.outcome_followup
            if payload['source']=='radar':
                row=next((r for r in bot.telegram.outcomes.rows if r['id']==payload['cycle_id']),None)
                finder=bot.radar_archive_followup if row and row['state']=='UNKNOWN' else bot.radar_followup
            try:return self._response(200,finder.request_correction(payload['cycle_id']))
            except ValueError as exc:return self._response(400,{'error':str(exc)})
        if path=='/api/workspace/open':
            if payload!={}:
                return self._response(400,{'error':'invalid_request'})
            try:
                result=self.server.bot.workspace.open(self.server.server_address[1])
            except OSError:
                return self._response(503,{'error':'desktop_launch_failed'})
            return self._response(503 if result['status']=='desktop_runtime_missing' else 200,result)
        if path=='/api/auto/strategy/status':
            return self._response(200,self.server.bot.strategy_status())
        if path=='/api/analyze':
            try:
                job_id=self.server.bot.submit(payload)
            except (ValueError,ArithmeticError) as exc:
                return self._response(400,{'error':'invalid_request','detail':str(exc)[:500]})
            except RuntimeError:
                return self._response(429,{'error':'busy'})
            return self._response(202,{'id':job_id,'status':'queued'})
        if path=='/api/shutdown':
            if payload!={}:
                return self._response(400,{'error':'invalid_request'})
            self.server.bot.stopping=True
            self.server.bot.auto_trade_channel.close()
            self.server.bot.telegram.close()
            self._response(200,{'status':'stopping'})
            Thread(target=self.server.shutdown,daemon=True).start()
            return
        if path=='/api/auto/strategy/status':
            return self._response(200,self.server.bot.strategy_status())

        if path=='/api/auto/strategy/analyze':
            if self.server.bot.analysis_preferences.get().get('engine')=='ai-auto':
                status=self.server.bot.strategy_status()
                return self._response(200,{'enabled':True,'running':True,'result':status['final_analysis']})
            # Shadow mode analysis endpoint
            if not hasattr(self.server.bot, '_shadow_mode') or self.server.bot._shadow_mode is None:
                return self._response(200,{'enabled': False, 'message': 'Shadow mode not initialized'})
            shadow = self.server.bot._shadow_mode
            if not shadow.enabled:
                return self._response(200,{'enabled': True, 'running': False, 'message': 'Shadow mode disabled'})
            
            # Get current snapshot
            snapshot = self.server.bot.workspace_analysis()
            if not (snapshot.get('payout') or {}).get('allowed'):
                return self._response(200,{'enabled':True,'running':True,'result':None,'message':'payout_unverified_or_low'})
            
            # Extract candle data from payload if provided
            candles = payload.get('candles', [])
            period_seconds = payload.get('period_seconds', 60)
            asset = payload.get('asset', '')
            
            result = shadow.analyze_live(snapshot, candles=candles, period_seconds=period_seconds, asset=asset)
            if result is None:
                return self._response(200,{'enabled': True, 'running': True, 'result': None, 'message': 'No analysis produced'})
            return self._response(200,{'enabled': True, 'running': True, 'result': result})

        return self._response(404,{'error':'not_found'})

    def _discard_small_body(self):
        # Closing a Windows TCP socket with an unread small POST body can reset
        # the connection before its useful rejection response reaches the client.
        if self.headers.get('Transfer-Encoding'):
            return
        try:
            length=int(self.headers.get('Content-Length','0'))
        except ValueError:
            return
        if not 0<length<=MAX_REQUEST_BYTES:
            return
        previous=self.connection.gettimeout()
        try:
            self.connection.settimeout(1)
            self.rfile.read(length)
        except OSError:
            pass
        finally:
            self.connection.settimeout(previous)


class LocalHTTPServer(ThreadingHTTPServer):
    # Linux can rebind after TIME_WAIT without sharing the live listener.
    # Windows uses exclusive binding instead of SO_REUSEADDR.
    allow_reuse_address=not hasattr(socket,'SO_EXCLUSIVEADDRUSE')

    def server_bind(self):
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()


def make_server(state,port=8765):
    server=LocalHTTPServer(('127.0.0.1',port),BotHandler)
    server.bot=state
    server.daemon_threads=True
    return server
