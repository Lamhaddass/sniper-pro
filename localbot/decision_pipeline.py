"""Single final gate for AI AUTO, local agents, UI and Telegram."""
from typing import Any, Dict, Optional, Tuple

PIPELINE_VERSION = 'unified-decision-1'
DIRECTIONAL_AGENTS = ('price_action', 'technical')


def agent_consensus(source: Dict[str, Any], proposed_vote: str, strategy: Optional[str] = None) -> Tuple[Optional[str], Dict[str, Any]]:
    """Require risk approval, no opposing agent and one independent supporter.

    ABSTAIN is missing evidence, not an opposing direction. Market regime is
    retained as evidence because AI AUTO owns regime-specific strategy choice.
    """
    agents = {row.get('agent'): row for row in source.get('agents', []) if isinstance(row, dict)}
    votes = {name: (agents.get(name) or {}).get('vote', 'ABSTAIN')
             for name in (*DIRECTIONAL_AGENTS, 'market_regime', 'risk_gate')}
    supporters = [name for name in DIRECTIONAL_AGENTS if votes[name] == proposed_vote]
    opponents = [name for name in DIRECTIONAL_AGENTS
                 if votes[name] in ('UP', 'DOWN') and votes[name] != proposed_vote]

    if strategy == 'RANGE_MEAN_REVERSION':
        if votes.get('market_regime') == 'ALLOW':
            supporters.append('market_regime')
        opponents = [name for name in ('price_action',) if votes[name] in ('UP', 'DOWN') and votes[name] != proposed_vote]
    elif strategy == 'PULLBACK_CONFIRMATION':
        if 'technical' in supporters:
            opponents = [name for name in opponents if name != 'price_action']

    evidence = {
        'pipeline_version': PIPELINE_VERSION,
        'proposed_vote': proposed_vote,
        'strategy': strategy,
        'agent_votes': votes,
        'supporters': supporters,
        'opponents': opponents,
        'baseline_decision': (source.get('decision') or {}).get('vote', 'ABSTAIN'),
    }
    if proposed_vote not in ('UP', 'DOWN'):
        return 'ai_auto_no_direction', evidence
    if votes['risk_gate'] != 'ALLOW':
        return 'ai_auto_risk_veto', evidence
    if opponents:
        return 'ai_auto_agents_conflict', evidence
    if not supporters:
        return 'ai_auto_agents_no_support', evidence
    return None, evidence
