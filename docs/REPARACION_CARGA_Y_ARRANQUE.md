# Reparación de carga y arranque — 13 de noviembre de 2026

La captura con texto sin formato y botones inactivos correspondía a un fallo real
de entrega de recursos. `index.html` pedía `/assets/app.css`, `/assets/app.js` y
`/assets/instruments.js`, mientras el servidor solo ofrecía esos archivos bajo
`/web`. El HTML respondía 200, pero los recursos requeridos respondían 404.

## Corrección

- `/assets` sirve ahora los archivos de la interfaz. La ruta explícita de Plotly
  tiene prioridad y `/web` se conserva por compatibilidad.
- El HTML se entrega sin caché y cada recurso lleva el identificador de build en
  su URL, para que una respuesta 404 o un script antiguo no se reutilicen después
  de una actualización.
- La regresión `tests/test_browser_assets.py` lee los `src` y `href` reales del
  HTML y exige respuesta 200, MIME adecuado y contenido de script/CSS. Comprobar
  solamente una ruta JavaScript distinta no detectaba el error.
- El lanzador identifica la instancia por puerto, directorio de trabajo, comando
  y build de código. En Windows el venv puede ejecutar el `pythonw.exe` base; su
  PID no debe confundirse con el del ejecutable intermediario del venv.
- Se guarda el PID del servidor real tras comprobar su salud. Un bloqueo de
  arranque evita que dos clics creen instancias a la vez. Una instancia vigente
  se reutiliza; una anterior se actualiza si no hay análisis en curso.
- No se detienen procesos de otro proyecto ni análisis activos. Se mantiene la
  ejecución oculta y en loopback, sin necesidad de CMD.

Medición local observada del helper: actualización y arranque del servidor en
1,54 segundos; reutilización de la instancia vigente en 0,009 segundos. No incluye
el arranque del navegador, la descarga de datos externos ni una garantía de tiempo
en otros equipos.

## Funciones y fiabilidad

Se integra el laboratorio de opciones europeas, bonos regulares y NAV de fondos
con el mismo núcleo financiero y Excel editables. Las seis vistas de navegación
se prueban junto al arranque completo de ambos scripts y sus formularios.

Un trabajo terminado no implica una valoración válida: se distinguen resultados
completos, parciales y bloqueados. Si falta el modelo fundamental o un control
crítico falla, no se emite rating/upside y solo se habilitan datos y controles
Excel/JSON. La interfaz respeta las descargas habilitadas por el resultado.

Se han corregido también cohortes FY antiguas que desplazaban a otras recientes,
ratios de periodos incompatibles, histórico británico en peniques frente a spot en
GBP y la pérdida de precio/histórico cuando un índice no tiene cuentas anuales.
DDM exige crecimiento de dividendos o supuesto explícito; Beneish/Piotroski exigen
años consecutivos y misma divisa.

La verificación de scripts, respuestas HTTP y plantillas no equivale a inspección
visual en navegador. El conector de navegador no estaba disponible para esa parte.
Los detalles de la validación financiera anterior siguen en
[la revisión técnica](REVISION_TECNICA_2026-11-13.md).

## Comprobación final

- Suite Python: **166 pruebas aprobadas**. Se incluye el recorrido de recursos
  HTML y las regresiones del lanzador, cobertura y datos anuales.
- Monitor por HTTP: 200, estado OK, 51 instrumentos en la muestra observada;
  búsqueda AAPL: 200 y ocho coincidencias del proveedor.
- Opciones, bonos y NAV: cálculo HTTP 200, controles sin FAIL y descargas
  Excel/JSON HTTP 200. Seis fixtures de Excel de escritorio recalculan sin errores,
  incluso tras editar inputs.
- AAPL: análisis completo, ningún checkpoint matemático FAIL; Excel, JSON, PDF y
  GeoGebra 2D/3D HTTP 200 desde el mismo resultado.
- Warrant con subyacente `^GSPC`: precio e histórico reales, condiciones de prueba
  manuales, cálculo y Excel HTTP 200. Que un índice carezca de cuentas FY ya no
  impide usarlo como subyacente; no se inventa una valoración empresarial para él.
- `web/qa_views.mjs` ejecuta el arranque completo, los seis apartados, las seis
  pestañas y los tres formularios nuevos. El número de gráficos ejercitados crece
  con los snapshots guardados; son pruebas de lógica y esquemas, no de píxeles.
