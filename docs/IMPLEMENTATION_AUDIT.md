# Auditoría y plan de integración · 12 noviembre 2026

La base es Python 3.10+, Streamlit, FastAPI, NumPy/pandas y almacenamiento
Parquet/DuckDB. `main.run_pipeline` ejecuta investigación de momentum;
`valuation.engine.value_model` y `valuation.excel_export` proporcionan DCF y Excel.
El dashboard y la API ya llaman a ese motor. No se reemplaza esta arquitectura.

La línea base ejecutada es **10 tests aprobados**. Una búsqueda inicial encuentra
180 archivos con marcadores de implementación pendiente, `pass` o
`NotImplemented`; este recuento no significa 180 motores terminados ni 180 errores.
Gran parte de ML, derivados, macro, riesgo y PDF estaba vacía. No hay Git accesible
en PATH en esta sesión. `requirements.txt` mezcla dependencias esenciales y
opcionales sin fijar versiones; se añade una instalación mínima para valoración.

Defectos prioritarios encontrados: doble suma de caja en equity y sensibilidad;
capitalización terminal a mitad del último año; reapalancamiento con D/E objetivo
pero WACC con pesos actuales; modo real que no convertía flujos; datos sintéticos
de fallback sin procedencia inequívoca; fuente inferida por número de filas.

## Dependencias y aceptación

`data → AnalysisContext → financial_core → L3 → L2 → L4/L6 → V01..V10 → confianza`

L0/L1/L5/L7/L8 usan el mismo contexto. Bots consumen evidencia, sin ejecutar
operaciones. Streamlit, CLI, API y reportes consumen el mismo resultado serializado.

1. Núcleo: curvas, convenciones, CAPM/WACC, bridge, instrumentos, BSM, bonos,
   Merton, NAV y P&L. Aceptación: benchmarks e invariantes independientes.
2. Capas: algoritmos ejecutables y ausencia de inputs visible como SKIPPED.
   No identificar SKIPPED con PASS. No inventar conexiones o precios.
3. Cruces: 10 nodos, dependencias explícitas, alertas diferenciadas de errores.
   WACC menor que Kd no es por sí solo un error: el escudo fiscal puede causarlo.
4. Confianza: penalización por capa, cobertura explícita, overrides, sin confundir
   dispersión entre modelos con intervalos estadísticos calibrados.
5. Visual y reportes: seis pestañas, inputs editables, demo marcada, JSON/Excel/PDF,
   evidencia y metodología visibles. Comprobar Streamlit con AppTest.

## Datos y límites

Yahoo es una fuente minorista que puede fallar o revisar fundamentales;
sus snapshots actuales no son un histórico point-in-time. No se usan para
backtests de fundamentales. Rf externo opcional FRED; DGS10 es un rendimiento
par aproximado para CAPM, no una curva cero para bonos/opciones. Otras divisas
necesitan un Rf y una curva de su moneda proporcionados por el analista.

La ERP del 2% es un supuesto solicitado. Los checkpoints no justifican reducir
la ERP ni garantizan una precisión predictiva del 2%. Se compara con 5,5% y
se mide por separado error numérico de simulación, sensibilidad y cobertura.

Referencias metodológicas: https://pages.stern.nyu.edu/~adamodar/New_Home_Page/background/valintro.htm
y https://quantlib-python-docs.readthedocs.io/en/latest/termstructures/yield.html .
