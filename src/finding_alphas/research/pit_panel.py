"""Build causal model inputs from observed feature releases and historic membership."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, timezone

import numpy as np

from finding_alphas.market_data.models import symbol_key
from .alphas import FEATURE_NAMES, digest


FUNDAMENTALS = {"earnings_yield", "roic", "roiic", "cash_conversion", "cash_margin", "operating_margin",
                "net_debt_to_ebitda", "interest_coverage"}


def timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Se requiere fecha y hora con zona horaria.")
    return stamp.astimezone(timezone.utc)


def triple_barrier(bars, index, *, horizon=21, atr_window=14, take=2., stop=2.):
    """Use ATR known at entry. Daily bars with an ambiguous first hit stay flagged."""
    if min(horizon, atr_window) < 1 or not np.isfinite([take, stop]).all() or min(take, stop) <= 0:
        raise ValueError("Parámetros de triple barrera inválidos.")
    if index < atr_window or index >= len(bars):
        return None
    history = bars[index-atr_window:index+1]
    close = history[-1]["close"]
    atr = np.mean([max(b["high"]-b["low"], abs(b["high"]-a["close"]), abs(b["low"]-a["close"]))
                   for a, b in zip(history, history[1:])])
    if close <= 0 or atr <= 0:
        return None
    upper, lower = close+take*atr, max(0., close-stop*atr)
    for b in bars[index+1:index+horizon+1]:
        if b.get("terminal"):
            outcome, price = "DELISTING", b["close"]
        elif b["open"] <= lower:
            outcome, price = "STOP", b["open"]
        elif b["open"] >= upper:
            outcome, price = "TAKE", b["open"]
        elif b["low"] <= lower and b["high"] >= upper:
            outcome, price = "AMBIGUOUS_STOP_FIRST", lower
        elif b["low"] <= lower:
            outcome, price = "STOP", lower
        elif b["high"] >= upper:
            outcome, price = "TAKE", upper
        else:
            continue
        return dict(exit=b["date"], outcome=outcome, gross_return=float(price/close-1), atr=float(atr))
    if index+horizon >= len(bars):
        return None
    b = bars[index+horizon]
    return dict(exit=b["date"], outcome="TIME", gross_return=b["close"]/close-1, atr=float(atr))


def build_pit_panel(packet, *, as_of, horizon=21):
    """Ingest revisioned features, adjusted EUR OHLC and terminal economic proceeds."""
    cutoff = as_of.date().isoformat()
    histories = {}
    withdrawals = {}
    for item in packet["membership"]:
        symbol = symbol_key(item["symbol"])
        stamp = timestamp(item["available_at"])
        start = date.fromisoformat(item["start"])
        end = date.fromisoformat(item["end"]) if item.get("end") else None
        if not item["sector"] or (end and end < start):
            raise ValueError("Intervalo de pertenencia inválido.")
        histories.setdefault(symbol, []).append((start, end, stamp, item["sector"]))
        if item.get("exit_kind") in {"DELISTING", "BANKRUPTCY", "ACQUISITION"} and end:
            withdrawals[symbol] = str(end)
    for intervals in histories.values():
        intervals.sort(key=lambda i: i[0])
        if any(a[1] is None or a[1] >= b[0] for a, b in zip(intervals, intervals[1:])):
            raise ValueError("Hay intervalos de pertenencia solapados para un símbolo.")
    sessions = sorted(packet["sessions"])
    if len(set(sessions)) != len(sessions):
        raise ValueError("El calendario contiene sesiones repetidas.")
    calendars = {d: datetime.combine(date.fromisoformat(d), datetime.max.time(), timezone.utc) for d in sessions}
    # Feature releases require the actual corresponding session cutoff. UTC day
    # boundaries alone would let after-hours filings enter the same close.
    if set(packet.get("session_closes", {})) != set(sessions):
        raise ValueError("Se requiere el instante de cierre de cada sesión.")
    calendars = {d: timestamp(packet["session_closes"][d]) for d in calendars}
    observed = defaultdict(dict)
    for row in packet["feature_releases"]:
        symbol, name = symbol_key(row["symbol"]), row["feature"]
        if name not in FEATURE_NAMES:
            raise ValueError(f"Variable desconocida: {name}")
        stamp = timestamp(row["available_at"])
        filing = date.fromisoformat(row["published_on"]) if row.get("published_on") else None
        if name in FUNDAMENTALS or row.get("kind") == "FUNDAMENTAL" or row.get("period_end"):
            period = date.fromisoformat(row["period_end"])
            accepted = timestamp(row["accepted_at"]) if row.get("accepted_at") else None
            if (not filing or period > filing or filing > stamp.date()
                    or (accepted and (accepted > stamp or accepted.date() < filing))
                    or (not accepted and filing >= stamp.date())):
                raise ValueError("Fundamental sin publicación PIT utilizable.")
        if not row.get("source") or not np.isfinite(row["value"]):
            raise ValueError("Variable sin valor o fuente trazable.")
        target = observed[symbol].setdefault(name, {})
        if stamp in target and target[stamp] != row["value"]:
            raise ValueError("Revisión ambigua con la misma fecha de disponibilidad.")
        target[stamp] = float(row["value"])
    rows, gaps, uncovered, terminal_missing = [], 0, 0, []
    for symbol, intervals in histories.items():
        source = packet["bars"].get(symbol, {})
        bars = []
        for day, data in sorted(source.items()):
            if day not in calendars or day >= cutoff:
                continue
            op, low, high, close = (data[k] for k in ("open", "low", "high", "close"))
            terminal = bool(data.get("terminal"))
            if (not np.isfinite([op, low, high, close]).all() or low < 0 or high < max(op, close)
                    or low > min(op, close) or (not terminal and low <= 0)):
                raise ValueError(f"Barra inválida para {symbol} el {day}.")
            bars.append(dict(date=day, open=op, low=low, high=high, close=close, terminal=terminal))
        terminal_days = [bar["date"] for bar in bars if bar["terminal"]]
        withdrawal = withdrawals.get(symbol)
        if terminal_days and (terminal_days != [bars[-1]["date"]] or terminal_days != [withdrawal]):
            raise ValueError(f"Fecha terminal inconsistente para {symbol}.")
        if withdrawal and withdrawal < cutoff and terminal_days != [withdrawal]:
            terminal_missing.append(symbol)
        positions = {b["date"]: j for j, b in enumerate(bars)}
        releases = {name: (sorted(series), series) for name, series in observed[symbol].items()}
        for start, end, known, sector in intervals:
            left = bisect_left(sessions, str(start))
            right = min(bisect_right(sessions, str(end)) if end else len(sessions), bisect_left(sessions, cutoff))
            for index in range(left, right):
                day = sessions[index]
                stamp = calendars[day]
                if stamp < known or stamp >= as_of:
                    continue
                values = {}
                for name, (dates, series) in releases.items():
                    slot = bisect_right(dates, stamp)-1
                    if slot >= 0:
                        values[name] = series[dates[slot]]
                if not values:
                    uncovered += 1
                bar_index = positions.get(day)
                gross, net, event = None, None, None
                maturity = sessions[min(index+horizon, len(sessions)-1)]
                if bar_index is not None and bars[bar_index]["close"] > 0 and not bars[bar_index]["terminal"]:
                    future = sessions[index+1:index+horizon+1]
                    if withdrawal in future:
                        future = future[:future.index(withdrawal)+1]
                    actual = [b["date"] for b in bars[bar_index+1:bar_index+1+len(future)]]
                    if future != actual and len(future) == horizon:
                        gaps += 1
                    if future and future == actual and (len(future) == horizon or bars[positions[future[-1]]]["terminal"]):
                        choice = bars[positions[future[-1]]]
                        maturity = choice["date"]
                        gross = choice["close"]/bars[bar_index]["close"]-1
                        # Only an explicit, sourced round trip can enter the selection gates.
                        execution = source[day].get("round_trip_cost_fraction")
                        if execution is not None and np.isfinite(execution) and execution >= 0:
                            net = gross-execution
                        event = triple_barrier(bars, bar_index, horizon=horizon)
                elif bar_index is None:
                    gaps += 1
                rows.append(dict(symbol=symbol, entry=day, exit=maturity, gross_return=gross, net_return=net,
                    triple_barrier=event, alpha=dict(sector=sector, available_at=stamp.isoformat(), values=values)))
    manifest = packet.get("manifest") or {}
    verified = bool(rows and not gaps and not uncovered and not terminal_missing and withdrawals
                    and manifest.get("membership_source") and manifest.get("price_source")
                    and manifest.get("cost_source") and manifest.get("currency") == "EUR"
                    and manifest.get("price_basis") == "ADJUSTED_TOTAL_RETURN"
                    and manifest.get("delistings_included") is True)
    return rows, dict(inputs_verified=verified, data_id=digest(packet), bars_missing=gaps,
                      members_without_features=uncovered, missing_terminal_proceeds=sorted(terminal_missing),
                      terminal_events=len(withdrawals), total_rows=len(rows), cost_source=manifest.get("cost_source"))
