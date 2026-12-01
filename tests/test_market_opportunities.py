from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

from localbot.ai_trading import AITrading
from localbot.market_opportunities import OpportunityMonitor, scan_opportunities
from test_ai_trading import fixture


def test_background_raw_stream_requires_its_own_verified_payout_before_analysis():
    source, background, now = fixture()
    background['chart']['state'] = 'observed'
    background.update(raw_source=source, raw_price_connected=True, price_feed_connected=False)
    active = {**background['chart'], 'asset': 'AUD/JPY'}
    view = {'chart':active, 'watch_views':[background]}
    before = deepcopy(view)
    guard = SimpleNamespace(check=lambda asset,duration,now:
                            {'allowed':False,'reason':'payout_identity_mismatch'})
    policy = {'duration_seconds':60, 'watchlist':['GBP/JPY (OTC)']}
    rows = scan_opportunities(view,policy,AITrading(),guard,now)['opportunities']
    assert rows == []
    assert view == before
    background['opportunity_payout']={'allowed':True,'reason':'payout_allowed','quote':{'payout_bps':8000}}
    rows=scan_opportunities(view,policy,AITrading(),guard,now)['opportunities']
    assert len(rows) == 1
    assert rows[0]['asset'] == 'GBP/JPY (OTC)'
    assert rows[0]['state'] == 'review'
    assert rows[0]['payout_bps'] == 8000
    active['asset'] = 'GBP/JPY'
    assert scan_opportunities(view,policy,AITrading(),guard,now)['available'] == 0


def test_preview_keeps_its_current_forecast_window_without_relaxing_alert_eligibility():
    source, background, now = fixture()
    background['chart']['state'] = 'observed'
    background.update(raw_source=source, raw_price_connected=True, snapshot=source)
    active = {**background['chart'], 'asset': 'AUD/JPY'}
    view = {'chart': active, 'watch_views': [background]}
    policy = {'duration_seconds': 60, 'watchlist': ['*']}
    guard = SimpleNamespace(check=lambda *_:
                            {'allowed': True, 'reason': 'payout_allowed', 'quote': {'payout_bps': 8800}})

    class PreviewOnly(AITrading):
        def evaluate(self, *_):
            raise AssertionError('an older dashboard preview must not reach alert eligibility')

    later = now + timedelta(seconds=28)
    background['feed']['last_tick'] = later.timestamp()
    result = scan_opportunities(view, policy, PreviewOnly(), guard, later)
    assert [(row['state'], row['payout_bps']) for row in result['opportunities']] == [('review', 8800)]
    expired = later + timedelta(seconds=31)
    background['feed']['last_tick'] = expired.timestamp()
    assert scan_opportunities(view, policy, PreviewOnly(), guard, expired)['opportunities'] == []
    active['asset'] = 'AUD/JPY'
    background['feed']['last_tick'] -= 15
    assert scan_opportunities(view,policy,AITrading(),guard,now)['available'] == 0


def test_opportunity_qualification_uses_the_configured_signal_direction():
    source, background, now = fixture()
    close = int(background['feed']['last_tick'])
    source['available_at'] = datetime.fromtimestamp(close,now.tzinfo).isoformat()
    background['chart'].update(state='observed',received_at=now.isoformat())
    background.update(state='browser_candles_analysis',snapshot=source)
    view = {'chart':{**background['chart'],'asset':'AUD/JPY'},'watch_views':[background]}
    policy = {'duration_seconds':60,'watchlist':['*']}
    guard = SimpleNamespace(check=lambda *_:{'allowed':True,'reason':'payout_allowed',
                                              'quote':{'payout_bps':8800}})

    def scan(direction):
        def evaluate(selected, _view, _now, settings):
            assert settings == policy
            return {**selected,'decision':{'vote':direction}}
        return scan_opportunities(view,policy,AITrading(),guard,now,evaluate_signal=evaluate)['opportunities'][0]

    assert scan('DOWN')['state']=='review'
    qualified = scan('UP')
    assert (qualified['state'],qualified['direction'],qualified['action_expires_at'])==('qualified','UP',close+25)


def test_auxiliary_candles_only_enter_opportunity_scan(tmp_path):
    source, background, now = fixture()
    context = {k: background['chart'][k] for k in ('asset', 'otc', 'step_seconds', 'account_mode', 'page_origin')}
    context['state'] = 'observed'
    active = {**context, 'asset': 'AUD/JPY', 'fresh': True}
    policy = {'duration_seconds': 60, 'watchlist': ['GBP/JPY (OTC)', 'AUD/JPY (OTC)']}
    guard = SimpleNamespace(check=lambda *_: (_ for _ in ()).throw(AssertionError('used primary payout')))
    view = {'chart': active, 'watch_views': []}
    monitor = OpportunityMonitor(tmp_path)
    monitor.settings({'enabled': True})
    request = monitor.request({'pairs': ['AUD/JPY (OTC)', 'EUR/USD', 'GBP/JPY (OTC)']}, policy, active)
    assert request['pairs'] == ['GBP/JPY (OTC)']
    digest = '1' * 64
    evidence = {'id': request['id'], 'state': 'observed', 'context': context,
                'payout': {'adapter_sha256': digest, 'quote': {'asset': 'GBP/JPY (OTC)',
                           'duration_seconds': 60, 'payout_bps': 8800, 'basis': 'visible_selected_asset_and_duration'}},
                'market': {'state': 'ready', 'bars': [{**b, 'time': int(datetime.fromisoformat(b['time']).timestamp())}
                                                     for b in source['chart']],
                           'symbol': 'GBPJPY_otc', 'period': 60, 'last_tick': background['feed']['last_tick'],
                           'event': 'history/list/v2', 'schema': 'v2_time_open_close_high_low', 'adapter_sha256': digest}}
    assert monitor.observe(evidence, now, primary=active, policy=policy)['accepted']
    scan = monitor.scan(view, policy, guard, now)
    assert scan['scanned'] == 1
    assert scan['monitor']['bars'] == len(source['chart'])
    assert [(item['asset'], item['payout_bps']) for item in scan['opportunities']] == [('GBP/JPY (OTC)', 8800)]
    assert scan['recent'] == scan['opportunities']
    assert view['watch_views'] == []
    assert monitor.observe({'id': request['id'], 'state': 'selecting'}, now + timedelta(seconds=4))['accepted']
    after_rotation = monitor.scan(view, policy, guard, now + timedelta(seconds=4))
    assert after_rotation['opportunities'] == []
    assert after_rotation['recent'] == scan['opportunities']
    active['account_mode'] = 'real'
    different_account = monitor.scan(view, policy, guard, now + timedelta(seconds=5))
    assert different_account['available'] == 0 and different_account['recent'] == []
    active['account_mode'] = 'demo'
    assert monitor.scan(view, policy, guard, now + timedelta(seconds=16))['available'] == 0
    assert monitor.observe({'id': request['id'], 'state': 'site_access_blocked'}, now)['accepted']
    blocked = monitor.scan(view, policy, guard, now)
    assert blocked['monitor']['state'] == 'site_access_blocked'
    assert blocked['available'] == 0
    monitor.settings({'enabled': False})
    monitor.settings({'enabled': True})
    assert monitor.observe(evidence, now) == {'accepted': False}
