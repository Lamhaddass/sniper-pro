"""Morocco session windows and durable, separate Telegram summaries."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from .signal_presentation import display_zone
from .gale_plan import MULTIPLIERS
from .telegram_language import DEFAULT_LANGUAGE, telegram_words

ZONE = display_zone('Africa/Casablanca')
SESSIONS = (
    (6, 'session_morning', '🌤️'),
    (14, 'session_afternoon', '☀️'),
    (22, 'session_night', '🌙'),
)


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime
    seconds: int
    title_key: str
    icon: str

    @property
    def title(self):
        return telegram_words()[self.title_key]

    @property
    def key(self):
        return f'{self.start.isoformat()}|{self.seconds}'

    def fits(self, entry):
        # Keep enough time for both stages and a small settlement margin.
        return self.start <= entry and entry.timestamp()+len(MULTIPLIERS)*self.seconds+10 <= self.end.timestamp()


def session_windows(now):
    day = now.astimezone(ZONE).date()
    for shift in (-1, 0, 1):
        d = day + timedelta(days=shift)
        for hour, title_key, icon in SESSIONS:
            start = datetime.combine(d, time(hour), ZONE)
            end = start + timedelta(hours=7)
            yield Window(start,end,60,title_key,icon)
            yield Window(end,start+timedelta(hours=8),300,'session_experiment', '🧪')


def current_window(now):
    return next(w for w in session_windows(now) if w.start <= now < w.end)


def half_days(now):
    day = now.astimezone(ZONE).date()
    for shift in (-1, 0):
        for hour in (0, 12):
            start = datetime.combine(day+timedelta(days=shift),time(hour),ZONE)
            yield start,start+timedelta(hours=12)


def cancelled(row):
    notice = (row.get('entry_cancellation') or {}).get('destinations') or {}
    return any(value.get('state') in ('api_accepted','accepted_after_entry') for value in notice.values())


def result_label(row):
    if cancelled(row):
        return None
    states = [stage['state'] for stage in row.get('stages', [])]
    if row['state']=='WIN' and 'WIN' in states:
        return 'DIRECT WIN' if states[0]=='WIN' else 'GALE WIN'
    if row['state']=='LOSS' and len(states) in (2,3) and all(stage=='LOSS' for stage in states):
        return 'LOSS'
    return None


def footer(rows, *, language=DEFAULT_LANGUAGE):
    words = telegram_words(language)
    outcomes = words['outcome']
    labels = [result_label(row) for row in rows]
    direct = labels.count('DIRECT WIN')
    gale = labels.count('GALE WIN')
    wins = direct + gale
    losses = labels.count('LOSS')
    total = wins+losses
    if not total:
        return words['no_results']
    icon, description = ('📈','summary_positive') if wins>losses else ('📉','summary_negative') if wins<losses else ('➖','summary_even')
    rate = words['summary_rate'].format(wins=wins,total=total,rate=f'{100*wins/total:.0f}')
    return (f"✅ {wins} {outcomes['WIN']}\n　↳ 🎯 {direct} {outcomes['DIRECT WIN']}\n"
            f"　↳ ♻️ {gale} {outcomes['GALE WIN']}\n\n❌ {losses} {outcomes['LOSS']}\n\n"
            f'{icon} {words[description]}\n{rate}')


def time_range(start, end, *, language=DEFAULT_LANGUAGE):
    return start.astimezone(ZONE).strftime('%H:%M')+'–'+end.astimezone(ZONE).strftime('%H:%M')+' · '+telegram_words(language)['morocco_time']


def render_summary(title, start, end, rows, *, detail=True, sequence_start=None, language=DEFAULT_LANGUAGE):
    outcomes = telegram_words(language)['outcome']
    decided = [(row,label) for row in rows if (label:=result_label(row))]
    lines = [f'{title}\n🕐 {time_range(start,end,language=language)}']
    if detail:
        entries=decided if sequence_start is None else [(row,result_label(row)) for row in rows]
        for index,(row,label) in enumerate(entries):
            at = datetime.fromisoformat(row['entry_at']).astimezone(ZONE).strftime('%H:%M')
            if label is None:
                label='CANCELLED' if cancelled(row) else 'DRAW' if row['state']=='DRAW' else 'UNKNOWN'
            icon={'LOSS':'❌','DRAW':'➖','UNKNOWN':'❔','CANCELLED':'⚠️'}.get(label,'✅')
            side = 'BUY' if row['vote']=='UP' else 'SELL'
            number=f'{sequence_start+index}. ' if sequence_start is not None else ''
            lines.append(f'{number}{icon} {at} · {row["asset"]} · {side} — {outcomes[label]}')
        if entries:
            lines.append('━━━━━━━━━━━━')
    if not detail:
        for period in (60,300):
            cohort = [label for row,label in decided if row['duration_seconds']==period]
            lines.append(f"{period//60}M · 🎯 {cohort.count('DIRECT WIN')} {outcomes['DIRECT WIN']}"
                         f" · ♻️ {cohort.count('GALE WIN')} {outcomes['GALE WIN']} · ❌ {cohort.count('LOSS')} {outcomes['LOSS']}")
    lines.append(footer(rows,language=language))
    return '\n'.join(lines)


def report_parts(text):
    def size(value):
        return len(value.encode('utf-16-le'))//2
    if size(text)<=4000:
        return [text]
    parts, section = [], []
    title=text.splitlines()[0]
    for line in text.splitlines():
        if section and size('\n'.join(section+[line]))>3800:
            parts.append('\n'.join(section))
            section=[title]
        section.append(line)
    if section:
        parts.append('\n'.join(section))
    return [f'{part}\n{number} / {len(parts)}' for number,part in enumerate(parts,1)]


class SessionProgram:
    def __init__(self, root):
        self.path = root/'session-program.json'
        self.db = root/'session-program.sqlite3'
        self.started = None
        self.last_poll = 0
        try:
            started = datetime.fromisoformat(json.loads(self.path.read_text(encoding='utf-8'))['started'])
            if started.utcoffset() is not None:
                self.started = started
        except (OSError,ValueError,TypeError,KeyError):
            pass

    def settings(self, enabled, now):
        if type(enabled) is not bool:
            raise ValueError('session_program_invalid')
        started=(self.started or now) if enabled else None
        if started==self.started:
            return self.status(now)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix('.tmp')
        temp.write_text(json.dumps({'started':started.isoformat() if started else None}),encoding='utf-8')
        temp.replace(self.path)
        self.started=started
        return self.status(now)

    def status(self, now):
        if self.started is None:
            return {'enabled':False}
        w = current_window(now)
        return {'enabled':True,'mode_seconds':w.seconds,'title':w.title,
                'starts_at':w.start.isoformat(),'ends_at':w.end.isoformat()}

    def _connect(self):
        db=sqlite3.connect(self.db)
        db.execute('CREATE TABLE IF NOT EXISTS reports (job TEXT, destination TEXT, receipt TEXT, PRIMARY KEY(job,destination))')
        columns={row[1] for row in db.execute('PRAGMA table_info(reports)')}
        if 'message_id' not in columns:
            db.execute('ALTER TABLE reports ADD COLUMN message_id INTEGER')
        if 'body_sha256' not in columns:
            db.execute('ALTER TABLE reports ADD COLUMN body_sha256 TEXT')
        db.execute('CREATE TABLE IF NOT EXISTS batch (scope TEXT, cycle TEXT, PRIMARY KEY(scope,cycle))')
        db.execute('''CREATE TABLE IF NOT EXISTS batch_cursor
            (scope TEXT PRIMARY KEY, accepted_at TEXT NOT NULL, cycle TEXT NOT NULL, position INTEGER NOT NULL)''')
        return db

    def poll(self, now, scope, candidates, destinations, send, *, language=DEFAULT_LANGUAGE):
        if self.started is None or not destinations or now.timestamp()-self.last_poll < 10:
            return
        self.last_poll=now.timestamp()
        words=telegram_words(language)
        scope=f'{scope}|{self.started.isoformat()}'
        rows=sorted(candidates,key=lambda row:datetime.fromisoformat(row['entry_at']))

        def group(start,end,period=None):
            return [row for row in rows if start<=datetime.fromisoformat(row['entry_at'])<end
                    and (period is None or row['duration_seconds']==period)]

        def done(window_rows, end):
            return now.timestamp()>=end.timestamp()+17*60 or not any(row['state']=='PENDING' for row in window_rows)

        with closing(self._connect()) as db:
            def publish(key,text,batch=(),cursor=None):
                job=scope+'|'+key
                waiting=[]
                parts=report_parts(text)
                with db:
                    for name, destination in destinations.items():
                        first=db.execute('INSERT OR IGNORE INTO reports(job,destination,receipt,body_sha256) VALUES (?,?,?,?)',
                                         (job,name,'uncertain',sha256(parts[0].encode()).hexdigest()))
                        if not first.rowcount:
                            continue
                        waiting.append((job,name,destination,parts[0]))
                        for index,part in enumerate(parts[1:],2):
                            part_job=f'{job}|part|{index}'
                            db.execute('INSERT INTO reports(job,destination,receipt,body_sha256) VALUES (?,?,?,?)',
                                       (part_job,name,'uncertain',sha256(part.encode()).hexdigest()))
                            waiting.append((part_job,name,destination,part))
                    for cycle in batch:
                        db.execute('INSERT OR IGNORE INTO batch VALUES (?,?)',(scope,cycle))
                    if cursor is not None:
                        db.execute('''INSERT INTO batch_cursor VALUES (?,?,?,?)
                            ON CONFLICT(scope) DO UPDATE SET accepted_at=excluded.accepted_at,
                            cycle=excluded.cycle, position=excluded.position
                            WHERE excluded.position>batch_cursor.position''',(scope,*cursor))
                for part_job,name,destination,part in waiting:
                    receipt=send(destination,part)
                    state,message_id=receipt if isinstance(receipt,tuple) else (receipt,None)
                    with db:
                        db.execute('UPDATE reports SET receipt=?, message_id=? WHERE job=? AND destination=?',
                                   (state,message_id,part_job,name))

            for w in session_windows(now):
                title=words[w.title_key]
                if w.seconds==60 and self.started<=now<w.start and 0<(w.start-now).total_seconds()<=300:
                    hours=time_range(w.start,w.end,language=language)
                    publish('open|'+w.key, f"{w.icon} SNIPER PRO · {title}\n{words['session_start']}\n🕐 {hours}")
                if self.started<w.end<=now:
                    sample=group(w.start,w.end,w.seconds)
                    if done(sample,w.end):
                        closing_title=words['session_close'].format(session=title)
                        publish('close|'+w.key,render_summary(f'🏁 SNIPER PRO · {closing_title}',w.start,w.end,sample,language=language))
            for start,end in half_days(now):
                if self.started<end<=now:
                    sample=group(start,end)
                    if done(sample,end):
                        publish('12h|'+start.isoformat(),render_summary('📊 SNIPER PRO · '+words['summary_half_day'],start,end,sample,detail=False,language=language))
            def order(row):
                return datetime.fromisoformat(row['accepted_at']),row['id']

            series=sorted((row for row in rows if row.get('session_program')
                           and datetime.fromisoformat(row['accepted_at'])>=self.started),key=order)
            cursor=db.execute('SELECT accepted_at,cycle,position FROM batch_cursor WHERE scope=?',(scope,)).fetchone()
            if cursor is None:
                reported={cycle for cycle, in db.execute('SELECT cycle FROM batch WHERE scope=?',(scope,))}
                for position,row in reversed(list(enumerate(series,1))):
                    if row['id'] in reported:
                        cursor=(row['accepted_at'],row['id'],max(position,len(reported)))
                        break
                if cursor:
                    with db:
                        db.execute('INSERT OR IGNORE INTO batch_cursor VALUES (?,?,?,?)',(scope,*cursor))
            if cursor:
                after=(datetime.fromisoformat(cursor[0]),cursor[1])
                previous_position=cursor[2]
                series=[row for row in series if order(row)>after]
            else:
                previous_position=0
            batch=series[:20]
            if len(batch)==20 and all(row['state'] in ('WIN','LOSS','DRAW','UNKNOWN')
                                      or cancelled(row) for row in batch):
                entries=[datetime.fromisoformat(row['entry_at']) for row in batch]
                first_number=previous_position+1
                last_number=previous_position+len(batch)
                title=f"📊 SNIPER PRO · {words['summary_batch']} · {first_number}–{last_number}"
                last=batch[-1]
                publish('batch|'+last['id'],render_summary(title,min(entries),max(entries),batch,sequence_start=first_number,language=language),
                        [row['id'] for row in batch],(last['accepted_at'],last['id'],last_number))
