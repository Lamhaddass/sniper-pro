"""Bounded, read-only requests for missing OHLC on already delivered signals."""
from datetime import datetime, timedelta, timezone
from decimal import InvalidOperation
from hashlib import sha256
import json
import re
from uuid import uuid4

from .chart_binding import ORIGINS, utcnow
from .live_feed import candle_prices


LEASE_SECONDS = 45
RETRY_SECONDS = 20
PREFETCH_SECONDS = 60
HISTORY_WINDOW = timedelta(hours=6)
ARCHIVE_WINDOW = timedelta(hours=24)
ARCHIVE_REQUEST_TTL = timedelta(minutes=30)
ARCHIVE_RETRY_SECONDS = 300
FX_PAIR = re.compile(r'[A-Z]{3}/[A-Z]{3}(?: \(OTC\))?')


class OutcomeFollowup:
    def __init__(self, telegram, *, source_scope=None, work='all'):
        self.telegram = telegram
        self.source_scope = source_scope
        self.work = work
        self.current = None
        self.retry = {}
        self.correction = None
        self.archive_requests = {}

    def request_correction(self,cycle_id,now=None):
        now=now or utcnow()
        with self.telegram.lock:
            if self.correction and now>=self.correction[1]:
                self.correction=None
            if self.telegram.outcomes.error or self.correction:
                raise ValueError('outcome_correction_busy')
            row=next((r for r in self.telegram.outcomes.rows if r['id']==cycle_id),None)
            if (not row or row.get('source_scope')!=self.source_scope or row.get('manually_resolved')
                    or row.get('settlement_reconciliation') or row.get('entry_cancellation')
                    or row['state'] not in ('WIN','LOSS','DRAW','UNKNOWN') or not row.get('stages')
                    or row.get('source_kind')!='quotex-browser-observed' or row.get('source_page_origin') not in ORIGINS
                    or not FX_PAIR.fullmatch(row.get('asset') or '')):
                raise ValueError('outcome_correction_invalid')
            if row['state']=='UNKNOWN':
                missing=next((stage for stage in row['stages'] if stage['state']=='UNKNOWN'
                              and stage.get('reason')=='missing_exact_completed_bars'),None)
                if not missing or row.get('duration_seconds') not in (60,300):
                    raise ValueError('outcome_correction_invalid')
                end=datetime.fromisoformat(missing['expiry_at'])
                if not timedelta(0)<=now-end<ARCHIVE_WINDOW:
                    raise ValueError('outcome_correction_outside_history')
                self.archive_requests={key:deadline for key,deadline in self.archive_requests.items() if now<deadline}
                if cycle_id not in self.archive_requests and len(self.archive_requests)>=12:
                    raise ValueError('outcome_correction_busy')
                self.archive_requests[cycle_id]=now+ARCHIVE_REQUEST_TTL
                self.retry.pop((cycle_id,missing['stage']),None)
                return {'accepted':True}
            end=datetime.fromisoformat(row['stages'][-1]['expiry_at'])
            if not timedelta(0)<=now-end<HISTORY_WINDOW:
                raise ValueError('outcome_correction_outside_history')
            self.correction=(cycle_id,now+timedelta(minutes=5))
            return {'accepted':True}

    @staticmethod
    def _matches(job, chart):
        return (chart.get('state') == 'observed' and chart.get('fresh')
                and job['account_mode'] == chart.get('account_mode')
                and job['page_origin'] == chart.get('page_origin'))

    @staticmethod
    def _archived(row, stage):
        return (stage['stage']!='correction'
                and (stage['state']=='UNKNOWN' or bool(row.get('history_recovery'))))

    def _pending(self, chart, now):
        self.archive_requests={key:deadline for key,deadline in self.archive_requests.items() if now<deadline}
        review=self.telegram.outcomes.review_recent(now,self.telegram.profile_id,self.telegram.bot_id)
        for row in self.telegram.outcomes.rows:
            if (row.get('source_kind') != 'quotex-browser-observed'
                    or row.get('source_scope') != self.source_scope
                    or row.get('manually_resolved') or row.get('state') not in ('PENDING', 'UNKNOWN')
                    or row.get('duration_seconds') not in (60, 300)
                    or not FX_PAIR.fullmatch(row.get('asset') or '')
                    or row.get('source_account_mode', 'demo') != chart['account_mode']
                    or row.get('source_page_origin') not in (None, chart['page_origin'])):
                continue
            for stage in row.get('stages', ()):
                if stage['state']=='PENDING' or (stage['state']=='UNKNOWN'
                        and stage.get('reason')=='missing_exact_completed_bars'):
                    end = datetime.fromisoformat(stage['expiry_at'])
                    archived=self._archived(row,stage)
                    if (archived and self.work=='live') or (not archived and self.work=='archive'):
                        break
                    if archived:
                        if row['id'] not in review['archive_ids'] and row['id'] not in self.archive_requests:
                            break
                        # Let the original signal schedule and its grace finish first.
                        ready_at=datetime.fromisoformat(row['stages'][-1]['expiry_at'])+timedelta(seconds=120)
                        window=ARCHIVE_WINDOW
                    else:
                        ready_at=end-timedelta(seconds=PREFETCH_SECONDS)
                        window=HISTORY_WINDOW
                    if now >= ready_at and now - end < window:
                        start = datetime.fromisoformat(stage['entry_at'])
                        yield row, stage, start, end
                    break
        if self.correction and self.work!='archive':
            cycle,deadline=self.correction
            if now>=deadline:
                self.correction=None
                return
            row=next((r for r in self.telegram.outcomes.rows if r['id']==cycle),None)
            if (row and row.get('source_account_mode')==chart['account_mode']
                    and row.get('source_page_origin')==chart['page_origin']):
                yield (row,{'stage':'correction'},datetime.fromisoformat(row['entry_at']),
                       datetime.fromisoformat(row['stages'][-1]['expiry_at']))

    def request(self, chart, now=None, *, cycle_id=None):
        now = now or utcnow()
        if (not chart or not chart.get('fresh') or chart.get('state') != 'observed'
                or chart.get('account_mode') not in ('demo', 'real') or chart.get('page_origin') not in ORIGINS):
            return None
        if not self.telegram.lock.acquire(blocking=False):
            active = self.current
            return self._public(active) if (active and now < active['lease'] and self._matches(active,chart)
                and (cycle_id is None or active['key'][0]==cycle_id)) else None
        try:
            if self.telegram.outcomes.error:
                return None
            pending_rows=(item for item in self._pending(chart,now)
                          if cycle_id is None or item[0]['id']==cycle_id)
            def priority(item):
                row,stage,_,end=item
                if stage['stage']=='correction':
                    return (1,-end.timestamp())
                if self._archived(row,stage):
                    return (2 if row['id'] in self.archive_requests else 3,-end.timestamp())
                return (0,end.timestamp())
            due=sorted(pending_rows,key=priority)
            keys = {(row['id'], stage['stage']):self._archived(row,stage) for row, stage, _, _ in due}
            pending = {(row['id'], stage['stage']) for row, stage, _, _ in due
                       if stage['stage']!='correction' and not self._archived(row,stage)}
            self.retry = {key: when for key, when in self.retry.items() if when > now}
            active = self.current
            if active and active['key'] in keys and self._matches(active, chart):
                still_same_mode=bool(active.get('archived'))==keys[active['key']]
                if now < active['lease'] and still_same_mode and (not pending or active['key'] in pending):
                    return self._public(active)
                if still_same_mode:
                    retry=ARCHIVE_RETRY_SECONDS if active.get('archived') and now>=active['lease'] else RETRY_SECONDS
                    self.retry[active['key']]=now+timedelta(seconds=retry)
            self.current = None
            for row, stage, start, end in due:
                key = (row['id'], stage['stage'])
                if key in self.retry:
                    continue
                archived=self._archived(row,stage)
                lease_seconds=(300 if now-end>=timedelta(hours=8) else 150) if archived else LEASE_SECONDS
                self.current = {'id': uuid4().hex, 'key': key, 'asset': row['asset'], 'account_mode': chart['account_mode'],
                                'page_origin': chart['page_origin'], 'duration': row['duration_seconds'],
                                'source_scope': self.source_scope,
                                'start': int(start.timestamp()), 'end': int(end.timestamp()),
                                'archived':archived,
                                'lease': max(now,end) + timedelta(seconds=lease_seconds)}
                return self._public(self.current)
            return None
        finally:
            self.telegram.lock.release()

    @staticmethod
    def _public(job):
        result={key:job[key] for key in ('id','asset','account_mode','page_origin','duration','start','end')}
        if job.get('archived'):
            result['archived']=True
        return result

    @staticmethod
    def _history(job, context, market, now):
        context_fields = {'state', 'asset', 'otc', 'account_mode', 'page_origin', 'step_seconds'}
        market_fields = {'symbol', 'period', 'bars', 'event', 'schema', 'adapter_sha256'}
        if not isinstance(context, dict) or set(context) != context_fields or not isinstance(market, dict) or set(market) != market_fields:
            raise ValueError('invalid_outcome_history')
        name, otc = context['asset'], context['otc']
        if (not isinstance(name, str) or type(otc) is not bool or name+(' (OTC)' if otc else '') != job['asset']
                or not OutcomeFollowup._matches(job, dict(context, fresh=True))):
            raise ValueError('outcome_chart_mismatch')
        period = market['period']
        if (type(period) is not int or period not in (60, 300) or period != context['step_seconds']
                or job['start'] % period or job['duration'] % period
                or market['symbol'] != name.replace('/', '')+('_otc' if otc else '')
                or (market['event'], market['schema']) not in (('history/list/v2', 'v2_time_open_close_high_low'),
                    ('history/list/v2', 'named_ohlc'), ('history/load', 'named_ohlc'))
                or not re.fullmatch('[a-f0-9]{64}', str(market['adapter_sha256']))):
            raise ValueError('invalid_outcome_history')
        expected = list(range(job['start'], job['end'], period))
        rows = market['bars']
        if not isinstance(rows, list) or len(rows) != len(expected):
            raise ValueError('incomplete_outcome_history')
        bars = {}
        for timestamp, row in zip(expected, rows):
            if (not isinstance(row, dict) or set(row) != {'time','open','high','low','close'}
                    or type(row['time']) is not int or row['time'] != timestamp or timestamp + period > now.timestamp()):
                raise ValueError('incomplete_outcome_history')
            try:
                opening, _, _, closing = candle_prices(row)
            except (InvalidOperation, OverflowError, TypeError) as exc:
                raise ValueError('invalid_outcome_history') from exc
            time = datetime.fromtimestamp(timestamp, timezone.utc)
            bars[time] = {'open': opening, 'close': closing, 'time': time.isoformat()}
        digest = sha256(json.dumps(rows, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        return (job['asset'], period, bars, digest, job['account_mode'], job['page_origin'],job.get('source_scope'))

    def observe(self, payload, chart, now=None):
        if not isinstance(payload, dict) or set(payload) != {'id', 'context', 'market'}:
            raise ValueError('invalid_outcome_observation')
        with self.telegram.lock:
            now = now or utcnow()
            job = self.current
            if not job or payload['id'] != job['id'] or now >= job['lease'] or not self._matches(job, chart or {}):
                return {'accepted': False}
            if now.timestamp()<job['end']:
                return {'accepted':False}
            if not any((row['id'], stage['stage']) == job['key'] for row, stage, _, _ in self._pending(chart, now)):
                self.current = None
                return {'accepted': False}
            history = self._history(job, payload['context'], payload['market'], now)
            if job['key'][1]=='correction':
                changed=self.telegram.outcomes.reconcile_history(job['key'][0],history,now)
                self.correction=None
            else:
                changed = self.telegram.outcomes.advance([], now, cycle_id=job['key'][0], history=history)
                if changed and job.get('archived'):
                    row=next(r for r in self.telegram.outcomes.rows if r['id']==job['key'][0])
                    if row['state'] in ('WIN','LOSS','DRAW'):
                        self.archive_requests.pop(row['id'],None)
            self.current = None
        if changed:
            self.telegram.notify()
        return {'accepted': changed}
