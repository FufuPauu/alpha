from collections import defaultdict

from .models import Observation
from finding_alphas.adapters.providers import TAGS


def near(left, right, tolerance=0.015):
    return abs(left-right) <= max(1, abs(left), abs(right)) * tolerance


def coherent_years(observations: list[Observation], reporting_currency: str):
    """Select complete filing cohorts, preserving contradictory observations."""
    grouped = defaultdict(lambda: defaultdict(list))
    for fact in observations:
        expected = "shares" if fact.metric == "diluted_shares" else reporting_currency
        if fact.currency == expected:
            group = fact.accession or fact.taxonomy
            grouped[fact.period_end][group].append(fact)
    official = {end:{fact.metric:fact.value for group,facts in cohorts.items() if group!="yahoo" for fact in facts}
                for end,cohorts in grouped.items() if any(group!="yahoo" for group in cohorts)}
    identity_fields = {"revenue","assets","net_income","cfo","common_equity"}
    for end, cohorts in list(grouped.items()):
        if end in official or "yahoo" not in cohorts:
            continue
        yahoo = {fact.metric:fact.value for fact in cohorts["yahoo"]}
        matches = [day for day, values in official.items() if abs((end-day).days)<=7 and
                   sum(near(yahoo[key],values[key]) for key in yahoo.keys()&values.keys()&identity_fields)>=2]
        if len(matches)==1 and "yahoo" not in grouped[matches[0]]:
            grouped[matches[0]]["yahoo"] = cohorts.pop("yahoo")
    years = []
    for end, cohorts in sorted(grouped.items(), reverse=True):
        values = []
        for facts in cohorts.values():
            selected = {}
            for fact in sorted(facts, key=lambda x: (TAGS.get(x.metric, (x.tag,)).index(x.tag)
                              if x.tag in TAGS.get(x.metric, ()) else 0)):
                selected.setdefault(fact.metric, fact)
            if not any(k in selected for k in ("revenue", "assets", "cfo", "common_equity")):
                continue
            earliest = min((f.published_on for f in selected.values() if f.published_on), default=None)
            values.append((selected, earliest))
        if not values:
            continue
        values.sort(key=lambda row: (row[1] is not None,
                                     sum(k in row[0] for k in ("revenue", "assets", "cfo", "ebit", "net_income")),
                                     len(row[0]), row[1]), reverse=True)
        primary, published = values[0]
        annual = {k: f.value for k, f in primary.items()}
        disagreements = []
        filled = {}
        for alternative, _ in values[1:]:
            comparable = set(primary) & set(alternative) & identity_fields
            material = [k for k in sorted(comparable) if not near(primary[k].value, alternative[k].value)]
            if material:
                disagreements.append(dict(source=next(iter(alternative.values())).source,
                                          accession=next(iter(alternative.values())).accession, metrics=material))
            elif len(comparable) >= 2:
                for k, value in alternative.items():
                    if k not in primary and k not in filled:
                        filled[k] = value
        annual.update({k: f.value for k, f in filled.items()})
        derivations = {}
        if "debt" not in annual and {"debt_current", "debt_noncurrent", "borrowings_short"} <= annual.keys():
            annual["debt"] = sum(annual[k] for k in ("debt_current", "debt_noncurrent", "borrowings_short"))
            derivations["debt"] = "debt_current + debt_noncurrent + borrowings_short"
        if "current_debt_total" not in annual and {"debt_current","borrowings_short"} <= annual.keys():
            annual["current_debt_total"] = annual["debt_current"] + annual["borrowings_short"]
            derivations["current_debt_total"] = "debt_current + borrowings_short"
        if "equity" not in annual and {"common_equity", "minorities"} <= annual.keys():
            annual["equity"] = annual["common_equity"] + annual["minorities"]
            derivations["equity"] = "common_equity + minorities"
        if ("equity" not in annual and {"assets","liabilities","common_equity"} <= annual.keys()
                and near(annual["assets"],annual["liabilities"]+annual["common_equity"],.001)):
            annual["equity"] = annual["common_equity"]
            derivations["equity"] = "common_equity reconcilia con activos y pasivos observados"
        if "liabilities" not in annual and {"assets", "equity"} <= annual.keys():
            annual["liabilities_derived"] = annual["assets"] - annual["equity"]
            derivations["liabilities_derived"] = "assets - equity; no valida de forma independiente el balance"
        if {"assets", "liabilities", "equity"} <= annual.keys():
            balance = "PASS" if near(annual["assets"], annual["liabilities"] + annual["equity"], .001) else "CONFLICT"
        else:
            balance = "MISSING"
        years.append(dict(period_end=end.isoformat(), published_on=published.isoformat() if published else None,
                          currency=reporting_currency, values=annual, balance=balance, disagreements=disagreements,
                          observations={k: f.document() for k, f in (primary | filled).items()},
                          derivations=derivations))
    return years
