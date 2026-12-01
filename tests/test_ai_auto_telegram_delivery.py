"""End-to-end mocked tests for AI AUTO + Signal Delivery Mode -> Telegram Bot 1."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import pytest

from localbot.analysis_preferences import AnalysisPreferences
from localbot.outcomes import OutcomeBook
from localbot.telegram_alerts import TelegramAlerts, TelegramError, eligible
from localbot.server import BotState


class FakeTelegramAPI:
    def __init__(self, token, *, fail_code=None):
        self.token = token
        self.fail_code = fail_code
        self.calls = []
        self._msg_id = 100

    def call(self, method, payload):
        self.calls.append((method, payload))
        if method == 'getMe':
            return {'id': 999001, 'is_bot': True, 'username': 'SniperMockBot1'}
        if method == 'getUpdates':
            return []
        if method in ('sendMessage', 'sendPhoto'):
            if self.fail_code:
                raise TelegramError(self.fail_code)
            self._msg_id += 1
            return {'message_id': self._msg_id}
        return {'message_id': self._msg_id}


def _trending_candles(end_time, count=65, direction='UP'):
    """Build strictly closed 1M trending OHLC candles ending at end_time."""
    rows = []
    base = 1.10000
    step = 0.00025 if direction == 'UP' else -0.00025
    start = end_time - timedelta(seconds=60 * count)
    for i in range(count):
        t = start + timedelta(seconds=60 * i)
        op = round(base + i * step, 5)
        cl = round(op + step * 0.85, 5)
        hi = round(max(op, cl) + 0.00008, 5)
        lo = round(min(op, cl) - 0.00004, 5)
        rows.append({'time': t.isoformat(), 'open': f'{op:.5f}', 'high': f'{hi:.5f}', 'low': f'{lo:.5f}', 'close': f'{cl:.5f}'})
    return rows


def _flat_candles(end_time, count=65):
    """Build middle-of-range choppy candles that AI AUTO must ABSTAIN on."""
    rows = []
    start = end_time - timedelta(seconds=60 * count)
    for i in range(count):
        t = start + timedelta(seconds=60 * i)
        delta = 0.00010 if i % 2 == 0 else -0.00010
        op = round(1.10000 + delta, 5)
        cl = 1.10000
        hi = round(max(op, cl) + 0.00010, 5)
        lo = round(min(op, cl) - 0.00010, 5)
        rows.append({'time': t.isoformat(), 'open': f'{op:.5f}', 'high': f'{hi:.5f}', 'low': f'{lo:.5f}', 'close': f'{cl:.5f}'})
    return rows


def _make_view(now, rows, *, asset='EUR/USD', otc=True, payout_bps=8500, stale=False, asset_mismatch=False, account_mode='demo'):
    bar_close = now.replace(second=0, microsecond=0)
    if stale:
        bar_close = bar_close - timedelta(seconds=180)
    display_asset = f'{asset} (OTC)' if otc else asset
    snap_asset = 'GBP/USD (OTC)' if asset_mismatch else display_asset
    digest = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    snap = {
        'asset': snap_asset,
        'available_at': bar_close.isoformat(),
        'signal_id': digest[:16],
        'assumptions': {'step_seconds': 60, 'expiry_bars': 1},
        'decision': {'vote': 'UP', 'reasons': ['research_evidence_aligned']},
        'agents': [
            {'agent': 'technical', 'vote': 'UP', 'evidence': {'ema_fast': 1.11, 'ema_slow': 1.10, 'rsi': 62.0, 'macd_histogram': 0.0003, 'atr': 0.0002}},
            {'agent': 'price_action', 'vote': 'UP', 'evidence': {}},
            {'agent': 'market_regime', 'vote': 'ALLOW', 'evidence': {}},
            {'agent': 'risk_gate', 'vote': 'ALLOW', 'evidence': {}},
        ],
        'data': {
            'kind': 'quotex-browser-observed',
            'sha256': digest,
            'workspace_binding': {
                'context_id': 'ctx-test-1',
                'asset': asset,
                'otc': otc,
                'step_seconds': 60,
                'account_mode': account_mode,
            },
            'capture': {
                'synthetic': False,
                'payout': {'asset': display_asset, 'payout_bps': payout_bps},
            },
        },
        'chart': rows,
    }
    return {
        'state': 'browser_candles_analysis',
        'price_feed_connected': True,
        'chart': {
            'state': 'observed',
            'fresh': True,
            'context_id': 'ctx-test-1',
            'asset': asset,
            'otc': otc,
            'step_seconds': 60,
            'account_mode': account_mode,
            'received_at': now.isoformat(),
        },
        'feed': {'last_tick': now.timestamp()},
        'observed_chart': rows,
        'snapshot': snap,
        'watch_views': [],
    }


def _setup_alerts(tmp_path, view_holder, now_holder, prefs, *, fail_code=None, payout_bps=8500, serial=True):
    api_holder = {}

    def factory(token):
        api = FakeTelegramAPI(token, fail_code=fail_code)
        api_holder['api'] = api
        return api

    outcomes = OutcomeBook(tmp_path / 'tg')
    alerts = TelegramAlerts(
        lambda: view_holder['view'],
        tmp_path / 'tg',
        api_factory=factory,
        clock=lambda: now_holder['t'].timestamp(),
        background=False,
        outcomes=outcomes,
        live_guard=lambda snap: payout_bps >= 8000,
        serial_signals=serial,
        analysis_prefs_provider=prefs.get,
        payout_provider=lambda asset, dur: {'allowed': payout_bps >= 8000, 'quote': {'asset': asset, 'payout_bps': payout_bps}},
    )
    alerts.connect('123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA')
    alerts.chat_id = 777001
    alerts.set_presentation({'photos_enabled': False, 'timezone': 'Africa/Casablanca', 'broker_url': ''})
    return alerts, api_holder['api'], outcomes


def _start_session(alerts):
    policy = {
        'watchlist': ['*'],
        'duration_seconds': 60,
        'indicators': ['EMA', 'RSI', 'MACD'],
        'analysis_mode': 'research',
        'ml_enabled': False,
        'price_action_filter': True,
        'regime_filter': True,
        'entry_policy': 'next_minute',
    }
    alerts.confirm_session({'policy': policy, 'delivery': {'max_signals': 5, 'runtime_seconds': 3600}, 'new_session': True})


def test_preferences_defaults_and_live_gate(tmp_path):
    prefs = AnalysisPreferences(tmp_path)
    assert prefs.get() == {'engine': 'manual', 'delivery_mode': 'shadow', 'live_approved': False}
    with pytest.raises(ValueError, match='live_delivery_approval_required'):
        prefs.set({'delivery_mode': 'live'})
    updated = prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    assert updated == {'engine': 'ai-auto', 'delivery_mode': 'demo', 'live_approved': False}
    reloaded = AnalysisPreferences(tmp_path)
    assert reloaded.get() == updated


def test_shadow_mode_sends_nothing(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'shadow'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    # Advance to next closed bar
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    alerts.poll_once()
    sent_calls = [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')]
    assert sent_calls == []
    assert alerts.diagnostic['state'] == 'alert_shadow_only'
    assert alerts.counters['accepted'] == 0


def test_demo_mode_routes_ai_auto_call_through_signalsession_and_dedupes_and_gale_blocks(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows_bar1 = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows_bar1[:-1], payout_bps=8500)}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs, payout_bps=8500, serial=True)
    _start_session(alerts)

    # Bar 1 closes -> AI AUTO UPTREND -> BUY sent to mocked Telegram Bot 1
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows_bar1, payout_bps=8500)
    alerts.poll_once()

    sent_calls = [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')]
    assert len(sent_calls) == 1
    text = sent_calls[0][1]['text']
    assert 'BUY' in text
    assert 'DEMO' in text and 'AI AUTO' in text and 'غير مثبت الربحية' in text
    assert '85%' in text
    assert '1.ª GALE' in text and '2.ª GALE' not in text
    assert alerts.counters['accepted'] == 1

    # Repeated poll on same candle -> NO duplicate message
    alerts.poll_once()
    assert len([c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')]) == 1

    # Next candle while GALE cycle from bar 1 is still active -> blocked by single-active-cycle gate
    now_holder['t'] = t0 + timedelta(seconds=120)
    rows_bar2 = _trending_candles(now_holder['t'].replace(second=0), direction='UP')
    view_holder['view'] = _make_view(now_holder['t'], rows_bar2, payout_bps=8500)
    alerts.poll_once()
    assert len([c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')]) == 1
    assert alerts.diagnostic['state'] in ('alert_waiting_direct', 'alert_waiting_gale', 'alert_waiting_outcome', 'alert_cycle_active')


def test_live_mode_real_account_delivers_alert_only_after_owner_selection(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'live', 'live_approved': True})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1], account_mode='real')}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows, account_mode='real')
    alerts.poll_once()
    sent = [call for call in api.calls if call[0] in ('sendMessage', 'sendPhoto')]
    assert len(sent) == 1
    assert 'AI AUTO' in sent[0][1]['text']
    assert 'DEMO' not in sent[0][1]['text']
    assert alerts.last_dispatch['state'] == 'telegram_api_accepted'
    assert alerts.status()['execution_enabled'] is False


def test_paused_session_sends_nothing(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    alerts.settings(False, False)  # Explicitly PAUSE Bot 1
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []


def test_unqualified_abstain_sends_nothing(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _flat_candles(t0.replace(second=0) + timedelta(seconds=60))
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []
    assert alerts.diagnostic['decision'] == 'ABSTAIN'


def test_ai_auto_cannot_override_independent_risk_gate(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    view_holder['view']['snapshot']['agents'][-1]['vote'] = 'BLOCK'
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []
    assert alerts.diagnostic['decision'] == 'ABSTAIN'
    assert 'ai_auto_risk_veto' in alerts.diagnostic['reasons']


def test_baseline_abstain_does_not_veto_supported_ai_direction(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    view_holder['view']['snapshot']['decision'] = {'vote': 'ABSTAIN', 'reasons': ['directional_consensus_missing']}
    alerts.poll_once()
    assert len([c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')]) == 1
    assert alerts.last_dispatch['state'] == 'telegram_api_accepted'


def test_ai_auto_needs_one_independent_directional_supporter(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    for agent in view_holder['view']['snapshot']['agents'][:2]:agent['vote']='ABSTAIN'
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []
    assert alerts.diagnostic['decision'] == 'ABSTAIN'
    assert 'ai_auto_agents_no_support' in alerts.diagnostic['reasons']


def test_opposing_directional_agent_vetoes_ai_auto(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    view_holder['view']['snapshot']['agents'][1]['vote']='DOWN'
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []
    assert 'ai_auto_agents_conflict' in alerts.diagnostic['reasons']


def test_stale_candle_and_asset_mismatch_blocked(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)

    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows, stale=True)
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []

    view_holder['view'] = _make_view(now_holder['t'], rows, asset_mismatch=True)
    alerts.poll_once()
    assert [c for c in api.calls if c[0] in ('sendMessage', 'sendPhoto')] == []


def test_telegram_failure_reported_never_fabricated(tmp_path):
    t0 = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    now_holder = {'t': t0}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(t0.replace(second=0) + timedelta(seconds=60), direction='UP')
    view_holder = {'view': _make_view(t0, rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs, fail_code='telegram_delivery_unknown')
    _start_session(alerts)
    now_holder['t'] = t0 + timedelta(seconds=60)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    alerts.poll_once()
    assert alerts.counters['accepted'] == 0
    assert alerts.last_dispatch['state'] == 'telegram_delivery_unknown'


def test_pair_selected_after_bar_open_cannot_replay_that_bar_as_new_signal():
    close = datetime(2026, 11, 21, 1, 12, tzinfo=timezone.utc)
    now = close + timedelta(seconds=5)
    view = _make_view(now, _trending_candles(close), account_mode='real')
    view['snapshot']['alert_policy'] = {'entry_policy': 'next_minute'}
    view['chart']['context_started_at'] = (close - timedelta(seconds=15)).isoformat()
    assert eligible(view, now, (close - timedelta(minutes=5)).timestamp(), False) is None
    view['chart']['context_started_at'] = (close - timedelta(seconds=61)).isoformat()
    assert eligible(view, now, (close - timedelta(minutes=5)).timestamp(), False) is not None


def test_next_minute_signal_is_skipped_when_less_than_35_seconds_remain(tmp_path):
    close = datetime(2026, 11, 21, 1, 12, tzinfo=timezone.utc)
    now_holder = {'t': close - timedelta(seconds=1)}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
    rows = _trending_candles(close)
    view_holder = {'view': _make_view(now_holder['t'], rows[:-1])}
    alerts, api, _ = _setup_alerts(tmp_path, view_holder, now_holder, prefs)
    _start_session(alerts)
    now_holder['t'] = close + timedelta(seconds=26)
    view_holder['view'] = _make_view(now_holder['t'], rows)
    alerts.poll_once()
    assert [call for call in api.calls if call[0] in ('sendMessage', 'sendPhoto')] == []
    assert alerts.diagnostic['state'] == 'alert_too_late'


def test_market_dashboard_uses_same_final_ai_auto_decision_as_telegram(tmp_path, monkeypatch):
    now = datetime(2026, 11, 22, 7, 54, 1, tzinfo=timezone.utc)
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)
    monkeypatch.setattr('localbot.server.datetime', FixedDateTime)
    rows = _flat_candles(now.replace(second=0))
    view = _make_view(now, rows, asset='AUD/CHF', account_mode='real')
    # The baseline dashboard path can look directional while the final AI AUTO
    # gate abstains. The UI must render the same final decision as Telegram.
    view['snapshot']['decision'] = {'vote': 'ABSTAIN', 'reasons': ['regime_abstention']}
    view['watch_views'] = []
    state = BotState(tmp_path)
    try:
        state.analysis_preferences.set({'engine': 'ai-auto', 'delivery_mode': 'demo'})
        policy = {'watchlist': ['*'], 'duration_seconds': 60, 'indicators': ['EMA', 'RSI', 'MACD'],
                  'analysis_mode': 'indicators', 'ml_enabled': False, 'price_action_filter': False,
                  'regime_filter': False, 'entry_policy': 'next_minute'}
        state.telegram.policy_active = policy
        state.workspace_analysis = lambda: view
        state.payout_guard.check = lambda *args, **kwargs: {
            'allowed': True, 'reason': 'payout_allowed',
            'quote': {'asset': 'AUD/CHF (OTC)', 'payout_bps': 7700}}
        overview = state.market_overview()
        shown = overview['pairs'][0]['snapshot']
        expected = state.telegram.evaluate_source(view['snapshot'], view, now, policy)
        assert shown['decision'] == expected['decision']
        assert shown['decision']['vote'] == 'ABSTAIN'
        assert shown['strategy_source']['engine'] == 'ai-auto'
        assert shown['ai_trading']['60']['state'] == 'ready'
        status = state.strategy_status()
        assert status['final_analysis']['decision'] == shown['decision']
        assert status['final_analysis']['strategy_source'] == shown['strategy_source']
        assert status['execution_enabled'] is False
    finally:
        state.close()


def test_v2_dispatch_respects_shadow_then_sends_live_once(tmp_path):
    from localbot.ai_trading import AITrading
    start = datetime(2026, 11, 19, 3, 0, 5, tzinfo=timezone.utc)
    rows = _trending_candles(start.replace(second=0) + timedelta(minutes=1), direction='UP')
    clock = {'t':start}
    source = {'view':_make_view(start, rows[:-1], payout_bps=8500)}
    prefs = AnalysisPreferences(tmp_path)
    prefs.set({'engine':'ai-auto','delivery_mode':'shadow'})
    alerts, api, _ = _setup_alerts(tmp_path, source, clock, prefs)
    alerts.ai_trading = AITrading()
    try:
        _start_session(alerts)
        clock['t'] = start + timedelta(minutes=1)
        source['view'] = _make_view(clock['t'],rows,payout_bps=8500)
        alerts.poll_once()
        assert alerts.diagnostic['state'] == 'alert_shadow_only'
        assert alerts.counters['accepted'] == 0
        prefs.set({'delivery_mode':'live','live_approved':True})
        alerts.poll_once()
        alerts.poll_once()
        delivered = [payload for method,payload in api.calls if method == 'sendMessage']
        assert len(delivered) == 1
        assert 'AI Trading V2' in delivered[0]['text']
    finally:
        alerts.close()
