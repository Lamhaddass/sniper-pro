from localbot.decision_pipeline import PIPELINE_VERSION, agent_consensus


def source(pa='ABSTAIN', technical='ABSTAIN', risk='ALLOW', regime='ABSTAIN', final='ABSTAIN'):
    return {'decision': {'vote': final}, 'agents': [
        {'agent': 'price_action', 'vote': pa},
        {'agent': 'technical', 'vote': technical},
        {'agent': 'market_regime', 'vote': regime},
        {'agent': 'risk_gate', 'vote': risk},
    ]}


def test_one_supporter_and_no_opponent_is_enough_for_strategy_gate():
    reason, evidence = agent_consensus(source(pa='UP'), 'UP')
    assert reason is None
    assert evidence['supporters'] == ['price_action']
    assert evidence['pipeline_version'] == PIPELINE_VERSION


def test_abstention_is_missing_evidence_while_opposition_is_veto():
    assert agent_consensus(source(), 'UP')[0] == 'ai_auto_agents_no_support'
    reason, evidence = agent_consensus(source(pa='UP', technical='DOWN'), 'UP')
    assert reason == 'ai_auto_agents_conflict'
    assert evidence['opponents'] == ['technical']


def test_risk_gate_remains_mandatory_and_range_regime_abstain_is_not_directional_conflict():
    assert agent_consensus(source(pa='DOWN', risk='BLOCK'), 'DOWN')[0] == 'ai_auto_risk_veto'
    reason, evidence = agent_consensus(source(technical='DOWN', regime='ABSTAIN'), 'DOWN')
    assert reason is None
    assert evidence['agent_votes']['market_regime'] == 'ABSTAIN'
