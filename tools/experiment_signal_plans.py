"""Exploratory chronological comparison of already-delivered Bot 1 alerts.

This is a selected alert cohort with OHLC proxy outcomes, not a broker-fill
backtest or evidence that a candidate will work on unseen market candles.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from html import escape
from math import sqrt
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'runtime' / 'localbot'
OUT = ROOT / 'reports' / 'workspace'
START = datetime.fromisoformat('2026-11-19T20:25:00+00:00')


def stamp(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def read(relative):
    raw = (DATA / relative).read_bytes()
    return raw, sha256(raw).hexdigest()


def event_fields(row):
    event = row['event']
    source = row.get('source') or {}
    baseline = ((source.get('decision') or {}).get('evidence') or {})
    evidence = event.get('intelligence') or {}
    direction = row['vote']
    pattern = evidence.get('pattern') or {}
    decision = event.get('decision') or {}
    details = decision.get('evidence') or {}
    return {
        'direction': direction,
        'ensemble': event.get('baseline_vote'),
        'pattern': pattern.get('vote'),
        'pattern_reasons': pattern.get('reasons') or [],
        'trend': (evidence.get('trend') or {}).get('vote'),
        'momentum': (evidence.get('momentum') or {}).get('vote'),
        'recent': (evidence.get('recent_bar') or {}).get('vote'),
        'strategy': details.get('strategy'),
        'price_action_agent': (baseline.get('price_action') or {}).get('vote', 'ABSTAIN'),
        'technical_agent': (baseline.get('technical') or {}).get('vote', 'ABSTAIN'),
        'risk_gate': (baseline.get('risk_gate') or {}).get('vote', 'ABSTAIN'),
    }


def unified_agent_quorum_proxy(x):
    direction=x['direction']
    agents=(x['price_action_agent'],x['technical_agent'])
    support=any(vote==direction for vote in agents)
    conflict=any(vote in ('UP','DOWN') and vote!=direction for vote in agents)
    candle_confirmed=(x['recent']==direction and x['trend']==direction and x['momentum']==direction and
                      (x['pattern'] not in ('UP','DOWN') or x['pattern']==direction))
    return x['risk_gate']=='ALLOW' and support and not conflict and candle_confirmed


def plans():
    return {
        'all_logged_alerts': lambda x: True,
        'ensemble_agrees': lambda x: x['ensemble'] == x['direction'],
        'trend_momentum_recent': lambda x: all(x[k] == x['direction'] for k in ('trend', 'momentum', 'recent')),
        'pattern_trend_momentum_recent': lambda x: all(x[k] == x['direction'] for k in ('pattern', 'trend', 'momentum', 'recent')),
        'ensemble_and_trend_momentum': lambda x: x['ensemble'] == x['direction'] and all(x[k] == x['direction'] for k in ('trend', 'momentum', 'recent')),
        'ensemble_and_pattern': lambda x: x['ensemble'] == x['direction'] and x['pattern'] == x['direction'],
        'confirmed_breakout': lambda x: x['strategy'] == 'BREAKOUT_CONFIRMATION' and x['pattern'] == x['direction'] and
            ('resistance_breakout' if x['direction'] == 'UP' else 'support_breakdown') in x['pattern_reasons'],
        'ensemble_confirmed_breakout': lambda x: x['ensemble'] == x['direction'] and x['strategy'] == 'BREAKOUT_CONFIRMATION' and
            ('resistance_breakout' if x['direction'] == 'UP' else 'support_breakdown') in x['pattern_reasons'],
        'confirmed_range_reversal': lambda x: x['strategy'] == 'RANGE_MEAN_REVERSION' and x['pattern'] == x['direction'] and x['recent'] == x['direction'],
        'unified_agent_quorum_proxy': unified_agent_quorum_proxy,
    }


def wilson_lower(successes, total):
    if not total:
        return None
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = p + z * z / (2 * total)
    margin = z * sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    return (center - margin) / denominator


def metrics(rows):
    resolved = [r for r in rows if r['state'] in ('WIN', 'LOSS', 'DRAW')]
    direct = sum(r['stages'][0]['state'] == 'WIN' for r in resolved)
    gale1 = sum(r['stages'][1]['state'] == 'WIN' for r in resolved)
    gale2 = sum(r['stages'][2]['state'] == 'WIN' for r in resolved)
    losses = sum(r['state'] == 'LOSS' for r in resolved)
    total = len(resolved)
    return {
        'selected': len(rows), 'resolved': total, 'unknown_or_pending': len(rows) - total,
        'direct_win': direct, 'gale1_win': gale1, 'gale2_win': gale2, 'full_loss': losses,
        'direct_or_gale1_rate': (direct + gale1) / total if total else None,
        'direct_or_gale1_wilson95_lower': wilson_lower(direct + gale1, total),
        'net_units_fixed_80pct': str(sum((Decimal(r['net_units']) for r in resolved), Decimal('0'))),
    }


def main():
    event_files = ('telegram/alert-events.previous.jsonl', 'telegram/alert-events.jsonl')
    source_hashes = {}
    accepted = {}
    for name in event_files:
        raw, source_hashes[name] = read(name)
        for line in raw.splitlines():
            if line:
                event = json.loads(line)
                if event.get('event') == 'accepted':
                    accepted[event['signal_id']] = event
    sources={}
    for name in ('browser-feed/signals.previous.jsonl','browser-feed/signals.jsonl'):
        raw, source_hashes[name]=read(name)
        for line in raw.splitlines():
            if line:
                source=json.loads(line);sources[source['signal_id']]=source
    outcome_raw, source_hashes['telegram/outcomes.json'] = read('telegram/outcomes.json')
    all_rows = [r for r in json.loads(outcome_raw)['rows'] if stamp(r['accepted_at']) >= START]
    rows = [dict(r,event=accepted[r['signal_id']],source=sources[r['signal_id']])
            for r in all_rows if r['signal_id'] in accepted and r['signal_id'] in sources]
    rows.sort(key=lambda r: stamp(r['accepted_at']))
    if len(rows) < 20:
        raise SystemExit('insufficient_matched_alerts')
    split = int(len(rows) * 0.7)
    boundary = stamp(rows[split]['accepted_at'])
    train = [r for r in rows[:split] if stamp(r['accepted_at']) < boundary - timedelta(minutes=5)]
    test = rows[split:]
    candidates = plans()
    results = {}
    for name, eligible in candidates.items():
        results[name] = {
            'train': metrics([r for r in train if eligible(event_fields(r))]),
            'holdout': metrics([r for r in test if eligible(event_fields(r))]),
        }
    qualifying_train = [name for name, result in results.items()
                        if result['train']['resolved'] >= 10 and
                        result['train']['direct_or_gale1_rate'] is not None and
                        result['train']['direct_or_gale1_rate'] >= .9 and
                        Decimal(result['train']['net_units_fixed_80pct']) > 0]
    # Candidate choice uses the earlier portion only. No holdout result may
    # influence this selection; low sample size still prevents a 90% claim.
    selected = max(qualifying_train, key=lambda name: Decimal(results[name]['train']['net_units_fixed_80pct'])) if qualifying_train else None
    chosen_holdout = results[selected]['holdout'] if selected else None
    achieved = bool(chosen_holdout and chosen_holdout['resolved'] >= 35 and
                    chosen_holdout['direct_or_gale1_wilson95_lower'] is not None and
                    chosen_holdout['direct_or_gale1_wilson95_lower'] >= .9 and
                    Decimal(chosen_holdout['net_units_fixed_80pct']) > 0)
    report = {
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'source': 'accepted Bot 1 alerts with local OHLC proxy outcomes; not broker fills',
        'range_start_utc': START.isoformat(),
        'matched_alerts': len(rows), 'unmatched_outcomes': len(all_rows) - len(rows),
        'train_count_before_purge': split, 'train_count_after_purge': len(train),
        'holdout_count': len(test), 'split_boundary_utc': boundary.isoformat(),
        'payout_assumption': '0.80 per winning stake; losses -1x/-2x/-3x',
        'target': 'direct or GALE 1 win rate >=90% with positive net and Wilson 95% lower bound >=90% on >=35 resolved holdout alerts',
        'candidate_selected_from_train': selected, 'target_achieved': achieved,
        'plans': results, 'source_sha256': source_hashes,
        'limitations': [
            'Only previously accepted signals have outcomes and full event evidence; this is a selected cohort.',
            'No counterfactual for bars where the bot abstained. This cannot establish a future signal rate or 90% accuracy.',
            'OHLC settlement is a proxy; no broker order confirmations or actual profit data.',
            'Multiple candidate filters are compared; exploratory comparisons can overfit even with a chronological split.',
            'The unified quorum row is a conservative proxy because old logs do not retain every barrier-distance input used by the new live gate.',
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / 'signal-plan-experiments-2026-11-21.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    def percent(value):
        return '—' if value is None else f'{value * 100:.1f}%'
    table_rows = ''.join(
        '<tr><td dir="ltr">{}</td><td>{}</td><td>{}</td><td dir="ltr">{}</td>'
        '<td>{}</td><td>{}</td><td dir="ltr">{}</td><td>{}</td></tr>'.format(
            escape(name), result['train']['resolved'], percent(result['train']['direct_or_gale1_rate']),
            escape(result['train']['net_units_fixed_80pct']), result['holdout']['resolved'],
            percent(result['holdout']['direct_or_gale1_rate']),
            escape(result['holdout']['net_units_fixed_80pct']),
            percent(result['holdout']['direct_or_gale1_wilson95_lower']))
        for name, result in results.items())
    verdict = 'ما وصلات حتى قاعدة للدليل المطلوب على 90%' if not achieved else 'الهدف الحسابي تحقق فهاد العينة؛ يلزم اختبار مستقل إضافي'
    html = '''<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8"><title>SNIPER PRO — تجارب قواعد الإشارات</title>
<style>body{{font:16px system-ui;max-width:1180px;margin:32px auto;padding:0 22px;background:#101216;color:#eee}}h1,h2{{color:#dec178}}.muted{{color:#aaa}}.lead{{font-size:20px}}table{{border-collapse:collapse;width:100%;font-size:13px}}th,td{{text-align:right;padding:10px;border-bottom:1px solid #444}}tr:nth-child(even){{background:#1b1e23}}section{{margin:28px 0}}strong{{color:#dec178}}</style>
<h1>تجارب قواعد الإشارات</h1><p class="muted">لقطة {time} UTC · سجلات Bot 1 المحلية · نتائج شموع OHLC فقط</p>
<p class="lead">{verdict}</p>
<p>لقينا {matched} إشارة فيها دليل التحليل ونتيجة؛ {missing} نتيجة أخرى بلا سجل دليل كامل بسبب دوران ملفات السجل. قسمت الإشارات زمنياً: {train} للتطوير بعد فجوة 5 دقائق و{holdout} للاختبار اللاحق. ما استعملناش نتائج الاختبار لاختيار القاعدة.</p>
<section><h2>شنو وقع لأفضل قاعدة على الجزء الأول؟</h2><p>قاعدة <strong dir="ltr">{selected}</strong> بانَت {train_rate} على {train_n} إشارات محسومة فجزء التطوير، وهبطات إلى <strong>{test_rate}</strong> على {test_n} فالجزء اللاحق. هادا ما كيحققش هدف 90%.</p></section>
<section><h2>جميع القواعد المجربة</h2><table><thead><tr><th>القاعدة</th><th>عدد التطوير</th><th>WIN مباشر أو GALE 1</th><th>الصافي الافتراضي</th><th>عدد الاختبار</th><th>WIN مباشر أو GALE 1</th><th>الصافي الافتراضي</th><th>الحد الأدنى الإحصائي 95%</th></tr></thead><tbody>{rows}</tbody></table></section>
<section><h2>حدود النتيجة</h2><p>هاد مقارنة استكشافية لإشارات تسيفطات من قبل، ماشي اختبار لجميع فرص السوق. الشموع المرصودة كتقرب النتيجة ولكن ما كايناش إيصالات صفقات أو ربح حقيقي. نسبة 5 من 5 ما كتعنيش 100% مستقبلاً؛ الحد الأدنى الإحصائي ديالها ضعيف. لا نفعّل قاعدة جديدة على أساس هاد العينة وحدها، ولا نعد بنسبة نجاح.</p></section></html>'''.format(
        time=escape(report['generated_at_utc'][:19]), verdict=verdict,
        matched=len(rows), missing=report['unmatched_outcomes'], train=len(train), holdout=len(test),
        selected=escape(selected or 'لا توجد قاعدة مؤهلة'),
        train_rate=percent(results[selected]['train']['direct_or_gale1_rate']) if selected else '—',
        train_n=results[selected]['train']['resolved'] if selected else 0,
        test_rate=percent(results[selected]['holdout']['direct_or_gale1_rate']) if selected else '—',
        test_n=results[selected]['holdout']['resolved'] if selected else 0,
        rows=table_rows)
    (OUT / 'signal-plan-experiments-2026-11-21.html').write_text(html, encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('matched_alerts', 'unmatched_outcomes', 'train_count_after_purge',
                                             'holdout_count', 'candidate_selected_from_train', 'target_achieved')}, indent=2))
    for name, result in results.items():
        print(name, result['train']['resolved'], result['train']['direct_or_gale1_rate'],
              result['train']['net_units_fixed_80pct'], '|', result['holdout']['resolved'],
              result['holdout']['direct_or_gale1_rate'], result['holdout']['net_units_fixed_80pct'])


if __name__ == '__main__':
    main()
