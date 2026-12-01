from datetime import datetime, timedelta, timezone
import json

from localbot.strategy_learning import BASIS, StrategyLearning, daily_report, observed_cycle


MIDNIGHT = datetime(2026, 11, 29, tzinfo=timezone.utc)


def signal(number, entry, states, final, **changes):
    row = {
        'id': str(number), 'message_id': number, 'entry_at': entry.isoformat(),
        'asset': 'NZD/CHF (OTC)', 'duration_seconds': 60, 'source_account_mode': 'real',
        'source_kind': 'quotex-browser-observed', 'basis': BASIS,
        'policy': {'version': '1.2-balanced-fast', 'policy_id': 'manual', 'entry_policy': 'next_minute'},
        'state': final,
        'stages': [{'stage': index, 'state': state} for index, state in enumerate(states)],
    }
    return {**row, **changes}


def write_ledger(path, rows):
    path.write_text(json.dumps({'version': 1, 'rows': rows}), encoding='utf-8')


def test_daily_report_persists_stages_and_revises_late_observation(tmp_path):
    path, ledger = tmp_path / 'learning.sqlite3', tmp_path / 'outcomes.json'
    entry = MIDNIGHT - timedelta(minutes=2)
    direct = signal(1, entry, ['WIN', 'SKIPPED', 'SKIPPED'], 'WIN')
    recovery = signal(2, entry, ['LOSS', 'WIN', 'SKIPPED'], 'WIN')
    late = signal(3, entry, ['LOSS', 'LOSS', 'PENDING'], 'PENDING')
    manual = signal(4, entry, ['UNKNOWN', 'SKIPPED', 'SKIPPED'], 'WIN', manually_resolved=True)
    next_day = signal(5, MIDNIGHT, ['PENDING', 'PENDING', 'PENDING'], 'PENDING')
    ignored = signal(6, entry, ['WIN'], 'WIN', source_kind='synthetic')
    write_ledger(ledger, [direct, recovery, late, manual, next_day, ignored])
    agent = StrategyLearning(path, ledger, background=False)
    agent.refresh(MIDNIGHT - timedelta(seconds=1))
    assert agent.status()['current']['sample'] == 4
    agent.refresh(MIDNIGHT)
    report = agent.status()['latest']
    assert agent.status()['current']['sample'] == 1
    assert report['sample'] == 4
    assert report['results']['direct']['win_rate'] == .3333
    assert report['results']['direct']['loss_rate'] == .6667
    assert report['results']['gale_1']['win'] == 1
    assert report['results']['gale_1']['loss'] == 1
    assert report['results']['gale_2']['pending'] == 1
    assert report['results']['final']['unknown'] == 1

    settled = signal(3, entry, ['LOSS', 'LOSS', 'LOSS'], 'LOSS')
    write_ledger(ledger, [settled, next_day])
    restarted = StrategyLearning(path, ledger, background=False)
    restarted.refresh(MIDNIGHT + timedelta(minutes=2))
    report = restarted.status(include_history=True)['history'][0]
    assert report['sample'] == 4
    assert report['results']['gale_2']['loss'] == 1
    assert report['results']['gale_2']['pending'] == 0
    assert report['results']['final']['loss'] == 1


def test_advice_separates_policy_account_and_engine(tmp_path):
    path, ledger = tmp_path / 'learning.sqlite3', tmp_path / 'outcomes.json'
    entry = MIDNIGHT - timedelta(hours=1)
    strong = [signal(i, entry, ['WIN'], 'WIN') for i in range(1, 21)]
    alternative = {'engine': 'ai-auto', 'version': '2', 'strategy': 'trend'}
    weak = [signal(i, entry, ['LOSS', 'LOSS', 'WIN'], 'WIN',
                   strategy_origin=alternative) for i in range(21, 41)]
    demo = signal(41, entry, ['WIN'], 'WIN', source_account_mode='demo')
    write_ledger(ledger, [*strong, *weak, demo])
    agent = StrategyLearning(path, ledger, background=False)
    agent.refresh(MIDNIGHT)
    assert agent.guidance('real', 60)['stronger'][0]['strategy']['engine'] == 'manual'
    assert agent.guidance('real', 60)['weaker'][0]['strategy']['plan'] == 'trend'
    assert agent.guidance('demo', 60)['sample'] == 1
    assert agent.guidance('demo', 60)['stronger'] == []
    assert agent.guidance('real', 300)['sample'] == 0
    assert agent.status()['latest']['results']['gale_2']['win'] == 20


def test_daily_reports_include_empty_days_after_offline_gap(tmp_path):
    path, ledger = tmp_path / 'learning.sqlite3', tmp_path / 'outcomes.json'
    cycle = signal(1, MIDNIGHT, ['DRAW', 'SKIPPED', 'SKIPPED'], 'DRAW')
    write_ledger(ledger, [cycle])
    agent = StrategyLearning(path, ledger, background=False)
    agent.refresh(MIDNIGHT)
    agent.refresh(MIDNIGHT + timedelta(days=3))
    assert [report['sample'] for report in agent.status(include_history=True)['history'][:3]] == [0, 0, 1]
    results = daily_report(int(MIDNIGHT.timestamp()), [observed_cycle(cycle)], int(MIDNIGHT.timestamp()))
    assert results['results']['direct']['win_rate'] is None
    assert results['results']['direct']['draw'] == 1

    
def test_manually_closed_two_stage_signal_retains_observed_final_loss():
    row = signal(55, MIDNIGHT, ['LOSS', 'LOSS'], 'LOSS', manually_resolved=True)
    assert observed_cycle(row)['final'] == 'LOSS'
    legacy = signal(56, MIDNIGHT, ['LOSS', 'LOSS', 'PENDING'], 'LOSS', manually_resolved=True)
    assert observed_cycle(legacy)['final'] == 'UNKNOWN'
