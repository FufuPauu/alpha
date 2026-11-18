# Finding Alphas

Terminal local de investigación financiera con un núcleo compartido para
acciones, valoración, riesgo, carteras y warrants vanilla.

La [revisión de integridad de información](docs/INTEGRIDAD_DE_INFORMACION.md)
documenta el patrimonio consolidado, los históricos SEC contrastados y la
diversidad de investigación entre cotizaciones.

El [gestor cloud](docs/GESTOR_CLOUD.md) ejecuta rondas programadas en GitHub
sin depender del PC; mantiene un libro privado único y sincroniza la terminal.

La [guía de cotizaciones y carteras](docs/COTIZACIONES_Y_CARTERAS.md) explica
la búsqueda alternativa, el recorrido completo por país, la selección de
empresa/bolsa, los decimales con coma y las carteras con efectivo y FX histórico.

La [revisión del coste de capital y Monte Carlo](docs/COSTE_CAPITAL_Y_CALIBRACION.md)
incorpora contrastes públicos sectoriales y de crédito, sensibilidades WACC
explícitas y errores históricos calculados cronológicamente. Convergencia
numérica y validación predictiva se muestran por separado.

La terminal online usa ERP documentado por país (el 2% sigue disponible como
supuesto manual), distingue candidatas provisionales y tesis validadas por
revisión documental, y busca desde cero con amplitud configurable. La
[guía de búsqueda](docs/CALIDAD_Y_BUSQUEDA.md) detalla fuentes, límites y revisión.

La [revisión V5](docs/REVISION_V5.md) documenta la corrección de sesgos de
anticipación, las comprobaciones matemáticas y el alcance de los datos.
La [auditoría de 100 riesgos](docs/AUDITORIA_100_PUNTOS.md) distingue fallos
corregidos, controles existentes y limitaciones pendientes.

El [gestor simulado](docs/GESTOR_SIMULADO.md) incorpora un libro de 25.000 EUR,
reserva fiscal, política sectorial, seguimiento local de listas y dossier de
fármacos con fuentes primarias. Está en fase de investigación y alertas;
las compras autónomas y el aprendizaje de estrategia siguen pendientes.

La [guía de búsqueda y calidad](docs/CALIDAD_Y_BUSQUEDA.md) explica el screener
regional de Financial Hub, los 62 criterios compartidos con Acciones, los
diagnósticos cuantitativos, la revisión de evidencias y los informes ampliados
hasta 30 páginas. La búsqueda distingue universo, presupuesto de investigación y
finalistas; filtra por sector, cuentas, riesgo y Monte Carlo del núcleo compartido,
reemplaza candidatas insuficientes y ofrece PDF/Excel desde el ranking.
La cobertura observada se muestra sin convertir carencias
en aprobaciones ni forzar compras por cuota.

## Abrir sin CMD

Haz doble clic en **Finding Alphas - PLAY** en el escritorio, o en
**PLAY Finding Alphas.lnk** dentro de esta carpeta. También sirve
[Abrir Finding Alphas.vbs](Abrir%20Finding%20Alphas.vbs).

La terminal usa [http://127.0.0.1:8517](http://127.0.0.1:8517).
El lanzador inicia el servidor con `pythonw` en segundo plano y abre el navegador;
no requiere escribir comandos. Si falla, muestra un mensaje y guarda el diagnóstico
en `.cache/launcher/terminal.log`.

Dentro de la aplicación, **Guía y recorridos** explica cómo analizar una empresa,
tasar un warrant, interpretar las probabilidades, comparar carteras y descargar
los resultados. Incluye el catálogo de los 100 riesgos con filtros y evidencias.

### Primera instalación desde GitHub en Windows

Requiere Python 3.10 o posterior. Desde la carpeta clonada:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-valuation.txt
.\.venv\Scripts\python.exe scripts/create_shortcuts.py
```

Después, abre **Finding Alphas - PLAY** o **Abrir Finding Alphas.vbs**.
Los accesos `.lnk` se generan en cada ordenador; no se distribuyen accesos con
rutas de otro equipo. La instalación completa de `requirements.txt` es opcional
y añade librerías de experimentación que la terminal básica no necesita.

Alternativa con Docker: `docker compose up --build -d`, y abrir
[localhost:8517](http://127.0.0.1:8517). El puerto se publica solo en loopback;
no es un despliegue público con autenticación multiusuario.

Para ejecutar las regresiones: instalar `requirements-dev.txt` y ejecutar
`python -m pytest -q`. El workflow de GitHub ejecuta las mismas pruebas sin
necesitar claves de proveedores ni cotizaciones en directo.

## Qué está integrado

La [revisión V4](docs/RESEARCH_WORKBENCH_V4.md) integra búsqueda del subyacente,
tasación de warrants con comparación de modelos y probabilidades definidas,
PDF visual de 14 páginas y ZIP con todas las parejas/tríos de comparación.

- Monitor Financial Hub, búsqueda por empresa/mercado e historial persistente de análisis.
- Estados anuales Yahoo/Financial Hub conciliados por periodo, moneda y unidades; fuentes y linaje por campo. Cotización con su fecha real, no una promesa de tiempo real.
- CAPM/WACC; FCFF bear/base/bull con conductores anuales; Gordon y múltiplo de salida explícito; bridge EV→Equity; DDM multietapa y Residual Income para financieras cuando hay datos.
- Riesgo histórico, VaR/ES, drawdown y evaluación fuera de muestra. La incertidumbre del DCF se separa de escenarios bursátiles de corto plazo.
- Matrices de correlación/covarianza, shrinkage Ledoit-Wolf, autovalores, contribuciones al riesgo y frontera long-only. Sin series FX no se agrega riesgo entre divisas.
- Warrants bancarios vanilla: BSM europeo y árbol americano con refinamiento, Greeks, IV cuando está identificada, bid/ask manual, escenarios, payoff y controles.
- Excel con fórmulas de valoración, JSON, PDF, PNG de gráficos y archivos GeoGebra `.ggb` 2D/3D desde el mismo snapshot. Un análisis incompleto permite descargar sus datos Excel/JSON y explica por qué no emite valoración.
- Revisión subjetiva opcional con modelo local y evidencias; no se sustituye por texto preescrito ni modifica las valoraciones. Las seis evaluaciones del pipeline no equivalen a seis analistas autónomos.

La ERP inicial de **2% es un supuesto editable**, comparado con 5,5%; no significa
error predictivo del 2%. Las fuentes gratuitas pueden fallar o discrepar. La referencia
visual es una terminal profesional; no existe equivalencia de cobertura, infraestructura,
seguridad certificada ni datos licenciados con Bloomberg.

Los controles verifican identidades, estabilidad y coherencia interna. No certifican
los estados contables ni garantizan precios futuros. El universo de portada es parcial.
Warrants turbo, barrera, quanto y dilutivos necesitan modelos distintos y se rechazan.

La [revisión técnica actual](docs/REVISION_TECNICA_2026-11-13.md) documenta fuentes,
correcciones, pruebas y límites. El [inventario](docs/CODE_INVENTORY.json) conserva
los archivos retirados y sus hashes. La interfaz Streamlit previa y el pipeline de
backtesting se mantienen como consumidores compatibles del núcleo común.

## Instalación y comandos opcionales

En otro equipo: Python 3.10+, crear `.venv` e instalar
`requirements-valuation.txt`. Para regenerar los accesos de Windows, ejecutar
`scripts/create_shortcuts.py`. El arranque habitual es el acceso PLAY.

`python launcher.py` abre la terminal. Para compatibilidad:
`python launcher.py --legacy-streamlit`; API aislada:
`python launcher.py --api-only`. La documentación API está en `/docs`.


## Main Commands

Run a complete illustrative layer analysis:

```powershell
python main.py --demo --exit-multiple 10
```

Real snapshot with explicit analyst assumptions (rates in decimals):

```powershell
python main.py --ticker AAPL --rf 0.04 --kd 0.055
```

Informe completo con contraste SEC, horizonte de 8 años y opinión generativa local:

```powershell
python main.py --ticker AAPL --rf 0.04 --kd 0.055 --years 8 --exit-multiple 10 --cik 320193 --bot
```

El modelo local ya está instalado en este workspace. En otra máquina:
`python scripts/setup_local_analyst.py` (aprox. 4,7 GB, sin API de pago).
El proceso se inicia en loopback y se cierra al terminar. La narrativa es
interpretación no certificada; no modifica los precios y se rechaza si falla
la validación de citas o contradice ciertas relaciones matemáticas verificables.

Preserved alpha research pipeline, with explicit illustrative data:

```powershell
python main.py --research --provider synthetic
```

Reproduce an exported analysis with `python main.py --input path/to/summary.json`.
Run validation with `python -m pytest -q`. Missing external evidence appears as
`SKIPPED`; failing downloads never silently become observed market data.

Run only the API:

```powershell
python launcher.py --api-only
```

Run only the dashboard:

```powershell
python launcher.py --dashboard-only
```

## API Highlights

- `POST /api/v1/analysis`: shared layer engine (snapshot or `{"demo": true}`).
- `POST /api/v1/research/company` y `/company/excel`: empresa online e informe completo.
- `POST /api/v1/research/warrant`: contrato vanilla bancario y escenarios.
- `GET /api/v1/analysis/example`: reproducible illustrative input schema.
- `POST /api/v1/analysis/pdf` and `/excel`: exports of the same analysis.

- `POST /api/pipeline/run`: run the pipeline synchronously.
- `POST /api/pipeline/jobs`: submit a background run.
- `GET /api/pipeline/jobs/{job_id}`: inspect job status/result.
- `GET /api/runs/latest`: read the latest persisted summary.
- `GET /api/runs`: list persisted run summaries.
- `POST /api/valuation/ingest`: ingest valuation inputs.
- `GET /api/valuation/excel`: download the latest DCF workbook.

Pipeline artifacts are written under `reports/pipeline_run`.
