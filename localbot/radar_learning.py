"""Local, prospective study of Radar decisions and exact DIRECT candle outcomes."""
from collections import Counter
from contextlib import closing
import json
import sqlite3

from .ai_trading import parse_rows
from .ai_trading_replay import direct_result
from .entry_timing_study import TIMING_STUDY_VERSION, advance_timing_trial
from .radar_timeframes import context_period, radar_timeframes
from .telegram_alerts import NEXT_MINUTE_MAX_ALERT_AGE_SECONDS


OBSERVED_OUTCOME_BASIS = 'OBSERVED_OHLC_PROXY_NOT_BROKER_FILLS'
OUTCOME_STATES = ('WIN', 'LOSS', 'DRAW', 'UNKNOWN', 'PENDING')


class RadarLearning:
    def __init__(self, path):
        self.path=path

    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        con=sqlite3.connect(self.path,timeout=.3)
        con.execute('''CREATE TABLE IF NOT EXISTS study (
            asset TEXT, mode TEXT, origin TEXT, closed_at INTEGER, duration INTEGER,
            decision TEXT, evidence TEXT, result TEXT,
            PRIMARY KEY(asset,mode,origin,closed_at,duration)
        )''')
        con.execute('''CREATE TABLE IF NOT EXISTS strategy_references (
            policy_id TEXT NOT NULL, version TEXT NOT NULL, first_entry TEXT NOT NULL,
            reviewed_at TEXT NOT NULL, reference TEXT NOT NULL,
            PRIMARY KEY(policy_id,version,first_entry,reviewed_at)
        )''')
        con.execute('''CREATE TABLE IF NOT EXISTS timing_trials (
            signal_id TEXT PRIMARY KEY, asset TEXT NOT NULL, mode TEXT NOT NULL, origin TEXT NOT NULL,
            original_entry INTEGER NOT NULL, trial TEXT NOT NULL, state TEXT NOT NULL, result TEXT
        )''')
        con.execute('''CREATE INDEX IF NOT EXISTS timing_trials_asset
            ON timing_trials(asset,mode,origin,original_entry)''')
        return con

    def record_timing_trial(self, snapshot, trial):
        if trial['version'] != TIMING_STUDY_VERSION or trial['decision'] != 'wait':
            return
        binding=snapshot['data']['workspace_binding']
        with closing(self.connect()) as con, con:
            con.execute('''INSERT OR IGNORE INTO timing_trials VALUES (?,?,?,?,?,?,?,NULL)''',
                        (snapshot['signal_id'],snapshot['asset'],binding['account_mode'],binding['page_origin'],
                         trial['original_entry'],json.dumps(trial,allow_nan=False),'waiting'))

    def timing_followups(self, now):
        if not self.path.is_file():
            return {}
        cutoff=int(now.timestamp())
        start=cutoff//86400*86400-29*86400
        with closing(self.connect()) as con:
            rows=con.execute('''SELECT original_entry,state,result,trial FROM timing_trials
                WHERE original_entry>=? AND original_entry<=?''',(start,cutoff+300)).fetchall()
        windows={}
        for entry,state,result,trial in rows:
            evidence=json.loads(trial)
            period=evidence.get('period_seconds',60)
            if entry>cutoff+period:
                continue
            if state=='waiting' and cutoff>=entry+period:
                state='unobserved_retest'
            if state=='reconfirmed' and not result:
                result='unknown' if cutoff>=entry+2*period+120 else 'pending'
            bucket=windows.setdefault(str(entry//86400*86400),Counter())
            bucket[state]+=1
            if result:
                bucket['hypothetical_'+result]+=1
            if evidence.get('held_before_send'):
                bucket['held_before_send']+=1
                outcome=evidence.get('held_original_direct') or ('unknown' if cutoff>=entry+period+120 else 'pending')
                bucket['held_original_'+outcome]+=1
        return {key:dict(counts) for key,counts in windows.items()}

    def record_strategy_reference(self, rows, reviewed_at):
        """Archive an approved cohort of accepted signals for later comparison."""
        if (not rows or any(row.get('basis') != OBSERVED_OUTCOME_BASIS
                            or row.get('source_kind') != 'quotex-browser-observed'
                            or row.get('manually_resolved') is not False
                            or not row.get('message_id') or not row.get('signal_id')
                            or not row.get('stages') or not row.get('entry_at')
                            for row in rows)
                or len({row['signal_id'] for row in rows}) != len(rows)):
            raise ValueError('invalid_strategy_reference_cohort')
        policy = rows[0].get('policy') or {}
        if (not policy.get('policy_id') or not policy.get('version')
                or any(row.get('policy') != policy for row in rows)):
            raise ValueError('mixed_strategy_reference_policy')

        direct = Counter(row['stages'][0]['state'] for row in rows)
        final = Counter(row['state'] for row in rows)
        if (set(direct) | set(final)) - set(OUTCOME_STATES):
            raise ValueError('invalid_strategy_reference_outcome')
        entries = sorted(row['entry_at'] for row in rows)
        key = (policy['policy_id'], policy['version'], entries[0], reviewed_at)
        record = {
            'basis': OBSERVED_OUTCOME_BASIS, 'policy': policy,
            'first_entry': entries[0], 'last_entry': entries[-1],
            'reviewed_at': reviewed_at, 'sample': len(rows),
            'direct': {state: direct[state] for state in OUTCOME_STATES},
            'final': {state: final[state] for state in OUTCOME_STATES},
            'gale_wins': {f'gale_{stage}': sum(
                row['state'] == 'WIN' and len(row['stages']) > stage
                and row['stages'][stage]['state'] == 'WIN' for row in rows
            ) for stage in (1, 2)},
            'sources': dict(Counter(
                'radar' if row.get('source_scope') == 'radar' else 'chart_trade'
                for row in rows)),
        }
        with closing(self.connect()) as con, con:
            con.execute('''INSERT INTO strategy_references VALUES (?,?,?,?,?)
                ON CONFLICT(policy_id,version,first_entry,reviewed_at) DO NOTHING''',
                        (*key, json.dumps(record, allow_nan=False)))
            saved, = con.execute('''SELECT reference FROM strategy_references
                WHERE policy_id=? AND version=? AND first_entry=? AND reviewed_at=?''', key).fetchone()
        return json.loads(saved)

    def observe(self, view, opportunity, duration, now):
        chart=view.get('chart') or {}
        source=view.get('raw_source') or view.get('snapshot') or {}
        data=source.get('data') or {}
        binding=data.get('workspace_binding') or {}
        period=chart.get('step_seconds')
        if ((period,duration) not in ((60,60),(60,300),(300,300)) or not chart.get('fresh')
                or data.get('kind')!='quotex-browser-observed'
                or (data.get('capture') or {}).get('synthetic') is not False
                or any(binding.get(key)!=chart.get(key) for key in ('context_id','asset','otc','account_mode','page_origin'))):
            return
        cutoff=int(now.timestamp())
        bars=parse_rows(view.get('observed_chart') or source.get('chart') or [],period,cutoff)
        if not bars:return
        closed_at=max(bars)+period
        if opportunity and opportunity.get('source_close',closed_at)!=closed_at:
            opportunity=None
        identity=(source['asset'],chart['account_mode'],chart['page_origin'])
        decision=opportunity['direction'] if opportunity else 'ABSTAIN'
        context=radar_timeframes(source,view,now,decision)
        symbol=chart['asset'].replace('/','')+('_otc' if chart['otc'] else '')
        evidence={'timeframes':context,'reason':(opportunity or {}).get('radar_reason'),
                  'capture_key':f'{symbol}-{period}-{closed_at-period}.png','source_period':period}
        with closing(self.connect()) as con, con:
            if 0<=cutoff-closed_at<NEXT_MINUTE_MAX_ALERT_AGE_SECONDS:
                con.execute('INSERT OR IGNORE INTO study VALUES (?,?,?,?,?,?,?,NULL)',
                            (*identity,closed_at,duration,decision,json.dumps(evidence,allow_nan=False)))
            pending=con.execute('''SELECT closed_at,duration,decision,evidence FROM study
                WHERE asset=? AND mode=? AND origin=? AND result IS NULL AND decision IN ('UP','DOWN')
                AND closed_at+?+duration<=? AND closed_at>=?''',(*identity,period,cutoff,min(bars)-period)).fetchall()
            for end,length,vote,prior_evidence in pending:
                if json.loads(prior_evidence).get('source_period',60)!=period:
                    continue
                result=direct_result(bars,end,length,cutoff,vote,source_period=period)
                if result:
                    con.execute('UPDATE study SET result=? WHERE asset=? AND mode=? AND origin=? AND closed_at=? AND duration=?',
                                (result,*identity,end,length))
            waiting=con.execute('''SELECT signal_id,trial,state,result FROM timing_trials
                WHERE asset=? AND mode=? AND origin=? AND original_entry<=? AND original_entry>=?''',
                (*identity,cutoff,cutoff-86400)).fetchall()
            for signal_id, trial, state, previous_result in waiting:
                evidence=json.loads(trial)
                if evidence.get('period_seconds',60)!=period:
                    continue
                updated,result=(state,previous_result) if previous_result else advance_timing_trial(evidence,state,bars,cutoff)
                original=None
                if evidence.get('held_before_send') and not evidence.get('held_original_direct'):
                    original=direct_result(bars,evidence['source_close'],period,cutoff,evidence['direction'],source_period=period)
                    if original:evidence['held_original_direct']=original
                if updated!=state or result!=previous_result or original:
                    con.execute('UPDATE timing_trials SET state=?,result=?,trial=? WHERE signal_id=?',
                                (updated,result,json.dumps(evidence,allow_nan=False),signal_id))
            con.execute('DELETE FROM study WHERE rowid IN (SELECT rowid FROM study ORDER BY closed_at DESC LIMIT -1 OFFSET 3000)')
            con.execute('DELETE FROM timing_trials WHERE original_entry<?',(cutoff-31*86400,))

    def summary(self, now):
        if not self.path.is_file():
            return {'mode':'shadow','observations':0,'five_minute_contexts':{},'strategy_references':[]}
        cutoff=int(now.timestamp())
        with closing(self.connect()) as con:
            rows=con.execute('SELECT decision,evidence,result,closed_at,duration FROM study').fetchall()
            references=con.execute('''SELECT reference FROM strategy_references
                ORDER BY reviewed_at DESC, first_entry DESC LIMIT 20''').fetchall()
        contexts={}
        for decision,evidence,result,closed,length in rows:
            evidence=json.loads(evidence)
            period=evidence.get('source_period',60)
            context=evidence['timeframes'].get(str(context_period(length)),{'state':'warming_up'})
            relation=context.get('relation') or context['state']
            counts=contexts.setdefault(relation,{key:0 for key in ('win','loss','draw','pending','unconfirmed','abstain')})
            state='abstain' if decision=='ABSTAIN' else result or (
                'pending' if cutoff<closed+period+length+120 else 'unconfirmed')
            counts[state]+=1
        return {'mode':'shadow','observations':len(rows),'five_minute_contexts':contexts,
                'strategy_references':[json.loads(reference) for reference, in references]}
