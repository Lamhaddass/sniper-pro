"""Persistent, local learning from settled Telegram signal candles."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import sqrt
import sqlite3
from threading import Event, Thread
from .entry_timing_study import TIMING_STUDY_VERSION
from .entry_stability import ENTRY_SENSOR_STUDY_VERSION, STABILITY_VERSION
from .direct_quality import DIRECT_QUALITY_VERSION
from .manual_candle_context import MANUAL_CONTEXT_VERSION, SETUPS


DAY_SECONDS = 86400
REPORT_HISTORY_DAYS = 30
STAGES = ('direct', 'gale_1', 'gale_2')
RESULTS = ('WIN', 'LOSS', 'DRAW', 'UNKNOWN', 'PENDING', 'SKIPPED')
BASIS = 'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS'


def strategy_identity(policy, source, duration):
    """Keep configuration changes and actual signal engines in separate cohorts."""
    version = source.get('version') or source.get('pipeline_version') or policy.get('version')
    engine = source.get('engine') or ('manual' if policy.get('version') == '1.2-balanced-fast' else 'unknown')
    config = {key: value for key, value in policy.items()
              if key not in ('policy_id', 'version', 'analysis_period_seconds')}
    fingerprint = policy.get('policy_id') or sha256(
        json.dumps(config, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {
        'engine': engine, 'version': version, 'plan': source.get('strategy'),
        'policy_id': fingerprint, 'duration_seconds': duration,
        'chart_period_seconds': source.get('chart_period_seconds') or policy.get('analysis_period_seconds'),
        'analysis_mode': policy.get('analysis_mode'),
        'indicators': policy.get('indicators', []), 'entry_policy': policy.get('entry_policy'),
    }


def observed_cycle(row):
    if (row.get('source_kind') != 'quotex-browser-observed' or row.get('basis') != BASIS
            or not row.get('id') or not row.get('message_id')):
        return None
    entry = datetime.fromisoformat(row['entry_at'])
    if entry.utcoffset() is None or row.get('state') not in RESULTS:
        return None
    stages = {stage['stage']: stage['state'] for stage in row['stages'] if stage['state'] in RESULTS}
    final = row['state']
    if row.get('manually_resolved'):
        last_stage = len(row['stages']) - 1
        final = next((stages.get(index) for index in range(last_stage, -1, -1)
                      if stages.get(index) in ('WIN', 'DRAW', 'UNKNOWN') or
                      (index == last_stage and stages.get(index) == 'LOSS')), 'UNKNOWN')
    policy = row.get('policy') or {}
    trial = (row.get('radar_review') or {}).get('entry_timing_study') or {}
    timing = trial.get('decision') if trial.get('version') == TIMING_STUDY_VERSION else None
    stability = row.get('entry_stability_study') or {}
    near_level_study = stability.get('wait_near_two_levels')
    sensor = row.get('entry_sensor_study') or {}
    recheck = (stability.get('recheck') or {}).get('decision') if stability.get('version')==STABILITY_VERSION else None
    stability = stability.get('decision') if stability.get('version') == STABILITY_VERSION else None
    if recheck=='wait' or stability=='insufficient' and recheck=='keep':
        stability=recheck
    strategy=strategy_identity(policy, row.get('strategy_origin') or {}, row['duration_seconds'])
    if row.get('entry_guard_version'):
        strategy['entry_guard_version']=row['entry_guard_version']
    direct_trial=row.get('direct_quality_study') or {}
    quality=direct_trial.get('decision') if direct_trial.get('version')==DIRECT_QUALITY_VERSION else None
    manual_context = row.get('manual_candle_context') or {}
    context_setup = manual_context.get('setup') if manual_context.get('version') == MANUAL_CONTEXT_VERSION else None
    return {
        'id': row['id'], 'entry': int(entry.timestamp()), 'asset': row['asset'],
        'account_mode': row.get('source_account_mode') or 'unknown',
        'source': 'radar' if row.get('source_scope') == 'radar' else 'chart_trade',
        'strategy': strategy,
        'stages': {name: stages.get(index, 'SKIPPED') for index, name in enumerate(STAGES)},
        'final': final,
        'entry_timing_study': timing if timing in ('keep', 'wait') else None,
        'entry_stability_study': stability if stability in ('keep','wait','insufficient') else None,
        'entry_stability_rechecked': recheck in ('keep','wait'),
        'entry_sensor_study': (('repeated' if sensor['shadow_repeated'] else 'single' if sensor['triggers']
                               else 'clear' if sensor['observations'] else 'insufficient')
                               if sensor.get('version')==ENTRY_SENSOR_STUDY_VERSION else None),
        'entry_near_two_levels_study': near_level_study if type(near_level_study) is bool else None,
        'direct_quality_study': quality if quality in ('keep','wait','insufficient') else None,
        'manual_candle_setup': context_setup if context_setup in SETUPS else None,
    }


def summarize(values):
    counts = Counter(values)
    decided = counts['WIN'] + counts['LOSS']
    return {**{state.lower(): counts[state] for state in RESULTS}, 'decided': decided,
            'win_rate': round(counts['WIN'] / decided, 4) if decided else None,
            'loss_rate': round(counts['LOSS'] / decided, 4) if decided else None}


def evidence_state(direct, engine):
    n = direct['decided']
    if engine == 'unknown' or n < 20:
        return 'insufficient'
    p = direct['win'] / n
    z2 = 1.96 ** 2
    center = p + z2 / (2 * n)
    distance = 1.96 * sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    adjusted = 1 + z2 / n
    if (center - distance) / adjusted > .5:
        return 'stronger'
    if (center + distance) / adjusted < .5:
        return 'weaker'
    return 'inconclusive'


def daily_report(day, rows, available_from):
    cohorts = defaultdict(list)
    for row in rows:
        strategy = row['strategy']
        key = (row['account_mode'], strategy['engine'], strategy['version'], strategy['plan'],
               strategy['policy_id'], strategy['duration_seconds'], strategy['chart_period_seconds'],
               strategy.get('entry_guard_version'))
        cohorts[key].append(row)

    def results(cycles):
        return {**{stage: summarize(cycle['stages'][stage] for cycle in cycles) for stage in STAGES},
                'final': summarize(cycle['final'] for cycle in cycles)}

    strategies = []
    for cycles in cohorts.values():
        sample = cycles[0]
        counts = results(cycles)
        strategies.append({'strategy': sample['strategy'], 'account_mode': sample['account_mode'],
                           'sample': len(cycles), 'results': counts,
                           'evidence': evidence_state(counts['direct'], sample['strategy']['engine'])})
    evidence_order = {'stronger': 0, 'weaker': 1, 'inconclusive': 2, 'insufficient': 3}
    strategies.sort(key=lambda item: (evidence_order[item['evidence']], -item['sample'],
                                       item['strategy']['policy_id']))
    start = datetime.fromtimestamp(day, timezone.utc)
    timing = {action: results([row for row in rows if row.get('entry_timing_study') == action])
              for action in ('keep', 'wait')}
    timing['sample'] = sum(row.get('entry_timing_study') in ('keep', 'wait') for row in rows)
    stability_groups={action:[row for row in rows if row.get('entry_stability_study')==action]
                      for action in ('keep','wait','insufficient')}
    stability={action:results(group) for action,group in stability_groups.items()}
    stability['counts']={action:len(group) for action,group in stability_groups.items()}
    stability['entry_rechecks']=sum(row.get('entry_stability_rechecked',False) for row in rows)
    direct_groups={action:[row['stages']['direct'] for row in rows if row.get('direct_quality_study')==action]
                   for action in ('keep','wait','insufficient')}
    direct_quality={action:summarize(group) for action,group in direct_groups.items()}
    direct_quality['baseline']=summarize(direct_groups['keep']+direct_groups['wait'])
    direct_quality['counts']={action:len(group) for action,group in direct_groups.items()}
    direct_quality['evidence']=evidence_state(direct_quality['keep'],'manual')
    manual_groups = defaultdict(list)
    for row in rows:
        if row.get('manual_candle_setup'):
            key = (row['account_mode'], row['asset'].endswith(' (OTC)'), row['manual_candle_setup'])
            manual_groups[key].append(row['stages']['direct'])
    return {
        'start': start.isoformat(), 'end': (start + timedelta(days=1)).isoformat(),
        'basis': BASIS, 'sample': len(rows), 'partial_history': day < available_from,
        'results': results(rows), 'strategies': strategies,
        'entry_timing_study': timing,
        'entry_stability_study': stability,
        'direct_quality_study': direct_quality,
        'entry_sensor_study': {
            'pre_entry': {group:summarize(row['stages']['direct'] for row in rows if row.get('entry_sensor_study')==group)
                          for group in ('repeated','single','clear','insufficient')},
            'pre_send_wait': summarize(row['stages']['direct'] for row in rows if row.get('entry_near_two_levels_study') is True),
        },
        'manual_candle_study': [
            {'account_mode': mode, 'otc': otc, 'setup': setup, 'direct': summarize(group)}
            for (mode, otc, setup), group in sorted(manual_groups.items())
        ],
    }


class StrategyLearning:
    def __init__(self, path, ledger_path, *, clock=lambda: datetime.now(timezone.utc), background=True):
        self.path = path
        self.ledger_path = ledger_path
        self.clock = clock
        self.stop = Event()
        self.signature = None
        self.day = None
        self.error = None
        self.reports = []
        self.current = None
        self.thread = None
        if background:
            self.thread = Thread(target=self._run, name='strategy-learning', daemon=True)
            self.thread.start()

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=2)
        con.executescript('''
            CREATE TABLE IF NOT EXISTS cycles (id TEXT PRIMARY KEY, entry INTEGER NOT NULL, body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS cycles_entry ON cycles(entry);
            CREATE TABLE IF NOT EXISTS daily_reports (day INTEGER PRIMARY KEY, body TEXT NOT NULL);
        ''')
        return con

    def refresh(self, now=None):
        now = now or self.clock()
        day = int(now.timestamp()) // DAY_SECONDS * DAY_SECONDS
        try:
            file = self.ledger_path.stat()
            signature = (file.st_mtime_ns, file.st_size)
        except FileNotFoundError:
            signature = None
        if day == self.day and signature == self.signature:
            return

        changed = set()
        with closing(self._connect()) as con, con:
            if signature is not None and (self.day is None or signature != self.signature):
                ledger = json.loads(self.ledger_path.read_text(encoding='utf-8-sig'))
                if ledger.get('version') != 1 or not isinstance(ledger.get('rows'), list):
                    raise ValueError('strategy_learning_invalid_ledger')
                for row in ledger['rows']:
                    cycle = observed_cycle(row)
                    if not cycle:
                        continue
                    body = json.dumps(cycle, sort_keys=True, allow_nan=False)
                    write = con.execute('''INSERT INTO cycles VALUES (?,?,?)
                        ON CONFLICT(id) DO UPDATE SET entry=excluded.entry, body=excluded.body
                        WHERE cycles.body<>excluded.body''', (cycle['id'], cycle['entry'], body))
                    if write.rowcount:
                        changed.add(cycle['entry'] // DAY_SECONDS * DAY_SECONDS)
            first, = con.execute('SELECT min(entry) FROM cycles').fetchone()
            latest, = con.execute('SELECT max(day) FROM daily_reports').fetchone()
            earliest = day - REPORT_HISTORY_DAYS * DAY_SECONDS
            if latest is None:
                start = min(day - DAY_SECONDS, (first // DAY_SECONDS * DAY_SECONDS) if first is not None else day)
            else:
                start = latest + DAY_SECONDS
            changed.update(range(max(earliest, start), day, DAY_SECONDS))
            for target in sorted(changed):
                if not earliest <= target < day:
                    continue
                rows = con.execute('SELECT body FROM cycles WHERE entry>=? AND entry<? ORDER BY entry,id',
                                   (target, target + DAY_SECONDS))
                report = daily_report(target, [json.loads(body) for body, in rows],
                                      first if first is not None else day)
                con.execute('INSERT OR REPLACE INTO daily_reports VALUES (?,?)',
                            (target, json.dumps(report, allow_nan=False)))
            reports = [json.loads(body) for body, in con.execute(
                'SELECT body FROM daily_reports ORDER BY day DESC LIMIT ?', (REPORT_HISTORY_DAYS,))]
            current_rows = con.execute('SELECT body FROM cycles WHERE entry>=? AND entry<? ORDER BY entry,id',
                                       (day, day + DAY_SECONDS))
            current = daily_report(day, [json.loads(body) for body, in current_rows],
                                   first if first is not None else int(now.timestamp()))
        self.reports = reports
        self.current = current
        self.signature = signature
        self.day = day

    def _run(self):
        while not self.stop.is_set():
            try:
                self.refresh()
                self.error = None
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                self.error = 'strategy_learning_unavailable'
            self.stop.wait(15)

    def status(self, *, include_history=False):
        reports = self.reports
        return {'latest': reports[0] if reports else None, 'current': self.current,
                'history': reports if include_history else [], 'error': self.error}

    def guidance(self, account_mode, duration):
        reports = self.reports
        report = reports[0] if reports else None
        if not report or account_mode not in ('real', 'demo'):
            return None
        candidates = [row for row in report['strategies'] if row['account_mode'] == account_mode
                      and row['strategy']['duration_seconds'] == duration]
        return {'start': report['start'], 'end': report['end'], 'basis': report['basis'],
                'advisory': True, 'stronger': [row for row in candidates if row['evidence'] == 'stronger'][:3],
                'weaker': [row for row in candidates if row['evidence'] == 'weaker'][:3],
                'sample': sum(row['sample'] for row in candidates)}

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)
