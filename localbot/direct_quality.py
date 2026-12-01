"""Prospective DIRECT comparison for conflicting momentum."""
from datetime import datetime

from .radar_timeframes import OPPOSING_CONTEXT


DIRECT_QUALITY_VERSION='direct-momentum-context-1'


def direct_confirmation_priority(snapshot):
    """Compare already eligible alerts using closed-candle confirmation."""
    decision=snapshot['decision']
    vote=decision['vote']
    evidence=decision.get('evidence') or {}
    context=evidence.get('manual_candle_context') or {}
    setup_confirmed=(context.get('direction')==vote
                     and context.get('setup') in ('confirmed_retest','fresh_impulse'))
    aligned=sum((evidence.get(key) or {}).get('vote')==vote for key in ('candle','momentum'))
    return (setup_confirmed,aligned)


def direct_quality_trial(snapshot,now):
    policy=snapshot.get('alert_policy') or {}
    data=snapshot.get('data') or {}
    binding=data.get('workspace_binding') or {}
    decision=snapshot.get('decision') or {}
    vote=decision.get('vote')
    period=policy.get('duration_seconds')
    if (policy.get('version')!='1.2-balanced-fast' or policy.get('analysis_mode')!='indicators'
            or period not in (60,300) or policy.get('entry_policy')!='next_minute'
            or binding.get('account_mode')!='real' or binding.get('step_seconds')!=period
            or vote not in ('UP','DOWN') or data.get('kind')!='quotex-browser-observed'
            or (data.get('capture') or {}).get('synthetic') is not False):
        return None
    entry=datetime.fromisoformat(snapshot['planned_entry_at'])
    if entry.utcoffset() is None or not 0<(entry-now).total_seconds()<=period:
        return None
    evidence=decision.get('evidence') or {}
    momentum=(evidence.get('momentum') or {}).get('vote')
    frames=(evidence.get('timeframe_confirmation') or {}).get('frames') or {}
    measured={key:frames[key].get('relation') for key in (str(period*2),str(period*3))
              if (frames.get(key) or {}).get('state')=='observed'
              and frames[key].get('relation') in OPPOSING_CONTEXT|{'aligned','neutral'}}
    conflicts=[key for key,relation in measured.items() if relation in OPPOSING_CONTEXT]
    opposed=momentum in ('UP','DOWN') and momentum!=vote
    if opposed and conflicts:
        action='wait'
    elif momentum not in ('UP','DOWN','ABSTAIN') or len(measured)<2:
        action='insufficient'
    else:
        action='keep'
    return {'version':DIRECT_QUALITY_VERSION,'decision':action,'checked_at':now.isoformat(),
            'planned_entry':entry.isoformat(),'momentum':momentum,'intermediate_relations':measured}
