# Finding Alphas: núcleo financiero y análisis por capas

La navegación vigente está descrita en [WORKSPACE_GUIDE.md](WORKSPACE_GUIDE.md).
La conexión Financial Hub y los controles actuales están en
[FINANCIAL_HUB_REVIEW.md](FINANCIAL_HUB_REVIEW.md).
La pantalla predeterminada es Acciones, que integra online, manual, JSON y demo.
Los seis tabs de la primera entrega descritos abajo son una descripción histórica.
Su entry point ahora delega en la vista unificada; no conserva otra pantalla de cálculo.

Actualización: la [segunda revisión](SECOND_REVIEW.md) incorpora acciones online,
warrants vanilla, Excel de 20 hojas y bot local. Sus cambios de interpretación
y ponderación prevalecen sobre la descripción de la primera entrega de abajo.

Esta entrega amplía el proyecto existente; conserva Streamlit, FastAPI, el
pipeline de investigación, Parquet/DuckDB y el Excel DCF. La auditoría previa está
en [IMPLEMENTATION_AUDIT.md](IMPLEMENTATION_AUDIT.md). La especificación maestra
es más amplia que esta entrega: el inventario de abajo distingue cálculo,
estimación, dato externo y métodos pendientes.

## Arranque

Desde la carpeta del proyecto, usando su entorno existente:

```powershell
.\.venv\Scripts\python.exe launcher.py --dashboard-only
.\.venv\Scripts\python.exe main.py --demo --exit-multiple 10
.\.venv\Scripts\python.exe -m pytest -q
```

Dashboard: http://127.0.0.1:8501. El módulo predeterminado es **Análisis por capas**.
Cada export también incluye `index.html`: vista interactiva del snapshot que
se abre localmente, con Plotly incluido y enlaces a JSON, Excel y PDF, sin servidor.
Seis pestañas, controles de inputs, resumen con gauge y football field,
escenarios, puente, sensibilidad, MC, quotes IV, macro/crédito, bots, validación
y descargas. El laboratorio comparte el núcleo para bonos, opciones, NAV y
P&L de cartera. La demo aparece marcada en UI, JSON, PDF y Excel.

Instalación nueva mínima:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-valuation.txt
```

`requirements.txt` conserva el stack ampliado existente. GARCH y regresión macro
HAC requieren opcionalmente `arch` y `statsmodels`, ya presentes en el entorno
verificado. No se descarga un modelo NLP pesado en segundo plano.

## Contrato común

```python
from config.valuation import ValuationConfig
from layers.contracts import AnalysisContext, LayerResult
from valuation.models import DCFAssumptions
from valuation.pipeline import analyze, export_analysis

ctx = AnalysisContext(
    assumptions=DCFAssumptions(...),
    config=ValuationConfig(equity_risk_premium=0.02),
    data={...},
    source="Analista / proveedor identificado",
    observed_at="2026-11-12T08:00:00+00:00",
    data_quality=0.7,
)
result = analyze(ctx)
folder = export_analysis(result)
```

Toda capa tiene la firma `run(ctx: AnalysisContext) -> LayerResult`.
El resultado contiene `layer`, `name`, `status`, `confidence`, `target_price`,
`metrics`, `warnings` y `methodology`. `status` es OK, SKIPPED o ERROR.
El contexto incluye el snapshot, configuración y resultados previos.
Para enchufar una capa nueva se registra su módulo en `valuation.pipeline.MODULES`
y su peso si aporta un precio. Los cruces se definen por campos y dependencias
explícitas, no leyendo frases de un mensaje.

```mermaid
flowchart LR
  Data[Datos y procedencia] --> Context[AnalysisContext]
  Context --> Core[financial_core]
  Core --> L3[Coste de capital L3]
  L3 --> L2[Fundamental L2]
  L2 --> L4[Incertidumbre L4]
  L2 --> L6[Escenario macro L6]
  Context --> Other[L0 L1 L5 L7 L8 y bots]
  L4 --> Validation[V01 a V10 y reconciliaciones]
  L6 --> Validation
  Other --> Validation
  Validation --> Ensemble[Confianza y pesos]
  Ensemble --> Views[Streamlit / API / JSON / Excel / PDF]
```

Las tasas se expresan como decimales: 2% = 0.02; 100bps = 0.01.
Las magnitudes de estados, deuda, caja y acciones deben ser compatibles:
si estados y acciones se expresan en millones, todas esas magnitudes usan millones.
El downloader usa cantidades absolutas de moneda y número absoluto de acciones.
El precio siempre es moneda por acción. La curva común usa factores de descuento
y cero efectivo anual. No se confunden yields par, yields continuos y YTM nominal.

## Inventario real

| Pieza | Implementado | Activación / límites |
|---|---|---|
| Núcleo | Instrument/Position, Decimal NAV, ACT/365F, ACT/360, 30E/360, curva DF log-lineal, CAPM/Hamada/WACC, FCFF, Gordon, bridge, P&L, VaR/ES | Curvas de una moneda; FX explícito. Instrument es identidad, no promesa de pricing para toda clase |
| L0 | Cinco dimensiones normalizadas, evidencia, justificación, origen/confianza | JSON documentado o agente externo; sin precio inferido arbitrariamente del score |
| L1 | 5–15 comparables únicos, sector/moneda/cap ±50%, cuartiles, EV/EBITDA, PE forward, EV/FCFF, PB, EV/ventas | `data.peers` y fundamentales positivos; universo proporcionado, sin base GICS licenciada |
| L2 | FCFF bear/base/bull, probabilidades configurables, Gordon y múltiplo, EV→equity, DDM 5+5+terminal, RI clean surplus | Financial Services activa RI y desactiva FCFF; DDM requiere dividendo y payout/madurez; múltiplo necesita input explícito |
| L3 | CAPM/Hamada y pesos objetivo coherentes, distribución 1000 draws, regresión FF5 opcional | Rf/ERP/Kd documentados; FF5 requiere datos alineados y primas esperadas; incertidumbres WACC son supuestos |
| L4 | 50k draws configurables, correlación PSD, rechazo de WACC≤g, percentiles, cola inferior, fragilidad, vueltas por SE, GBM P | General FCFF; incertidumbre asumida, NOL al PV base; GARCH opcional con `enable_garch` |
| L5 | BSM europeo, Greeks, IV Brent, límites, diagnóstico por strike, SVI opcional y Heston MC Q opcional | Quotes europeas y curva cero explícita; SVI sin garantía global/calendario; parámetros Heston suministrados, no calibración automática |
| L6 | Regímenes por reglas, Taylor nominal, escenario adverso DCF, OLS/HAC opcional | Macro proporcionada; no llamar probabilidad a una heurística. Probabilidad externa exige procedencia |
| L7 | HistGradientBoostingRegressor, expanding-window con purga por fin de etiqueta, RMSE/IC, Altman y Beneish completos | Dataset PIT resuelto; features y labels suministrados. Sin dataset, scores contables no se presentan como ML |
| L8 | Bonos regulares, dirty/clean/accrued, YTM, duración, DV01, convexidad, z-spread, hazard aproximado y Merton calibrado | Contratos/precios/curva; sin discovery TRACE ni valoración callable/OAS |
| Bots 1–6 | Consenso, NLP suministrado, insiders, short interest, actividad OTM, narrativa macro y agregador | Consenso/short se alimentan de Yahoo; otros necesitan evidencia/servicio. Volumen/OI no prueba dirección ni smart money |
| Validación | V01–V10, nodo→capas explícito, SKIPPED con motivos, reconciliación bridge/PV, convergencia MC | Se preserva diferencia entre FAIL y WARNING. V02 no impone incorrectamente WACC>Kd |
| Confianza | Pesos por datos/confianza/nodos, rating, overrides contables/recesión y cobertura | L2/L4/L6 están correlacionadas. La dispersión P10–P90 no se llama IC predictivo. Subjetividad ≤peso máximo configurado |
| Salidas | CLI, API v1, dashboard 6 tabs, laboratorio, JSON snapshot, HTML offline, Excel y PDF 24 páginas | PDF es informe técnico de auditoría; tablas amplias y series completas quedan en JSON/Excel. Sin PNG automático por falta de rasterizador |

## Qué se corrigió en el motor anterior

- Caja sumada dos veces en equity y sensibilidad.
- Terminal Gordon descontado a mitad del último año: ahora el TV a cierre se
  descuenta al cierre; mid-year solo afecta a los flujos explícitos.
- D/E objetivo usado para beta pero no para pesos WACC.
- Modo real que no convertía ni comprobaba los flujos: se rechaza con mensaje
  explícito hasta contar con una previsión real coherente.
- Dilución TSM que podía disminuir acciones básicas por exceso de proceeds.
- Fuente de datos deducida erróneamente del número de filas.
- Fallback a sintéticos oculto: ahora es opt-in y conserva `data_source`.
- Extractor DCF antiguo: deja de estimar EBIT como EBITDA×0,85, generar drivers
  SaaS inventados o rellenar cotizaciones/deuda/acciones ausentes con una demo.
  Comparte downloader y contratos; escala todos los importes y acciones juntos.
  Un error de extracción conserva los inputs anteriores y muestra el fallo.

El endpoint legacy `/api/valuation/ingest` ahora exige inputs explícitos: ingresos,
caja, deuda, market cap, beta, precio, acciones, `growth`, `ebit_margin`, Rf, Kd,
ERP, tax_rate, g_terminal, da_pct_sales, capex_pct_sales, nwc_pct_sales y nwc0.
`units` vale `absolute` (default) o `millions`; precio y tasas no se escalan.
Los ceros son datos válidos y no disparan valores por defecto. Los CSV aceptan
arrays JSON en las columnas growth/ebit_margin. Este rechazo de entradas
incompletas es intencional para evitar precios calculados desde datos inventados.

APV/EVA históricos permanecen accesibles como diagnósticos de la herramienta
anterior; no se usan como estimadores independientes del ensemble LAS.
APV necesita política de deuda y escudo terminal para una equivalencia completa;
EVA requiere reconciliar capital y reinversión terminal con el DCF.

## ERP 2%, error numérico y comprobaciones

El 2% solicitado es la ERP configurable por defecto. Se compara automáticamente
con 5,5% a igualdad de demás supuestos. Menor ERP implica menor Ke/WACC y suele
elevar el DCF. Cambiarla no mejora por sí mismo la precisión del modelo.

Hay tres controles diferentes:

1. Reconciliaciones deterministas bridge/PV con tolerancia de 1e-10 relativa.
2. Monte Carlo aumenta draws hasta tres vueltas si la SE de la media supera 2%.
   Se exporta cada vuelta, aceptados, rechazados y criterio de convergencia.
3. Validación financiera cruzada y shocks de supuestos, con umbrales propios.

Ninguno mide un error predictivo de valoración del 2%. Eso exige observaciones
externas, cobertura de intervalos y validación temporal fuera de muestra.

## Datos reales y fallos

```powershell
.\.venv\Scripts\python.exe main.py --ticker AAPL --rf 0.04 --kd 0.055
.\.venv\Scripts\python.exe main.py --input results\RUN\summary.json
.\.venv\Scripts\python.exe main.py --research --provider synthetic
```

`--rf` y `--kd` son supuestos del analista, no rendimientos observados. Sin `--rf`,
se intenta FRED DGS10 solo para USD y con `FRED_API_KEY`. Para otra moneda hay que
proporcionar su Rf. DGS10 no se reutiliza como curva cero de opciones/bonos.
Si falta Kd, el downloader usa Rf+200bps como estimación visible; la UI pide Kd.

Yahoo devuelve snapshots actuales: nunca se reconstruye un backtest de
fundamentales con ellos. La cache tiene TTL 24h, hash de ticker, escritura
atómica y reintentos acotados. Cache caducada baja confianza a 0.2; falta total
devuelve ERROR. No hay sustitución por datos inventados.

Las proyecciones automáticas usan reportes y crecimiento del proveedor como
punto de partida. No suplen previsiones del analista. Deuda contable como proxy
de mercado, impuestos, leases, minorías, pensiones y dilución requieren revisión.
Si faltan campos esenciales o los cierres no coinciden, se exige conciliación.

## Inputs adicionales y firmas

Consultar `GET /api/v1/analysis/example` para el contrato completo reproducible.
`python main.py --demo` genera un `summary.json` con todos los inputs del ejemplo.

| Clave `data` | Esquema mínimo |
|---|---|
| qualitative | `scores` con moat, management, esg, competitive_dynamics, regulatory_safety en [0,1]; sources, summary, confidence |
| peers | lista con symbol, sector, currency, market_cap y múltiplos de la tabla anterior |
| discount_curve | DiscountCurve(times, factors, currency); JSON se reconstruye automáticamente |
| options | lista strike, time_years, kind, bid, ask, exercise_style='european'; dividend_yield opcional |
| dcf_correlation | matriz 4×4 PSD: growth, margin, WACC, g terminal |
| ff5 | factors N×5, excess_returns N, expected_annual_premiums 5 |
| macro | gdp_growth, pmi, yield_spread, inflation, output_gap, neutral_real_rate; probabilidades con probability_model_source |
| macro_regression | features N×K, returns N, hac_lags, source |
| ml_dataset | features, targets 12m simples, feature_dates, target_end_dates, current_features, prediction_date |
| accounting.altman | applicable_public_manufacturer, total_assets/liabilities, working_capital, retained_earnings, ebit, market_equity, sales |
| accounting.beneish_indices | DSRI, GMI, AQI, SGI, DEPI, SGAI, TATA, LVGI |
| bonds | contract de FixedBond, dirty_price, identifier, recovery opcional |
| merton_inputs | equity, debt_face, equity_vol, time; measure Q explícita |
| bots | consensus/news/insiders/short/options_flow/macro_narrative; cada input con source |

Las etiquetas ML terminan antes de `prediction_date`, que no puede superar la
fecha de observación del snapshot. Cada fold entrena solo con etiquetas resueltas
antes de predecir. La procedencia PIT real de las features debe preservarse en la
fuente: ninguna validación puede recuperar timestamps perdidos.

El adaptador externo usa `RESEARCH_AGENT_URL` HTTPS y
`RESEARCH_AGENT_TOKEN` opcional, leídos de entorno. Contrato:
`POST {task: str, evidence: object} -> object`. En `data.external_research`,
`enabled=True` y evidencia en qualitative/news/macro_narrative activan la llamada.
No se implementa un proveedor OpenAI/Anthropic específico ni se afirma que esté
conectado. Resultados inválidos se rechazan por las capas. Los secretos no se
exportan. Una reproducción exacta usa la evidencia ya exportada y deja
`external_research.enabled=False` para no volver a consultar un modelo cambiante.

## API

```text
POST /api/v1/analysis          snapshot completo, o {"demo": true}
GET  /api/v1/analysis/example snapshot ilustrativo del contrato
POST /api/v1/analysis/pdf      mismo input → PDF
POST /api/v1/analysis/excel    mismo input → Excel
```

La API conserva los endpoints anteriores. Arranque por defecto limitado a
loopback mediante launcher. Antes de exponerla a Internet hacen falta
autenticación, límites de recursos/peticiones y política de acceso; no se ha
publicado ningún servicio ni configurado ejecución de órdenes.

## Pendiente de la especificación maestra

Prioridad 1: estados PIT/revisiones y calendario de publicación, conciliación de
deuda/leases/dilución, estimación ERP multi-método con inputs del analista,
universo comparable trazable, calibración de intervalos y backtest externo.

Prioridad 2: HMM macro calibrado, calibración Heston, superficie sin arbitraje
calendario, pricing americano/dividendos discretos y opciones exóticas, bonos
fechados/stubs/callables, curvas bootstrapped multi-moneda y crédito completo.

Prioridad 3: conectores específicos para earnings calls, NewsAPI/FinBERT,
SEC/CNMV Form 4, TRACE/CDS y flujos de opciones con clasificación de operaciones;
dependen de licencias, credenciales y cobertura. No se declaran conectados
porque exista una interfaz. FF5 y ML avanzados necesitan datasets PIT adecuados.

Prioridad 4: rentabilidad neta de fondos, look-through completo, derivados
multi-activo, ejecución/bróker real, seguridad multiusuario y optimización a
escala. Los archivos legacy vacíos no se cuentan como implementados.

## Validación ejecutada

La base tenía 10 tests. La ampliación cubre benchmarks BSM, paridad y Greeks por
diferencias finitas; bono a par, YTM, duración y monedas; Merton con parámetros
conocidos; cash bridge, terminal, MC sin incertidumbre para tres convenciones;
replay; seis bots; overrides; cache/fallos; purga temporal ML; PDF 24 páginas,
Excel, API y navegación/ejecución manual de Streamlit. Ver
`docs/VALIDATION_RESULTS.md` para el resultado final de la sesión.
