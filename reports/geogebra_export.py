"""Native GeoGebra worksheets with inspectable formulas and snapshot provenance.

GGB is a ZIP containing geogebra.xml, per the GeoGebra public file specification.
No scripts, external URLs, macros or data refresh is embedded in these files.
"""
from io import BytesIO
import json
import math
from zipfile import ZipFile, ZIP_DEFLATED
import xml.etree.ElementTree as ET
import numpy as np


def _number(v):
    value=float(v)
    if not math.isfinite(value):raise ValueError("GeoGebra necesita coeficientes finitos")
    return format(value,".17g")


def dcf_expression(result, w="x", g="y"):
    """Exact base-case FCFF sensitivity, including WACC-dependent NOL shields."""
    metrics=result.get("layers",{}).get("2",{}).get("metrics",{})
    base=metrics.get("scenarios",{}).get("base")
    if not base:raise ValueError("Sin FCFF: para este emisor se exporta Residual Income")
    a=result["snapshot"]["assumptions"]
    fcff=base["fcff"];times=base["discount_exponents"]
    if len(fcff)!=len(times) or not fcff:raise ValueError("FCFF y exponentes no alineados")
    pv="+".join(f"({_number(c)})/(1+({w}))^({_number(t)})" for c,t in zip(fcff,times))
    terminal_time=len(fcff) if a.get("discount")!="stub" else a.get("stub_fraction",1)+len(fcff)-1
    if base.get("terminal_fcff") is not None:
        operating=base["nopat"][-1]+base["depreciation"][-1]-base["capex"][-1]
        terminal_flow=f"(({_number(operating)})*(1+({g}))-({_number(base['nwc'][-1])})*({g}))"
    else:
        terminal_flow=f"({_number(fcff[-1])})*(1+({g}))"
    terminal=f"({terminal_flow})/(({w})-({g}))/(1+({w}))^{_number(terminal_time)}"
    bridge=metrics["bridge"]
    fixed=sum(bridge.get(k,0) for k in ("cash","associates","non_operating_assets"))-sum(bridge.get(k,0) for k in ("debt","leases","pension","minorities"))
    remaining=a.get("nol_balance",0);shields=[]
    for ebit,t in zip(base["ebit"],times):
        used=min(max(ebit,0),remaining);remaining-=used
        shields.append(f"({_number(used*a['tax_rate'])})/(1+({w}))^({_number(t)})")
    return f"(({pv})+({terminal})+({_number(fixed)})+({'+'.join(shields)}))/{_number(base['diluted_shares'])}"


def _document(title,dimension):
    root=ET.Element("geogebra",{"format":"5.0","version":"6.0","app":"3d" if dimension==3 else "classic","platform":"d"})
    gui=ET.SubElement(root,"gui");ET.SubElement(gui,"window",width="1280",height="800")
    ET.SubElement(gui,"settings",ignoreDocument="false",showTitleBar="true")
    ET.SubElement(gui,"mouse",reverseWheel="false")
    ET.SubElement(gui,"font",size="14");ET.SubElement(gui,"graphicsSettings",javaLatexFonts="false")
    ev=ET.SubElement(root,"euclidianView")
    ET.SubElement(ev,"size",width="1000",height="700")
    ET.SubElement(ev,"coordSystem",xZero="80",yZero="620",scale="7000",yscale="2")
    ET.SubElement(ev,"evSettings",axes="true",grid="true",pointCapturing="3",rightAngleStyle="1",checkboxSize="26",gridType="3")
    for tag,rgb in [("bgColor",(255,255,255)),("axesColor",(30,40,50)),("gridColor",(215,220,225))]:
        ET.SubElement(ev,tag,r=str(rgb[0]),g=str(rgb[1]),b=str(rgb[2]))
    ET.SubElement(ev,"lineStyle",axes="1",grid="0")
    for i,label in enumerate(("Tasa / Ke (decimal)","Valor por acción")):
        ET.SubElement(ev,"axis",id=str(i),show="true",label=label,showNumbers="true",tickStyle="1",axisCross="0",positiveAxis="false")
    if dimension==3:
        ev3=ET.SubElement(root,"euclidianView3D")
        ET.SubElement(ev3,"coordSystem",xZero="0",yZero="0",zZero="-5",scale="40",xAngle="20",zAngle="-60")
        for i,label in enumerate(("WACC o Ke (decimal)","g o ROE (decimal)","Valor por acción")):
            ET.SubElement(ev3,"axis",id=str(i),show="true",label=label,showNumbers="true")
        ET.SubElement(ev3,"plate",show="true");ET.SubElement(ev3,"bgColor",r="255",g="255",b="255")
        ET.SubElement(ev3,"clipping",use="false",show="false",size="1");ET.SubElement(ev3,"projection",type="0")
    kernel=ET.SubElement(root,"kernel")
    ET.SubElement(kernel,"uses3D",val="true" if dimension==3 else "false")
    ET.SubElement(kernel,"decimals",val="8");ET.SubElement(kernel,"angleUnit",val="radiant");ET.SubElement(kernel,"coordStyle",val="0")
    ET.SubElement(root,"scripting",disabled="true",blocked="true")
    construction=ET.SubElement(root,"construction",title=title,author="Finding Alphas")
    return root,construction


def _function(parent,label,expression,dimension=2,visible=True):
    typ="functionNVar" if dimension==3 else "function"
    vars_="x,y" if dimension==3 else "x"
    ET.SubElement(parent,"expression",label=label,exp=f"{label}({vars_}) = {expression}",type=typ)
    el=ET.SubElement(parent,"element",type=typ,label=label)
    ET.SubElement(el,"show",object="true" if visible else "false",label="false")
    ET.SubElement(el,"objColor",r="225",g="142",b="30",alpha="0.7")
    ET.SubElement(el,"lineStyle",thickness="5",type="0",typeHidden="1")
    return el


def build_geogebra(result, dimension=2):
    if dimension not in (2,3):raise ValueError("Dimensión 2 o 3")
    metrics=result.get("layers",{}).get("2",{}).get("metrics",{})
    root,construction=_document(f"{result.get('ticker','')} — sensibilidad de valoración",dimension)
    price=max(float(result.get("price") or 1),1e-9)
    root.find("euclidianView/coordSystem").set("yscale",_number(600/(2*price)))
    commands=[]
    if metrics.get("scenarios"):
        g=_number(metrics["g_terminal"])
        expression=dcf_expression(result,"x","y" if dimension==3 else g)
        domain="x>y && x>-1 && y>-1" if dimension==3 else f"x>{g}"
        expression=f"If({domain},{expression})"
        _function(construction,"f",expression,dimension,dimension==2)
        commands.append(f"f({'x,y' if dimension==3 else 'x'}) = {expression}")
        axes=["WACC decimal","valor por acción"]
        if dimension==3:
            plotted=f"If(x>y+0.1 && x>=1 && x<=30 && y>=-2 && y<=6,f(x/100,y/100)/{_number(price)})"
            _function(construction,"vista",plotted,3);commands.append(f"vista(x,y) = {plotted}")
            axes=["WACC (%)","g terminal (%)","Valor / precio observado"]
    elif metrics.get("residual_income"):
        ri=metrics["residual_income"];n=len(ri["projection"]);v="x,y" if dimension==3 else "x"
        _function(construction,"b0",_number(ri["book_value_per_share"]),dimension,False)
        commands.append(f"b0({v}) = {_number(ri['book_value_per_share'])}")
        for i in range(1,n+1):
            initial="y" if dimension==3 else _number(ri["roe"])
            roe=f"(({initial})+(x-({initial}))*{i-1}/{n-1})"
            prev=f"b{i-1}({v})"
            expr=f"{prev}*(1+({roe})-Max({roe},0)*{_number(ri['payout'])})"
            _function(construction,f"b{i}",expr,dimension,False);commands.append(f"b{i}({v}) = {expr}")
        terms=[]
        for i in range(1,n+1):
            initial="y" if dimension==3 else _number(ri["roe"])
            terms.append(f"b{i-1}({v})*((({initial})+(x-({initial}))*{i-1}/{n-1})-x)/(1+x)^{i}")
        expr=f"If(x>0,b0({v})+({'+'.join(terms)}))"
        _function(construction,"f",expr,dimension,dimension==2);commands.append(f"f({v}) = {expr}")
        axes=["Ke decimal","valor por acción"]
        if dimension==3:
            plotted=f"If(x>=1 && x<=30 && y>=-10 && y<=40,f(x/100,y/100)/{_number(price)})"
            _function(construction,"vista",plotted,3);commands.append(f"vista(x,y) = {plotted}")
            axes=["Ke (%)","ROE inicial (%)","Valor / precio observado"]
    else:raise ValueError("No hay valoración fundamental válida para GeoGebra")
    if dimension==3:
        for axis,label in zip(root.findall("euclidianView3D/axis"),axes):axis.set("label",label)
    xml=ET.tostring(root,encoding="utf-8",xml_declaration=True)
    manifest=dict(ticker=result.get("ticker"),generated_at=result.get("generated_at"),snapshot_sha256=result.get("reproducibility",{}).get("snapshot_sha256"),
                  dimension=dimension,axes=axes,formula_scope="Fixed operating forecasts; change discount/terminal parameters only",
                  note="f usa tasas decimales y devuelve valor por acción. vista 3D usa tasas porcentuales y valor/precio para escala legible. Exportación de fórmula, no predicción. Sin conexión externa ni scripts. Abrir con GeoGebra Classic/3D.")
    out=BytesIO()
    with ZipFile(out,"w",ZIP_DEFLATED) as archive:
        archive.writestr("geogebra.xml",xml)
        archive.writestr("FindingAlphas_provenance.json",json.dumps(manifest,ensure_ascii=False,indent=2))
        archive.writestr("FindingAlphas_commands.txt","\n".join(commands))
    with ZipFile(BytesIO(out.getvalue())) as archive:
        if archive.testzip():raise ValueError("GeoGebra ZIP CRC inválido")
        ET.fromstring(archive.read("geogebra.xml"))
    return out.getvalue()


def build_matrix_geogebra(result,dimension=3):
    """Covariance geometry for the first 2/3 assets, not a confidence region."""
    tickers=result["tickers"]
    if dimension not in (2,3) or len(tickers)<dimension:raise ValueError("Faltan activos para esa dimensión")
    cov=np.asarray(result["covariance"],float)[:dimension,:dimension]/252
    eigen,vectors=np.linalg.eigh(cov)
    if eigen.min()<=0 or eigen.max()/eigen.min()>1e12:raise ValueError("Matriz degenerada: no se exporta una geometría inestable")
    # Axes are percent returns: r_decimal = r_percent / 100.
    precision=(vectors@np.diag(1/eigen)@vectors.T)/10000
    variables=["x","y","z"][:dimension]
    terms=[]
    for i in range(dimension):
        for j in range(i,dimension):
            coefficient=precision[i,j]*(1 if i==j else 2)
            terms.append(f"({_number(coefficient)})*{variables[i]}*{variables[j]}")
    expression="+".join(terms)+"=1"
    root,construction=_document("Covarianza diaria — "+", ".join(tickers[:dimension]),dimension)
    ev=root.find("euclidianView")
    ev.find("coordSystem").attrib.update(xZero="500",yZero="350",scale="100",yscale="100")
    for axis,t in zip(ev.findall("axis"),tickers[:2]):axis.set("label",t+" retorno diario (%)")
    if dimension==3:
        root.find("euclidianView3D/coordSystem").attrib.update(xZero="0",yZero="0",zZero="0",scale="100")
        for axis,t in zip(root.findall("euclidianView3D/axis"),tickers[:3]):axis.set("label",t+" retorno diario (%)")
    typ="quadric" if dimension==3 else "conic"
    ET.SubElement(construction,"expression",label="riesgo",exp=expression,type=typ)
    el=ET.SubElement(construction,"element",label="riesgo",type=typ)
    ET.SubElement(el,"show",object="true",label="false")
    ET.SubElement(el,"objColor",r="30",g="150",b="180",alpha="0.35")
    ET.SubElement(el,"lineStyle",thickness="4",type="0",typeHidden="1")
    meta=dict(tickers=tickers[:dimension],all_tickers=tickers,dimension=dimension,observations=result["observations"],
              start=result["start"],end=result["end"],covariance_daily=cov.tolist(),precision_percent=precision.tolist(),
              equation=expression,definition="r^T Sigma_daily^-1 r = 1, with plotted returns in percent",
              note="Geometría de covarianza, no región probabilística garantizada. Solo los primeros activos indicados; no representa toda la cartera.")
    out=BytesIO()
    with ZipFile(out,"w",ZIP_DEFLATED) as archive:
        archive.writestr("geogebra.xml",ET.tostring(root,encoding="utf-8",xml_declaration=True))
        archive.writestr("FindingAlphas_provenance.json",json.dumps(meta,ensure_ascii=False,indent=2))
        archive.writestr("FindingAlphas_commands.txt",expression)
    return out.getvalue()
