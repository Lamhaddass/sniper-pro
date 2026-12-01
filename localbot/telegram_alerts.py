"""Private-chat research alerts and optional paper outcomes; no broker orders."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from hashlib import sha256
import json,re,secrets,sqlite3,time
from pathlib import Path
from threading import Event,RLock,Thread
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler,HTTPSHandler
from urllib.error import HTTPError,URLError
import ssl
from .signal_presentation import DEFAULTS,CardCache,validate_presentation,card_model,display_zone,message_parts
from .gale_plan import MAX_ALERT_AGE_SECONDS
from .alert_policy import DEFAULT_POLICY,validate_policy,evaluate as evaluate_policy
from .telegram_vault import VaultError
from .signal_session import SignalSession,validate_delivery
from .live_feed import fresh_market_tick
from .ai_auto_adapter import evaluate_ai_auto_snapshot
from .health_monitor import delivery_health
from .entry_stability import (ENTRY_CANCELLATION_VERSION, ENTRY_RECHECK_SECONDS, ENTRY_SENSOR_STUDY_VERSION,
                              MIN_CANCELLATION_LEAD_SECONDS, cancellation_recheck,
                              entry_recheck, record_sensor_sample, stability_trial)
from .direct_quality import direct_confirmation_priority, direct_quality_trial
from .entry_timing_study import LIVE_ENTRY_GUARD_VERSION, TIMING_STUDY_VERSION
from .session_program import SessionProgram, current_window
from .telegram_language import DEFAULT_LANGUAGE, telegram_language, telegram_words

NEXT_MINUTE_MAX_ALERT_AGE_SECONDS=25


def full_bar_observed_in_context(chart,stamp,period):
    started=chart.get('context_started_at')
    if not started:return True  # Older read-only test fixtures and passive watch views.
    try:
        opened=datetime.fromisoformat(started)
        return opened.utcoffset()==timedelta(0) and stamp.timestamp()-period>=opened.timestamp()
    except (ValueError,TypeError,OverflowError):return False


class TelegramError(Exception):
    def __init__(self,code,retry_after=0):
        self.code=code;self.retry_after=retry_after
        super().__init__(code)  # Never propagate URLs, tokens or Telegram descriptions.


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise TelegramError('telegram_redirect_rejected')


class TelegramAPI:
    @staticmethod
    def photo_file_id(value):
        return isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_-]{16,512}',value) is not None

    def __init__(self,token):
        if not isinstance(token,str) or not re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{30,100}',token):raise TelegramError('telegram_invalid_token')
        self._token=token
        self._opener=build_opener(ProxyHandler({}),HTTPSHandler(context=ssl.create_default_context()),NoRedirect())

    def call(self,method,payload,*,timeout=8):
        if method not in ('getMe','getUpdates','getChat','getChatMember','sendMessage','sendPhoto','editMessageCaption','editMessageText'):raise TelegramError('telegram_method_rejected')
        if method=='sendPhoto' and not self.photo_file_id(payload.get('photo')):
            photo=payload.get('photo')
            if not isinstance(photo,bytes) or not photo.startswith(b'\x89PNG\r\n\x1a\n') or len(photo)>2_000_000:raise TelegramError('telegram_invalid_photo')
            boundary='sniper'+secrets.token_hex(16);parts=[]
            for name,value in payload.items():
                if name=='photo':continue
                if name not in ('chat_id','caption','reply_markup'):raise TelegramError('telegram_bad_request')
                value=json.dumps(value,ensure_ascii=False) if isinstance(value,(dict,list)) else str(value)
                parts.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+name+'"\r\n\r\n'+value+'\r\n').encode())
            parts.extend([('--'+boundary+'\r\nContent-Disposition: form-data; name="photo"; filename="sniper-signal.png"\r\nContent-Type: image/png\r\n\r\n').encode(),photo,('\r\n--'+boundary+'--\r\n').encode()])
            body=b''.join(parts);content_type='multipart/form-data; boundary='+boundary
        else:body=json.dumps(payload,allow_nan=False).encode();content_type='application/json'
        request=Request('https://api.telegram.org/bot'+self._token+'/'+method,
                        data=body,headers={'Content-Type':content_type},method='POST')
        try:
            try:
                with self._opener.open(request,timeout=timeout) as response:raw=response.read(524289)
            except HTTPError as exc:raw=exc.read(524289)
            if len(raw)>524288:raise TelegramError('telegram_invalid_response')
            result=json.loads(raw)
            if not isinstance(result,dict):raise TelegramError('telegram_invalid_response')
            if result.get('ok') is not True:
                error_code=result.get('error_code');code={400:'telegram_bad_request',401:'telegram_unauthorized',403:'telegram_forbidden',409:'telegram_webhook_conflict',429:'telegram_rate_limited'}.get(error_code,'telegram_delivery_unknown' if type(error_code) is int and error_code>=500 else 'telegram_rejected')
                description=result.get('description')
                if (error_code==400 and method in ('editMessageCaption','editMessageText')
                        and isinstance(description,str) and
                        (description=='Bad Request: message is not modified' or
                         description.startswith('Bad Request: message is not modified:'))):
                    code='telegram_message_unchanged'
                parameters=result.get('parameters');delay=parameters.get('retry_after',0) if isinstance(parameters,dict) else 0
                raise TelegramError(code,min(86400,max(0,delay)) if type(delay) is int else 0)
            return result.get('result')
        except TelegramError:raise
        except (OSError,URLError,TimeoutError):raise TelegramError('telegram_delivery_unknown') from None
        except (ValueError,TypeError):raise TelegramError('telegram_invalid_response') from None


NAMES={'price_action':'حركة السعر','technical':'EMA/RSI/MACD/ATR','market_regime':'حالة السوق','risk_gate':'المخاطر الافتراضية','decision':'القرار'}
VOTES={'UP':'صاعد','DOWN':'هابط','ABSTAIN':'امتناع','ALLOW':'اجتاز الفحوصات','BLOCK':'موقوف'}
REASONS={'directional_consensus_missing':'لا يوجد توافق بين حركة السعر والمؤشرات.',
         'regime_abstention':'حالة السوق غير واضحة بما يكفي.','risk_veto':'فحوصات المخاطر الافتراضية منعت القرار.',
         'consensus_with_risk_approval':'اتفقت وحدات التحليل على الاتجاه، وفق شروط المحاكاة.'}


def eligible(view,now,enabled_at,include_abstentions):
    """Recheck identity and causality at send time; never use CSV, history or cached backlog."""
    if view.get('state')!='browser_candles_analysis' or not view.get('price_feed_connected'):return None
    chart,s=view.get('chart') or {},view.get('snapshot') or {}
    if (s.get('strategy_source') or {}).get('analysis_only'):return None
    if chart.get('state')!='observed' or chart.get('account_mode') not in ('demo','real') or chart.get('fresh') is not True:return None
    data=s.get('data') or {};binding=data.get('workspace_binding') or {}
    if data.get('kind')!='quotex-browser-observed' or data.get('capture',{}).get('synthetic') is not False:return None
    period=chart.get('step_seconds');asset=chart.get('asset');otc=chart.get('otc')
    if type(period) is not int or period<60 or period%60 or not isinstance(asset,str) or type(otc) is not bool:return None
    if (binding.get('context_id')!=chart.get('context_id') or binding.get('asset')!=asset
        or binding.get('otc') is not otc or binding.get('step_seconds')!=period
        or binding.get('account_mode')!=chart['account_mode']):return None
    if s.get('asset')!=asset+(' (OTC)' if otc else '') or s.get('assumptions',{}).get('step_seconds')!=period:return None
    vote=s.get('decision',{}).get('vote')
    if (s.get('decision',{}).get('evidence') or {}).get('timeframe_confirmation',{}).get('state')=='blocked':return None
    if 'ai_trading_choppy_market' in s.get('decision',{}).get('reasons',[]):return None
    if vote not in (('UP','DOWN','ABSTAIN') if include_abstentions else ('UP','DOWN')):return None
    try:
        stamp=datetime.fromisoformat(s['available_at']);received=datetime.fromisoformat(chart['received_at'])
        if stamp.utcoffset()!=timedelta(0) or received.utcoffset()!=timedelta(0):return None
        age=now.timestamp()-stamp.timestamp()
        if stamp.second or stamp.microsecond:return None
        limit=NEXT_MINUTE_MAX_ALERT_AGE_SECONDS if s.get('alert_policy',{}).get('entry_policy')=='next_minute' else MAX_ALERT_AGE_SECONDS
        if not full_bar_observed_in_context(chart,stamp,period):return None
        if not 0<=age<limit or not 0<=now.timestamp()-received.timestamp()<10 or stamp.timestamp()<enabled_at:return None
        tick=view.get('feed',{}).get('last_tick')
        if not fresh_market_tick(tick,now):return None
    except (KeyError,ValueError,TypeError,OverflowError):return None
    # Bar identity, not changing signal/config/history digest, prevents duplicate corrections.
    key=sha256(json.dumps([asset,otc,period,stamp.isoformat()],separators=(',',':')).encode()).hexdigest()
    return key,s


def format_alert(s):
    decision=s['decision'];period=s['assumptions']['step_seconds']
    stamp=datetime.fromisoformat(s['available_at']);expires=stamp+timedelta(seconds=period)
    lines=['SNIPER PRO · Demo · قراءة بحثية',s['asset']+' · شمعة '+str(period)+' ثانية',
           'إغلاق الشمعة UTC: '+stamp.strftime('%Y-%m-%d %H:%M:%S'),
           'الاتجاه التحليلي: '+VOTES[decision['vote']]]
    lines.extend(REASONS[r] for r in decision.get('reasons',[]) if r in REASONS)
    for a in s.get('agents',[]):
        if a.get('agent') in NAMES and a['agent']!='decision':lines.append(NAMES[a['agent']]+': '+VOTES.get(a.get('vote'),'امتناع'))
    lines.extend(['حتى الشمعة الموالية UTC: '+expires.strftime('%H:%M:%S'),
                  'المخاطر محسوبة برصيد افتراضي وعائد مفترض 80%؛ ليس رصيد حسابك.',
                  'النقاط ليست احتمالاً معايراً للربح. تنبيه فقط، بلا تنفيذ صفقات.',
                  'بصمة القراءة: '+str(s.get('signal_id',''))[:16]])
    return '\n'.join(lines)[:3500]


class TelegramAlerts:
    def __init__(self,provider,root,api_factory=TelegramAPI,clock=time.time,background=True,vault=None,outcomes=None,live_guard=None,identity_guard=None,*,serial_signals=False,analysis_prefs_provider=None,payout_provider=None,auto_engine=None,radar_provider=None,language_provider=None):
        self.provider=provider;self.root=Path(root);self.api_factory=api_factory;self.clock=clock;self.background=background;self.outcomes=outcomes;self.live_guard=live_guard;self.identity_guard=identity_guard
        self.serial_signals=serial_signals
        self.analysis_prefs_provider=analysis_prefs_provider;self.payout_provider=payout_provider;self.auto_engine=auto_engine
        self.radar_provider=radar_provider
        self.language_provider=language_provider
        self.foreground_switching=None
        self.health_event=lambda target,state,operation=None:None
        self.session_program=SessionProgram(self.root)
        self.sync_session_chart=None
        self.entry_sensor_traces={}
        self.entry_cancellation_path=self.root/'entry-cancellation.json'
        try:
            self.entry_cancellation_enabled=json.loads(self.entry_cancellation_path.read_text(encoding='utf-8'))=={'enabled':True}
        except FileNotFoundError:
            self.entry_cancellation_enabled=True
        except (OSError,ValueError):
            self.entry_cancellation_enabled=False
        self.radar_delivered=None
        self.radar_review=None
        self.radar_timing_held=None
        self.timeframe_confirmation=None
        self.ai_trading=None
        self.learning_guidance=None
        self.source_retry_at=0
        self.uncertain_window_until=None
        self.lock=RLock();self.stop_event=Event();self.wake_event=Event();self.thread=None
        self.presentation=dict(DEFAULTS);self.card_cache=CardCache(self.root.parent/'signal-cards')
        try:self.presentation=validate_presentation(json.loads((self.root/'presentation.json').read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
        self.api=None;self.bot_id=None;self.username=None;self.chat_id=None;self.code=None;self.pair_at=0;self.vault=vault;self.profile_id=None
        self.enabled=False;self.include_abstentions=False;self.enabled_at=0;self.backoff_until=0;self.last='telegram_disabled'
        self.last_dispatch=None
        self.channel_path=self.root/'channel-destination.json';self.channel=None;self.channel_last='telegram_channel_unconfigured'
        try:
            channel=json.loads(self.channel_path.read_text(encoding='utf-8'))
            if (not isinstance(channel,dict) or set(channel)!={'version','bot_id','chat_id','username','title','enabled'} or channel['version']!=1 or
                type(channel['bot_id']) is not int or channel['bot_id']<=0 or type(channel['chat_id']) is not int or channel['chat_id']>=0 or
                not isinstance(channel['username'],str) or not re.fullmatch('[A-Za-z0-9_]{5,32}',channel['username']) or
                not isinstance(channel['title'],str) or not 1<=len(channel['title'])<=100 or type(channel['enabled']) is not bool):raise ValueError()
            self.channel=channel;self.channel_last='telegram_channel_enabled' if channel['enabled'] else 'telegram_channel_verified'
        except (OSError,ValueError,TypeError):pass
        self.sent=[]
        self.policy_config=dict(DEFAULT_POLICY,indicators=list(DEFAULT_POLICY['indicators']));self.policy_active=None
        self.signal_control=SignalSession(self.root,lambda:self.clock())
        try:self.policy_config=validate_policy(json.loads((self.root/'alert-policy.json').read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
        self.diagnostic={'state':'alert_confirmation_required'};self._checked_bar=None;self._checked_keys={};self.pair_diagnostics={};self._decision_cache={};self._pair_abstain_streak={}
        self.counters={'checked_bars':0,'directional':0,'abstained':0,'attempted':0,'accepted':0}
        try:
            value=json.loads((self.root/'attempted-bars.json').read_text(encoding='utf-8'))
            if isinstance(value,list):self.sent=[x for x in value if isinstance(x,str) and re.fullmatch('[a-f0-9]{64}',x)][-1000:]
        except (OSError,ValueError):pass

        if self.vault:
            try:
                profile=self.vault.get()
                if profile:
                    self.api=self.api_factory(profile['token']);self.bot_id=profile['bot_id'];self.username=profile['username'];self.chat_id=profile['chat_id'];self.profile_id=profile['id'];self.last='telegram_saved_ready' if self.chat_id else 'telegram_saved_unpaired'
                    if not self.chat_id:self.code=secrets.token_hex(8);self.pair_at=self.clock()
            except (VaultError,TelegramError):self.last='telegram_vault_unavailable'
        if outcomes and outcomes.rows and background:
            self.thread=Thread(target=self._loop,daemon=True,name='telegram-research-alerts');self.thread.start()

    def _vault_call(self,method,*args):
        if not self.vault:raise TelegramError('telegram_secure_storage_unavailable')
        try:return getattr(self.vault,method)(*args)
        except VaultError as exc:raise TelegramError(str(exc)) from None

    def select_profile(self,profile_id):
        if not isinstance(profile_id,str):raise TelegramError('telegram_profile_not_found')
        profile=self._vault_call('get',profile_id)
        if not profile:raise TelegramError('telegram_profile_not_found')
        return self.connect(profile['token'])

    def delete_profile(self,profile_id):
        if not isinstance(profile_id,str):raise TelegramError('telegram_profile_not_found')
        with self.lock:
            self._vault_call('delete',profile_id)
            if self.profile_id==profile_id:
                self.enabled=False;self.api=None;self.chat_id=None;self.code=None;self.username=None;self.bot_id=None;self.profile_id=None;self.policy_active=None;self.last='telegram_disabled'
                if self.signal_control.active:
                    try:self.signal_control.pause()
                    except ValueError as exc:raise TelegramError(str(exc)) from None
            return self.status()

    def status(self):
        with self.lock:
            delivery=self.signal_control.status();session=delivery['session'];delivery['bound_to_current_destination']=bool(session and self.signal_control.value['session']['identity_hash']==self._identity())
            if delivery['error']:self.enabled=False;self.last=delivery['error']
            elif session and session['state']!='RUNNING':
                self.enabled=False
                if session['state'] in ('LIMIT_REACHED','TIME_REACHED') or self.last in ('telegram_disabled','telegram_saved_ready','telegram_paired_disabled','telegram_waiting_new_bar'):self.last='signal_'+session['state'].lower()
            profiles=self.vault.public() if self.vault else None
            return {'configured':self.api is not None,'username':self.username,'paired':self.chat_id is not None,
                    'recipient_suffix':str(self.chat_id)[-4:] if self.chat_id else None,
                    'pair_command':'/start '+self.code if self.code and self.clock()-self.pair_at<300 else None,
                    'enabled':self.enabled,'include_abstentions':self.include_abstentions,'state':self.last,
                    'token_storage':profiles.get('storage','windows_dpapi_current_user') if profiles is not None else 'memory_only','saved_profiles':profiles,'profile_id':self.profile_id,'execution_enabled':False,'presentation':dict(self.presentation),
                    'alert_config':dict(self.policy_config),'alert_active':dict(self.policy_active) if self.policy_active else None,
                    'alert_confirmed':self.policy_active is not None,'delivery':delivery,'analysis_delivery':self._analysis_settings(),'last_dispatch':self.last_dispatch,'diagnostic':dict(self.diagnostic),'pair_diagnostics':dict(self.pair_diagnostics),'counters':dict(self.counters),'outcomes':self.outcomes.public(session['id'] if session else None) if self.outcomes else None,
                    'channel':self.channel_status(),
                    'outcome_review':self.outcomes.outcome_review_status(self.profile_id,self.bot_id) if self.outcomes else None,
                    'entry_cancellation_enabled':self.entry_cancellation_enabled,
                    'session_program':self.session_program.status(datetime.fromtimestamp(self.clock(),timezone.utc))}

    def channel_status(self):
        configured=bool(self.channel and self.bot_id and self.channel['bot_id']==self.bot_id)
        return {'configured':configured,'enabled':bool(configured and self.channel['enabled']),
                'username':self.channel['username'] if configured else None,
                'title':self.channel['title'] if configured else None,'state':self.channel_last}

    @staticmethod
    def _channel_username(value):
        if not isinstance(value,str):raise TelegramError('telegram_channel_invalid')
        value=value.strip()
        m=re.fullmatch(r'(?:https://t\.me/|@)([A-Za-z0-9_]{5,32})/?',value)
        if not m:raise TelegramError('telegram_channel_invalid')
        return m.group(1)

    def _save_channel(self,value):
        self.root.mkdir(parents=True,exist_ok=True);temp=self.channel_path.with_suffix('.tmp')
        try:temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(self.channel_path)
        except OSError:raise TelegramError('telegram_channel_storage_failed') from None
        self.channel=value

    def configure_channel(self,value):
        with self.lock:
            if not self.api or not self.bot_id:raise TelegramError('telegram_pair_required')
            username=self._channel_username(value);chat=self.api.call('getChat',{'chat_id':'@'+username})
            if (not isinstance(chat,dict) or chat.get('type')!='channel' or type(chat.get('id')) is not int or chat['id']>=0 or
                str(chat.get('username','')).lower()!=username.lower()):raise TelegramError('telegram_channel_invalid')
            member=self.api.call('getChatMember',{'chat_id':chat['id'],'user_id':self.bot_id})
            if not isinstance(member,dict) or member.get('status') not in ('administrator','creator') or member.get('status')=='administrator' and member.get('can_post_messages') is not True:
                raise TelegramError('telegram_channel_admin_required')
            title=str(chat.get('title','')).strip()
            if not 1<=len(title)<=100:raise TelegramError('telegram_channel_invalid')
            self._save_channel({'version':1,'bot_id':self.bot_id,'chat_id':chat['id'],'username':username,'title':title,'enabled':False})
            self.channel_last='telegram_channel_verified';return self.status()

    def channel_settings(self,enabled):
        if type(enabled) is not bool:raise TelegramError('telegram_channel_invalid')
        with self.lock:
            if not self.channel or self.channel.get('bot_id')!=self.bot_id:raise TelegramError('telegram_channel_unconfigured')
            value=dict(self.channel,enabled=enabled);self._save_channel(value)
            self.channel_last='telegram_channel_enabled' if enabled else 'telegram_channel_disabled';return self.status()

    def test_channel(self):
        with self.lock:
            if not self.api or not self.channel or self.channel.get('bot_id')!=self.bot_id:raise TelegramError('telegram_channel_unconfigured')
            words=telegram_words(self.language())
            text=f"🧪 SNIPER PRO · {words['channel_test_title']}\n{words['channel_test']}"
            result=self.api.call('sendMessage',{'chat_id':self.channel['chat_id'],'text':text,'link_preview_options':{'is_disabled':True}})
            if not isinstance(result,dict) or type(result.get('message_id')) is not int:raise TelegramError('telegram_invalid_response')
            self.channel_last='telegram_channel_test_accepted';return self.status()

    def _analysis_settings(self):
        if not self.analysis_prefs_provider:
            return {'engine':'manual','delivery_mode':'legacy','live_approved':True}
        try:
            raw=self.analysis_prefs_provider() or {}
            return {'engine':raw.get('engine','manual'),'delivery_mode':raw.get('delivery_mode','shadow'),'live_approved':bool(raw.get('live_approved',False))}
        except Exception:
            return {'engine':'manual','delivery_mode':'shadow','live_approved':False}

    def scheduled_window(self,now):
        if self.session_program.started is None or not self.enabled or not self.policy_active:
            return None
        settings=self._analysis_settings()
        if settings.get('engine')=='manual' and settings.get('delivery_mode')=='live' and settings.get('live_approved'):
            return current_window(now)
        return None

    def effective_policy(self,now):
        base=self.policy_active or self.policy_config
        window=self.scheduled_window(now)
        return dict(base,duration_seconds=window.seconds,entry_policy='next_minute') if window else base

    def program_settings(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'enabled'} or type(payload['enabled']) is not bool:
            raise TelegramError('session_program_invalid')
        with self.lock:
            try:
                return self.session_program.settings(payload['enabled'],datetime.fromtimestamp(self.clock(),timezone.utc))
            except OSError:
                raise TelegramError('session_program_storage_failed') from None

    def entry_cancellation_settings(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'enabled'} or type(payload['enabled']) is not bool:
            raise TelegramError('entry_cancellation_invalid')
        with self.lock:
            try:
                self.root.mkdir(parents=True,exist_ok=True)
                temp=self.entry_cancellation_path.with_suffix('.tmp')
                temp.write_text(json.dumps(payload),encoding='utf-8')
                temp.replace(self.entry_cancellation_path)
            except OSError:
                raise TelegramError('entry_cancellation_storage_failed') from None
            self.entry_cancellation_enabled=payload['enabled']
            return {'enabled':self.entry_cancellation_enabled}

    def language(self):
        return telegram_language(self.language_provider()) if self.language_provider else DEFAULT_LANGUAGE

    def _program_reports(self,now):
        if not self.outcomes or self.outcomes.error:
            return
        destinations={'bot':self.chat_id}
        if self.channel and self.channel.get('enabled') and self.channel.get('bot_id')==self.bot_id:
            destinations['channel']=self.channel['chat_id']

        def send(chat_id,text):
            try:
                result=self.api.call('sendMessage',{'chat_id':chat_id,'text':text},timeout=2.5)
            except TelegramError as exc:
                if exc.code=='telegram_rate_limited':
                    self.backoff_until=self.clock()+max(1,exc.retry_after)
                return exc.code,None
            message_id=result.get('message_id') if isinstance(result,dict) else None
            return ('api_accepted',message_id) if type(message_id) is int and message_id>0 else ('telegram_invalid_response',None)

        rows=(row for row in self.outcomes.rows if row.get('bot_id')==self.bot_id
              and row.get('profile_id')==self.profile_id and row.get('recipient_chat_id')==self.chat_id
              and row.get('source_account_mode')=='real' and row.get('message_id'))
        self.session_program.poll(now,self._identity(),rows,destinations,send,language=self.language())

    def evaluate_source(self,source,view,now,policy=None):
        engine=self._analysis_settings().get('engine','manual')
        active_policy=policy if policy is not None else self.effective_policy(now) if self.policy_active else {}
        if engine=='ai-auto':
            if self.ai_trading is not None:
                evaluated=self.ai_trading.evaluate(source,view,now,active_policy)
            else:
                evaluated=evaluate_ai_auto_snapshot(source,active_policy,engine=self.auto_engine,now=now,observed_chart=view.get('observed_chart'))
        else:
            evaluated=evaluate_policy(source,active_policy)
            window=self.scheduled_window(now)
            if window and active_policy['duration_seconds']==window.seconds and active_policy.get('entry_policy')=='next_minute':
                entry=datetime.fromisoformat(evaluated['available_at'])+timedelta(seconds=window.seconds)
                evaluated['planned_entry_at']=entry.isoformat()
                evaluated['session_program']={'window':window.key,'seconds':window.seconds}
        if self.timeframe_confirmation:
            evaluated=self.timeframe_confirmation(evaluated,view,now)
        if self.learning_guidance:
            chart=view.get('chart') or {}
            guidance=self.learning_guidance(chart.get('account_mode'),active_policy.get('duration_seconds'))
            if guidance is not None:
                evaluated={**evaluated,'learning_guidance':guidance}
        return evaluated

    def _delivery_details(self,snapshot,settings,language=DEFAULT_LANGUAGE):
        words=telegram_words(language)
        mode=settings.get('delivery_mode','legacy')
        engine=settings.get('engine','manual')
        src=snapshot.get('strategy_source') or {}
        strat=src.get('strategy')
        ai_label=words['experimental_badge'] if snapshot.get('ai_trading') else 'AI AUTO'
        lines=[]
        if mode=='demo':
            if engine=='ai-auto' or src.get('engine')=='ai-auto':
                label=ai_label+(' · '+strat if strat else '')
                lines.append('🧪 DEMO · '+words['demo_ai'].format(label=label))
            else:
                lines.append('🧪 DEMO · '+words['demo_manual'])
        elif mode=='live' and (engine=='ai-auto' or src.get('engine')=='ai-auto'):
            label=ai_label+(' · '+strat if strat else '')
            lines.append('🤖 '+words['live_ai'].format(label=label))
        duration=snapshot.get('alert_policy',{}).get('duration_seconds',snapshot.get('assumptions',{}).get('step_seconds',60))
        if duration==300 and snapshot.get('session_program'):
            lines.append('🧪 '+words['experimental'])
        payout_bps=None
        if self.payout_provider and (snapshot.get('data',{}).get('workspace_binding') or {}).get('source_scope')!='radar':
            try:
                checked=self.payout_provider(snapshot['asset'],duration) or {}
                quote=checked.get('quote') or {}
                if quote.get('asset')==snapshot['asset'] and type(quote.get('payout_bps')) is int:
                    payout_bps=quote['payout_bps']
            except Exception:
                payout_bps=None
        if payout_bps is None:
            cap_payout=(snapshot.get('data',{}).get('capture') or {}).get('payout') or {}
            if type(cap_payout.get('payout_bps')) is int:
                payout_bps=cap_payout['payout_bps']
        if payout_bps is not None and (mode in ('demo','live') or engine=='ai-auto'):
            pct=payout_bps/100
            pct_str=f'{pct:.0f}%' if payout_bps%100==0 else f'{pct:.2f}%'
            lines.append('💹 '+words['observed_payout'].format(asset=snapshot['asset'],payout=pct_str))
        return tuple(lines)

    def _identity(self):
        return sha256(json.dumps([self.bot_id,self.chat_id,self.profile_id],separators=(',',':')).encode()).hexdigest() if self.api and self.bot_id and self.chat_id else None

    def _delivery_guard(self,key=None):
        if self.signal_control.error:self.enabled=False;self.last=self.signal_control.error;return False
        if not self.signal_control.active:return True
        control=self.signal_control
        if control.error or not control.matches(self.policy_active or self.policy_config,control.value['config'],self._identity()) or not control.allow(key):
            self.enabled=False;self.last=control.error or ('signal_new_session_required' if not control.matches(self.policy_active or self.policy_config,control.value['config'],self._identity()) else 'signal_'+control.status()['session']['state'].lower());self.diagnostic={'state':self.last};return False
        return True

    def confirm_session(self,payload):
        if not isinstance(payload,dict) or set(payload)!={'policy','delivery','new_session'} or type(payload['new_session']) is not bool:raise TelegramError('signal_invalid_settings')
        try:policy=validate_policy(payload['policy']);delivery=validate_delivery(payload['delivery'])
        except ValueError as exc:raise TelegramError(str(exc)) from None
        with self.lock:
            if not self.api or not self.chat_id:raise TelegramError('telegram_pair_required')
            if self.stop_event.is_set():raise TelegramError('telegram_stopped')
            if self.enabled:raise TelegramError('signal_stop_before_configure')
            try:
                self.root.mkdir(parents=True,exist_ok=True);temp=self.root/'alert-policy.tmp';temp.write_text(json.dumps(policy),encoding='utf-8');temp.replace(self.root/'alert-policy.json')
                if payload['new_session'] or not self.signal_control.active:self.signal_control.start(policy,delivery,self._identity())
                else:self.signal_control.resume(policy,delivery,self._identity())
            except (ValueError,OSError) as exc:self.enabled=False;self.last=str(exc) if isinstance(exc,ValueError) else 'signal_storage_write_failed';raise TelegramError(self.last) from None
            self.policy_config=policy;self.policy_active=policy;self._checked_bar=None;self._checked_keys={};self.pair_diagnostics={};self._decision_cache={};self._pair_abstain_streak={}
            if payload['new_session']:self.counters={k:0 for k in self.counters}
            self.diagnostic={'state':'alert_waiting_next_bar'};result=self.settings(True,False);self.notify();return result

    def arm_batch(self,limit=10,payout='0.80',pause_after=True):
        with self.lock:
            if self.signal_control.active:raise TelegramError('signal_use_session_controls')
            if not self.api or not self.chat_id:raise TelegramError('telegram_pair_required')
            if not self.outcomes:raise TelegramError('outcome_unavailable')
            try:self.outcomes.arm(datetime.fromtimestamp(self.clock(),timezone.utc),limit,payout,pause_after)
            except ValueError as exc:raise TelegramError(str(exc)) from None
            return self.status()

    def _cancel_unstable_entry(self, views, now):
        changed = False
        if self.entry_sensor_traces:
            for row in reversed(self.outcomes.rows):
                trace=self.entry_sensor_traces.get(row['id'])
                if trace and now.timestamp()>=trace['deadline']:
                    self.entry_sensor_traces.pop(row['id'])
                    row['entry_sensor_study']=trace
                    changed = True
        if changed:
            self.outcomes.save()
        for row in reversed(self.outcomes.rows):
            trial = row.get('entry_stability_study') or {}
            if (row['state']!='PENDING'
                    or trial.get('cancellation_version')!=ENTRY_CANCELLATION_VERSION
                    or row['profile_id']!=self.profile_id or row['bot_id']!=self.bot_id
                    or row.get('recipient_chat_id')!=self.chat_id):
                continue
            entry = datetime.fromisoformat(row['entry_at'])
            seconds_left=(entry-now).total_seconds()
            if not 0 < seconds_left <= ENTRY_RECHECK_SECONDS:
                continue
            checked = entry_recheck(row, views, now, repeat=True)
            trace=self.entry_sensor_traces.setdefault(row['id'],{
                'version':ENTRY_SENSOR_STUDY_VERSION,'deadline':entry.timestamp(),
                'observations':0,'triggers':0,'missed_polls':0,'shadow_repeated':False,'samples':[],
            })
            trace['live_notice_enabled']=self.entry_cancellation_enabled
            record_sensor_sample(trace,checked,seconds_left)
            if (not self.entry_cancellation_enabled or row.get('entry_cancellation')
                    or not self.api or self.clock()<self.backoff_until
                    or seconds_left<MIN_CANCELLATION_LEAD_SECONDS or not cancellation_recheck(checked)):
                continue
            destinations = {'bot':(self.chat_id,row['message_id'])}
            if (row.get('channel_message_id') and self.channel
                    and self.channel.get('bot_id')==self.bot_id
                    and self.channel.get('chat_id')==row.get('channel_chat_id')):
                destinations['channel'] = (row['channel_chat_id'],row['channel_message_id'])
            zone = display_zone(self.presentation['timezone'])
            clock = entry.astimezone(zone).strftime('%H:%M')
            direction = 'BUY' if row['vote']=='UP' else 'SELL'
            words = telegram_words(row.get('telegram_language'))
            message = (f"⚠️ {words['cancel_title']}\n{row['asset']} · {direction} · {clock}\n"
                       f"{words['cancel_instruction']}\n{words['cancel_reason']}")
            notice = {
                'version':ENTRY_CANCELLATION_VERSION,'checked_at':checked['checked_at'],
                'reason':'rapid_price_reversals','movement':checked['movement'],
                'destinations':{kind:{'state':'uncertain'} for kind in destinations},
            }
            # Persist the reservation first. An ambiguous send is never retried.
            row['entry_cancellation'] = notice
            self.outcomes.save()

            def send(destination):
                chat_id, original_id = destination
                remaining = entry.timestamp() - self.clock()
                if remaining < MIN_CANCELLATION_LEAD_SECONDS:
                    return {'state':'expired'}
                try:
                    result = self.api.call('sendMessage', {
                        'chat_id':chat_id,'text':message,
                        'reply_parameters':{'message_id':original_id,'allow_sending_without_reply':True},
                    }, timeout=min(2.5,remaining-.4))
                    if not isinstance(result,dict) or type(result.get('message_id')) is not int or result['message_id']<=0:
                        raise TelegramError('telegram_invalid_response')
                except TelegramError as exc:
                    return {'state':exc.code}
                accepted = datetime.fromtimestamp(self.clock(),timezone.utc)
                return {'state':'api_accepted' if accepted<entry else 'accepted_after_entry',
                        'message_id':result['message_id'],'accepted_at':accepted.isoformat()}

            # Give bot and channel the same short deadline.
            with ThreadPoolExecutor(max_workers=len(destinations)) as workers:
                results = workers.map(send,destinations.values())
                for kind, result in zip(destinations,results):
                    notice['destinations'][kind] = result
                    if result['state']=='api_accepted':
                        key = 'annotation_state' if kind=='bot' else 'channel_annotation_state'
                        row[key] = 'entry_cancelled'
            self.outcomes.save()
            return

    def _settle(self,root):
        if not self.outcomes or self.outcomes.error:return
        radar=self.radar_provider() if self.radar_provider else None
        now=datetime.fromtimestamp(self.clock(),timezone.utc)
        views = [root,*root.get('watch_views',[]),*([radar] if radar else [])]
        self._cancel_unstable_entry(views,now)
        self.outcomes.advance(views,now)
        self._edit_outcomes(now)

    def _edit_outcomes(self,now):
        if not self.outcomes or self.outcomes.error:return
        review=self.outcomes.review_recent(now,self.profile_id,self.bot_id)
        if not self.api or not self.chat_id or self.clock()<self.backoff_until:return
        def latest_outcome(row):
            return max((stage.get('observed_at','') for stage in row['stages']),default='')

        for row in sorted(reversed(self.outcomes.rows),key=latest_outcome,reverse=True):
            text=self.outcomes.annotation(row)
            if not text:continue
            version=sha256(text.encode()).hexdigest()
            if row['profile_id']!=self.profile_id or row['bot_id']!=self.bot_id:row['annotation_state']='waiting_original_profile';continue
            primary_pending=row.get('annotated_version')!=version and row.get('annotation_state')!='entry_cancelled'
            if primary_pending and row.get('recipient_chat_id') not in (None,self.chat_id):
                row['annotation_state']='waiting_original_profile'
                primary_pending=False
            channel_pending=(row.get('channel_message_id') is not None and row.get('channel_annotated_version')!=version and
                             row.get('channel_annotation_state')!='entry_cancelled' and
                             self.channel and self.channel.get('bot_id')==self.bot_id and self.channel.get('chat_id')==row.get('channel_chat_id'))
            if not primary_pending and not channel_pending:continue
            destinations=[]
            if primary_pending:destinations.append(('primary',self.chat_id,row['message_id']))
            if channel_pending:destinations.append(('channel',row['channel_chat_id'],row['channel_message_id']))
            attempted=False
            for kind,chat_id,message_id in destinations:
                prefix='' if kind=='primary' else 'channel_'
                if row.get(prefix+'edit_version')!=version:row.update({prefix+'edit_version':version,prefix+'edit_attempts':0,prefix+'edit_after':0})
                # Older builds stored every HTTP 400 under the same code, even
                # when Telegram confirmed the desired content was already present.
                revisit=False
                if (row[prefix+'edit_attempts']>=3 and row.get(prefix+'annotation_state')=='telegram_bad_request'
                        and row.get(prefix+'edit_rechecked_version')!=version):
                    try:revisit=timedelta(0)<=now-datetime.fromisoformat(row['entry_at'])<timedelta(hours=24)
                    except (KeyError,TypeError,ValueError):pass
                review_time=review['checked_at'].timestamp()
                review_retry=(row[prefix+'edit_attempts']>=3 and row['id'] in review['recent_ids']
                              and row.get(prefix+'annotation_state') in
                              ('telegram_delivery_unknown','telegram_invalid_response','telegram_rate_limited')
                              and row.get(prefix+'edit_review_retry_at',0)<review_time)
                if (row[prefix+'edit_attempts']>=3 and not (revisit or review_retry)) or self.clock()<row[prefix+'edit_after']:continue
                if revisit:row[prefix+'edit_rechecked_version']=version
                if review_retry:row[prefix+'edit_review_retry_at']=review_time
                attempted=True;row[prefix+'edit_attempts']+=1;row[prefix+'edit_after']=self.clock()+30;self.outcomes.save()
                target='bot' if kind=='primary' else 'channel'
                if row[prefix+'edit_attempts']>1:self.health_event(target,'retrying','edit')
                body={'chat_id':chat_id,'message_id':message_id,'caption' if row['photo'] else 'text':text}
                if row['markup']:body['reply_markup']=row['markup']
                try:
                    result=self.api.call('editMessageCaption' if row['photo'] else 'editMessageText',body)
                    if not isinstance(result,dict) or result.get('message_id')!=message_id:raise TelegramError('telegram_invalid_response')
                except TelegramError as exc:
                    if exc.code!='telegram_message_unchanged':
                        row[prefix+'annotation_state']=exc.code
                        self.health_event(target,delivery_health(exc.code),'edit')
                        if exc.code=='telegram_rate_limited':self.backoff_until=self.clock()+max(1,exc.retry_after)
                        if exc.code in ('telegram_bad_request','telegram_forbidden','telegram_unauthorized'):
                            row[prefix+'edit_attempts']=3
                        if exc.code=='telegram_bad_request':row[prefix+'edit_rechecked_version']=version
                        if exc.code=='telegram_rate_limited':break
                        continue
                row[prefix+'annotation_state']='api_accepted';row[prefix+'annotated_version']=version
                accepted_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat()
                row[prefix+'edit_accepted_at']=accepted_at
                if row['stages'][0]['state'] in ('WIN','LOSS','DRAW'):
                    row.setdefault(prefix+'direct_edit_accepted_at',accepted_at)
                self.health_event(target,'recovered' if row[prefix+'edit_attempts']>1 else 'healthy','edit')
            self.outcomes.save()
            if attempted:break  # One outcome row per poll; private and channel stay synchronized.

    def radar_pair_hold(self,chart,now=None):
        """Keep the verified Radar pair until settlement and original edits finish."""
        now=now or datetime.fromtimestamp(self.clock(),timezone.utc)
        mode,origin=chart.get('account_mode'),chart.get('page_origin')
        if mode not in ('real','demo') or not origin:
            return None
        dispatch=self.last_dispatch or {}
        if (dispatch.get('kind')=='signal' and dispatch.get('state')=='sending'
                and dispatch.get('source_scope')=='radar' and dispatch.get('account_mode')==mode
                and dispatch.get('page_origin')==origin
                and now<datetime.fromisoformat(dispatch['at'])+timedelta(seconds=35)):
            return {'id':'sending','asset':dispatch['asset'],'account_mode':mode,'kind':'sending'}
        if not self.outcomes or self.outcomes.error:
            return None
        for row in reversed(self.outcomes.rows):
            if (row.get('source_scope')!='radar' or row.get('profile_id')!=self.profile_id
                    or row.get('bot_id')!=self.bot_id or row.get('source_account_mode')!=mode
                    or row.get('source_page_origin')!=origin or row.get('manually_resolved')
                    or row.get('history_recovery') or row.get('state')=='UNKNOWN'
                    or not row.get('message_id') or not row.get('stages')):
                continue
            deadline=datetime.fromisoformat(row['stages'][-1]['expiry_at'])+timedelta(seconds=120)
            hold={'id':row['id'],'asset':row['asset'],'account_mode':mode}
            if row['state']=='PENDING' and now<deadline:
                return {**hold,'kind':'outcome'}
            text=self.outcomes.annotation(row)
            if not text:
                continue
            latest=max((stage.get('observed_at') or '' for stage in row['stages']),default='')
            settled=datetime.fromisoformat(latest) if latest else deadline
            if now>=settled+timedelta(seconds=150):
                continue
            version=sha256(text.encode()).hexdigest()
            private=row.get('recipient_chat_id') in (None,self.chat_id)
            channel=bool(row.get('channel_message_id') and self.channel
                         and row.get('channel_chat_id')==self.channel.get('chat_id')
                         and self.channel.get('bot_id')==self.bot_id)
            for prefix,available in (('',private),('channel_',channel)):
                if (available and row.get(prefix+'annotation_state')!='entry_cancelled'
                        and row.get(prefix+'annotated_version')!=version
                        and (row.get(prefix+'edit_version')!=version or row.get(prefix+'edit_attempts',0)<3)):
                    return {**hold,'kind':'edits'}
        return None

    def signal_window(self, now=None, *, radar_asset=None):
        if not self.serial_signals or not self.outcomes:
            return None
        if self.outcomes.error:
            return {'state':'alert_outcome_unavailable'}
        now=now or datetime.fromtimestamp(self.clock(),timezone.utc)
        session=self.signal_control.status().get('session')
        blocker=self.outcomes.signal_window(self.profile_id,self.bot_id,now,
                                            session['id'] if session else None)
        if blocker:return blocker
        if session:
            latest=next((row for row in reversed(self.outcomes.rows)
                         if row.get('profile_id')==self.profile_id and row.get('bot_id')==self.bot_id and
                         row.get('delivery_session_id')==session['id'] and not row.get('manually_resolved')),None)
            if latest and latest.get('state')=='LOSS':
                root=self.provider() or {};chart=root.get('chart') or {}
                active=radar_asset or (chart.get('asset')+(' (OTC)' if chart.get('otc') else '') if chart.get('asset') else None)
                if active==latest.get('asset'):
                    return {'state':'alert_rotate_after_loss','asset':active,'cycle_id':latest.get('id'),
                            'signal_id':latest.get('signal_id')}
        if self.uncertain_window_until and now<datetime.fromisoformat(self.uncertain_window_until):
            return {'state':'alert_waiting_gale','until':self.uncertain_window_until}
        return None

    def resolve_unresolved(self, cycle_id, resolution='RESOLVED_LOSS', note='manual_recovery', operator='owner'):
        with self.lock:
            if not self.outcomes:raise TelegramError('outcome_unavailable')
            try:
                res=self.outcomes.resolve_unresolved(cycle_id,resolution=resolution,note=note,operator=operator)
                self.uncertain_window_until=None;self.diagnostic={'state':'alert_waiting_next_bar'}
                return res
            except ValueError as exc:raise TelegramError(str(exc)) from None

    def confirm_policy(self,value):
        if self.signal_control.error:raise TelegramError(self.signal_control.error)
        try:value=validate_policy(value)
        except ValueError as exc:raise TelegramError(str(exc)) from None
        if self.signal_control.active:return self.confirm_session({'policy':value,'delivery':dict(self.signal_control.value['config']),'new_session':False})
        with self.lock:
            if not self.api or not self.chat_id:raise TelegramError('telegram_pair_required')
            if self.stop_event.is_set():raise TelegramError('telegram_stopped')
            self.root.mkdir(parents=True,exist_ok=True);temp=self.root/'alert-policy.tmp';temp.write_text(json.dumps(value),encoding='utf-8');temp.replace(self.root/'alert-policy.json')
            self.policy_config=value;self.policy_active=value;self.enabled=False;self._checked_bar=None;self._checked_keys={};self.pair_diagnostics={};self._decision_cache={};self._pair_abstain_streak={}
            self.counters={k:0 for k in self.counters};self.diagnostic={'state':'alert_waiting_next_bar'}
            result=self.settings(True,False);self.notify();return result

    def set_presentation(self,value):
        try:value=validate_presentation(value)
        except ValueError as exc:raise TelegramError(str(exc)) from None
        with self.lock:
            self.root.mkdir(parents=True,exist_ok=True);temp=self.root/'presentation.tmp';temp.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');temp.replace(self.root/'presentation.json');self.presentation=value
            return self.status()

    def renew_pair(self):
        with self.lock:
            if not self.api or self.chat_id or self.stop_event.is_set():raise TelegramError('telegram_pair_required')
            self.code=secrets.token_hex(8);self.pair_at=self.clock();self.last='telegram_pair_required';return self.status()

    def connect(self,token,label=None):
        self.enabled=False
        with self.lock:
            if self.stop_event.is_set():raise TelegramError('telegram_stopped')
            if self.signal_control.active:
                try:self.signal_control.pause()
                except ValueError as exc:raise TelegramError(str(exc)) from None
            if self.clock()<self.backoff_until:raise TelegramError('telegram_rate_limited')
            self.enabled=False;self.api=None;self.chat_id=None;self.code=None;self.username=None;self.bot_id=None
            self.policy_active=None;self.diagnostic={'state':'alert_confirmation_required'}
            self.last='telegram_disabled'
            api=self.api_factory(token)
            try:bot=api.call('getMe',{})
            except TelegramError as exc:
                self.last=exc.code
                if exc.code=='telegram_rate_limited':self.backoff_until=self.clock()+max(1,exc.retry_after)
                raise
            if not isinstance(bot,dict) or bot.get('is_bot') is not True or type(bot.get('id')) is not int or not re.fullmatch('[A-Za-z0-9_]{5,32}',str(bot.get('username',''))):raise TelegramError('telegram_invalid_response')
            if self.identity_guard and not self.identity_guard(bot['id']):raise TelegramError('telegram_separate_bot_required')
            profile=self._vault_call('save',token,bot['username'],bot['id'],label) if self.vault else None
            self.api=api;self.bot_id=bot['id'];self.username=bot['username'];self.profile_id=profile['id'] if profile else None;self.chat_id=profile['chat_id'] if profile else None;self.code=None if self.chat_id else secrets.token_hex(8);self.pair_at=self.clock();self.backoff_until=0;self.last='telegram_saved_ready' if self.chat_id else 'telegram_pair_required'
            return self.status()

    def pair(self):
        with self.lock:
            if self.clock()<self.backoff_until:raise TelegramError('telegram_rate_limited')
            if not self.api or not self.code or self.clock()-self.pair_at>=300:raise TelegramError('telegram_pair_expired')
            try:updates=self.api.call('getUpdates',{'timeout':0,'limit':100,'allowed_updates':['message']})
            except TelegramError as exc:
                self.last=exc.code
                if exc.code=='telegram_rate_limited':self.backoff_until=self.clock()+max(1,exc.retry_after)
                raise
            if not isinstance(updates,list):raise TelegramError('telegram_invalid_response')
            chats=set()
            for u in updates:
                m=u.get('message',{}) if isinstance(u,dict) else {};chat=m.get('chat',{});sender=m.get('from',{})
                if chat.get('type')!='private' or type(chat.get('id')) is not int or chat['id']<=0 or sender.get('id')!=chat['id'] or sender.get('is_bot') is not False:continue
                if type(m.get('date')) is not int or not self.pair_at-3<=m['date']<=self.clock()+3:continue
                if m.get('text') in ('/start '+self.code,'/start@'+self.username+' '+self.code):chats.add(chat['id'])
            if len(chats)!=1:raise TelegramError('telegram_pair_not_found' if not chats else 'telegram_pair_ambiguous')
            chat=chats.pop()
            if self.vault:self._vault_call('pair',self.profile_id,chat)
            self.chat_id=chat;self.code=None;self.last='telegram_paired_disabled';return self.status()

    def settings(self,enabled,include_abstentions):
        if type(enabled) is not bool or type(include_abstentions) is not bool:raise TelegramError('telegram_invalid_settings')
        if enabled and self.signal_control.error:raise TelegramError(self.signal_control.error)
        if not enabled:self.enabled=False
        with self.lock:
            if enabled and (not self.api or not self.chat_id):raise TelegramError('telegram_pair_required')
            if self.stop_event.is_set():raise TelegramError('telegram_stopped')
            if self.signal_control.active:
                try:
                    if enabled:
                        if self.signal_control.status()['session']['state']!='RUNNING':self.signal_control.resume(self.policy_active or self.policy_config,self.signal_control.value['config'],self._identity())
                        if not self._delivery_guard():raise ValueError(self.last)
                    else:self.signal_control.pause()
                except ValueError as exc:self.enabled=False;raise TelegramError(str(exc)) from None
            if enabled and not self.enabled:self.enabled_at=self.clock()
            self.enabled=enabled;self.include_abstentions=include_abstentions;self.last='telegram_waiting_new_bar' if enabled else 'telegram_disabled'
            if enabled and self.background and self.thread is None:
                self.thread=Thread(target=self._loop,daemon=True,name='telegram-research-alerts');self.thread.start()
            return self.status()

    def _send(self,text,photo=None,markup=None):
        try:
            payload={'chat_id':self.chat_id,'caption':text,'photo':photo} if photo else {'chat_id':self.chat_id,'text':text,'link_preview_options':{'is_disabled':True}}
            if markup:payload['reply_markup']=markup
            result=self.api.call('sendPhoto' if photo else 'sendMessage',payload)
            if not isinstance(result,dict) or type(result.get('message_id')) is not int:raise TelegramError('telegram_invalid_response')
            bot_accepted_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat()
            channel_message_id=None
            channel_accepted_at=None
            channel_delivery=None
            if self.channel and self.channel.get('enabled') and self.channel.get('bot_id')==self.bot_id:
                mirror=dict(payload,chat_id=self.channel['chat_id'])
                file_id=None
                if photo:
                    sizes=result.get('photo')
                    if isinstance(sizes,list):
                        file_id=next((size['file_id'] for size in reversed(sizes)
                                      if isinstance(size,dict) and TelegramAPI.photo_file_id(size.get('file_id'))),None)
                        if file_id:mirror['photo']=file_id
                try:
                    channel_result=self.api.call('sendPhoto' if photo else 'sendMessage',mirror)
                    if not isinstance(channel_result,dict) or type(channel_result.get('message_id')) is not int:raise TelegramError('telegram_invalid_response')
                    channel_message_id=channel_result['message_id'];self.channel_last='telegram_channel_api_accepted'
                    channel_accepted_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat()
                except TelegramError as channel_error:
                    self.channel_last=channel_error.code
                    channel_delivery={'state':channel_error.code}
                    self.health_event('channel',delivery_health(channel_error.code))
                    if channel_error.code=='telegram_rate_limited' and (not photo or file_id):
                        channel_delivery.update(retry_at=self.clock()+max(1,channel_error.retry_after),
                                                chat_id=mirror['chat_id'],photo_file_id=file_id)
                    if channel_error.code in ('telegram_forbidden','telegram_unauthorized'):
                        self._save_channel(dict(self.channel,enabled=False))
            self.last='telegram_api_accepted'  # This is not proof of phone notification delivery.
            self.health_event('bot','healthy')
            if channel_message_id:self.health_event('channel','healthy')
            return dict(result,channel_message_id=channel_message_id,channel_delivery=channel_delivery,
                        bot_accepted_at=bot_accepted_at,channel_accepted_at=channel_accepted_at)
        except TelegramError as exc:
            self.last=exc.code
            self.health_event('bot',delivery_health(exc.code))
            if exc.code=='telegram_rate_limited':self.backoff_until=self.clock()+max(1,exc.retry_after)
            if exc.code in ('telegram_unauthorized','telegram_forbidden'):self.enabled=False
            raise

    def _source_still_eligible(self,snapshot,parent_context):
        binding=snapshot['data']['workspace_binding']
        if binding.get('source_scope')=='radar':
            root=(self.radar_provider() if self.radar_provider else None) or {}
        else:
            root=self.provider()
        root_chart=root.get('chart') or {}
        if (root_chart.get('context_id'),root_chart.get('account_mode'))!=parent_context:
            return False
        expected=(binding['context_id'],binding['account_mode'],snapshot['available_at'],
                  snapshot['signal_id'],snapshot['data'].get('sha256'),snapshot['decision'])
        for view in [root,*root.get('watch_views',[])]:
            source=view.get('snapshot')
            chart=view.get('chart') or {}
            if not source or chart.get('context_id')!=binding['context_id'] or chart.get('account_mode')!=binding['account_mode']:
                continue
            now=datetime.fromtimestamp(self.clock(),timezone.utc)
            if snapshot.get('session_program'):
                window=self.scheduled_window(now)
                if not window or snapshot['session_program']['window']!=window.key:
                    return False
            if self.policy_active:
                source=self.evaluate_source(source,view,now)
            elif self.timeframe_confirmation:
                source=self.timeframe_confirmation(source,view,now)
            if not eligible(dict(view,snapshot=source),now,self.enabled_at,self.include_abstentions):
                continue
            observed=(chart['context_id'],chart['account_mode'],source['available_at'],
                      source['signal_id'],source['data'].get('sha256'),source['decision'])
            if observed==expected:
                return True
        return False

    def _defer_source(self):
        self.source_retry_at=self.clock()+5
        self.diagnostic={'state':'alert_waiting_source','source_state':'temporarily_unavailable'}
        self.health_event('bot','retrying','feed')

    def _send_snapshot(self,snapshot,test=False,delivery_key=None,parent_context=None):
        now=datetime.fromtimestamp(self.clock(),timezone.utc)
        destination=self._identity()
        settings=self._analysis_settings()
        if not test:
            mode=settings.get('delivery_mode','legacy')
            if mode=='shadow':
                self.last='alert_shadow_only';return
            if mode=='live' and not settings.get('live_approved'):
                self.last='live_delivery_approval_required';return
            binding=snapshot.get('data',{}).get('workspace_binding') or {}
            if binding.get('source_scope')=='radar' and mode in ('demo','live') and binding.get('account_mode')!=('demo' if mode=='demo' else 'real'):
                self.last='telegram_source_changed_or_stale';return
        try:
            model=card_model(snapshot,self.presentation,now,test)
            language=self.language()
            details=() if test else self._delivery_details(snapshot,settings,language)
            text,photo,markup,fallback=message_parts(model,self.presentation,self.card_cache,details=details,language=language)
        except ValueError:
            raise TelegramError('telegram_card_unavailable') from None
        if not test:
            available_at=datetime.fromisoformat(snapshot['available_at']).timestamp()
            limit=NEXT_MINUTE_MAX_ALERT_AGE_SECONDS if snapshot.get('alert_policy',{}).get('entry_policy')=='next_minute' else MAX_ALERT_AGE_SECONDS
            if not 0<=self.clock()-available_at<limit:
                self.last='telegram_signal_expired';return
            if self.live_guard and not self.live_guard(snapshot):
                self.last='telegram_payout_blocked';return
            try:
                eligible_source=self._source_still_eligible(snapshot,parent_context)
            except OSError:
                self._defer_source()
                eligible_source=False
            if not eligible_source:
                self.last='telegram_source_changed_or_stale';return
            if not self.enabled or self.stop_event.is_set():return
            if destination!=self._identity() or not self.sent or delivery_key!=self.sent[-1]:
                self.last='telegram_dispatch_changed';return
            if not self._delivery_guard(delivery_key):return
            if not 0<=self.clock()-available_at<limit:
                self.last='telegram_signal_expired';return
        self.last_dispatch={'kind':'test' if test else 'signal','state':'sending','asset':snapshot['asset'],
                            'at':datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),
                            'entry_at':snapshot.get('planned_entry_at'),
                            **{key:(snapshot.get('data',{}).get('workspace_binding') or {}).get(key)
                               for key in ('source_scope','account_mode','page_origin')}}
        if self.serial_signals and not test and model['gale_stages']:
            self.last_dispatch['until']=model['gale_stages'][-1]['expiry_at']
        try:receipt=self._send(text,photo,markup)
        except TelegramError as exc:
            self.last_dispatch['state']=exc.code
            if self.last_dispatch.get('until') and exc.code in ('telegram_delivery_unknown','telegram_invalid_response'):
                self.uncertain_window_until=self.last_dispatch['until']
            raise
        self.last_dispatch.update(state='telegram_api_accepted',at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat())
        if fallback:self.last='telegram_api_accepted_text_fallback'
        return {'message_id':receipt['message_id'],'channel_message_id':receipt.get('channel_message_id'),
                'channel_delivery':receipt.get('channel_delivery'),'text':text,'photo':bool(photo),'markup':markup,
                'language':language,
                'bot_accepted_at':receipt.get('bot_accepted_at'),'channel_accepted_at':receipt.get('channel_accepted_at')}

    def _repair_channel_delivery(self):
        """Retry a definitive rate-limit rejection once, before the original entry."""
        if not self.outcomes or self.outcomes.error:
            return
        session=self.signal_control.status().get('session') or {}
        for row in reversed(self.outcomes.rows):
            retry=row.get('channel_delivery') or {}
            if 'retry_at' not in retry or row.get('channel_message_id'):
                continue
            now=self.clock()
            if now+10>=datetime.fromisoformat(row['entry_at']).timestamp():
                row['channel_delivery']={'state':'expired'}
                self.outcomes.save()
                self.health_event('channel','expired')
                continue
            if (now<retry['retry_at'] or not self.api or not self.channel_status()['enabled']
                    or row['bot_id']!=self.bot_id or row['profile_id']!=self.profile_id
                    or row.get('recipient_chat_id')!=self.chat_id or row.get('delivery_session_id')!=session.get('id')
                    or retry['chat_id']!=self.channel['chat_id']):
                continue
            # Store the attempt before calling the API. An uncertain send cannot be replayed.
            row['channel_delivery']={'state':'telegram_delivery_unknown'}
            self.outcomes.save()
            if not self.enabled or self.stop_event.is_set():
                row['channel_delivery']=retry
                self.outcomes.save()
                return
            self.health_event('channel','retrying')
            body={'chat_id':retry['chat_id']}
            if row['photo']:
                body.update(photo=retry['photo_file_id'],caption=row['caption'])
            else:
                body.update(text=row['caption'],link_preview_options={'is_disabled':True})
            if row['markup']:body['reply_markup']=row['markup']
            try:
                result=self.api.call('sendPhoto' if row['photo'] else 'sendMessage',body)
                if not isinstance(result,dict) or type(result.get('message_id')) is not int or result['message_id']<=0:
                    raise TelegramError('telegram_invalid_response')
            except TelegramError as exc:
                row['channel_delivery']={'state':exc.code}
                self.channel_last=exc.code
                self.health_event('channel',delivery_health(exc.code))
                if exc.code in ('telegram_forbidden','telegram_unauthorized'):
                    self._save_channel(dict(self.channel,enabled=False))
            else:
                self.channel_last='telegram_channel_api_accepted'
                row.update(channel_message_id=result['message_id'],channel_chat_id=retry['chat_id'],
                           channel_accepted_at=datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),
                           channel_annotation_state='pending',channel_delivery={'state':'api_accepted'})
                self.health_event('channel','recovered')
            self.outcomes.save()
            return

    def preview_card(self,period_seconds=60):
        with self.lock:
            try:return self.card_cache.get(card_model(self.sample(period_seconds),self.presentation,datetime.fromtimestamp(self.clock(),timezone.utc),True))
            except ValueError as exc:raise TelegramError(str(exc)) from None

    def sample(self,period_seconds=60):
        if type(period_seconds) is not int or period_seconds not in (60,300):raise TelegramError('telegram_invalid_settings')
        stamp=datetime.fromtimestamp(self.clock(),timezone.utc).replace(second=0,microsecond=0)
        return {'asset':'EUR/USD (OTC)','available_at':stamp.isoformat(),'assumptions':{'step_seconds':period_seconds,'expiry_bars':1},
                'decision':{'vote':'UP','reasons':[]},'signal_id':'TEST-NOT-A-REAL-SIGNAL',
                'agents':[{'agent':'technical','vote':'UP','evidence':{'ema_fast':1.0812,'ema_slow':1.0808,'rsi':62.4,'macd_histogram':.00024,'atr':.00091}}]}

    def test_message(self,period_seconds=60):
        if type(period_seconds) is not int or period_seconds not in (60,300):raise TelegramError('telegram_invalid_settings')
        with self.lock:
            if not self.api or not self.chat_id:raise TelegramError('telegram_pair_required')
            if self.clock()<self.backoff_until:raise TelegramError('telegram_rate_limited')
            if self.clock()-getattr(self,'test_at',0)<10:raise TelegramError('telegram_test_cooldown')
            self.test_at=self.clock()
            self._send_snapshot(self.sample(period_seconds),True)
            return self.status()

    def _preferred_direct_chart(self, chart_view, radar_view, now, window):
        chart_source=chart_view.get('snapshot')
        radar_source=radar_view.get('snapshot')
        if not chart_source or not radar_source or chart_source['asset']==radar_source['asset']:
            return None
        policy=self.effective_policy(now)
        selected=[]
        for view,source in ((chart_view,chart_source),(radar_view,radar_source)):
            if not view.get('price_feed_connected'):
                return None
            if window and view['chart'].get('step_seconds')!=window.seconds:
                return None
            if self.live_guard and not self.live_guard(dict(source,alert_policy=policy)):
                return None
            decision=self.evaluate_source(source,view,now,policy)
            if not eligible(dict(view,snapshot=decision),now,self.enabled_at,False):
                return None
            selected.append(decision)
        chart,radar=selected
        if direct_confirmation_priority(chart)>direct_confirmation_priority(radar):
            return chart
        return None

    def poll_once(self):
        with self.lock:
            if self.stop_event.is_set():return
            if self.clock()<self.source_retry_at:
                self._edit_outcomes(datetime.fromtimestamp(self.clock(),timezone.utc))
                return
            try:
                root=self.provider()
            except OSError:
                # The source failed before any dispatch or delivery reservation.
                self._defer_source()
                self._edit_outcomes(datetime.fromtimestamp(self.clock(),timezone.utc))
                return
            if self.source_retry_at:
                self.source_retry_at=0
                self.health_event('bot','recovered','feed')
            self._settle(root)
            if not self.enabled or not self.api or not self.chat_id or self.clock()<self.backoff_until or self.stop_event.is_set():return
            if not self._delivery_guard():return
            settings=self._analysis_settings()
            mode=settings.get('delivery_mode')
            if mode!='shadow' and (mode!='live' or settings.get('live_approved')):
                self._repair_channel_delivery()
            now=datetime.fromtimestamp(self.clock(),timezone.utc)
            window=self.scheduled_window(now)
            blocker=self.signal_window()
            if window and (not blocker or blocker['state'] not in ('alert_waiting_direct','alert_waiting_gale')):
                try:self._program_reports(now)
                except (OSError,ValueError,sqlite3.Error):self.health_event('bot','failed','delivery')
                if self.clock()<self.backoff_until:return
            if blocker and blocker['state']!='alert_rotate_after_loss':
                self.diagnostic=blocker
                if blocker.get('asset'):self.pair_diagnostics={blocker['asset']:dict(blocker)}
                return
            if window and self.sync_session_chart:
                self.sync_session_chart(window.seconds,root.get('chart') or {})
            watch=self.policy_active.get('watchlist') if self.policy_active else None
            radar=self.radar_provider() if self.radar_provider and watch else None
            radar_hold_diagnostic={}
            preferred_chart=None
            if radar and radar.get('price_feed_connected'):
                radar_chart=radar['chart']
                asset=radar_chart['asset']+(' (OTC)' if radar_chart['otc'] else '')
                mode=self._analysis_settings().get('delivery_mode')
                expected={'demo':'demo','live':'real'}.get(mode)
                if ((expected is None or radar_chart['account_mode']==expected)
                        and (watch==['*'] or asset in watch) and not self.radar_pair_hold(radar_chart)):
                    if (not blocker and settings['engine']=='manual' and
                            (not self.foreground_switching or not self.foreground_switching())):
                        preferred=self._preferred_direct_chart(root,radar,now,window)
                        if preferred is not None:
                            chart=root['chart']
                            before=self.counters['attempted']
                            self._poll_view(root,(chart['context_id'],chart['account_mode']),evaluated=preferred)
                            if self.counters['attempted']!=before:return
                            preferred_chart=preferred['asset'],dict(self.diagnostic)
                    before=self.counters['attempted']
                    self._poll_view(radar,(radar_chart['context_id'],radar_chart['account_mode']))
                    if self.counters['attempted']!=before:return
                    if (self.diagnostic.get('asset')==asset
                            and self.diagnostic.get('reasons')==['radar_entry_wait_retest']):
                        radar_hold_diagnostic={asset:dict(self.diagnostic)}
            if self.foreground_switching and self.foreground_switching():
                return
            if blocker:
                self.diagnostic=blocker
                return
            chart=root.get('chart') or {}
            parent_context=(chart.get('context_id'),chart.get('account_mode'))
            selected_market=(chart.get('asset'),chart.get('otc'))
            if not watch:return self._poll_view(root,parent_context)
            candidates={}
            for view in [root]+root.get('watch_views',[]):
                chart=view.get('chart') or {};asset=chart.get('asset');name=asset+(' (OTC)' if chart.get('otc') else '') if asset else None
                if view is not root and (asset,chart.get('otc'))==selected_market:continue
                if chart.get('account_mode')!=parent_context[1]:continue
                if window and chart.get('step_seconds')!=window.seconds:continue
                if not name or watch!=['*'] and name not in watch:continue
                if name not in candidates or view.get('price_feed_connected'):candidates[name]=view
            self.pair_diagnostics=radar_hold_diagnostic.copy()
            for name,view in candidates.items():
                if preferred_chart and view is root and name==preferred_chart[0]:
                    self.pair_diagnostics[name]=preferred_chart[1]
                    continue
                self._poll_view(view,parent_context);self.pair_diagnostics[name]=dict(self.diagnostic)
            for name in watch:
                if name!='*' and name not in candidates:self.pair_diagnostics[name]={'state':'alert_waiting_source'}
            if not candidates:
                self.diagnostic=next(iter(radar_hold_diagnostic.values()),{'state':'alert_waiting_source'})

    def _poll_view(self,view,parent_context,*,evaluated=None):
        with self.lock:
            if not self.enabled or not self.api or not self.chat_id or self.clock()<self.backoff_until or self.stop_event.is_set():return
            now=datetime.fromtimestamp(self.clock(),timezone.utc)
            window=self.scheduled_window(now)
            settings=self._analysis_settings()
            engine=settings.get('engine','manual');delivery_mode=settings.get('delivery_mode','legacy');live_approved=bool(settings.get('live_approved',False))
            if self.policy_active:
                source=view.get('snapshot')
                if source and view.get('state')=='browser_candles_analysis' and view.get('price_feed_connected'):
                    if window:
                        stamp=datetime.fromisoformat(source['available_at'])
                        if (view['chart'].get('step_seconds')!=window.seconds or stamp<window.start
                                or not window.fits(stamp+timedelta(seconds=window.seconds))):
                            self.diagnostic={'state':'alert_waiting_source'};return
                    if self.live_guard and not self.live_guard(dict(source,alert_policy=self.effective_policy(now))):
                        self.diagnostic={'state':'payout_blocked','asset':source['asset'],'engine':engine,'delivery_mode':delivery_mode,'reasons':['payout_unknown_or_below_minimum']};return
                    selected=evaluated if evaluated is not None else self.evaluate_source(source,view,now)
                    view=dict(view,snapshot=selected)
                    if (selected.get('strategy_source') or {}).get('analysis_only'):
                        self.diagnostic={'state':'alert_shadow_only','asset':selected['asset'],'decision':selected['decision']['vote']}
                        return
                    confirmation=(selected['decision'].get('evidence') or {}).get('timeframe_confirmation') or {}
                    if confirmation.get('state')=='blocked' and confirmation.get('cause')=='waiting':
                        self.diagnostic={'state':'alert_waiting_complete_bar','asset':selected['asset'],
                                         'engine':engine,'delivery_mode':delivery_mode}
                        return
                    bar=(selected.get('asset'),selected.get('available_at'),selected.get('assumptions',{}).get('step_seconds'))
                    cache_key=bar+(engine,self.policy_active.get('analysis_mode','indicators'),
                                   (selected.get('data',{}).get('workspace_binding') or {}).get('source_scope'))
                    fingerprint=selected.get('data',{}).get('sha256')
                    if self.enabled_at<=datetime.fromisoformat(selected['available_at']).timestamp()<=self.clock():
                        previous=self._decision_cache.get(cache_key)
                        if previous and (previous['revised'] or previous['source']!=fingerprint or previous['decision']!=selected['decision']):
                            self.diagnostic={'state':'alert_source_revised','asset':selected['asset'],'available_at':selected['available_at'],'decision':'ABSTAIN','reasons':['alert_source_revised'],'first_vote':previous['decision']['vote'],'engine':engine,'delivery_mode':delivery_mode}
                            if not previous['revised']:self._record_policy_event('source_revision_blocked',selected)
                            previous['revised']=True;return
                        if not previous:
                            self._decision_cache[cache_key]={'source':fingerprint,'decision':selected['decision'],'revised':False}
                            if len(self._decision_cache)>256:self._decision_cache.pop(next(iter(self._decision_cache)))
                    new_checked=self._checked_keys.get((bar[0],bar[2]))!=bar[1] and self.enabled_at<=datetime.fromisoformat(selected['available_at']).timestamp()<=self.clock()
                    if new_checked:
                        self._checked_bar=bar;self._checked_keys[(bar[0],bar[2])]=bar[1];self.counters['checked_bars']+=1;self.counters['abstained' if selected['decision']['vote']=='ABSTAIN' else 'directional']+=1;self._record_policy_event('checked',selected)
                        streak_key=(bar[0],bar[2])
                        self._pair_abstain_streak[streak_key]=self._pair_abstain_streak.get(streak_key,0)+1 if selected['decision']['vote']=='ABSTAIN' else 0
                    self.diagnostic={'state':'alert_abstained' if selected['decision']['vote']=='ABSTAIN' else 'alert_directional',
                        'asset':selected['asset'],'available_at':selected.get('available_at'),'decision':selected['decision']['vote'],'reasons':selected['decision']['reasons'],
                        'selected_indicator_votes':selected['decision']['evidence']['selected_indicator_votes'],'analysis_period_seconds':selected['assumptions']['step_seconds'],
                        'duration_seconds':self.policy_active['duration_seconds'],'engine':engine,'delivery_mode':delivery_mode,
                        'abstain_streak':self._pair_abstain_streak.get((bar[0],bar[2]),0)}
                    age=self.clock()-datetime.fromisoformat(selected['available_at']).timestamp()
                    if datetime.fromisoformat(selected['available_at']).timestamp()<self.enabled_at:self.diagnostic['state']='alert_waiting_next_bar'
                    elif age>=(NEXT_MINUTE_MAX_ALERT_AGE_SECONDS if self.policy_active.get('entry_policy')=='next_minute' else MAX_ALERT_AGE_SECONDS) and selected['decision']['vote']!='ABSTAIN':self.diagnostic['state']='alert_too_late'
                if not source or not view.get('price_feed_connected'):self.diagnostic={'state':'alert_waiting_source','source_state':view.get('state'),'engine':engine,'delivery_mode':delivery_mode}
            elif self.timeframe_confirmation and view.get('snapshot'):
                view=dict(view,snapshot=self.timeframe_confirmation(view['snapshot'],view,now))
            if delivery_mode=='shadow':
                if self.diagnostic.get('state')=='alert_directional':self.diagnostic['state']='alert_shadow_only'
                return
            if delivery_mode=='live' and not live_approved:
                self.diagnostic['state']='live_delivery_approval_required'
                return
            candidate=eligible(view,now,self.enabled_at,self.include_abstentions)
            if not candidate:
                selected=view.get('snapshot') or {}
                chart=view.get('chart') or {}
                if selected.get('decision',{}).get('vote') in ('UP','DOWN') and chart.get('context_started_at'):
                    try:
                        stamp=datetime.fromisoformat(selected['available_at'])
                        if not full_bar_observed_in_context(chart,stamp,chart['step_seconds']):
                            self.diagnostic['state']='alert_waiting_complete_bar'
                    except (ValueError,KeyError,TypeError):pass
                return
            binding=(view.get('snapshot') or {}).get('data',{}).get('workspace_binding') or {}
            radar_asset=(view.get('snapshot') or {}).get('asset') if binding.get('source_scope')=='radar' else None
            blocker=self.signal_window(now,radar_asset=radar_asset)
            if blocker:
                self.diagnostic=blocker
                return
            key,s=candidate;key=sha256((str(self.bot_id)+':'+str(self.chat_id)+':'+key).encode()).hexdigest()
            if key in self.sent:
                if self.policy_active:self.diagnostic['state']='alert_already_processed'
                return
            if not self._delivery_guard():return
            if not radar_asset and self.policy_active:
                radar_checked=self._decision_cache.get(cache_key[:-1]+('radar',)) or {}
                if radar_checked.get('timing_held'):
                    self.diagnostic={'state':'alert_abstained','asset':s['asset'],
                                     'available_at':s['available_at'],'decision':'ABSTAIN',
                                     'reasons':['radar_entry_wait_retest']}
                    return
            try:
                study=stability_trial(s,view,now)
                if study:s={**s,'entry_stability_study':study}
            except (KeyError,TypeError,ValueError,ArithmeticError):pass
            radar_review=None
            if radar_asset and self.radar_review:
                try:radar_review=self.radar_review(s,view,now)
                except (KeyError,ValueError,TypeError,ArithmeticError):pass
            trial=(radar_review or {}).get('entry_timing_study') or {}
            if trial.get('version')==TIMING_STUDY_VERSION and trial.get('decision')=='wait':
                self.diagnostic={'state':'alert_abstained','asset':s['asset'],
                                 'available_at':s['available_at'],'decision':'ABSTAIN',
                                 'reasons':['radar_entry_wait_retest']}
                cached=self._decision_cache.get(cache_key) if self.policy_active else None
                if cached is not None and not cached.get('timing_held'):
                    cached['timing_held']=True
                    self._record_policy_event('radar_entry_wait_retest',{**s,'radar_review':radar_review})
                    if self.radar_timing_held:self.radar_timing_held(s,trial)
                return
            policy=s.get('alert_policy') or {}
            if policy.get('version')=='1.2-balanced-fast' and policy.get('duration_seconds') in (60,300):
                s={**s,'entry_guard_version':LIVE_ENTRY_GUARD_VERSION}
            try:
                direct_trial=direct_quality_trial(s,now)
                if direct_trial:s={**s,'direct_quality_study':direct_trial}
            except (KeyError,TypeError,ValueError,ArithmeticError):pass
            managed=self.signal_control.active
            if managed:
                try:self.signal_control.reserve(key)
                except ValueError as exc:self.enabled=False;self.last=str(exc);return
            self.counters['attempted']+=1
            if self.policy_active:self._record_policy_event('attempt',s)
            # Persist BEFORE the attempt: an ambiguous timeout must never trigger a duplicate retry.
            self.sent=(self.sent+[key])[-1000:];self.root.mkdir(parents=True,exist_ok=True)
            try:
                temp=self.root/'attempted-bars.tmp';temp.write_text(json.dumps(self.sent),encoding='utf-8');temp.replace(self.root/'attempted-bars.json')
            except OSError:
                self.enabled=False;self.last='signal_storage_write_failed'
                if managed:
                    try:self.signal_control.finish(key,'rejected');self.signal_control.pause()
                    except ValueError:pass
                return
            try:
                receipt=self._send_snapshot(s,delivery_key=key,parent_context=parent_context)
            except TelegramError as exc:
                if managed:
                    uncertain=exc.code in ('telegram_delivery_unknown','telegram_invalid_response','telegram_redirect_rejected')
                    config=self.signal_control.value['config']
                    keep_running=(exc.code=='telegram_delivery_unknown'
                                  and config['max_signals']==0 and config['runtime_seconds']==0 and self.enabled)
                    try:self.signal_control.finish(key,'unknown' if uncertain else 'rejected',keep_running=keep_running)
                    except ValueError as error:self.enabled=False;self.last=str(error);return
                    if keep_running:self.backoff_until=max(self.backoff_until,self.clock()+30)
                    elif uncertain:self.enabled=False
                    if not self.enabled and self.signal_control.allow():
                        try:self.signal_control.pause()
                        except ValueError:self.last='signal_storage_write_failed'
                    self._delivery_guard()
                return
            except Exception:
                self.enabled=False;self.last='signal_delivery_unknown'
                if managed:
                    try:self.signal_control.finish(key,'unknown')
                    except ValueError:self.last='signal_storage_write_failed'
                return
            try:
                if managed:self.signal_control.finish(key,'accepted' if receipt else 'rejected',receipt['message_id'] if receipt else None)
                if receipt and self.last in ('telegram_api_accepted','telegram_api_accepted_text_fallback'):
                    self.counters['accepted']+=1
                    if self.policy_active:self.diagnostic['state']='alert_api_accepted';self._record_policy_event('accepted',s)
                    if self.outcomes and receipt:
                        self.outcomes.add(s,receipt['message_id'],self.profile_id,self.bot_id,receipt['text'],receipt['photo'],receipt['markup'],now,self.signal_control.value['session']['id'] if managed else None,
                                          channel_message_id=receipt.get('channel_message_id'),
                                          channel_chat_id=self.channel['chat_id'] if receipt.get('channel_message_id') and self.channel else None,
                                          recipient_chat_id=self.chat_id,radar_review=radar_review,
                                          channel_delivery=receipt.get('channel_delivery'),receipt_times=receipt,
                                          language=receipt.get('language',DEFAULT_LANGUAGE))
                        if not managed and self.outcomes.should_pause():self.enabled=False
                    if self.radar_delivered and (s.get('data',{}).get('workspace_binding') or {}).get('source_scope')=='radar':
                        self.radar_delivered(s,now,radar_review)
                elif self.policy_active:self.diagnostic['state']='alert_waiting_source' if self.last=='telegram_source_changed_or_stale' else 'alert_too_late'
                if managed:self._delivery_guard()
            except (ValueError,OSError):
                self.enabled=False;self.last='signal_storage_write_failed'
                if managed and not self.signal_control.error:
                    try:self.signal_control.pause()
                    except ValueError:pass

    def notify(self):self.wake_event.set()

    def _record_policy_event(self,event,snapshot):
        self.root.mkdir(parents=True,exist_ok=True);log=self.root/'alert-events.jsonl'
        if log.exists() and log.stat().st_size>2_000_000:
            try:log.replace(self.root/'alert-events.previous.jsonl')
            except PermissionError:pass
        row={'event':event,'checked_at':datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),'asset':snapshot['asset'],
             'available_at':snapshot['available_at'],'signal_id':snapshot['signal_id'],'policy':snapshot.get('alert_policy'),
             'decision':snapshot['decision'],'baseline_vote':snapshot.get('baseline_decision',{}).get('vote'),
               'source_kind':snapshot.get('data',{}).get('kind'),'source_sha256':snapshot.get('data',{}).get('sha256'),
               'planned_entry_at':snapshot.get('planned_entry_at'),'provenance':snapshot.get('provenance'),
               'intelligence':snapshot.get('intelligence'),'execution_enabled':False}
        if snapshot.get('radar_review'):row['radar_review']=snapshot['radar_review']
        if snapshot.get('entry_guard_version'):row['entry_guard_version']=snapshot['entry_guard_version']
        if snapshot.get('direct_quality_study'):row['direct_quality_study']=snapshot['direct_quality_study']
        with log.open('a',encoding='utf-8') as stream:stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')

    def _loop(self):
        while not self.stop_event.is_set():
            self.wake_event.wait(2);self.wake_event.clear()
            if self.stop_event.is_set():break
            try:self.poll_once()
            except Exception as exc:
                from traceback import extract_tb
                location=extract_tb(exc.__traceback__)[-1]
                with self.lock:
                    self.last='telegram_local_error';self.enabled=False
                    self.health_event('bot','failed')
                    self.diagnostic={'state':'telegram_local_error','error_type':type(exc).__name__,
                                     'module':Path(location.filename).name,'line':location.lineno}

    def close(self):
        self.enabled=False;self.stop_event.set();self.wake_event.set()
        with self.lock:
            if self.signal_control.active:
                try:self.signal_control.pause()
                except ValueError:pass
            self.api=None;self.code=None;self.chat_id=None;self.last='telegram_stopped'
        if self.thread:self.thread.join(timeout=10)
