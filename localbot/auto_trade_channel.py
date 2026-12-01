"""Bot 2 for broker-bound preparation approvals. There is no execution adapter."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Event, RLock, Thread
import json
import sqlite3
import time

from .signal_presentation import DEFAULTS, card_model, message_parts
from .telegram_alerts import TelegramAlerts, TelegramAPI, TelegramError
from .telegram_vault import TelegramVault
from .telegram_language import DEFAULT_LANGUAGE, telegram_words


class AutoTradeChannel:
    def __init__(self, root, touch, identity_guard, *, presentation_provider=lambda: DEFAULTS,
                 clock=time.time, background=True, api_factory=TelegramAPI, vault=None, language_provider=lambda: DEFAULT_LANGUAGE):
        self.root=Path(root)
        self.touch=touch
        self.clock=clock
        self.allows_bot=identity_guard
        self.presentation_provider=presentation_provider
        self.language_provider=language_provider
        self.telegram=TelegramAlerts(lambda:{}, self.root/'connection', api_factory=api_factory,
                                     clock=clock, background=False, identity_guard=identity_guard,
                                     vault=vault if vault is not None else TelegramVault(self.root/'private'))
        self.enabled=False
        self.enabled_at=None
        self.lock=RLock()
        self.dispatch_lock=RLock()
        self.stop_event=Event()
        self.thread=None
        self.last_delivery=None
        if background:
            self.thread=Thread(target=self._loop,daemon=True,name='auto-trade-telegram')
            self.thread.start()

    def _paired(self):
        tg=self.telegram
        return bool(tg.api and tg.chat_id and tg.bot_id and self.allows_bot(tg.bot_id) and
                    tg.last not in ('telegram_unauthorized','telegram_forbidden'))

    def settings(self, enabled):
        if type(enabled) is not bool:raise TelegramError('telegram_invalid_settings')
        with self.lock:
            if enabled and not self._paired():raise TelegramError('telegram_pair_required')
            if self.stop_event.is_set():raise TelegramError('telegram_stopped')
            if enabled and not self.enabled:self.enabled_at=self.clock()
            self.enabled=enabled
        return self.status()

    def verify(self, token, label=None):
        self.settings(False)
        self.telegram.connect(token,label)
        with self.lock:self.last_delivery=None
        return self.status()

    def test_message(self,period_seconds=60):
        tg=self.telegram
        sample=tg.sample(period_seconds)
        with tg.lock:
            if not self._paired():raise TelegramError('telegram_pair_required')
            now=self.clock()
            if now<tg.backoff_until:raise TelegramError('telegram_rate_limited')
            if hasattr(tg,'test_at') and now-tg.test_at<10:raise TelegramError('telegram_test_cooldown')
            tg.test_at=now
            text,photo,markup,fallback=self._message(sample,test=True)
            tg._send(text,photo,markup)
            self._record('telegram_api_accepted_text_fallback' if fallback else 'telegram_api_accepted',
                         photo=bool(photo),kind='test')
        return self.status()

    def status(self):
        tg=self.telegram.status()
        with self.lock:
            enabled=self.enabled
            last_delivery=self.last_delivery
        workflow_enabled=self.touch.notifications_armed()
        paired=tg['paired'] and self._paired()
        return {'configured':tg['configured'],'username':tg['username'],'paired':paired,'state':tg['state'],
                'pair_command':tg['pair_command'],'enabled':enabled,'workflow_enabled':workflow_enabled,
                'notifications_active':enabled and workflow_enabled and paired and self.clock()>=self.telegram.backoff_until and not self.stop_event.is_set(),
                'token_storage':tg['token_storage'],'last_delivery':last_delivery,'execution_enabled':False}

    def _approval(self):
        with self.lock:
            if not self.enabled or self.stop_event.is_set():return None
            enabled_at=self.enabled_at
        if not self._paired() or self.clock()<self.telegram.backoff_until:return None
        # The provider rejects stale market data, ambiguous identity and changed plans.
        notice=self.touch.approved_notification()
        if not notice or notice['approved_at']<=enabled_at or notice['broker_execution_enabled'] is not False:return None
        if notice['account_mode'] not in ('demo','real') or notice['vote'] not in ('UP','DOWN'):return None
        now=self.clock()
        entry=datetime.fromisoformat(notice['entry_at']);expiry=datetime.fromisoformat(notice['expiry_at'])
        if not notice['approved_at']<=now<entry.timestamp()<expiry.timestamp():return None
        with self.lock:
            return notice if self.enabled and self.enabled_at==enabled_at and not self.stop_event.is_set() else None

    def _reserve(self, notice):
        # One notification per asset and entry window across account rebinds and token changes.
        key=sha256(json.dumps([notice['asset'],notice['entry_at']],separators=(',',':')).encode()).hexdigest()
        self.root.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.root/'attempts.sqlite3',timeout=2)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, at REAL NOT NULL)')
            db.execute('DELETE FROM attempts WHERE at < ?', (self.clock()-172800,))
            row=db.execute('INSERT OR IGNORE INTO attempts VALUES (?, ?)',(key,self.clock()))
            return row.rowcount==1

    def _record(self,state,**delivery):
        with self.lock:
            self.last_delivery={'state':state,'at':datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),**delivery}
            if state in ('telegram_unauthorized','telegram_forbidden','auto_trade_notification_storage_failed'):
                self.enabled=False

    def _message(self,snapshot,notice=None,test=False):
        presentation=dict(self.presentation_provider())
        now=datetime.fromtimestamp(self.clock(),timezone.utc)
        try:
            model=card_model(snapshot,presentation,now,test)
            language=self.language_provider()
            words=telegram_words(language)
            details=[words['chart'].format(timeframe=model['chart_timeframe'],zone=model['timezone'])]
            if notice:
                if datetime.fromisoformat(notice['expiry_at'])!=datetime.fromisoformat(model['expiry_reference_at_utc']):
                    raise ValueError('invalid_signal_time')
                details.extend((words['amount'].format(amount=notice['amount'],currency=notice['currency']),
                                words['signal_id'].format(id=notice['signal_id'])))
            details.append(words['preparation'] if notice else words['bot2_test'])
            return message_parts(model,presentation,self.telegram.card_cache,
                                 channel='SNIPER PRO AUTO TRADE',details=details,language=language)
        except (OSError,ValueError) as exc:
            raise TelegramError('telegram_card_unavailable') from exc

    @staticmethod
    def _snapshot(notice):
        entry=datetime.fromisoformat(notice['entry_at'])
        available=datetime.fromisoformat(notice['available_at'])
        return {'asset':notice['asset'],'available_at':notice['available_at'],'planned_entry_at':notice['entry_at'],
                'assumptions':{'step_seconds':notice['timeframe_seconds']},'decision':{'vote':notice['vote']},
                'alert_policy':{'duration_seconds':notice['duration_seconds'],
                                'entry_policy':'next_minute' if entry-available==timedelta(seconds=60) else 'bar_open'},
                'signal_id':notice['signal_id'],'data':{'workspace_binding':{'account_mode':notice['account_mode']}}}

    def step(self):
        if not self.dispatch_lock.acquire(blocking=False):return
        try:
            notice=self._approval()
            if notice is None:return
            tg=self.telegram
            destination=tg._identity()
            if not self._reserve(notice):return
            with tg.lock:
                if destination is None or destination!=tg._identity():return
                text,photo,markup,fallback=self._message(self._snapshot(notice),notice)
                appr=self._approval()
                if destination!=tg._identity() or notice!=appr:return
                tg._send(text,photo,markup)
            self._record('telegram_api_accepted_text_fallback' if fallback else 'telegram_api_accepted',
                         photo=bool(photo),kind='preparation')
        except (OSError,sqlite3.Error):
            self._record('auto_trade_notification_storage_failed')
        except TelegramError as error:
            self._record(error.code)
        finally:
            self.dispatch_lock.release()

    def _loop(self):
        while not self.stop_event.wait(.5):
            try:self.step()
            except (ValueError,KeyError,TypeError):self._record('auto_trade_notification_invalid')

    def close(self):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=10)
        self.telegram.close()
