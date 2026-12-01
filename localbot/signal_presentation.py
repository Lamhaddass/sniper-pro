"""Deterministic black/gold signal cards, truthful reference times and affiliate CTA."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import io,json,math,random,re
from .gale_plan import plan
from .telegram_language import DEFAULT_LANGUAGE, telegram_words

ASSETS=Path(__file__).parent/'assets'
DEFAULTS={'photos_enabled':True,'timezone':'Africa/Casablanca','broker_url':''}


def validate_presentation(value):
    if not isinstance(value,dict) or set(value)!=set(DEFAULTS):raise ValueError('telegram_invalid_presentation')
    if type(value['photos_enabled']) is not bool or value['timezone'] not in ('UTC','Africa/Casablanca'):raise ValueError('telegram_invalid_presentation')
    link=value['broker_url']
    if not isinstance(link,str) or len(link)>1500 or any(ord(c)<33 for c in link):
        if link!='':raise ValueError('telegram_invalid_broker_url')
    if link:
        try:
            url=urlsplit(link);host=(url.hostname or '').lower()
            allowed=any(host==base or host.endswith('.'+base) for base in ('quotex.com','qxbroker.com')) or host in ('broker-qx.pro','www.broker-qx.pro')
            if url.scheme!='https' or not allowed or url.username or url.password or url.port not in (None,443) or url.fragment:raise ValueError
        except ValueError:raise ValueError('telegram_invalid_broker_url') from None
    return dict(value)


def display_zone(name):
    if name=='UTC':return timezone.utc
    if name!='Africa/Casablanca':raise ValueError('telegram_invalid_presentation')
    with (ASSETS/'timezones/Africa_Casablanca.tzif').open('rb') as stream:return ZoneInfo.from_file(stream,key=name)


def timeframe(seconds):
    if type(seconds) is not int or not 1<=seconds<=86400*60:raise ValueError('invalid_signal_duration')
    if seconds%3600==0:return str(seconds//3600)+'H'
    if seconds%60==0:return str(seconds//60)+'M'
    return str(seconds)+'S'


def card_model(snapshot,presentation,now=None,test=False):
    presentation=validate_presentation(presentation);now=now or datetime.now(timezone.utc)
    cfg=snapshot['assumptions'];period=cfg['step_seconds'];bars=cfg.get('expiry_bars',1)
    if type(period) is not int or type(bars) is not int or not 1<=bars<=60:raise ValueError('invalid_signal_duration')
    duration=snapshot.get('alert_policy',{}).get('duration_seconds',period*bars);tf=timeframe(duration);vote=snapshot['decision']['vote']
    if vote not in ('UP','DOWN','ABSTAIN'):raise ValueError('invalid_signal_vote')
    asset=snapshot['asset']
    if not isinstance(asset,str) or not re.fullmatch(r'[A-Z0-9/ .()_-]{1,50}',asset):raise ValueError('invalid_card_asset')
    stamp=datetime.fromisoformat(snapshot['available_at'])
    if stamp.utcoffset()!=timedelta(0) or now.tzinfo is None:raise ValueError('invalid_signal_time')
    entry_stamp=datetime.fromisoformat(snapshot.get('planned_entry_at',snapshot['available_at']))
    if entry_stamp.utcoffset()!=timedelta(0) or entry_stamp.second or entry_stamp.microsecond:raise ValueError('invalid_signal_time')
    delay=duration if snapshot.get('session_program') else 60
    if entry_stamp!=stamp+(timedelta(seconds=delay) if snapshot.get('alert_policy',{}).get('entry_policy')=='next_minute' else timedelta(0)):raise ValueError('invalid_signal_time')
    zone=display_zone(presentation['timezone']);entry=entry_stamp.astimezone(zone);end=(entry_stamp+timedelta(seconds=duration)).astimezone(zone)
    stages=plan(entry_stamp,duration,vote)
    offset=entry.strftime('%z');offset='UTC'+offset[:3]+':'+offset[3:]
    technical=next((a.get('evidence',{}) for a in snapshot.get('agents',[]) if a.get('agent')=='technical'),{})
    def num(name,digits=4):
        value=technical.get(name)
        return round(float(value),digits) if type(value) in (int,float) and math.isfinite(value) else None
    fast,slow=num('ema_fast'),num('ema_slow');macd=num('macd_histogram',6)
    account_mode=(snapshot.get('data',{}).get('workspace_binding') or {}).get('account_mode')
    return {'version':5,'test':bool(test),'asset':asset,'timeframe':tf,'chart_timeframe':timeframe(period),'duration_seconds':duration,
            'source_account_mode':account_mode if not test and account_mode in ('demo','real') else None,
            'vote':vote,'side':{'UP':'BUY','DOWN':'SELL','ABSTAIN':'WAIT'}[vote],
            'entry_reference':entry.strftime('%H:%M') if vote!='ABSTAIN' else '--:--',
            'expiry_reference':end.strftime('%H:%M') if vote!='ABSTAIN' else '--:--',
            'date':entry.strftime('%Y-%m-%d'),'expiry_date':end.strftime('%Y-%m-%d'),'timezone':presentation['timezone'],'offset':offset,
            'reference_age_seconds':max(0,int((now-stamp).total_seconds())),
            'entry_reference_at_utc':entry_stamp.isoformat(),'expiry_reference_at_utc':(entry_stamp+timedelta(seconds=duration)).isoformat(),
            'gale_stages':stages,'stage_end_times':[datetime.fromisoformat(s['expiry_at']).astimezone(zone).strftime('%H:%M') for s in stages],
            'stage_end_dates':[datetime.fromisoformat(s['expiry_at']).astimezone(zone).strftime('%Y-%m-%d') for s in stages],
            'indicators':{'ema':'N/A' if fast is None or slow is None else 'UP' if fast>slow else 'DOWN' if fast<slow else 'FLAT',
                          'rsi':num('rsi',1),'macd':'N/A' if macd is None else 'UP' if macd>0 else 'DOWN' if macd<0 else 'FLAT','atr':num('atr',6)},
            'signal_id':str(snapshot.get('signal_id',''))[:16]}


def caption(model,presentation,*,channel=None,language=DEFAULT_LANGUAGE):
    words=telegram_words(language)
    side={'UP':'BUY 🟩','DOWN':'SELL 🟥','ABSTAIN':'WAIT ⏸️'}[model['vote']]
    test_header='🧪 '+words['test']+(' · '+channel if channel else '')
    prefix=f"{test_header} — {words['preview']}\n" if model['test'] else ''
    minutes=model['duration_seconds']//60
    validity=words['expires_one'] if minutes==1 else words['expires_many'].format(minutes=minutes)
    lines=[prefix+'🤖 SNIPER PRO · '+words['signal_title'],f'⚠️ {validity}',
           f"💰 {model['asset']} ➖ {words['entry']} {model['entry_reference']} {side}",'']
    if model['vote']=='ABSTAIN':lines.append('⏸️ '+words['wait_signal'])
    else:
        ends=[time+(' · '+date if date!=model['date'] else '') for time,date in zip(model['stage_end_times'],model['stage_end_dates'])]
        lines.append(f"🕘 {words['expiry']} {ends[0]}")
        for stage,end in zip(model['gale_stages'][1:],ends[1:]):
            lines.append('♻️ '+words['gale'].format(stage=stage['stage'],multiplier=stage['multiplier'],expiry=words['expiry'],at=end))
    text='\n'.join(lines)
    if len(text)>1024:raise ValueError('telegram_caption_too_long')
    return text


def broker_markup(presentation,*,language=DEFAULT_LANGUAGE):
    p=validate_presentation(presentation)
    return {'inline_keyboard':[[{'text':telegram_words(language)['affiliate'],'url':p['broker_url']}]]} if p['broker_url'] else None


def message_parts(model,presentation,cache,*,channel=None,details=(),language=DEFAULT_LANGUAGE):
    text='\n'.join((caption(model,presentation,channel=channel,language=language),*details))
    if len(text.encode('utf-16-le'))//2>1024:raise ValueError('telegram_caption_too_long')
    markup=broker_markup(presentation, language=language)
    try:
        photo=cache.get(model) if presentation['photos_enabled'] else None
    except ValueError as exc:
        if str(exc) not in ('telegram_pillow_missing','telegram_pillow_upgrade_required'):raise
        return text,None,markup,True
    return text,photo,markup,False


def pillow_image_status():
    from importlib.metadata import PackageNotFoundError,version
    try:
        return 'available' if version('Pillow')=='13.0.0' else 'telegram_pillow_upgrade_required'
    except PackageNotFoundError:
        return 'telegram_pillow_missing'


def render_card(model):
    """New code-rendered graphic, not a screenshot or an edited market chart."""
    status=pillow_image_status()
    if status!='available':raise ValueError(status)
    try:from PIL import Image,ImageDraw,ImageFont,ImageFilter,ImageOps
    except ImportError:raise ValueError('telegram_pillow_missing') from None
    width,height=1200,675;rng=random.Random(703)
    gradient=Image.linear_gradient('L').resize((width,height))
    image=ImageOps.colorize(gradient,(8,12,14),(23,25,21)).convert('RGB')
    glow=Image.new('RGB',(width,height));g=ImageDraw.Draw(glow)
    for x,y,r in [(100,170,140),(1090,430,180),(550,340,170)]:g.ellipse((x-r,y-r,x+r,y+r),fill=(65,51,14))
    image=Image.blend(image,glow.filter(ImageFilter.GaussianBlur(80)),.28);d=ImageDraw.Draw(image)
    # Fixed decorative candles and particles are artwork, never presented as price data.
    for n in range(44):
        x=40+n*26;y=int(450-n*5+math.sin(n/3)*42);h=rng.randint(17,60)
        color=(62,56,30);d.line((x,y-h,x,y+h),fill=color,width=2);d.rectangle((x-5,y-h//2,x+5,y+h//2),fill=(43,42,26))
    for _ in range(390):
        x=rng.randrange(width);y=rng.randrange(height);r=rng.choice([1,1,1,2]);d.ellipse((x-r,y-r,x+r,y+r),fill=rng.choice([(56,50,27),(83,68,27),(35,37,26)]))
    gold=(214,184,80);muted=(161,149,100);light=(247,230,162)
    border=[(58,20),(455,20),(476,38),(724,38),(745,20),(1142,20),(1178,56),(1178,619),(1142,655),(745,655),(724,637),(476,637),(455,655),(58,655),(22,619),(22,56),(58,20)]
    d.line(border,fill=(68,61,30),width=13,joint='curve');d.line(border,fill=gold,width=3,joint='curve')
    for x in (40,1160):d.line((x,79,x,132),fill=light,width=4);d.line((x,542,x,596),fill=light,width=4)
    def font(size,bold=False):
        name='Rajdhani-Bold.ttf' if bold else 'Rajdhani-SemiBold.ttf';path=ASSETS/'card-fonts'/name
        try:return ImageFont.truetype(str(path),size)
        except OSError:
            try:return ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',size)
            except OSError:return ImageFont.load_default(size=size)
    def centered(text,y,size,color=light,bold=False):
        f=font(size,bold)
        while d.textbbox((0,0),text,font=f)[2]>1050 and size>16:size-=2;f=font(size,bold)
        d.text((width/2,y),text,font=f,fill=color,anchor='mm',stroke_width=0)
    centered('S N I P E R   P R O',79,34,gold,True)
    d.rounded_rectangle((1014,52,1144,88),radius=6,fill=(50,42,20),outline=gold,width=1)
    badge='TEST' if model['test'] else (model['source_account_mode'] or 'analysis').upper()
    d.text((1079,70),badge,font=font(22,True),fill=gold,anchor='mm')
    centered(model['asset'],157,54,light,True)
    mask=Image.new('L',(width,height));md=ImageDraw.Draw(mask);md.text((width/2,304),model['timeframe'],font=font(245,True),fill=255,anchor='mm',stroke_width=1)
    image=Image.composite(Image.new('RGB',(width,height),(92,73,23)),image,mask.filter(ImageFilter.GaussianBlur(14)).point(lambda v:int(v*.3)))
    plate=ImageOps.colorize(Image.linear_gradient('L').resize((width,height)),(255,244,182),(143,105,25)).convert('RGB');image.paste(plate,(0,0),mask);d=ImageDraw.Draw(image)
    color={'UP':(68,211,143),'DOWN':(244,101,97),'ABSTAIN':gold}[model['vote']]
    d.rounded_rectangle((429,424,771,489),radius=9,fill=(16,23,23),outline=color,width=2)
    d.text((603,457),model['side'],font=font(48,True),fill=color,anchor='mm')
    if model['vote']!='ABSTAIN':
        points=[(471,453),(485,434),(499,453)] if model['vote']=='UP' else [(471,449),(485,469),(499,449)]
        d.polygon(points,fill=color)
    if model['vote']!='ABSTAIN':centered('1 GALE',554,70,gold,True)
    output=io.BytesIO();image.save(output,format='PNG',optimize=False);return output.getvalue()


class CardCache:
    def __init__(self,root):self.root=Path(root)
    def get(self,model):
        visual={k:model[k] for k in ('version','test','asset','timeframe','vote','side','source_account_mode')}
        key=sha256(json.dumps(visual,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest();self.root.mkdir(parents=True,exist_ok=True);target=self.root/(key+'.png')
        if target.is_file():return target.read_bytes()
        data=render_card(model);target.write_bytes(data)
        cached=sorted((p for p in self.root.glob('*.png') if re.fullmatch(r'[a-f0-9]{64}\.png',p.name)),key=lambda p:p.stat().st_mtime,reverse=True)
        for old in cached[32:]:old.unlink()
        return data
