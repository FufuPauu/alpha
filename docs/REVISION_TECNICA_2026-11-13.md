# Revisión de fuentes, cálculo y archivos — 13 de noviembre de 2026

Esta revisión documenta lo comprobado en el código y con consultas públicas. No certifica datos de emisores, capacidad predictiva, igualdad con un terminal Bloomberg ni disponibilidad permanente de un proveedor.

## Fuentes y coherencia

| Módulo | Papel | Límite conservado |
|---|---|---|
| `data/fetcher.py` | Cotización Yahoo, historial ajustado de hasta diez años, estados anuales y caché con TTL | El beta publicado no describe aquí su benchmark/ventana. Un fallo no genera observaciones sintéticas. Una caché caducada conserva su estado. |
| `data/hub_api.py` | Consultas GET anónimas a los endpoints públicos que utiliza Financial Hub: búsqueda, estados FY, estimaciones e histórico | Adaptador con origen/rutas restringidos. No usa claves, cookies ni cuentas. No es una API contratada; un cambio de esquema o restricción del proveedor exige revisión. |
| `data/financial_hub.py` | Lectura de la portada y las fichas públicas; contraste de cotizaciones | No copia ni ejecuta el JavaScript del proveedor. La portada es un universo parcial, no un screener completo. Dos cotizaciones de fechas/mercados distintos no se validan entre sí. |
| `data/company_data.py` | Selección de una cohorte financiera y complemento solo con periodos/divisas compatibles; linaje por campo | Los cierres fiscales separados hasta siete días solo se concilian con al menos dos importes independientes idénticos. No suma balances de emisores, monedas ni años diferentes. |
| `data/forecast_inputs.py` | Proyecciones explícitas, consenso consecutivo fechado y calibración pareada de crecimiento/margen | Un dato futuro estimado no se etiqueta como realizado. Se exige misma divisa, fecha no futura y al menos tres analistas para usar consenso. La extrapolación restante es un supuesto revisable. |
| `data/free_sources.py` | SEC XBRL, Treasury y ECB | SEC puede denegar acceso; se informa `UNAVAILABLE`. El tipo ECB continuo se convierte con `exp(r)-1` a tipo anual efectivo. Se rechaza Rf futuro o con más de catorce días. |
| `data/research_service.py` | Construcción común del contexto de análisis | Bancos/aseguradoras usan el ámbito RI/DDM; no se inventa EBIT para activar FCFF. La moneda de las cuentas debe coincidir con la valoración o se requiere conciliación FX/ADR. |

Las diferencias de deuda entre proveedores pueden corresponder a definiciones distintas, incluidos arrendamientos. El sistema las señala; una coincidencia de ingresos no certifica que todos los demás campos sean equivalentes. Las inversiones a largo plazo tratadas como no operativas y las partidas ausentes del bridge requieren criterio del analista.

## Papel de las familias de archivos

| Familia | Uso |
|---|---|
| `financial_core/` | Convenciones y motores compartidos: descuento, FCFF, capital, warrants vanilla, riesgo, estadística y matrices. |
| `layers/`, `valuation/`, `validation/` | Modelos especializados, orquestación y controles independientes. Una capa sin datos permanece explícitamente omitida. |
| `api/`, `web/`, `scripts/open_app.py` | Terminal local y sus descargas; launcher gráfico mediante `pythonw`, servidor en loopback. |
| `reports/`, `visualization/` | Generadores de Excel, PDF, GeoGebra y gráficos desde el snapshot analizado. Los módulos de verificación manual quedan fuera del inventario de producción. |
| `dashboard/` | Interfaz Streamlit previa y consumidores compatibles del mismo motor. Conservar un consumidor alternativo no justifica duplicar cálculos financieros. |
| `data_engine/`, `feature_factory/`, `alpha_generator/`, `backtesting/`, `portfolio_optimizer/`, `database/` | Pipeline de investigación de factores y backtest. Tiene una ruta y contratos distintos del análisis fundamental; los datos sintéticos solo se activan por elección explícita. |
| `subjectivity/` | Seis evaluadores con evidencia tipada y revisión opcional con modelo local. No son seis analistas autónomos completos: sin noticias, operaciones de insiders o narrativa con fuente, esos evaluadores se omiten. La opinión local generada necesita revisión. |
| `tests/`, `scripts/audit_repository.py`, `docs/` | Regresiones, inventario, contratos y documentación. |

Los alias `dashboard/dcf_page.py`, `visualization/final_dashboard.py` y `reports/excel_report.py` se conservan como compatibilidad. Delegan en los implementadores actuales y no constituyen otro motor de valoración.

## Inventario y retirada

Se ejecutó `python scripts/audit_repository.py` sin la opción de borrado: 170 archivos Python en el inventario final, cero módulos vacíos de scaffolding restantes y cero eliminaciones en esta revisión. `docs/CODE_INVENTORY.json` conserva el manifiesto y hashes de las retiradas de scaffolding efectuadas anteriormente.

El criterio de retirada es estrecho: un módulo que contiene únicamente el docstring `Placeholder module.`, sin importación ni referencia textual detectada. El análisis estático no demuestra todos los usos dinámicos. No se eliminaron módulos funcionales, entradas CLI, paquetes, archivos del usuario ni libros Excel por carecer de una ruta visible en el menú.

## Verificación observada

- Ocho pruebas nuevas de coherencia cubren degradación Yahoo→Financial Hub sin ceros inventados, precios caducados, timestamps futuros, alias de cierres, unidades, consenso fechado/divisa, conversión del tipo ECB y beta OLS con intercepto; catorce pruebas de esta familia y contratos relacionados pasaron.
- Consultas reales de AAPL, MSFT, SAN.MC, IBE.MC y OR.PA produjeron contextos y valoración fundamental. La cobertura histórica varía por emisor. IBE requiere el alias público de ingresos `statement_total_revenues_template_specific`; las estimaciones usan el código `revenue`.
- Integración API local: análisis AAPL y SAN.MC, 100 simulaciones, verificación SEC desactivada expresamente, estados `COMPLETE`, ningún checkpoint matemático en `FAIL`. Excel, JSON y GeoGebra 2D/3D devolvieron HTTP 200. Se comprobaron contenedores ZIP, XML y ausencia de errores cacheados de Excel. Esto no equivale a abrir GeoGebra y comprobar su renderizado.
- AAPL/MSFT/NVDA: matriz sobre 1.260 retornos alineados; simetría, PSD, reconstrucción espectral y suma de contribuciones de riesgo pasaron. Excel matricial y JSON descargables.

Evidencia reproducible de integración: `reports/verification/qa_terminal_api_live.py` y el informe local generado `reports/verification/terminal_api_live_20261113.json`. Las comprobaciones de Excel nativo, interfaz y suite general se documentan por separado cuando se ejecutan; este informe no las da por realizadas.

## Terminal e integración terminadas

La entrada habitual es el acceso **Finding Alphas - PLAY** del escritorio o
**PLAY Finding Alphas.lnk** en el proyecto. `scripts/open_app.py` usa `pythonw`,
crea el servidor en loopback y comprueba su identidad antes de abrir el navegador.
No hace falta abrir CMD. Streamlit se conserva como interfaz alternativa mediante
`python launcher.py --legacy-streamlit`.

`api/desktop.py` y `web/` integran monitor, búsqueda, cuentas, seis pestañas por
empresa, warrants, matrices y revisión local opcional. Los trabajos tienen dos
workers y una cola limitada; cálculos/exports síncronos también tienen concurrencia
limitada. Caché, lotes NumPy y compresión HTTP reducen trabajo y transferencia.
Esto no es una prueba comparativa de rendimiento con Bloomberg.

Los resultados se guardan con identificador y SHA-256. Las descargas usan ese
snapshot, sin volver a consultar precios. Una alteración del snapshot bloquea su
lectura. Los hosts/orígenes permitidos están restringidos a localhost, se rechaza
POST cross-site y existen límites de tamaño. Los checksums detectan cambios
accidentales; no son firma digital, cifrado ni seguridad institucional certificada.

## Matemática y exportaciones adicionales

- Se corrigieron terminales de escenario, ratios anuales, activos no operativos,
  minoritarios y NOL para que Excel y el motor compartan la valoración.
- RI bancaria y DDM tienen proyecciones recalculables. ROIC con capital no positivo
  y reinversión con NOPAT cero se muestran como no definidos. EVA se calcula
  directamente como NOPAT − WACC × capital inicial.
- La gamma americana procede de las primeras capas del árbol. Con volatilidad
  muy baja y carry alto se usa una parametrización con probabilidades admisibles;
  el método y su convergencia quedan declarados.
  La pantalla permite indicar la hora de corte UTC del vencimiento; ACT/365F usa
  esa hora en vez de sustituirla por el final del día. Es una condición contractual
  que el usuario debe confirmar con el emisor.
- VaR/ES usa un único núcleo: inversa de la distribución empírica y masa exacta de
  cola. El ES histórico al 99% con 252 retornos tiene solo 2,52 observaciones de masa
  en cola; no demuestra estabilidad futura.
- `financial_core/matrix_analytics.py` alinea primero precios, calcula retornos con
  los mismos extremos temporales y regulariza covarianzas con Ledoit-Wolf.
  Verifica simetría, PSD, reconstrucción espectral y descomposición del riesgo.
  El Excel permite editar pesos y recalcular volatilidad y contribuciones;
  covarianzas y frontera siguen siendo snapshots de la muestra original.
- GeoGebra exporta fórmulas FCFF/RI y elipses/elipsoides de covarianza para los
  primeros dos/tres activos. Las geometrías no constituyen regiones de probabilidad
  garantizada. Las vistas 3D declaran sus escalas y unidades.

## Verificación final observada

- Suite Python completa: **142 pruebas aprobadas**.
- Excel de escritorio, instancias aisladas: AAPL, Santander, fixtures industriales,
  bancos y NOL, warrants y matrices de dos/tres activos recalculan sin errores de
  fórmula. Máxima diferencia de valoración observada respecto a Python inferior a
  `3e-13`. Cambiar pesos en los Excel matriciales conserva la identidad de Euler.
- Cien contratos de warrants en condiciones extremas produjeron resultados finitos
  y sin controles matemáticos en FAIL. No prueba exactitud frente a cotizaciones
  negociables ni calibración a una superficie de volatilidad.
- `scripts/verify_geogebra.py`: seis archivos validados contra los XSD oficiales de
  GeoGebra. Se corrige el valor de esquema `angleUnit="radiant"`. Las fórmulas FCFF
  se contrastan con Python, incluyendo NOL y activos no operativos.
- `web/qa_views.mjs`: doce comprobaciones de lógica/renderizado de plantillas y
  veintisiete esquemas de gráficos en la pasada final sobre snapshots reales, datos incompletos,
  restricciones FX, unidades, escaping y respuestas de warrants. Son pruebas en VM,
  no un navegador ni una comprobación de píxeles.
- Servidor de escritorio: HTML, JavaScript, Plotly local y salud devuelven HTTP 200;
  los trabajos y las descargas se han ejecutado por HTTP en la instancia local.

La inspección visual del navegador y la apertura de los `.ggb` en GeoGebra quedan
pendientes: el conector de navegador no está disponible y el intento de abrir Chrome
para QA fue rechazado por la revisión automática con «blocked by policy». No se
declaran verificadas esas dos comprobaciones.
