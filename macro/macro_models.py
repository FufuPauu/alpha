"""Transparent policy scenarios with explicit units."""


def taylor_rate(neutral_real, inflation, target_inflation, output_gap):
    """Nominal Taylor rule: r* + inflation + .5 inflation gap + .5 output gap."""
    return neutral_real+inflation+.5*(inflation-target_inflation)+.5*output_gap


def classify_regime(gdp_growth, pmi, yield_spread):
    if gdp_growth < 0 and pmi < 50:
        return "Recession"
    if pmi < 50 or yield_spread < 0:
        return "Slowdown"
    if gdp_growth < .02 and pmi >= 50:
        return "Recovery"
    return "Expansion"
