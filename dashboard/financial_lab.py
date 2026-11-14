"""Instrument-specific UI consuming shared curve, pricing and accounting engines."""
from decimal import Decimal
import numpy as np
import pandas as pd
import streamlit as st
from financial_core.conventions import DiscountCurve
from financial_core.instruments import Instrument, AssetClass, Position
from financial_core.pricing import FixedBond, bsm, implied_vol
from financial_core.risk import fund_nav, portfolio_pnl, loss_risk


def render_lab():
    st.title("Otros instrumentos")
    st.caption("Contratos y escenarios manuales · mismos factores de descuento, unidades y motores de riesgo")
    a, b = st.columns(2)
    currency = a.selectbox("Moneda del laboratorio", ["USD", "EUR", "GBP"])
    rate = b.number_input("Tasa cero efectiva anual (%)", -5., 30., 4.)/100
    curve = DiscountCurve.flat(rate, currency)
    st.caption("Curva plana definida por el analista. Estos cálculos comparten convenciones y motores con el análisis por capas.")
    bond_tab, option_tab, portfolio_tab = st.tabs(["Bonos", "Opciones europeas", "Fondos y cartera"])
    with bond_tab:
        a, b = st.columns(2)
        face = a.number_input("Nominal", min_value=1., value=100.)
        coupon = a.number_input("Cupón anual (%)", 0., 30., 5.)/100
        maturity = b.number_input("Vencimiento (años enteros)", 1, 50, 5)
        frequency = b.selectbox("Cupones por año", [1, 2, 4, 12], index=1)
        bond = FixedBond(face, coupon, maturity, frequency, currency=currency)
        prices = bond.price(curve)
        analytics = bond.analytics(prices["dirty"])
        a, b, c = st.columns(3)
        a.metric("Precio limpio", f"{prices['clean']:,.4f} {currency}")
        b.metric("Precio sucio", f"{prices['dirty']:,.4f} {currency}")
        c.metric("YTM nominal anual", f"{analytics['ytm']:.2%}")
        st.dataframe(pd.DataFrame([{"Magnitud": k, "Valor": v} for k, v in analytics.items()]), hide_index=True, width="stretch")
        t, cf = bond.cashflows()
        st.dataframe(pd.DataFrame({"Tiempo (años)": t, "Flujo": cf, "DF compartido": curve.discount(t)}), hide_index=True)
        st.caption("Bono regular en fecha de cupón. YTM nominal con frecuencia elegida; curva expresada como tasa efectiva anual.")
    with option_tab:
        a, b, c = st.columns(3)
        spot = a.number_input("Spot", min_value=.01, value=100.)
        strike = b.number_input("Strike", min_value=.01, value=100.)
        time = c.number_input("Años al vencimiento", min_value=.001, max_value=50., value=1.)
        vol = a.number_input("Volatilidad (%)", min_value=.01, max_value=300., value=20.)/100
        dividend = b.number_input("Dividend yield continuo (%)", min_value=0., max_value=50., value=0.)/100
        kind = c.selectbox("Contrato", ["call", "put"])
        result = bsm(spot, strike, time, vol, curve, dividend, kind)
        st.metric("Prima por unidad subyacente", f"{result['price']:.6f} {currency}")
        st.dataframe(pd.DataFrame([{"Sensibilidad": k, "Valor": v} for k, v in result.items() if k != "price"]), hide_index=True, width="stretch")
        st.caption("Vega y rho por incremento absoluto de 1,00; theta por año. Medida Q, ejercicio europeo, dividendos continuos.")
        quote = st.number_input("Prima observada para invertir IV", min_value=.000001, value=max(result["price"], .000001))
        try:
            st.metric("IV de la prima introducida", f"{implied_vol(quote, spot, strike, time, curve, dividend, kind):.2%}")
        except ValueError as exc:
            st.info(str(exc))
    with portfolio_tab:
        st.caption("Importes en una sola moneda. Escenarios manuales de precio; no son una distribución probabilística de mercado.")
        assets = st.number_input("Activos del fondo", min_value=0., value=1000000.)
        liabilities = st.number_input("Pasivos", min_value=0., value=100000.)
        units = st.number_input("Participaciones", min_value=.01, value=10000.)
        nav = fund_nav([Decimal(str(assets))], [Decimal(str(liabilities))], Decimal(str(units)))
        st.metric("NAV por participación", str(nav))
        base = pd.DataFrame([dict(identifier="ACTIVO-A", price=100., quantity=10., multiplier=1., stress_down=.20, stress_up=.10),
                             dict(identifier="ACTIVO-B", price=50., quantity=-5., multiplier=1., stress_down=.15, stress_up=.15)])
        rows = st.data_editor(base, num_rows="dynamic", key="lab_positions", use_container_width=True)
        try:
            if rows.empty or rows["identifier"].duplicated().any():
                raise ValueError("Introduce identificadores únicos")
            positions, prices, scenarios = [], {}, {}
            for row in rows.to_dict("records"):
                if not np.isfinite([row[k] for k in ("price", "quantity", "multiplier", "stress_down", "stress_up")]).all() or row["price"] <= 0 or not 0 <= row["stress_down"] <= 1 or row["stress_up"] < 0:
                    raise ValueError("Inputs finitos, precio positivo y shocks válidos requeridos")
                key = row["identifier"]
                positions.append(Position(Instrument(key, AssetClass.EQUITY, currency), Decimal(str(row["quantity"])), Decimal(str(row["multiplier"]))))
                prices[key] = row["price"]
                scenarios[key] = row["price"]*np.array([1-row["stress_down"], 1., 1+row["stress_up"]])
            pnl = portfolio_pnl(positions, prices, scenarios, currency)
            st.dataframe(pd.DataFrame({"Escenario": ["Caída", "Referencia", "Subida"], "P&L": pnl}), hide_index=True)
            st.caption("Tres escenarios de estrés no bastan para estimar VaR estadístico; el motor VaR requiere escenarios probabilísticos adecuados.")
        except (ValueError, KeyError, TypeError) as exc:
            st.error(str(exc))
