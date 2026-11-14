"""Market overview, partial screener and calendar from Financial Hub public data."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from data.financial_hub import FinancialHubClient


@st.cache_data(ttl=300,show_spinner=False)
def market_snapshot():
    return FinancialHubClient().home()


def open_stock(row):
    ticker = row["ticker"]+(".MC" if row.get("region")=="ES" else "")
    st.session_state["equity_ticker"] = ticker
    st.session_state["equity_hub_url"] = row["source"]
    st.session_state["equity_input_mode"] = "Mercado online"
    st.session_state["workspace_section"] = "Acciones"


def render_markets():
    a,b = st.columns([4,1])
    a.title("Hoy en los mercados")
    if b.button("Actualizar mercados",width="stretch"):
        market_snapshot.clear()
    with st.spinner("Leyendo snapshot público de Financial Hub…"):
        data = market_snapshot()
    if data["status"]!="OK":
        st.warning("Financial Hub no disponible: "+data.get("reason",data["status"]))
        st.link_button("Abrir Financial Hub","https://financial-hub.es/")
        return
    timestamp = datetime.fromisoformat(data["retrieved_at"]).astimezone(ZoneInfo("Europe/Madrid")).strftime("%d/%m/%Y %H:%M %Z")
    st.caption("Financial Hub · consulta "+timestamp+" · cada dato conserva su fecha de sesión")
    tabs = st.tabs(["Bolsas del mundo","Movimientos","Agenda","Screener"])
    with tabs[0]:
        for start in range(0,len(data["indices"]),4):
            columns = st.columns(4)
            for col,row in zip(columns,data["indices"][start:start+4]):
                with col:
                    st.metric(row["name"],f"{row['p']:,.2f}",f"{row['chg']:+.2f}%" if row.get("chg") is not None else None)
                    st.caption(str(row.get("date",""))+" · "+str(row.get("marketStatus","")))
        st.caption("Nivel del índice y variación de su sesión. Los futuros no se mezclan con el nivel del índice al contado.")
    stocks = pd.DataFrame(data.get("stocks",[]))
    with tabs[1]:
        if not stocks.empty:
            region = st.radio("Mercado",["ES","US"],format_func=lambda v:"España" if v=="ES" else "EE. UU.",horizontal=True)
            frame = stocks[stocks.region==region].dropna(subset=["change_pct"])
            a,b = st.columns(2)
            with a:
                st.subheader("Mayores subidas de la captura")
                _table(frame.sort_values("change_pct",ascending=False).head(8))
            with b:
                st.subheader("Mayores caídas de la captura")
                _table(frame.sort_values("change_pct").head(8))
    with tabs[2]:
        raw = data.get("agenda",{}).get("items",[]) if isinstance(data.get("agenda"),dict) else []
        events = [dict(Fecha=v.get("d"),Hora=v.get("at"),Evento={"earn":"Resultados","div":"Dividendo","macro":"Macro"}.get(v.get("k"),v.get("k")),
                       Nombre=v.get("n"),País=v.get("cc"),**{"BPA previsto":v.get("epsForecast"),"Dividendo anunciado":v.get("amount"),"Moneda":v.get("cur")}) for v in raw if isinstance(v,dict)]
        if events:
            st.dataframe(pd.DataFrame(events).sort_values(["Fecha","Nombre"]),hide_index=True,width="stretch")
            st.caption("Horas ISO con zona UTC cuando el proveedor las publica. Un BPA previsto es una estimación, no un resultado realizado.")
        else:
            st.info("La captura pública no contiene agenda utilizable.")
    with tabs[3]:
        if not stocks.empty:
            a,b,c = st.columns([2,1,1])
            search = a.text_input("Buscar empresa, ticker o ISIN")
            country = b.selectbox("País",["Todos","ES","US"])
            direction = c.selectbox("Variación",["Todas","Positiva","Negativa"])
            frame = stocks.copy()
            if search:
                text = frame[["name","ticker","isin"]].fillna("").agg(" ".join,axis=1)
                frame = frame[text.str.contains(search,case=False,regex=False)]
            if country!="Todos":
                frame = frame[frame.region==country]
            if direction!="Todas":
                frame = frame[frame.change_pct>0] if direction=="Positiva" else frame[frame.change_pct<0]
            st.caption(f"{len(frame)} de {len(stocks)} cotizaciones del snapshot de portada. No representa todo el mercado.")
            _table(frame)
            csv_frame=frame.copy()
            for column in csv_frame.select_dtypes(include="object"):
                csv_frame[column]=csv_frame[column].map(lambda v:"'"+v if isinstance(v,str) and v.startswith(("=","+","-","@")) else v)
            st.download_button("Descargar tabla CSV",csv_frame.to_csv(index=False).encode("utf-8-sig"),file_name="FinancialHub_public_snapshot.csv",mime="text/csv",on_click="ignore")
    if not stocks.empty:
        st.divider()
        st.subheader("De la cotización al análisis")
        rows = stocks.to_dict("records")
        selected = st.selectbox("Abrir una empresa del snapshot",range(len(rows)),format_func=lambda j:f"{rows[j]['name']} · {rows[j]['ticker']} · {rows[j]['currency']}")
        st.button("Analizar esta acción",type="primary",on_click=open_stock,args=(rows[selected],))
        st.caption("Se abre su ficha Financial Hub y se obtienen cuentas Yahoo/SEC para el modelo. El precio Financial Hub se adopta solo si lo eliges y supera la conciliación.")
    st.caption(data["note"])
    st.link_button("Ver fuente y catálogo completo","https://financial-hub.es/")


def _table(frame):
    columns = [c for c in ("name","ticker","currency","price","change_pct","weekly_return","volume","date") if c in frame]
    st.dataframe(frame[columns].rename(columns={"name":"Empresa","ticker":"Ticker","currency":"Divisa","price":"Precio","change_pct":"Sesión (%)","weekly_return":"Semana","volume":"Volumen","date":"Fecha"}),hide_index=True,width="stretch",column_config={"Semana":st.column_config.NumberColumn(format="percent")})
