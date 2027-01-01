"""Dated public factor and vintage-macro inputs. Credentials never enter output."""
import csv
from datetime import date
from io import BytesIO,StringIO
import os
import re
from zipfile import ZipFile

import numpy as np

from finding_alphas.adapters.http import SourceError


FRENCH_URL="https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_daily_CSV.zip"


def french_factors(http, *, as_of):
    packet=http.get("french",FRENCH_URL,ttl=86400,max_bytes=4_000_000)
    with ZipFile(BytesIO(packet.body)) as archive:
        files=[i for i in archive.infolist() if i.filename.lower().endswith(".csv") and i.file_size<=15_000_000]
        if len(files)!=1:
            raise SourceError("french","contenido de factores no reconocido")
        content=archive.read(files[0]).decode("utf-8-sig")
    rows={}
    for row in csv.reader(StringIO(content)):
        if len(row)<7 or not re.fullmatch(r"\d{8}",row[0].strip()):
            continue
        raw=row[0].strip();day=date(int(raw[:4]),int(raw[4:6]),int(raw[6:]))
        if day>=as_of.date():
            continue
        values=np.array([float(x) for x in row[1:7]])
        if not np.isfinite(values).all() or (values<-90).any():
            continue
        rows[day]=dict(zip(("MKT_RF","SMB","HML","RMW","CMA","RF"),(values/100).tolist()))
    return dict(status="AVAILABLE",prices_currency="USD",rows=rows,source=FRENCH_URL,
        retrieved_at=packet.retrieved_at.isoformat(),point_in_time_vintage_verified=False,
        interpretation="Versión publicada actualmente de factores; sus revisiones históricas no se tratan como disponibles en fechas anteriores")


def macro_vintage(http,series, *, vintage):
    if not re.fullmatch(r"[A-Z0-9_]{2,30}",series):
        raise ValueError("Serie macro inválida.")
    key=os.getenv("ALPHAS_FRED_API_KEY") or os.getenv("FRED_API_KEY")
    if not key:
        return dict(status="FRED_API_KEY_NOT_CONFIGURED",series=series,vintage=str(vintage))
    url="https://api.stlouisfed.org/fred/series/observations"
    packet=http.get("fred",url,params=dict(series_id=series,api_key=key,file_type="json",
        realtime_start=str(vintage),realtime_end=str(vintage),limit=50000),ttl=86400,max_bytes=10_000_000)
    document=packet.json()
    rows={}
    for observation in document.get("observations",[]):
        try:
            day=date.fromisoformat(observation["date"]);value=float(observation["value"])
        except (ValueError,KeyError,TypeError):
            continue
        if day<=vintage and np.isfinite(value):
            rows[day]=value
    return dict(status="AVAILABLE" if rows else "NO_VINTAGE_OBSERVATIONS",series=series,vintage=str(vintage),
        rows=rows,source=url,publication_time_precision="DATE_ONLY",retrieved_at=packet.retrieved_at.isoformat())


def economic_factor_exposures(histories,factor_packet, *, fx=None):
    if factor_packet.get("status")!="AVAILABLE":
        return dict(status="FACTOR_SERIES_UNAVAILABLE")
    import statsmodels.api as sm
    factors=factor_packet["rows"]
    output=[]
    for symbol,prices in sorted(histories.items()):
        days=sorted(prices)
        returns={b:prices[b]/prices[a]-1 for a,b in zip(days,days[1:]) if prices[a]>0 and prices[b]>0}
        common=sorted(set(returns)&set(factors))
        if len(common)<126:
            continue
        names=["MKT_RF","SMB","HML","RMW","CMA"]
        x=np.array([[factors[d][k] for k in names] for d in common])
        y=np.array([returns[d]-factors[d]["RF"] for d in common])
        fx_added=False
        if fx:
            fx_days=sorted(fx)
            fx_returns={b:fx[b]/fx[a]-1 for a,b in zip(fx_days,fx_days[1:]) if fx[a]>0 and fx[b]>0}
            if all(d in fx_returns for d in common):
                x=np.c_[x,[fx_returns[d] for d in common]];names.append("FX_USD_EUR");fx_added=True
        fitted=sm.OLS(y,sm.add_constant(x,has_constant="add")).fit(cov_type="HAC",cov_kwds={"maxlags":5})
        if not np.isfinite(fitted.params).all():
            continue
        output.append(dict(symbol=symbol,observations=len(common),intercept_per_interval=float(fitted.params[0]),
            hac_intercept_standard_error=float(fitted.bse[0]),loadings=dict(zip(names,fitted.params[1:].tolist())),
            residual_volatility=float(np.std(fitted.resid,ddof=len(names)+1)*np.sqrt(252)),
            r_squared=float(fitted.rsquared),fx_factor_included=fx_added))
    return dict(status="DESCRIPTIVE_EXPOSURES" if output else "INSUFFICIENT_COMMON_FACTOR_HISTORY",assets=output,
        asset_currency="EUR",factor_currency="USD",source=factor_packet["source"],
        interpretation="Regresión descriptiva con errores HAC; sin FX explícito persiste confusión de divisa. El intercepto no acredita alpha fuera de muestra.")
