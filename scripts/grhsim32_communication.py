"""Choose a feasible initial partition using only static graph quantities."""
from fractions import Fraction

METRICS = ('total_words', 'max_part_sent_words', 'max_part_recv_words', 'piece_km1')
PRODUCTION_POLICIES = ('balanced', 'communication')
POLICIES = PRODUCTION_POLICIES + ('peak', 'total', 'km1')


def select_static_seed(rows, policy):
    eligible = [row for row in rows if row['capacity_feasible']]
    if not eligible:
        raise ValueError('no seed satisfies all six compute capacities')
    if policy not in POLICIES:
        raise ValueError(f'unknown communication seed policy {policy!r}')
    if policy == 'km1':
        return min(eligible, key=lambda row: (row['km1'], row['seed']))
    keys = {'balanced': METRICS, 'communication': METRICS[:3],
            'peak': METRICS[1:3], 'total': METRICS[:1]}[policy]
    minima = {key: min(row[key] for row in eligible) for key in keys}

    def rank(row):
        # A zero minimum is possible on a graph with no cut edges. Adding one
        # for that metric preserves the zero row's strict preference.
        ratios = [Fraction(row[k] + (minima[k] == 0), minima[k] or 1) for k in keys]
        return max(ratios), sum(ratios), row['km1'], row['seed']
    return min(eligible, key=rank)
