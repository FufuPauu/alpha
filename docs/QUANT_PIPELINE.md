# Investigación quant y conexiones externas

La pestaña **Gestor → Investigación** muestra el laboratorio económico, los métodos cuantitativos, el flujo de cuatro capas y las fuentes externas. Los experimentos conservan identificador de datos, fechas, versiones, fórmulas registradas antes de evaluar y artefactos JSON.

## Flujo causal de cuatro capas

La revisión `conditional-horizon-3` añade la familia `RESIDUAL_MLP`: tres redes
residuales entrenables con retropropagación y grafo de coactivaciones adaptado
de [MCMCneuro](../integrations/mcmcneuro/README.md). El entrenamiento usa
resultados maduros, características financieras y macro fechada; el grafo se
congela antes de validación y test. La adaptación del método original se ejecuta
por JSON en un proceso separado. Los modelos sin aprobar continúan fuera de
las compras. Reentrenamiento supervisado no equivale a razonamiento humano ni
a aprendizaje por refuerzo online.

El lote entero recibe una evaluación marginal en EUR a 21 sesiones. La media
de retorno aprobada, menos gastos simulados de ida y vuelta e impacto supuesto,
produce un resultado esperado condicionado al modelo. Se separan el escenario
prudente tras 1,64 errores estándar y la utilidad media-varianza incremental
frente al efectivo con retorno supuesto cero. La penalización de riesgo usa
las posiciones existentes y las otras compras simultáneas. Una compra puede
tener resultado esperado positivo y no justificar ampliar la exposición. Se
vuelve a comprobar antes del fill; si no hay predicción aprobada, el valor
esperado queda sin estimar y se conserva la identificación de política
heurística. No se convierte el descuento del DCF en retorno bursátil esperado.

El contexto cualitativo conserva argumentos favorables, objeciones y
condiciones que invalidarían la tesis, junto a documentos disponibles en la
fecha. Relaciona crédito/deuda e inflación/margen mediante hipótesis explícitas,
sin inventar exposición geográfica ni probabilidades narrativas. Esas hipótesis
no ajustan automáticamente retornos ni sustituyen una revisión documental.

1. Terminales causales de retornos, rangos, volatilidad, FFT/Haar y residuos SVD con ajustes sobre prefijos anteriores. RMT limpia la covarianza, sin afirmar que elimina todo el ruido económico. Hawkes exige eventos reales fechados: los cierres diarios y los cambios agregados de un precio del libro no se convierten en pedidos individuales.
2. Programación genética y búsqueda UCT/MCTS con AST acotado y un presupuesto predeterminado de 128 fórmulas. El CPCV reajusta las proyecciones dentro de cada partición purgada sobre las fórmulas elegidas en desarrollo. El test cronológico exterior queda separado. La GNN evalúa conexiones de correlación con signo ajustadas en entrenamiento y conserva las variables propias de cada activo. CVXPY o SciPy ensambla señales con pesos no negativos, regularización y penalización de costes.
3. HMM filtrado causal modula familias de reversión y momento. OU estima estabilidad y vida media de spreads, sin autorizar posiciones cortas en un mandato largo. La planificación multiperiodo emplea escenarios, covarianzas Ledoit–Wolf/RMT, Kelly fraccional, efectivo y límites. Un meta-alpha que falla el test cronológico exterior no llega a esa planificación.
4. Almgren–Chriss calcula una trayectoria ilustrativa de unidades enteras y respeta el ticket mínimo; no envía órdenes hijas sin datos de ejecución. El feedback distingue gastos observados en el simulador de impacto real. PPO exige rollouts de su propia política y verifica log-probabilidades; DQN exige transiciones suficientes. Ambos controladores son experimentales. El commit operativo conserva sus comprobaciones transaccionales de precio, tesis, efectivo, exposición y liquidez.

La aprobación exterior requiere mejorar al menos un 5% el error frente a retorno activo cero, al menos doce bloques de test no solapados y pasar DSR 0,95. Después siguen siendo necesarias las comprobaciones de universo histórico, datos y replay del libro. Estos umbrales son reglas de aceptación del proyecto, no probabilidades de beneficio.

El modo quant incorpora cointegración ADF/Johansen con FDR y hedge congelado, OU, HMM, Kelly, SVD/PCA, Almgren–Chriss, Hawkes, FFT/Haar, GRU, atención causal, LSTM, TCN, DQN y RMT. Las cuatro redes temporales estiman ajustes sobre los cuantiles históricos de cada activo. Los cuantiles de referencia se ajustan en entrenamiento y compiten con las redes en validación. El panel muestra la pérdida y cobertura en test, incluida una medición con ventanas sin solapamiento. El entorno DQN aplica el mismo coste de entrada al agente y a la referencia del 10 %. Factores públicos de French, referencias macro con vintage cuando hay acceso FRED, estado dinámico del negocio y estudios de catalizadores completan el contexto.

La validación de pronósticos reduce el tamaño efectivo de la muestra cuando se solapan intervalos mensuales. La publicación para el simulador requiere verificación del replay y evidencia de uso del pronóstico de la misma familia, cohorte y horizonte en el planificador.

## Compras y aprendizaje

Una posición con tesis pendiente se mantiene fija y continúa contando en los escenarios EUR. Si su precio y riesgo están completos, esa incidencia no bloquea compras independientes. La falta real de riesgo, precios o conciliación corporativa sí bloquea la cuenta. Se amplía el conjunto de candidatas a 48 y se permite solicitar actualizaciones cada quince minutos. La cola mantiene espacio para emisores nuevos y diversidad.

El calendario y el presupuesto del mandato siguen visibles, pero no imponen una exposición mínima al optimizador: una candidata elegible con cola adversa puede recibir cero. Las entradas, recompras después de venta y ampliaciones en caídas exigen sus propias evidencias y tramos. El aprendizaje de aciertos y errores usa resultados maduros, cohortes y ajustes acotados; no premia una compra por subir inmediatamente después.

## GS-Quant, TradingView y FinRL

| Integración | Implementado y conectado | Acceso pendiente / alcance |
|---|---|---|
| GS-Quant 1.6.35, Apache-2.0 | Volatilidad 63 sesiones, beta 126, drawdown y z-score sobre panel EUR archivado; unidades porcentuales convertidas a fracción | Marquee, datos, pricing remoto y riesgo institucional requieren cuenta y permisos. No se solicitan automáticamente. |
| `@mathieuc/tradingview` 4.1.2, ISC | Proceso Node separado, lecturas diarias acotadas, validación OHLC/fechas, metadatos y características espectrales sobre barras terminadas | Proyecto comunitario independiente. El símbolo solicitado puede resolverse en otro mercado: ambos se conservan. Sin cookies ni sesiones extraídas. No certifica precios ejecutables o permisos de datos. |
| FinRL 0.3.7, MIT | Entorno upstream `StockTradingEnv` y PPO de Stable-Baselines3; acción retrasada un cierre, límites al comprar, train/test cronológico y pesos JSON | Benchmark manual de CPU, 512 pasos por defecto y máximo 2048. No reproduce el libro fiscal completo. No se instala la pila completa de Ray, brókers y TA-Lib. |

Los motores Python viven en `.runtime/quant-integrations`, sin heredar los paquetes globales. El proceso del gestor no importa GS-Quant, Gymnasium o FinRL. Cada llamada tiene timeout; se limita a 16 activos y 512 observaciones. Node tiene heap de 96 MB. Se reserva la vía de control del trabajador para revisión y liquidación. La tarea diaria externa calcula diagnósticos locales; FinRL y las fuentes de red se solicitan explícitamente. La CPU de entrenamiento es transitoria y usa un hilo numérico.

```powershell
powershell -NoProfile -File scripts/setup_quant_integrations.ps1
.venv/Scripts/python.exe scripts/run_quant_integrations.py --finrl --tradingview-symbol NASDAQ:AAPL --book-symbol BTC-USD --output output/integrations.json
.venv/Scripts/python.exe scripts/run_quant_mode.py
.venv/Scripts/python.exe scripts/run_alpha_pipeline.py --budget 128
```

`GET/POST /api/portfolio/quant-integrations` consulta o encola el diagnóstico. `GET /api/portfolio/orderbook-coverage` detalla mercados, formato y requisitos. Los comandos de investigación no arrancan un escritor de órdenes ni reescriben análisis anteriores.

## Profundidad de mercado

No hay una categoría universal «nivel 4» ni una API pública para todo el mercado mundial. Se distinguen MBP (agregado por precio), MBO (pedidos visibles), profundidad retenida, mercado, antigüedad y continuidad. Ningún libro permite inferir toda la liquidez oculta.

La cobertura documentada incluye [Nasdaq TotalView](https://www.nasdaq.com/products/data/equities/nasdaq-totalview), [NYSE OpenBook](https://www.nyse.com/data-products/catalog/openbook-ultra), [CME MBO](https://www.cmegroup.com/articles/faqs/market-by-order-mbo.html), [Eurex EOBI](https://www.eurex.com/ex-en/technology/connection-fees), [LSE](https://www.londonstockexchange.com/equities-trading/market-data), [JPX FLEX MBO](https://www.jpx.co.jp/english/markets/paid-info-equities/realtime/index.html) y [HKEX FullTick](https://www.hkex.com.hk/Services/Market-Data-Services/Infrastructure/Overview?sc_lang=en). Son rutas de contratación y conectores pendientes, no conexiones concedidas por instalar librerías.

El conector público implementado captura un único producto Coinbase Level 2 durante unos segundos, conserva hasta 100.000 niveles internos y publica como máximo 500 por lado. Reconstruye snapshot y deltas, comprueba la secuencia de todos los mensajes del transporte, procesa borrados, rechaza precios inválidos/libros cruzados y exige resincronización tras huecos. Normaliza la precisión temporal variable compatible con Python 3.10. La captura queda inutilizable si la edad o la diferencia de relojes no permite verificar vigencia. No realiza suscripciones mundiales persistentes. La liquidez crypto nunca se asigna a una acción del mismo nombre ni autoriza ejecución.

## Verificación de esta revisión

Las pruebas completas se ejecutan mediante `scripts/verify_manager_revision.py` en PostgreSQL desechable. Incluyen conservación del libro, ausencia de compras forzadas, aislamiento de tesis pendiente, causalidad de terminales y splits, rechazo exterior, costes sin fills futuros, procedencia PPO, reconstrucción de profundidad y ejecución real de las librerías opcionales cuando están instaladas.

La ejecución registrada de 128 fórmulas sobre 495 observaciones y 16 activos produjo un superviviente de desarrollo. Su meta-modelo empeoró el error en el test exterior y solo tuvo cuatro bloques no solapados; fue rechazado. El benchmark inicial FinRL quedó en efectivo. Ninguno de estos resultados acredita alpha ni justifica modificar filtros para lograr compras.

Referencias: [GS-Quant](https://github.com/goldmansachs/gs-quant), [API comunitaria TradingView](https://github.com/Mathieu2301/TradingView-API), [FinRL](https://github.com/AI4Finance-Foundation/FinRL), [canales Coinbase](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-channels).

## Calibración sectorial y validación temporal

`quant-fit` ajusta una logística regularizada con Platt para estimar \(P(R_{t+k}>\theta)\), y una regresión Ridge sobre retorno excedente frente al promedio del sector para ordenar candidatas. Cada variable usa percentiles con empates dentro de sector y sesión. Se requieren tres observaciones de la variable para calcular su percentil. La salida conserva indicadores de ausencia. El umbral predeterminado es +2 % en 21 sesiones. Con OHLC compatible se entrena también una señal experimental de *take profit* primero, con barreras a dos ATR de 14 sesiones y tratamiento explícito de barras que tocan ambos niveles.

La selección usa walk-forward, Platt se ajusta en un tramo posterior al entrenamiento y se purga por fecha de vencimiento de la etiqueta con embargo de cinco sesiones observadas. El último bloque se reserva para el test. Hay un Purged K-Fold de desarrollo y una tabla de fiabilidad con frecuencias y recuentos fuera de muestra. Para influir en el gestor se requiere Brier inferior al modelo de frecuencia base, IC sectorial positivo, DSR ≥ 95 %, PBO CSCV ≤ 20 % y procedencia histórica documentada. Los modelos operativos caducan a los siete días. Más ensayos registrados aumentan la corrección del Sharpe. [Deflated Sharpe Ratio](https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf) · [Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf).

```powershell
.venv/Scripts/python.exe -m finding_alphas.cli quant-fit datos-pit.json --horizon 21 --threshold 0.02 --output calibracion.json
```

El JSON contiene `sessions`, `session_closes` con zona horaria, `membership` con `symbol`, `sector`, `start`, `end`, `available_at` y `exit_kind`, `feature_releases` con `symbol`, `feature`, `value`, `source` y `available_at`, y `bars` con OHLC ajustado en EUR por símbolo y sesión. En fundamentales usa `kind: "FUNDAMENTAL"`, `period_end`, `published_on` y, si existe, `accepted_at`. Con fecha de publicación sin hora, la disponibilidad comienza como pronto al día UTC siguiente. Marca `terminal: true` en la barra del evento de salida y registra sus ingresos económicos, incluido cero en una quiebra sin recuperación. `manifest` identifica `membership_source`, `price_source`, `cost_source`, `currency: "EUR"`, `price_basis: "ADJUSTED_TOTAL_RETURN"` y `delistings_included`. Para evaluar rentabilidad neta se requiere `round_trip_cost_fraction` por observación. `--publish` archiva los ensayos y publica el diagnóstico para el gestor local. El calendario y las declaraciones del proveedor se someten a controles de consistencia del panel.

El ensayo local reproducible `scripts/evaluate_archive_calibration.py` utiliza los expedientes y precios archivados del experimento público. Usa sector estático, costes supuestos de 40 pb por ida y vuelta y ejecución hipotética en el siguiente cierre. Sus miembros son supervivientes. Los resultados serán `SHADOW` o insuficientes para el uso operativo.

## Riesgo, fuentes y ejecución paper

- **Cartera.** Ledoit–Wolf estima la covarianza en EUR. El planificador Black–Litterman mezcla el equilibrio de capitalización de los candidatos con vistas aprobadas del mismo horizonte y su error. El optimizador limita a 25 % del NAV por sector. Aplica la banda beta 0,7–1,1 a la parte invertida si hay betas disponibles. La cartera puede aumentar efectivo para reducir riesgo. [Ledoit–Wolf](https://www.ledoit.net/Well-conditioned2004.pdf) · [Black–Litterman](https://rpc.cfainstitute.org/research/financial-analysts-journal/1992/faj-v48-n5-28).
- **Controles dinámicos.** Volatilidad objetivo anual del 12 % sobre las últimas 20 sesiones. Un CVaR diario del 2,5 % al nivel del 95 %, un drawdown intradía del 3 % o un drawdown acumulado del 8 % mantienen bloqueadas las compras durante el día y limitan la exposición a la mitad de la observada al activarse el control. Las reducciones requieren precio negociable y acciones corporativas conciliadas. El HMM de FRED reduce límites cíclicos y eleva efectivo en estados de estrés. Usa pendiente 10Y–2Y, high yield, VIX y un proxy de liquidez de la Fed. Sin clave FRED, el histórico descargado se utiliza con la fecha de recepción actual. [Series FRED](https://fred.stlouisfed.org/series/T10Y2Y) · [Balance de la Fed](https://fred.stlouisfed.org/series/WALCL).
- **Documentos.** El trabajador de evidencias descarga 10-K, 10-Q y los hechos y anexos de resultados publicados en EDGAR. `ALPHAS_DOCUMENT_API_KEY` y `ALPHAS_DOCUMENT_MODEL` habilitan la extracción JSON. El expediente conserva fecha, URL, hash, sección y cita verificable de cada hallazgo. Las alertas de dilución o anomalía contable se vuelven a comprobar en la transacción de compra. El calendario bloquea nuevas posiciones en los tres días anteriores a resultados cuando hay fecha disponible. [EDGAR](https://www.sec.gov/about/developer-resources).
- **Replay.** `broker_tariff` permite importar una tarifa trazable con comisión por acción, mínimos, máximos, costes de FX y financiación. Cada `market[symbol].execution_friction[date]` necesita `source`, `adv20`, `spread_fraction` y `daily_volatility`. El replay con tarifa admite hasta 1 % del ADV y spread máximo del 0,15 %, y guarda los costes por fill. El bootstrap móvil informa pérdida y drawdown al 99 % según los bloques observados.

El proceso IBKR usa un libro SQLite propio y las últimas decisiones del gestor. En una cuenta paper dedicada con moneda base EUR, activa la API de TWS/Gateway y configura `ALPHAS_IBKR_PAPER_ACCOUNT` con la cuenta `DU…`. El archivo de contratos es un JSON que asigna símbolo a `conId`. Usa el calendario de la bolsa de ese conjunto de contratos.

```powershell
.venv/Scripts/python.exe -m pip install -e '.[broker-paper]'
.venv/Scripts/python.exe -m finding_alphas.cli broker-paper --state .runtime/ibkr-paper.sqlite --contracts contratos.json --once
.venv/Scripts/python.exe -m finding_alphas.cli broker-paper --state .runtime/ibkr-paper.sqlite --contracts contratos.json --submit
```

La conciliación se ejecuta antes de enviar o modificar una orden. Compara posiciones por `conId` contra fills persistidos y detecta órdenes ajenas o envíos sin confirmar. Una discrepancia o fallo de API bloquea órdenes nuevas. Las órdenes `LMT` usan el midpoint, ajustan un tick una vez tras 60 segundos y se cancelan a los 120 segundos, con límite adverso de 0,10 % sobre el precio de decisión. El máximo ejecutado por contrato y sesión es el 1 % del ADV. Los fills y comisiones de IBKR se archivan con su divisa. El informe de sesión compara NAV paper y teórico y desglosa precio, comisiones y diferencia de FX. La conversión EUR usa el último minuto completo disponible y conserva importes nativos y faltantes. El informe identifica los flujos de efectivo sin conciliar. La duración de 3–6 meses se observa a partir del inicio efectivo del proceso conectado. [Órdenes IBKR](https://www.interactivebrokers.com/docs/tws-api/doc/orders/place-order) · [Ejecuciones y comisiones](https://www.interactivebrokers.com/docs/tws-api/doc/order-management/execution-details).
## Motores de investigación

**Métodos cuantitativos** alinea cierres en EUR mediante Polars cuando está disponible y limita la muestra a 32 activos y 512 sesiones. Busca paneles con suficientes fechas comunes, conserva el orden por fecha y emplea solo precios observados. NumPy ofrece una alternativa cuando Polars está ausente. TA-Lib muestra RSI, EMA, MACD y bandas de Bollinger. Statsmodels y SciPy cubren cointegración y contrastes, y Statsmodels y `arch` ajustan ARIMA y GARCH. Los pronósticos a un paso se comparan con referencias simples en un tramo cronológico posterior al ajuste.

PyPortfolioOpt estima la frontera de mínima varianza con covarianza Ledoit-Wolf. Riskfolio-Lib estima una cartera con aportaciones iguales a la varianza. Ambos usan como máximo 16 activos. Sus pesos se congelan antes del tramo de prueba y se comparan con la misma cartera equiponderada. El resultado representa comprar y mantener antes de gastos. Los motores se incluyen instalando `python -m pip install -e ".[quant]"` en el entorno de la aplicación. La versión de PyPortfolioOpt preserva la compatibilidad con el entorno de series temporales.

**Integraciones** muestra el estado de NautilusTrader, LEAN y VectorBT PRO. NautilusTrader 1.x se ejecuta en `.runtime/nautilus` con Python 3.13 y usa cierres en EUR normalizados, una unidad, señal calculada en el cierre previo y comisión simulada. Para reproducir el entorno, crea el venv con `uv venv --python 3.13 .runtime/nautilus` e instala `nautilus_trader==1.231.0` en su intérprete. Los resultados incluyen operaciones conciliadas y el valor final. El CSV del mismo ensayo se puede importar como datos personalizados de LEAN o como tabla de señales de otro motor. Su cabecera describe la sesión de ejecución, el cierre en EUR normalizado, la sesión que originó la señal y las unidades objetivo. El detector de LEAN busca un lanzador local o la ruta configurada en `ALPHAS_LEAN_LAUNCHER`. VectorBT PRO se detecta si está instalado en el entorno con licencia.

