# Financial Hub, cálculo y controles

## Conexión y procedencia

El proveedor solicitado es **https://financial-hub.es/**, distinto de Finnhub.
No se usa un token Finnhub ni se necesita una clave para esta integración.

`data/financial_hub.py` lee los snapshots JSON que Financial Hub incluye en sus
páginas HTML públicas. No ejecuta JavaScript, reutiliza credenciales ni consulta
endpoints privados. No se encontró una API pública documentada para terceros.
La compatibilidad depende del esquema de la página; un cambio o un error genera
UNAVAILABLE/SCHEMA_CHANGED/INVALID_DATA, sin inventar observaciones.

Hay caché de cinco minutos, timeouts, tamaño limitado y allowlist de dominio y
rutas. Solo se aceptan portada/screener y fichas `/stock/ISIN`, con `listingId`
numérico opcional. Las redirecciones no se siguen. Ticker, mercado, moneda y
hora deben ser comparables antes de contrastar precios. Un dato futuro, antiguo,
de otra moneda o mercado no obtiene PASS. El umbral de revisión del precio es
1%, una regla operativa y no una probabilidad de exactitud.

En Acciones puedes introducir una ficha Financial Hub o abrirla desde Mercados.
Por defecto se contrasta con Yahoo. Si marcas explícitamente adoptar el precio,
se exige conciliación de identidad/moneda/mercado/tiempo, se conserva el precio
Yahoo original y se reescala la capitalización usada por WACC. Las cuentas siguen
procediendo de Yahoo y, cuando se solicita, del contraste SEC. No se convierten
ratios públicos TTM ni fechas distintas en estados contables anuales equivalentes.

La fuente subyacente de Financial Hub no se presume independiente de Yahoo.
Dos portales coincidentes no equivalen necesariamente a dos mediciones independientes.
Algunos apartados financieros del portal cargan otros datos dinámicamente: esta
entrega no afirma extraer todo su catálogo ni los estados que no están en el snapshot.

## Interfaz

- Mercados: índices internacionales, movimientos de España/EE. UU., agenda y
  filtros por empresa, ticker, ISIN, país y variación sobre la captura de portada.
  La lectura verificada devolvió 12 índices y 50 acciones; el contenido varía.
  El screener se identifica como parcial, sin atribuirle todo el universo del portal.
- Acciones: ficha, previsiones, nueve capas, fuentes, revisión y descargas reunidas.
- Warrants: contrato, precio/escenarios, riesgo, cascada matemática y procedencia.
- Comparador: hasta cuatro análisis guardados, supuestos y valoración relativa,
  con descargas individuales. Los precios en distintas monedas no se suman.
- Otros instrumentos y Backtesting conservan el núcleo compartido existente.

La organización sigue el patrón de exploración y ficha de activo de Financial Hub.
No se afirma equivalencia de todas sus funciones ni se reutilizan sus logos/código.
El catálogo completo se enlaza como fuente. La revisión visual por navegador quedó
bloqueada porque el control de escritorio no pudo verificar la URL; las rutas y
estados se verificaron con Streamlit AppTest, incluido Mercados → Acciones.

## Cascadas matemáticas

La cascada de acciones se añade a V01–V10 y a los controles existentes. Recalcula
pesos WACC/escudo fiscal y, para bear/base/bull, comprueba longitud/finitud de
vectores, identidad FCFF, cada valor presente, Gordon con g de su escenario,
terminal a cierre y equity por acción con acciones diluidas. Un fallo crítico
bloquea el target consolidado. Los controles no aplicables quedan SKIPPED.

La cascada de warrants verifica límites de no arbitraje, Greeks finitos, paridad,
FX/cobertura, put-call parity europea, convergencia americana, valor de ejercicio,
monotonicidad por spot, P&L al ask y repricing de IV. Los fallos críticos impiden
entregar el resultado. WARNING/SKIPPED no se convierten en PASS.

El árbol CRR descuenta cada paso con la curva completa, en lugar de aplanarla al
tipo de vencimiento. Compara 500/1000/2000 pasos cuando son numéricamente
admisibles; una discretización no convergente se señala para revisión. Las
primas calculadas se reutilizan dentro del análisis para evitar recálculos iguales.
Una IV americana en el valor de ejercicio inmediato puede no ser identificable:
no se entrega una raíz arbitraria como si fuera una estimación única.

Los controles verifican coherencia matemática bajo el modelo; no validan crédito
del emisor, ejecución, documentación de emisión ni una probabilidad de ganar.
Turbos, barreras, inline, quanto y warrants corporativos dilutivos siguen fuera
del contrato vanilla soportado.

## Potencia numérica, escenarios y predicción

Monte Carlo trabaja en bloques y continúa el RNG al ampliar muestras, sin volver
a calcular los draws de rondas anteriores. Evalúa convergencia de la media y
del error numérico de P05/P50/P95. La correlación es un supuesto salvo evidencia
aportada. Hay normal y Student-t multivariante normalizada antes de limitarla
a ±6 desviaciones: el recorte mantiene momentos finitos cuando el crecimiento
se compone durante muchos años. Las correlaciones/varianzas realizadas cambian
con recorte y rechazo; no se presenta como una calibración histórica.

En una medición local del núcleo de muestreo normal, 500.000 draws con bloques
de 8.192 utilizaron 7,75 MiB de memoria rastreada y unos 0,10 s; con bloques de
65.536 fueron 34,06 MiB y unos 0,16 s. Excluye ingestión, capas adicionales,
cuantiles, interfaz, informes y LLM. No es una garantía de latencia general.

Además de los doce stresses, se calcula sensibilidad separada de crecimiento,
margen, WACC y g, y reverse DCF: qué desplazamiento paralelo de crecimiento o
margen permitiría justificar el precio manteniendo lo demás fijo. Las búsquedas
tienen rangos explícitos y pueden devolver cero/varias raíces; no son previsiones
ni pruebas de unicidad global.

ML utiliza bloques de test walk-forward, purga de etiquetas y comparación con
media histórica y retorno cero. El bootstrap usa bloques ligados al solapamiento
de horizontes. Si no hay suficientes bloques independientes o no se demuestra
mejora de MAE, el modelo no aporta un precio al ensemble. OOS_CANDIDATE sigue
siendo evidencia interna, pendiente de validación externa y de costes operativos.
No se ha demostrado una mejora de predicción real por añadir estas pruebas.

El redactor local recibe además discrepancias, reverse DCF y validación predictiva
cuando existen. La prosa permanece experimental, separada del target y pendiente
de revisión semántica. No se crean noticias ni opiniones de analistas ausentes.

## Excel y limpieza

Se mantienen Excel de 20 hojas para acciones y 3 para warrants. Incluyen las
cascadas y, en acciones, la conciliación Financial Hub. La generación verifica
integridad ZIP, hojas obligatorias, errores cacheados y números no finitos antes
de ofrecer la descarga. Esto se complementa con el recálculo nativo en Excel.

La consulta AAPL real completó conciliación Financial Hub/Yahoo y generó un Excel
con 20 hojas, sin errores de fórmula al recalcular en Microsoft Excel. La diferencia
de DCF frente a Python fue aproximadamente 1,7e-13. Warrants también se comprobó
en Excel: P&L, cantidades, tres hojas y aviso de inputs modificados.

Se eliminaron 173 archivos que solo contenían `Placeholder module.` y carecían
de referencias AST/textuales detectadas. `docs/CODE_INVENTORY.json` registra
rutas y hashes; `scripts/audit_repository.py` permite repetir la auditoría.
Los módulos funcionales y `__init__.py` se conservaron. El análisis estático no
prueba todos los posibles usos dinámicos externos. Las pantallas heredadas DCF
y por capas ahora delegan en el espacio unificado. Se eliminó el generador Excel
snapshot duplicado, conservando el entry point de exportación existente.

La prueba de código se complementa con tests de corrupción deliberada: precios,
flujos, fechas/mercados/monedas incompatibles, error de fórmula en XLSX y ausencia
de ventaja predictiva. Superarlos no certifica todos los escenarios financieros
posibles; identifica explícitamente el alcance y los límites de la comprobación.
