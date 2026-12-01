from datetime import datetime, timezone
from string import Formatter

import pytest

from localbot.session_program import SessionProgram, render_summary
from localbot.signal_presentation import DEFAULTS, caption, card_model
from localbot.telegram_language import telegram_words
from localbot.ui_preferences import LANGUAGES

START = datetime(2026, 11, 30, 6, tzinfo=timezone.utc)


@pytest.mark.parametrize('language', LANGUAGES)
def test_telegram_catalog_languages_have_complete_compatible_templates(language):
    base = telegram_words()
    localized = telegram_words(language)
    assert localized.keys() == base.keys()
    assert localized['outcome'].keys() == base['outcome'].keys()
    formatter = Formatter()
    for key,value in base.items():
        if isinstance(value,str):
            assert {field for _,field,_,_ in formatter.parse(value) if field} == {
                field for _,field,_,_ in formatter.parse(localized[key]) if field}
    snapshot = {'asset':'EUR/USD (OTC)','assumptions':{'step_seconds':60},
                'available_at':START.isoformat(),'decision':{'vote':'UP'}}
    model = card_model(snapshot,DEFAULTS,START)
    text = caption(model,DEFAULTS,language=language)
    assert localized['expires_one'] in text and localized['expiry'] in text
    assert localized['entry'] in text and len(text.encode('utf-16-le'))//2 < 1024


def test_session_and_summary_take_the_current_language(tmp_path):
    program = SessionProgram(tmp_path)
    program.settings(True,START.replace(hour=5))
    received=[]
    poll_at=START.replace(hour=5,minute=55)
    program.poll(poll_at,'reader',[],{'bot':1,'channel':2},
                 lambda chat,text:(received.append((chat,text)) or 'api_accepted'),language='fr')
    opened=[(c,t) for c,t in received if 'Session du matin' in t]
    assert len(opened)==2
    assert {chat for chat,_ in opened}=={1,2}
    assert all('heure du Maroc' in text for _,text in opened)

    finished={'entry_at':START.isoformat(),'vote':'UP','asset':'EUR/USD',
              'state':'WIN','stages':[{'state':'WIN'},{'state':'SKIPPED'}]}
    summary=render_summary('Resumen',START,START.replace(hour=7),[finished],language='es')
    assert 'GANANCIA DIRECTA' in summary
    assert 'Tasa de acierto 100%' in summary
