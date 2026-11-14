"""Every independent asset pair/triple, with dated observations and geometry."""
from io import BytesIO,StringIO
from itertools import combinations
from zipfile import ZipFile,ZIP_DEFLATED
from html import escape
import csv
import json
import re
import xml.etree.ElementTree as ET
import numpy as np
from plotly import graph_objects as go
from plotly.subplots import make_subplots
from plotly.offline import get_plotlyjs
from reports.geogebra_export import build_matrix_geogebra


def comparison_subsets(result,dimension):
    if dimension not in (2,3):raise ValueError("Dimensión 2 o 3")
    n=len(result["tickers"])
    if not dimension<=n<=15:raise ValueError("Entre dimensión y 15 activos")
    return list(combinations(range(n),dimension))


def observation_matrix(result):
    values=result.get("normalized_prices",{})
    tickers=result["tickers"];dates=values.get("dates",[])
    columns=[np.asarray(values.get("series",{}).get(t,[]),float) for t in tickers]
    if not columns or min(map(len,columns))<2 or len({len(c) for c in columns})!=1 or len(dates)!=len(columns[0]):
        raise ValueError("Faltan precios alineados para los gráficos de observaciones")
    prices=np.column_stack(columns)
    if not np.isfinite(prices).all() or (prices<=0).any():raise ValueError("Precios no finitos o no positivos")
    return dates[1:],prices[1:]/prices[:-1]-1


def subset_result(result,indices):
    cov=np.asarray(result["covariance"],float)
    return dict(result,tickers=[result["tickers"][i] for i in indices],covariance=cov[np.ix_(indices,indices)].tolist())


def _sample(data,limit=300):
    if len(data)<=limit:return np.arange(len(data))
    # Spread sampling plus the largest joint moves, explicitly for display only.
    extremes=np.argsort(np.linalg.norm(data,axis=1))[-30:]
    return np.unique(np.r_[np.linspace(0,len(data)-1,limit-30,dtype=int),extremes])


def comparison_figure(result,indices):
    dates,returns=observation_matrix(result)
    names=[result["tickers"][i] for i in indices];dimension=len(indices)
    raw=returns[:,indices];centered=raw-raw.mean(axis=0)
    points=centered*100;pick=_sample(points)
    cov=np.asarray(result["covariance"],float)[np.ix_(indices,indices)]/252*10000
    eigen,vectors=np.linalg.eigh(cov)
    if eigen.min()<=0:raise ValueError("Covarianza degenerada")
    colors=np.linalg.norm(points[pick],axis=1)
    text=[dates[i] for i in pick]
    if dimension==2:
        fig=make_subplots(rows=1,cols=2,subplot_titles=("Movimientos conjuntos y dispersión","Evolución comparable · base 100"),column_widths=[.55,.45])
        fig.add_trace(go.Scattergl(x=points[pick,0],y=points[pick,1],mode="markers",text=text,
            marker=dict(size=5,color=colors,colorscale="Cividis",opacity=.7),name="Observaciones",
            hovertemplate="%{text}<br>x %{x:.2f}% · y %{y:.2f}%<extra></extra>"),row=1,col=1)
        angle=np.linspace(0,2*np.pi,100);ellipse=(vectors@np.diag(np.sqrt(eigen))@np.array([np.cos(angle),np.sin(angle)])).T
        fig.add_trace(go.Scatter(x=ellipse[:,0],y=ellipse[:,1],mode="lines",line=dict(color="#ffb454"),name="Contorno de covarianza · no IC"),row=1,col=1)
        for name in names:
            fig.add_trace(go.Scatter(x=result["normalized_prices"]["dates"],y=result["normalized_prices"]["series"][name],mode="lines",name=name),row=1,col=2)
        fig.update_xaxes(title_text=names[0]+" · retorno centrado (%)",row=1,col=1)
        fig.update_yaxes(title_text=names[1]+" · retorno centrado (%)",row=1,col=1)
        fig.update_yaxes(title_text="Base 100",row=1,col=2)
    else:
        fig=go.Figure(go.Scatter3d(x=points[pick,0],y=points[pick,1],z=points[pick,2],mode="markers",text=text,
            marker=dict(size=3,color=colors,colorscale="Cividis",opacity=.65),name="Sesiones observadas",
            hovertemplate="%{text}<br>x %{x:.2f}% · y %{y:.2f}% · z %{z:.2f}%<extra></extra>"))
        u,v=np.meshgrid(np.linspace(0,2*np.pi,30),np.linspace(0,np.pi,18))
        unit=np.array([np.cos(u)*np.sin(v),np.sin(u)*np.sin(v),np.cos(v)])
        ellipsoid=np.einsum("ij,jkl->ikl",vectors@np.diag(np.sqrt(eigen)),unit)
        fig.add_trace(go.Surface(x=ellipsoid[0],y=ellipsoid[1],z=ellipsoid[2],opacity=.12,showscale=False,colorscale=[[0,"#ffb454"],[1,"#ffb454"]],hoverinfo="skip",name="Geometría de covarianza"))
        for j in range(3):
            p=vectors[:,j]*np.sqrt(eigen[j])*2
            fig.add_trace(go.Scatter3d(x=[-p[0],p[0]],y=[-p[1],p[1]],z=[-p[2],p[2]],mode="lines",name=f"Componente {3-j}",line=dict(width=5)))
        fig.update_layout(scene=dict(xaxis_title=names[0]+" (%)",yaxis_title=names[1]+" (%)",zaxis_title=names[2]+" (%)",aspectmode="data"))
    fig.update_layout(template="plotly_dark",paper_bgcolor="#141920",plot_bgcolor="#141920",height=650,
        title=" / ".join(names)+" · retornos diarios centrados",font=dict(family="Arial",size=12),margin=dict(t=85,l=65,r=30,b=60),
        legend=dict(orientation="h",y=-.13),meta=dict(tickers=names,observations=len(points),displayed_observations=len(pick),
            centered=True,note="Se muestra una selección distribuida y eventos extremos; CSV conserva todas las observaciones. El contorno no es una región de probabilidad."))
    return fig


def _geogebra_cloud(result,indices):
    subset=subset_result(result,indices);dimension=len(indices)
    with ZipFile(BytesIO(build_matrix_geogebra(subset,dimension))) as original:
        content={name:original.read(name) for name in original.namelist()}
    root=ET.fromstring(content["geogebra.xml"]);construction=root.find("construction")
    _,returns=observation_matrix(result);data=returns[:,indices];data=(data-data.mean(axis=0))*100;pick=_sample(data,180)
    expression="{"+",".join("("+",".join(format(x,".12g") for x in row)+")" for row in data[pick])+"}"
    ET.SubElement(construction,"expression",label="observaciones",exp=expression,type="list")
    element=ET.SubElement(construction,"element",label="observaciones",type="list")
    ET.SubElement(element,"show",object="true",label="false");ET.SubElement(element,"objColor",r="55",g="130",b="200",alpha="0.65")
    ET.SubElement(element,"pointSize",val="2")
    axes=root.findall("euclidianView3D/axis") if dimension==3 else root.findall("euclidianView/axis")
    for axis,name in zip(axes,subset["tickers"]):axis.set("label",name+" retorno centrado (%)")
    content["geogebra.xml"]=ET.tostring(root,encoding="utf-8",xml_declaration=True)
    meta=json.loads(content["FindingAlphas_provenance.json"]);meta.update(parent_tickers=result["tickers"],centered_observations=True,displayed_points=len(pick),total_points=len(data))
    content["FindingAlphas_provenance.json"]=json.dumps(meta,ensure_ascii=False,indent=2).encode()
    out=BytesIO()
    with ZipFile(out,"w",ZIP_DEFLATED) as zipped:
        for name,value in content.items():zipped.writestr(name,value)
    return out.getvalue()


def build_comparison_bundle(result,dimension):
    combos=comparison_subsets(result,dimension);dates,returns=observation_matrix(result)
    out=BytesIO();manifest=[]
    with ZipFile(out,"w",ZIP_DEFLATED) as archive:
        archive.writestr("plotly.min.js",get_plotlyjs())
        for number,indices in enumerate(combos,1):
            names=[result["tickers"][i] for i in indices]
            stem=f"{number:03d}_"+"__".join(re.sub(r"[^A-Za-z0-9_.-]","_",t) for t in names)
            fig=comparison_figure(result,indices)
            graph=fig.to_html(full_html=False,include_plotlyjs="../plotly.min.js",config=dict(responsive=True,displaylogo=False))
            page='<!doctype html><meta charset="utf-8"><title>'+escape(stem)+'</title><body style="background:#141920;color:#eee;font:14px Arial;margin:28px"><h1>'+escape(" / ".join(names))+'</h1><p>Fechas comunes; retornos en moneda local centrados en su media. Geometría descriptiva, sin probabilidad futura asignada.</p>'+graph+'</body>'
            archive.writestr(f"graficos/{stem}.html",page)
            archive.writestr(f"geogebra/{stem}.ggb",_geogebra_cloud(result,indices))
            csv_file=StringIO();writer=csv.writer(csv_file);writer.writerow(["date"]+names)
            for day,row in zip(dates,returns[:,indices]):writer.writerow([day]+row.tolist())
            archive.writestr(f"datos/{stem}.csv",csv_file.getvalue())
            manifest.append(dict(tickers=names,indices=list(indices),html=f"graficos/{stem}.html",geogebra=f"geogebra/{stem}.ggb",csv=f"datos/{stem}.csv"))
        archive.writestr("manifest.json",json.dumps(dict(dimension=dimension,count=len(combos),parent_tickers=result["tickers"],comparisons=manifest,
            units=dict(csv="Original decimal close-to-close returns, not centered",graphs="(return minus sample mean) ×100, percentage points",covariance="Annual shrinkage covariance /252 for daily geometry")),indent=2))
        archive.writestr("LEEME.txt","Descomprime todo el ZIP antes de abrir los HTML. Se comparte plotly.min.js. Cada combinación independiente incluye HTML interactivo, GeoGebra y CSV con todas las sesiones. No se asigna una probabilidad de acierto a los contornos. Divisas locales sin conversión FX.")
    return out.getvalue()
