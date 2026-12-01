"""Read-only opportunities from passive market streams."""
from collections import OrderedDict
from datetime import datetime
from threading import RLock
from uuid import uuid4
import json
import sqlite3

from .ai_trading import AITrading
from .chart_binding import ChartBinding, utcnow
from .live_feed import LiveFeed, fresh_market_tick
from .payout_guard import MAX_AGE_SECONDS, MIN_PAYOUT_BPS, RADAR_MIN_PAYOUT_BPS, PayoutGuard
from .radar_timeframes import OPPOSING_CONTEXT, confirm_minute_signal, context_period, radar_timeframes
from .radar_learning import RadarLearning
from .entry_timing_study import timing_trial
from .session_program import current_window
from .telegram_alerts import NEXT_MINUTE_MAX_ALERT_AGE_SECONDS, eligible


MAX_SCAN_PAIRS = 3
MAX_RECENT_OPPORTUNITIES = 30
RADAR_SHORTLIST_LIMIT = 3
RADAR_OPPORTUNITY_TTL = 180


def radar_coverage(path, now, duration, account_mode):
    """Read only fresh, validated Radar cycle counters from the desktop."""
    try:
        if path.stat().st_size > 2048:
            return None
        report = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(report, dict)
                or set(report) != {'eligible', 'scanned', 'failed', 'catalog_complete',
                                   'duration_seconds', 'account_mode', 'updated_at'}):
            return None
        updated = report['updated_at']
        if (type(updated) not in (int, float) or not 0 <= now.timestamp() - updated < 20
                or report['duration_seconds'] != duration
                or report['account_mode'] not in ('demo', 'real')
                or (account_mode in ('demo', 'real') and report['account_mode'] != account_mode)
                or type(report['catalog_complete']) is not bool
                or any(type(report[key]) is not int or not 0 <= report[key] <= 500
                       for key in ('eligible', 'scanned', 'failed'))):
            return None
        return report
    except (ValueError, OSError):
        return None


def chart_asset(chart):
    asset = chart.get('asset')
    return asset + (' (OTC)' if chart.get('otc') else '') if asset else None


RADAR_FILTER_VERSION = 'radar-m1-entry-timing-v6'


def radar_setup(forecast):
    agents=forecast.get('agents') or {}
    regime=agents.get('regime') or {}
    volatility=agents.get('volatility') or {}
    if regime.get('choppy') or volatility.get('state')=='abnormal':
        return None
    direction=forecast.get('direction')
    side={'UP':1,'DOWN':-1}.get(direction,0)
    if not side:
        return None
    action=agents.get('price_action') or {}
    structure=agents.get('structure') or {}
    momentum=(agents.get('momentum') or {}).get('macd_score',0)*side
    body=action.get('body_fraction',0)*side
    trend_evidence=agents.get('trend') or {}
    trend=trend_evidence.get('score',0)*side
    ma=trend_evidence.get('moving_average') or {}
    if ma.get('state') in ('compressed','extended') or ma.get('direction') not in (None,'NEUTRAL',direction):
        return None
    state=regime.get('state')
    atr=volatility.get('atr',0)
    close=forecast.get('reference_price')
    opposing=structure.get('resistance' if side==1 else 'support')
    if structure.get('confirmed_breakout')==side and momentum>0 and body>0:
        return 3,'radarReasonBreakout'
    if structure.get('breakout')==side:
        return None
    if atr>0 and close is not None and opposing is not None and 0<=side*(opposing-close)<.2*atr:
        return None
    if ma.get('state')=='pullback' and ma.get('direction')==direction and momentum>0 and body>=.2:
        return 3,'radarReasonEMAPullback'
    ma_aligned=not ma or ma.get('direction')==direction
    if ma_aligned and state==('strong_uptrend' if side==1 else 'strong_downtrend') and momentum>0 and body>=.35:
        return 3,'radarReasonTrend'
    if atr>0 and momentum>0 and body>0:
        near=structure.get('support' if side==1 else 'resistance')
        edge=action.get('low' if side==1 else 'high')
        wick=action.get('lower_wick' if side==1 else 'upper_wick',0)
        if (close is not None and near is not None and edge is not None
                and abs(edge-near)<=.25*atr and .15*atr<=side*(close-near)<=1.25*atr
                and wick>=.2*atr and trend>=0):
            return 2,'radarReasonSupport' if side==1 else 'radarReasonResistance'
    if ma_aligned and state in ('strong_uptrend','strong_downtrend') and trend>0 and momentum>0:
        return 1,'radarReasonMomentum'
    return None


def radar_shortlist(items, now):
    newest={}
    for item in items:
        if not 0<=now-item['detected_at']<RADAR_OPPORTUNITY_TTL:
            continue
        key=(item['asset'],item['period_seconds'])
        rank=(item['source_close'],bool(item.get('telegram_sent')))
        previous=newest.get(key)
        if previous is None or rank>(previous['source_close'],bool(previous.get('telegram_sent'))):
            newest[key]=item
    return sorted(newest.values(),key=lambda item:(
        item['expires_at']<=now,-item.get('radar_priority',0),item['state']!='qualified',
        -(item.get('score') or 0),-item['detected_at'],item['asset']
    ))[:RADAR_SHORTLIST_LIMIT]


class OpportunityMonitor:
    def __init__(self, root, *, source_scope=None):
        self.root = root
        self.source_scope = source_scope
        self.learning=RadarLearning(root/'study.sqlite3') if source_scope=='radar' else None
        self.minimum_payout_bps = RADAR_MIN_PAYOUT_BPS if source_scope=='radar' else MIN_PAYOUT_BPS
        self.lock = RLock()
        self.id = None
        self.analyzer = AITrading()
        self.evaluate_signal = None
        self.recent = OrderedDict()
        self.recent_scope = None

    def settings(self, payload):
        if set(payload) != {'enabled'} or type(payload['enabled']) is not bool:
            raise ValueError('invalid_opportunity_settings')
        with self.lock:
            if payload['enabled'] and not self.id:
                self.id = uuid4().hex
                self.binding = ChartBinding()
                self.payout = PayoutGuard(self.binding,account_modes=('demo','real'),minimum_payout_bps=self.minimum_payout_bps)
                self.feed = LiveFeed(self.binding, self.root, self.payout, account_modes=('demo', 'real'),source_scope=self.source_scope)
                self.last_observation = None
                self.state = 'starting'
                self.updated_at = utcnow()
            elif not payload['enabled']:
                self.id = None
                self.binding = self.payout = self.feed = None
                self.recent.clear()
                self.recent_scope = None
            return {'enabled': bool(self.id)}

    def request(self, inventory, policy, primary):
        with self.lock:
            if not self.id:
                return None
            watch = policy.get('watchlist') or ['*']
            active = chart_asset(primary)
            candidates = [p for p in inventory['pairs'] if (self.source_scope or p != active) and (watch == ['*'] or p in watch)]
            if self.source_scope and active and active not in candidates and (watch == ['*'] or active in watch):
                candidates.append(active)
            return {'id': self.id, 'pairs': candidates, 'primary': active,
                    'duration': policy['duration_seconds'], 'account_mode': primary['account_mode'],
                    'minimum_payout_bps':self.minimum_payout_bps}

    def source_view(self, now):
        with self.lock:
            if not self.id or self.state != 'observed' or not 0 <= (now - self.updated_at).total_seconds() < 10:
                return None
            return self.feed.overlay(self.binding.summary([], now), now)

    def allows(self, snapshot, now):
        with self.lock:
            if not self.id or self.state != 'observed':
                return False
            chart = self.binding.view(now)
            binding = snapshot['data']['workspace_binding']
            if not chart or not chart['fresh'] or chart['context_id'] != binding['context_id']:
                return False
            duration = snapshot.get('alert_policy',{}).get('duration_seconds',snapshot['assumptions']['step_seconds'])
            return self.payout.check(snapshot['asset'], duration, now)['allowed']

    def review_delivery(self,snapshot,view,now):
        """Evaluate the new ranking in shadow before the existing send attempt."""
        period=snapshot['alert_policy']['duration_seconds']
        forecast=self.analyzer.analyze(snapshot,view,now).get(str(period),{})
        ma=(forecast.get('agents') or {}).get('trend',{}).get('moving_average',{})
        frames=radar_timeframes(snapshot,view,now,snapshot['decision']['vote'])
        context=frames.get(str(context_period(period)),{})
        setup=radar_setup(forecast) if forecast.get('state')=='ready' else None
        evidence={'version':RADAR_FILTER_VERSION,'ma_state':ma.get('state'),'timeframes':frames}
        def reviewed(selected,reason):
            result={**evidence,'selected':selected,'reason':reason}
            trial=timing_trial(snapshot,result,now)
            if trial:
                result['entry_timing_study']=trial
            return result
        if context.get('relation') in OPPOSING_CONTEXT:
            return reviewed(False,'five_minute_context' if period==60 else 'higher_timeframe_context')
        if not setup or forecast.get('direction')!=snapshot['decision']['vote']:
            return reviewed(False,'setup_unconfirmed')
        priority,reason=setup
        ts=now.timestamp()
        card={'id':forecast['id'],'asset':snapshot['asset'],'period_seconds':period,
              'state':'qualified','radar_priority':priority,'score':forecast['score'],
              'detected_at':forecast['created_at'],'source_close':forecast['source_close'],
              'expires_at':forecast['expires_at']}
        binding=snapshot['data']['workspace_binding']
        scope=(binding['account_mode'],period,tuple(snapshot['alert_policy'].get('watchlist') or ['*']))
        with self.lock:
            alternatives=[row for row in self.recent.values() if row['asset']!=card['asset']
                          and row['state']=='qualified' and not row.get('telegram_sent')
                          and fresh_market_tick(row.get('observed_at'),now) and ts<row['expires_at']
                          and 0<=ts-(row.get('payout_checked_at') or 0)<MAX_AGE_SECONDS
                          and row.get('source_close',0)<=ts<row.get('source_close',0)+NEXT_MINUTE_MAX_ALERT_AGE_SECONDS
                          ] if self.recent_scope==scope else []
        ranked=radar_shortlist([card,*alternatives],ts)
        selected=bool(ranked and ranked[0]['id']==card['id'])
        return reviewed(selected,reason if selected else 'stronger_fresh_candidate')

    def record_held_timing(self, snapshot, trial):
        if self.learning:
            try:self.learning.record_timing_trial(snapshot,{**trial,'held_before_send':True})
            except (OSError,sqlite3.Error,TypeError,ValueError):pass

    def record_delivery(self, snapshot, now, review=None):
        decision=snapshot['decision']['vote']
        if decision not in ('UP','DOWN'):
            return
        trial=(review or {}).get('entry_timing_study')
        if self.learning and trial and trial['decision']=='wait':
            try:self.learning.record_timing_trial(snapshot,trial)
            except (OSError,sqlite3.Error,TypeError,ValueError):pass
        period=snapshot.get('alert_policy',{}).get('duration_seconds',snapshot['assumptions']['step_seconds'])
        close=datetime.fromisoformat(snapshot['available_at']).timestamp()
        forecast=(snapshot.get('ai_trading') or {}).get(str(period),{})
        score=forecast.get('score')
        payout=(snapshot.get('data',{}).get('capture') or {}).get('payout') or {}
        item={'id':forecast.get('id') or snapshot['signal_id'],'asset':snapshot['asset'],'period_seconds':period,
              'direction':decision,'score':score,'state':'qualified','detected_at':now.timestamp(),
              'observed_at':now.timestamp(),'expires_at':close+period,'payout_bps':payout.get('payout_bps'),
              'payout_reason':'payout_allowed','telegram_sent':True,'source_close':close,
              'radar_ma_state':(review or {}).get('ma_state'),
              'radar_timeframes':(review or {}).get('timeframes'),
              'radar_reason':review['reason'] if review and review.get('selected') else 'radarReasonBaseline'}
        with self.lock:
            if self.id:
                binding=snapshot['data']['workspace_binding']
                scope=(binding['account_mode'],period,tuple(snapshot.get('alert_policy',{}).get('watchlist') or ['*']))
                if scope != self.recent_scope:
                    self.recent.clear()
                    self.recent_scope=scope
                previous=self.recent.get(item['id'])
                if previous:
                    item['detected_at']=previous['detected_at']
                    item['radar_priority']=previous.get('radar_priority',0)
                    item['radar_reason']=previous.get('radar_reason') or item['radar_reason']
                    item['radar_ma_state']=previous.get('radar_ma_state') or item['radar_ma_state']
                    item['radar_timeframes']=previous.get('radar_timeframes') or item['radar_timeframes']
                self.recent[item['id']]=item
                while len(self.recent)>MAX_RECENT_OPPORTUNITIES:self.recent.popitem(last=False)

    def observe(self, payload, now=None, *, primary=None, policy=None):
        now = now or utcnow()
        fields = {'id', 'state'}
        statuses = {'starting', 'selecting', 'no_pairs', 'unavailable', 'account_mismatch',
                    'site_access_blocked', 'load_failed', 'login_required', 'waiting_primary', 'following_outcome',
                    'radar_manual','radar_payout_wait'}
        if set(payload) not in (fields, fields | {'context', 'payout', 'market'}):
            raise ValueError('invalid_opportunity_observation')
        state = payload['state']
        record = False
        with self.lock:
            if not self.id or self.id != payload['id']:
                return {'accepted': False}
            if state == 'observed' and set(payload) != fields:
                payout, market = payload['payout'], payload['market']
                if not isinstance(payout, dict) or not isinstance(market, dict):
                    raise ValueError('invalid_opportunity_observation')
                context = self.binding.update(payload['context'], now)
                self.payout.update({**payout, 'context_id': context['context_id']}, now)
                if self.source_scope=='radar' and not self.payout.check(chart_asset(context),(policy or {}).get('duration_seconds'),now)['allowed']:
                    self.state='radar_payout_wait'
                    self.updated_at=now
                    self.last_observation=None
                    return {'accepted':False}
                self.feed.update({**market, 'context_id': context['context_id']}, now)
                if primary and policy and market['state'] == 'ready' and 0 <= now.timestamp() - market['last_tick']:
                    key = (context['context_id'], market['bars'][-1]['time'], policy['duration_seconds'],
                           primary.get('account_mode'), tuple(policy.get('watchlist') or ['*']))
                    record = key != self.last_observation
                    self.last_observation = key
                    guard = self.payout
            elif isinstance(state, str) and state in statuses and set(payload) == fields:
                # The picker can fail without changing the pair. Pause dispatch while
                # selecting, then let the next verified observation decide identity.
                if not (self.source_scope=='radar' and state=='selecting'):
                    self.binding.update({'state': 'unavailable', 'asset': None, 'otc': None,
                                         'step_seconds': None, 'account_mode': 'unknown', 'page_origin': None}, now)
            else:
                raise ValueError('invalid_opportunity_observation')
            self.state = state
            self.updated_at = now
        if record:
            result=self.scan({'chart': primary}, policy, guard, now)
            if self.learning:
                measured=self.source_view(now)
                if measured:
                    asset=chart_asset(measured['chart'])
                    selected=next((item for item in result['opportunities'] if item['asset']==asset),None)
                    try:self.learning.observe(measured,selected,policy['duration_seconds'],now)
                    except (OSError,sqlite3.Error,ValueError):pass
        return {'accepted': True}

    def scan(self, view, policy, primary_payout, now):
        status, secondary = {'enabled': False}, None
        with self.lock:
            monitor_id = self.id
            if monitor_id:
                state = self.state
                if not 0 <= (now - self.updated_at).total_seconds() < 15:
                    state = 'unavailable'
                status = {'enabled': True, 'state': state}
                chart = self.binding.view(now)
                if state == 'observed' and chart and chart['fresh']:
                    primary = view.get('chart') or {}
                    if not primary.get('fresh') and not self.source_scope:
                        status['state'] = 'waiting_primary'
                    elif chart['account_mode'] != primary.get('account_mode') and not self.source_scope:
                        status['state'] = 'account_mismatch'
                    else:
                        secondary = self.feed.overlay(self.binding.summary([], now), now)
                        name = chart_asset(chart)
                        secondary['opportunity_payout'] = self.payout.check(name, policy['duration_seconds'], now)
                        tick = (secondary.get('feed') or {}).get('last_tick')
                        status.update(asset=name, bars=len(secondary.get('observed_chart', [])),
                                      tick=tick if fresh_market_tick(tick, now) else None)
                        if self.source_scope=='radar' and not secondary['opportunity_payout']['allowed']:
                            secondary=None
                            status={'enabled':True,'state':'radar_payout_wait'}
                        elif self.source_scope=='radar':
                            source=secondary.get('raw_source') or secondary.get('snapshot') or {}
                            status['timeframes']=radar_timeframes(source,secondary,now,None)
        if secondary:
            if self.source_scope:
                view = {'chart':dict(secondary['chart'],asset=None,otc=None), 'watch_views':[secondary]}
            else:
                view = {**view, 'watch_views': [secondary, *view.get('watch_views', [])]}
        limited=self.source_scope=='radar'
        result = scan_opportunities(view, policy, self.analyzer, primary_payout, now, radar=limited,
                                    evaluate_signal=self.evaluate_signal)
        with self.lock:
            if monitor_id and self.id == monitor_id and (view.get('chart') or {}).get('fresh'):
                scope = (view['chart'].get('account_mode'), policy['duration_seconds'],
                         tuple(policy.get('watchlist') or ['*']))
                if scope != self.recent_scope:
                    self.recent.clear()
                    self.recent_scope = scope
                for item in result['opportunities']:
                    if not self.recent.get(item['id'],{}).get('telegram_sent'):
                        self.recent[item['id']]=item.copy()
                while len(self.recent) > MAX_RECENT_OPPORTUNITIES:
                    self.recent.popitem(last=False)
                if limited:
                    timestamp=now.timestamp()
                    for key,item in list(self.recent.items()):
                        if timestamp-item['detected_at']>=RADAR_OPPORTUNITY_TTL:del self.recent[key]
                    result['recent']=radar_shortlist(self.recent.values(),timestamp)
                    ids={row['id'] for row in result['recent']}
                    result['opportunities']=[row for row in result['opportunities'] if row['id'] in ids]
                else:
                    result['recent'] = list(self.recent.values())
                result['recent_scope'] = [*scope[:2], list(scope[2])]
            elif monitor_id and self.id != monitor_id:
                # A stopped monitor must not publish observations captured before stopping.
                return {'scanned': 0, 'available': 0, 'limit': MAX_SCAN_PAIRS, 'opportunities': [],
                        'recent': [], 'monitor': {'enabled': bool(self.id)}}
        return {**result,'monitor':status,**({'radar_shortlist':True} if limited else {})}


def scan_opportunities(view, policy, analyzer, payout_guard, now, *, radar=False, evaluate_signal=None):
    active = view.get('chart') or {}
    duration = policy['duration_seconds']
    watchlist = policy.get('watchlist') or ['*']
    candidates = []
    for market in view.get('watch_views', []):
        chart = market.get('chart') or {}
        identity = (chart.get('asset'), chart.get('otc'))
        if identity == (active.get('asset'), active.get('otc')):
            continue
        if not active.get('fresh') or chart.get('account_mode') != active.get('account_mode'):
            continue
        source = market.get('raw_source') or market.get('snapshot') or {}
        asset = identity[0]
        if not asset or not chart.get('fresh') or chart.get('state') != 'observed':
            continue
        name = asset + (' (OTC)' if identity[1] else '')
        if source.get('asset') != name or (watchlist != ['*'] and name not in watchlist):
            continue
        data = source.get('data') or {}
        tick = (market.get('feed') or {}).get('last_tick')
        if (data.get('kind') != 'quotex-browser-observed'
                or (data.get('capture') or {}).get('synthetic') is not False
                or not (market.get('raw_price_connected') or market.get('price_feed_connected'))
                or not fresh_market_tick(tick, now)):
            continue
        # Prefer native data for the requested timeframe, then the lowest
        # supported source period so M5 can aggregate from M1.
        period = chart.get('step_seconds')
        if period not in (60, 300) or period > duration:
            continue
        payout=market.get('opportunity_payout') or payout_guard.check(name,duration,now)
        if not payout['allowed']:
            continue
        candidates.append((name, period != duration, 'opportunity_payout' not in market, -tick, market, source, payout))

    by_asset = {}
    for candidate in sorted(candidates, key=lambda row: row[:4]):
        by_asset.setdefault(candidate[0], candidate)
    ordered = list(by_asset.values())
    offset = int(now.timestamp() // duration) * MAX_SCAN_PAIRS % max(1, len(ordered))
    batch = (ordered[offset:] + ordered[:offset])[:MAX_SCAN_PAIRS]
    opportunities = []
    for name, _, _, negative_tick, market, source, payout in batch:
        snapshot = analyzer.analyze(source, {**market, 'price_feed_connected': True}, now).get(str(duration), {})
        if snapshot.get('state') == 'ready':
            direction=snapshot.get('direction')
            setup=radar_setup(snapshot) if radar else None
            frames=radar_timeframes(source,market,now,direction) if radar else None
            timing=(frames or {}).get(str(duration),{}).get('entry_timing',{})
            early_watch=bool(radar and setup is None and timing.get('state')=='fresh_impulse')
            if early_watch:
                if direction!=timing['direction']:
                    direction=timing['direction']
                    frames=radar_timeframes(source,market,now,direction)
                setup=(0,'radarReasonEarlyImpulse')
            if direction not in ('UP','DOWN'):
                continue
            if radar and setup is None:
                continue
            if frames and frames.get(str(context_period(duration)),{}).get('relation') in OPPOSING_CONTEXT:
                continue
            # The dashboard can show a closed-candle preview for its current
            # forecast period. Eligibility still uses the shorter alert window.
            expires_at = snapshot['expires_at']
            if now.timestamp() < expires_at:
                # A preview of raw bars never inherits authorization from the
                # main chart. Test the normal delivery rules on the original view.
                qualified = False
                action_expires_at=min(expires_at,snapshot['source_close'] + NEXT_MINUTE_MAX_ALERT_AGE_SECONDS)
                if (not early_watch and now.timestamp() < action_expires_at
                        and payout['allowed'] and market.get('snapshot') and market.get('price_feed_connected')):
                    if evaluate_signal:
                        final = evaluate_signal(market['snapshot'], market, now, policy)
                    else:
                        final = confirm_minute_signal(analyzer.evaluate(market['snapshot'],market,now,policy),market,now)
                    scheduled=final.get('session_program')
                    within_slot=(not scheduled or current_window(now).fits(datetime.fromisoformat(final['planned_entry_at'])))
                    qualified = (within_slot and final['decision']['vote']==direction
                                 and eligible({**market,'snapshot':final},now,0,False) is not None)
                quote = payout.get('quote') if payout['allowed'] else None
                payout_time=(quote or {}).get('observed_at')
                opportunities.append({
                    'id': snapshot['id'], 'asset': name, 'period_seconds': duration,
                    'direction': direction, 'score': snapshot['score'],
                    'state': 'qualified' if qualified else 'review',
                    'action_expires_at': action_expires_at,
                    'detected_at': snapshot.get('created_at', now.timestamp()),
                    'source_close': snapshot['source_close'],
                    **({'radar_priority':setup[0],'radar_reason':setup[1],
                        'radar_ma_state':snapshot['agents']['trend'].get('moving_average',{}).get('state'),
                        'radar_timeframes':frames}
                       if setup else {}),
                    'observed_at': -negative_tick, 'expires_at': expires_at,
                    'payout_bps': quote['payout_bps'] if quote else None,
                    'payout_checked_at':datetime.fromisoformat(payout_time).timestamp() if payout_time else None,
                    'payout_reason': payout['reason'],
                    'regime': snapshot['agents']['regime']['state'],
                })
    opportunities.sort(key=lambda row: (row['state'] != 'qualified', -row['score'], row['asset']))
    return {'scanned': len(batch), 'available': len(ordered), 'limit': MAX_SCAN_PAIRS, 'opportunities': opportunities}
