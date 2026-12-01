"""Send one labelled diagnostic through the app route to an existing private pairing."""
import argparse
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from localbot.server import BotState, make_server
from localbot.telegram_alerts import TelegramAlerts, TelegramError
from localbot.telegram_vault import TelegramVault


def verify(vault_dir, expected_bot):
    vault = TelegramVault(vault_dir)
    with TemporaryDirectory(prefix='sniper-telegram-test-') as directory:
        state = BotState(directory)
        state.telegram.close()
        state.telegram = TelegramAlerts(lambda: {}, Path(directory) / 'diagnostic', background=False, vault=vault)
        telegram = state.telegram
        try:
            status = telegram.status()
            if not status['paired'] or (status['username'] or '').lower() != expected_bot.lower():
                raise TelegramError('telegram_matching_private_pair_required')
            bot = telegram.api.call('getMe', {})
            if not isinstance(bot, dict) or bot.get('is_bot') is not True or bot.get('id') != telegram.bot_id or str(bot.get('username', '')).lower() != expected_bot.lower():
                raise TelegramError('telegram_profile_identity_mismatch')
            telegram.presentation.update(photos_enabled=False, broker_url='')
            with make_server(state, 0) as server:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
                thread.start()
                try:
                    origin = f'http://127.0.0.1:{server.server_address[1]}'
                    opener = build_opener(ProxyHandler({}))
                    with opener.open(origin, timeout=5) as response:
                        token = re.search(rb'name="local-token" content="([a-f0-9]{64})"', response.read())[1].decode()
                    request = Request(origin + '/api/telegram/test', data=b'{}', headers={
                        'Origin': origin, 'Content-Type': 'application/json', 'X-Local-Token': token
                    })
                    with opener.open(request, timeout=15) as response:
                        receipt = json.load(response)
                finally:
                    server.shutdown()
                    thread.join()
            dispatch = receipt['last_dispatch']
            if receipt['enabled'] or not dispatch or dispatch['kind'] != 'test' or dispatch['state'] != 'telegram_api_accepted':
                raise TelegramError('telegram_test_acceptance_unconfirmed')
            return {'bot': expected_bot, 'diagnostic': 'synthetic', 'api_accepted_at_utc': dispatch['at'],
                    'alerts_enabled': False, 'device_receipt_verified': False}
        finally:
            state.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault-dir', type=Path, required=True)
    parser.add_argument('--bot', required=True, help='Expected paired Telegram bot username, without @')
    parser.add_argument('--send-test', action='store_true', required=True)
    options = parser.parse_args()
    if not re.fullmatch('[A-Za-z0-9_]{5,32}', options.bot):
        parser.error('Invalid bot username')
    try:
        print(json.dumps(verify(options.vault_dir, options.bot), indent=2))
    except TelegramError as error:
        print(error.code, file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        print('telegram_integration_unconfirmed', file=sys.stderr)
        sys.exit(1)
