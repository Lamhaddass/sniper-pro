"""Checks the audit math without treating proxy outcomes as broker fills."""
from tools.experiment_signal_plans import metrics, wilson_lower


def row(states, state, net):
    return {'stages': [{'state': value} for value in states], 'state': state, 'net_units': net}


def test_gale2_win_counts_as_win_but_can_have_negative_net():
    result = metrics([
        row(['WIN', 'SKIPPED', 'SKIPPED'], 'WIN', '0.80'),
        row(['LOSS', 'WIN', 'SKIPPED'], 'WIN', '0.60'),
        row(['LOSS', 'LOSS', 'WIN'], 'WIN', '-0.60'),
        row(['LOSS', 'LOSS', 'LOSS'], 'LOSS', '-6'),
    ])
    assert result['resolved'] == 4
    assert result['direct_or_gale1_rate'] == 0.5
    assert result['gale2_win'] == 1
    assert result['net_units_fixed_80pct'] == '-5.20'


def test_five_of_five_cannot_establish_a_ninety_percent_lower_bound():
    assert wilson_lower(5, 5) < 0.9
    assert wilson_lower(35, 35) >= 0.9
