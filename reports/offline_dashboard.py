"""Portable interactive snapshot using the same Plotly figures as Streamlit."""
from html import escape
import json


def build_offline_dashboard(result, charts, artifact_stem=None):
    final, currency = result["final"], escape(result["currency"])
    stem = escape(artifact_stem or result["ticker"])
    money = lambda v: f"{v:,.2f}" if v is not None else "Sin datos"
    cards = [("Precio de referencia", money(result["price"])), ("Valor consolidado", money(final.get("target_price"))),
             ("Upside", f"{final['upside']:+.1%}" if final.get("upside") is not None else "—"),
             ("Rating del modelo", escape(final["rating"])), ("Cobertura", f"{final.get('valuation_coverage',0):.0%}")]
    groups = [("Resumen", ["upside", "football_field"]), ("Fundamental", ["scenarios", "sensitivity", "bridge", "cashflows"]),
              ("Cuantitativo", ["monte_carlo", "gbm_fan", "iv_quotes"]), ("Señales", ["bots"]), ("Validación", ["weights", "layer_confidence"])]
    nav, panels = [], []
    for idx, (name, keys) in enumerate(groups):
        nav.append(f'<button data-tab="tab{idx}" aria-selected="{"true" if idx == 0 else "false"}">{name}</button>')
        figures = "".join(charts[k].to_html(full_html=False, include_plotlyjs=False, div_id="chart_"+k) for k in keys if k in charts)
        if not figures:
            figures = "<p>Sin datos suficientes. Consulta las dependencias de cada capa.</p>"
        panels.append(f'<section id="tab{idx}" class="panel {"active" if idx == 0 else ""}">{figures}</section>')
    rows = "".join(f'<tr><td>{escape(n["node"])}</td><td class="{n["status"]}">{escape(n["status"])}</td><td>{escape(n["message"])}</td></tr>' for n in result["nodes"])
    layers = "".join(f'<tr><td>L{k} · {escape(l["name"])}</td><td>{escape(l["status"])}</td><td>{l["confidence"]:.0%}</td><td>{escape("; ".join(l["warnings"]))}</td></tr>' for k, l in result["layers"].items())
    card_html = "".join(f'<div class="card"><span>{label}</span><strong>{value}</strong></div>' for label, value in cards)
    demo = '<div class="notice">DEMO ILUSTRATIVA · Datos generados para revisar el funcionamiento, sin observaciones de mercado.</div>' if result["mode"] == "illustrative" else ""
    return f'''<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Finding Alphas · {escape(result['ticker'])}</title><script src="charts/plotly.min.js"></script>
<style>*{{box-sizing:border-box}}body{{margin:0;background:#0b1423;color:#dce6f3;font:15px system-ui,sans-serif}}main{{max-width:1400px;margin:auto;padding:36px}}.brand{{color:#28c998;letter-spacing:3px;font-size:12px}}h1{{font-size:36px;margin-bottom:8px}}p,.meta{{color:#91a3b9}}.notice{{background:#43351c;color:#ffd995;padding:14px;border-radius:8px;margin:20px 0}}.cards{{display:grid;grid-template-columns:repeat(5,1fr);gap:16px;margin:28px 0}}.card{{padding:22px;background:#101c2e;border:1px solid #25364e;border-radius:10px}}.card span{{display:block;color:#91a3b9;font-size:12px}}strong{{display:block;font-size:26px;margin-top:10px}}nav{{display:flex;gap:10px;border-bottom:1px solid #25364e;margin-bottom:24px;flex-wrap:wrap}}button{{cursor:pointer;background:none;border:0;color:#91a3b9;padding:16px;font:inherit}}button[aria-selected=true]{{color:#28c998;border-bottom:2px solid #28c998}}.panel{{display:none;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}}.panel.active{{display:grid}}.panel>div{{min-width:0}}table{{width:100%;border-collapse:collapse;background:#101c2e;font-size:13px}}td,th{{text-align:left;padding:13px;border-bottom:1px solid #25364e}}th{{color:#91a3b9}}.PASS{{color:#28c998}}.WARNING{{color:#f3b84b}}.FAIL{{color:#ee6474}}.SKIPPED{{color:#91a3b9}}a{{color:#28c998}}.links{{margin:24px 0;display:flex;gap:24px}}@media(max-width:900px){{.cards{{grid-template-columns:repeat(2,1fr)}}.panel.active{{display:block}}main{{padding:18px}}.table-wrap{{overflow:auto}}h1{{font-size:28px}}}}</style></head>
<body><main><div class="brand">FINDING ALPHAS / RESEARCH TERMINAL</div><h1>Una empresa. Todas las perspectivas.</h1>
<p>Snapshot interactivo · {escape(result['ticker'])} · {currency} · Solo investigación</p>{demo}
<div class="meta">Fuente: {escape(result['source'])} · Observado: {escape(result['observed_at'])}</div>
<div class="cards">{card_html}</div><nav>{''.join(nav)}</nav>{''.join(panels)}
<h2>Validación cruzada</h2><div class="table-wrap"><table><tr><th>Nodo</th><th>Estado</th><th>Interpretación</th></tr>{rows}</table></div>
<h2>Disponibilidad por capa</h2><div class="table-wrap"><table><tr><th>Capa</th><th>Estado</th><th>Confianza de inputs</th><th>Detalle</th></tr>{layers}</table></div>
<div class="links"><a href="summary.json" download>Snapshot JSON</a><a href="{stem}_analysis.xlsx" download>Excel</a><a href="{stem}_full_report.pdf">PDF · 24 páginas</a></div>
<p>La dispersión de modelos y la convergencia numérica no garantizan error predictivo del 2%. Cambia supuestos y recalcula desde Streamlit.</p>
<div class="meta">Snapshot SHA256: {escape(result['reproducibility']['snapshot_sha256'])}</div></main>
<script>document.querySelectorAll('nav button').forEach(b=>b.addEventListener('click',()=>{{document.querySelectorAll('nav button').forEach(x=>x.setAttribute('aria-selected','false'));b.setAttribute('aria-selected','true');document.querySelectorAll('.panel').forEach(p=>p.classList.toggle('active',p.id===b.dataset.tab));window.dispatchEvent(new Event('resize'));}}));</script></body></html>'''
