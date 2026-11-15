# Búsqueda regional y revisión empresarial

## Preferencias vigentes — 15 de noviembre de 2026

Estas decisiones sustituyen los valores predeterminados anteriores:

- **ERP documentado por país** en los análisis online de la terminal. Fuente:
  [NYU Stern / Aswath Damodaran](https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/ctryprem.html).
  Se conservan fecha de publicación, recuperación, país y hash de la fuente.
  `Ke = Rf + beta × ERP maduro + prima país`; el ERP total de la tabla no se
  multiplica por beta y se vuelve a sumar como prima país. La misma definición
  llega a L3, DCF, DDM/RI y fórmulas del Excel. El domicilio es una aproximación
  declarada, no exposición de ingresos ponderada geográficamente. La referencia
  Rf y sus convenciones siguen documentadas por separado.
- **2% manual editable**: escribir 2 en el campo ERP de la interfaz, o pasar
  `erp: 0.02` por API. Campo vacío / `erp: null` selecciona el dato documentado.
  En modo manual no se añade prima país automáticamente. Si faltan fuente,
  fecha o país no se introduce silenciosamente un 2%. Las APIs internas/offline
  que reciben supuestos explícitos conservan el modo manual de compatibilidad.
- **Dos niveles de investigación**: `PROVISIONAL` identifica candidatas con
  controles numéricos suficientes y evidencia pendiente; `VALIDATED` identifica
  tesis contrastadas documentalmente por un revisor nombrado dentro de su
  alcance y límites aceptados. La valoración del modelo no constituye por sí
  sola una tesis validada. Las tablas mantienen los criterios desconocidos.
- **Búsqueda amplia desde cero**: cinco páginas por segmento por defecto,
  hasta diez configurables. Reinicia los cursores y la rotación; puede consultar
  hasta 7.500 filas antes de duplicados y controles, o 15.000 en modo intensivo.
  Se conserva el modo reanudable como opción, no como valor predeterminado.
  Las páginas y los mercados sin cobertura se declaran; no se promete agotar
  todas las acciones mundiales en una ejecución. El presupuesto de análisis
  profundo sigue separado del tamaño del universo descargado.

La fuente ERP es una estimación publicada, no un rendimiento futuro observado.
Una publicación de más de 550 días o futura se rechaza. La caché de transporte
es diaria y el perfil se captura con el análisis; no se presenta la fecha de
descarga como fecha económica del dato.

### Revisión documental identificada

En Evidencia y tesis existe un formulario para guardar una revisión final en
una nueva captura; la original no cambia. `POST /desk/manager/thesis_review/{id}`
recibe `reviewer`, `source_checks` y `accepted_limits`. Cada contraste requiere
URL HTTPS, fecha publicada, extracto (≥40 caracteres), notas (≥20 caracteres)
y estado `CORROBORATED` declarado por el revisor. Se exigen dos fuentes distintas.
Los límites aceptados deben coincidir con los pendientes mostrados y justificar
su aceptación. No se sobrescriben los PASS/FAIL ni los valores de los ratios.

Esta revisión es una **declaración documental atribuida al revisor**, no una
verificación independiente automática de todo el contenido de las fuentes.
Los fallos matemáticos, la falta de convergencia, el deterioro grave de caja,
los balances incoherentes y el Año 1 sin conciliar siguen bloqueando. Ningún
nivel activa ejecución de órdenes real ni automática. Las revisiones se reflejan
en las listas sin reescribir la búsqueda histórica ni su snapshot numérico.

### Comprobaciones de esta revisión

ERP automático y manual comprobados mediante dos análisis HTTP reales. Export
comprobado: 21 hojas Excel y PDF de 23 páginas, con fuente y fecha ERP visibles.
Prueba amplia desde cero: 3.593 emisores únicos (Europa 1.589, EEUU 1.460,
emergentes 544); siete segmentos quedaron truncados por la configuración de
páginas. Son resultados de una captura concreta, no cobertura permanente.
El prefiltro reutiliza distribuciones sectoriales ordenadas para evitar repetir
comparaciones cuadráticas al ampliar el universo. Un ensayo sintético de 5.000
emisores tardó aproximadamente 0,05 s en este equipo; no es una garantía de
latencia del proveedor ni una medida de capacidad predictiva.

## Recorrido en la aplicación

1. Abre **Gestor simulado → Descubrir empresas**. No necesitas elegir tickers.
2. Elige amplitud (hasta 4.500 filas antes de controles), objetivo de finalistas
   (hasta 15), presupuesto de empresas a investigar (hasta 60) y trayectorias DCF
   iniciales (1.000–50.000). Son parámetros distintos: una empresa fallida se
   reemplaza dentro del presupuesto y no ocupa una plaza de finalista.
   Diez finalistas tienen cuotas 6 Europa, 3 EEUU, 1 emergente y 6 value,
   2 grandes fuera de value, 2 small/mid fuera de las anteriores. Son cuotas
   por número para investigación, no pesos de una cartera ni compras aprobadas.
3. El screener público de Financial Hub aporta candidatos, fechas, identidad,
   bolsa, divisa y ratios preliminares. Se recorren cursores, se filtran cotizaciones
   principales y se declaran truncamiento, errores y mercados sin traducción válida.
   Antes del universo se consulta contexto macro EUR/USD fechado. Eurozona no
   sustituye al conjunto de Europa; emergentes necesita análisis país por país.
   Las capas microregional y temática quedan pendientes si no hay evidencia,
   sin confundir un indicador macro recuperado con un entorno favorable.
4. El análisis profundo utiliza **el mismo orquestador** que Acciones, CLI y API:
   Yahoo + Financial Hub para cuentas y precio, convenciones, CAPM/WACC, FCFF/RI,
   Monte Carlo, controles, explicación de valoración y revisión empresarial.
5. Examina el embudo, el ranking, los motivos de exclusión y el mapa margen/riesgo.
   Abre el análisis, sus **62 criterios**, PDF o **Excel individual**. Los análisis
   parciales también permiten Excel de datos y controles, sin valoración inventada.
   Si falta Rf en una divisa
   distinta de USD/EUR, aporta un supuesto explícito en `rf_by_currency` (JSON,
   tasas anuales en decimales). No se usa el tipo de otra moneda por defecto.
6. Aporta hechos, interpretación, contraevidencia, URL y fecha para los juicios
   cualitativos. Se guardan como opinión pendiente de contraste en **otra revisión**;
   el original, sus flujos y su precio no se modifican. No se convierten en PASS.

Europa es una política geográfica por domicilio publicado del emisor; emergentes
es una lista excluyente declarada, no un índice MSCI replicado. No se clasifica
por la bolsa de una cotización extranjera ni por exposición geográfica de ingresos.
Instrumentos duplicados se excluyen; clases con nombres coincidentes se agrupan
de forma heurística y se contabilizan como potencial duplicado, sin certificar LEI.

La búsqueda recorre tres bandas explícitas: grandes ≥10.000 millones, medianas
2.000–10.000 millones y pequeñas desde el mínimo elegido hasta 2.000 millones EUR.
Los límites de capitalización y países se envían al proveedor **antes de paginar**.
Se consultan tres fuentes en paralelo, cada una con su sesión; si una falla,
se conserva el resto y se declara la cobertura perdida. No es un universo mundial
exhaustivo ni una muestra aleatoria: cada banda sigue ordenada por capitalización
en la fuente. Las cuentas y cotizaciones gratuitas tampoco certifican datos PIT.

## Filtros, ranking y validación estocástica

El prefiltro usa percentiles con empates, preferentemente entre cinco o más
empresas del mismo sector. Si faltan pares utiliza la familia financiera o
industrial y lo declara. Calidad, crecimiento y múltiplos positivos contribuyen
según pesos exportados por componente. La ausencia no se renormaliza para dar
una nota perfecta con pocos datos. No hay puntos por tener más capitalización.
Financieras usan ROE, margen neto, crecimiento, PER y P/B; no margen industrial
ni EV/EBITDA. Estos ratios del proveedor son un prefiltro, no cuentas verificadas.

Los filtros incluyen capitalización, país/sector, cobertura observada, ROE,
crecimiento, margen de seguridad, fragilidad, rechazo MC, cobertura empresarial,
volatilidad, ROIC−WACC mínimo de cinco FY, ROIIC 3/5 años, conversión de caja de
cinco FY, deuda neta/EBITDA, cobertura de intereses y dependencia del terminal.
Los filtros adicionales son opcionales; si se activan y falta su dato, no pasan.
Los ratios industriales no se inventan para bancos. Las definiciones y valores
de la revisión empresarial son los mismos que Acciones, PDF y Excel.

El análisis profundo se ejecuta con dos trabajadores, intercalado entre regiones,
penalización explícita por repetir sector y prioridad small/mid. Se reutilizan
solo capturas completas del mismo día, de hasta seis horas, con código y petición
idénticos. Una revisión con forecasts o Rf distinto no puede entrar silenciosamente.
La reutilización se puede desactivar. Una divisa sin Rf disponible se declara
antes de gastar una investigación; no se consume una plaza y se prueba otra empresa.

El filtro final usa P10/P50/P90, fracción de valor DCF por debajo de spot,
convergencia, rechazo y controles reales del orquestador. Las estadísticas de L4
usan **todas las trayectorias aceptadas**, no las primeras 5.000 exportadas.
El motor puede cuadruplicar las trayectorias iniciales durante la validación;
no converger sigue siendo un resultado posible y visible. RI de financieras
sin Monte Carlo de valoración conserva su análisis, pero no supera este filtro
estocástico: no se sustituye por una simulación de precios de mercado.

La prioridad posterior es un índice de política (0–100): valoración 30%, ratios
sectoriales 25%, fragilidad 20%, riesgo histórico 15% y cobertura 10%. No está
optimizado con rentabilidades futuras ni es una probabilidad de acierto.
VALUE exige margen `1−spot/base` de al menos 30% por defecto y superar los otros
filtros; para grandes/small-mid fuera de value el margen global es opcional.
Un control matemático o nodo en FAIL, criterio empresarial crítico conocido
fallido (salvo Q29, que define value) o MC insuficiente impide pasar los filtros.
Los criterios críticos desconocidos **siguen pendientes** aunque se superen
los cuantitativos; no se aprueba una compra por falta de evidencia.

La lista final resuelve conjuntamente cuotas de región y estilo con una
selección de máxima cardinalidad y después máxima puntuación. Se comprueba
integralidad; no usa selección voraz que pueda bloquear una combinación factible.
Si no existe una lista completa se muestran déficits, todos los análisis y sus
exclusiones. No se rebajan los filtros ni se rellena con empresas no aptas.

## Qué se calcula automáticamente cuando existen datos

- Cohorte anual consecutiva y de una sola divisa, con rechazo de duplicados.
- NOPAT con tasa fiscal reportada utilizable, IC consolidado y ROIC sobre IC medio.
  Si solo hay patrimonio común sin minoritarios, no se inventa IC consolidado.
- ROIIC a 3 y 5 años. Se requieren 4 y 6 cierres, respectivamente. No se divide
  por un ΔIC no positivo o casi cero ni se llama retorno anualizado al cociente.
- Conversión de caja acumulada de cinco FY: Σ(CFO−Capex)/ΣNI positivo.
- Deuda neta/EBITDA, cobertura, intensidad de capital, variación del circulante y
  diagnóstico de SBC. CFO−Capex−SBC **no se resta de nuevo al FCFF**, que ya parte
  de EBIT después del gasto contable de SBC.
- DuPont de cinco factores con conciliación a ROE directo, evitando mezclar
  beneficio consolidado y patrimonio común. El primer cociente incluye atribución
  a minoritarios cuando se usa beneficio común, además del efecto fiscal.
- Sloan por variaciones de balance, distinto del accrual (NI−CFO)/activos.
- DSO/DIO/DPO y CCC con saldos medios; no se sustituyen proveedores por pasivo
  corriente total. Sin trimestres no se declara desestacionalización.
- AR(1) de márgenes solo con al menos ocho FY, sin convertirlo en un forecast.
- Margen de seguridad `1 − precio/valor`, distinto de upside `valor/precio − 1`.
- Reverse DCF y simulación se reutilizan del núcleo existente. La distribución
  de valor no se etiqueta como VaR de una posición negociada ni error predictivo.

Para financieras los ratios industriales se marcan como no aplicables, sin
aprobar por ello capital regulatorio, crédito ni solvencia.

## Diagnósticos avanzados con inputs adicionales

En la ficha de 62 criterios se pueden introducir inputs JSON y referencias. API:
`POST /desk/manager/quant/{analysis_id}`. Una revisión conserva la valoración
original y añade los diagnósticos; no recalibra silenciosamente el DCF.

```json
{
  "inputs": {
    "intangibles": {
      "expenses": [10, 10, 10, 10], "life": 3,
      "ebit": 20, "invested_capital": 100
    },
    "covenants": {
      "revenue": 100, "variable_cost_ratio": 0.4, "fixed_cost": 30,
      "da": 5, "debt": 60, "cash": 10, "interest": 2,
      "floating_fraction": 0.5, "max_leverage": 3, "min_coverage": 5
    }
  },
  "sources": {}
}
```

Este ejemplo es ilustrativo, no una calibración de una empresa. Importes monetarios
en la misma unidad; ratios en decimales; sin fuente se etiquetan como inputs del
analista. No se capitaliza SG&A completo sin separar adquisición y mantenimiento.

`operating_leverage` recibe `revenue` y `ebit`: al menos 12 trimestres consecutivos
prealineados con EBIT positivo. Se regresan cambios YoY; no se identifica elasticidad
precio-demanda sin precios y volúmenes. La estructura de solapamiento impide tratar
los puntos como observaciones independientes de una relación causal.

`ff6` recibe `returns`, `factors` (N×6), `rf`, `dates`,
`names=["Mkt-RF","SMB","HML","RMW","CMA","MOM"]`, `currency="USD"`,
`frequency="monthly"` y `lags`. Exige ≥60 meses consecutivos cerrados, retornos
totales y factores en **decimales**, ya convertidos/alineados a USD. No mezcla
retornos EUR con factores USD ni sustituye una serie RF por una tasa anual actual.
OLS y errores HAC se contrastan con statsmodels. El alfa ajustado no acredita una
ventaja fuera de muestra; faltan búsqueda múltiple/holdout y control de revisiones.

El stress usa ingresos −20% y +300 pb sobre la fracción flotante explícita; asume
covenants deuda neta/EBITDA y EBIT/intereses. Una malla de 0,1 puntos porcentuales
no es un punto de default contractual exacto ni sirve para otras definiciones.

## Interpretación, informes y cobertura

Los 32 criterios de negocio, 15 cuantitativos y 15 subjetivos aparecen en Acciones,
Gestor y PDF con ID, estado, resultado, fuente y alcance. `COMPUTED` significa un
diagnóstico parcial, no aprobación. UNKNOWN, REVIEW y no aplicable no son PASS.
La revisión tiene versión de fórmulas y SHA-256 propios. Las vistas y el PDF pueden
derivar diagnósticos nuevos de cuentas guardadas; el JSON original conserva la
captura anterior y su versión. Recalcular un análisis crea una captura con la
versión nueva; no modifica retroactivamente la valoración financiera original.

El PDF conserva la síntesis financiera y añade cálculos disponibles y pendientes
compactados. Se limita a 30 páginas; los estados brutos siguen en el anexo separado.
Una opinión aportada se muestra con contraevidencia y procedencia, sin atribuirla
a un agente independiente o a entrevistas no realizadas.

No se han implementado automáticamente los 62 requisitos completos. Entre otros,
pricing power probado, mantenimiento vs expansión, cohortes, SOTP, comparables
históricos, Ohlson calibrado, entrevistas y lectura de tono necesitan datos o
trabajo específico que no está en los agregados públicos utilizados. La decisión
permanece en investigación cuando faltan criterios críticos. No hay compras
autónomas ni se garantiza ausencia de todos los sesgos históricos.

## Revisión adicional de esta entrega

Se corrigieron redondeo por unidad en el libro (ahora se redondea el efectivo total),
reclasificación del mismo ticker para eludir límites, mezcla de patrimonio/beneficio,
ventanas con FY duplicados, ROIIC con denominadores inválidos y borrado de textos
de análisis por el polling de búsquedas. NAV y P&L latente usan precios/FX fechados;
una posición sin dato impide publicar un NAV total engañoso. La reserva fiscal se
resta aparte una sola vez, sin convertir plusvalías latentes en efectivo disponible.

### Comprobación del buscador estocástico (14 de noviembre de 2026)

- 316 regresiones Python, incluyendo sector vs banca, ausencia
  de datos, filtros antes de paginar, unidades, uso de todos los draws, criterios
  críticos, rechazo/convergencia, selección simultánea de cuotas y publicación
  consistente del progreso mientras el usuario consulta una búsqueda activa.
- Prueba HTTP con Financial Hub: 751 emisores tras controles, 735 con prefiltro
  suficiente, 407 con divisa valorable y 328 excluidos por Rf pendiente. Presupuesto
  de 15 investigaciones: 10 valoraciones completas y 2 finalistas cuantitativas;
  se conservan cinco análisis parciales y todos los motivos, sin forzar diez compras.
  Son cifras de esa captura y filtros, no una lista permanente ni resultados bursátiles.
- Repetir la petición reutilizó las 10 valoraciones compatibles. Las cinco parciales
  se reintentaron; no se cachean como un éxito ni se reutilizan modelos de otro código.
- Descarga HTTP real desde el ranking: PDF de 23 páginas y Excel de 20 hojas
  legibles por pypdf/openpyxl. Los ficheros de esta prueba quedan en el directorio
  local ignorado; no se publican capturas de cartera ni datos personales.
- Integración DOM: ocho vistas, filtros porcentuales vs múltiplos, conservación
  de valores, mapa de riesgo, 62 criterios, enlaces Excel/PDF y recuperación tras
  fallar descargas. Es una prueba de integración, **no revisión visual de navegador**.


## Revisi?n de selecci?n flexible y gestor (15-11-2026)

El corte de 29 queda retirado por instrucci?n del usuario. La candidatura de
investigaci?n exige al menos tres criterios documentados y consistencia de al
menos 70% entre criterios evaluados; los desconocidos quedan pendientes. No se
equipara esta candidatura con compra aprobada. Caja gravemente deteriorada,
balance incoherente, A?o 1 sin conciliar y fallos matem?ticos siguen bloqueando.
Son reglas expl?citas de investigaci?n, pendientes de calibraci?n externa.

La b?squeda complementa las p?ginas generales con cohortes rotatorias de pa?ses
y alterna capitalizaci?n ascendente/descendente entre ejecuciones. La cobertura
por pa?ses, orden y rotaci?n queda en el JSON; no se afirma exhaustividad mundial.

El gestor separa Descubrir, Evidencia, Cartera y Seguimiento. El inspector muestra
el perfil completo disponible, f?rmulas y operandos, caja y puente FY?A?o 1.
Liquidez de balance y volumen burs?til son magnitudes distintas.

El agente externo admite nuevas citas primarias de dominios p?blicos permitidos
tras recuperar su contenido. Verificar acceso a una fuente no prueba que cada
afirmaci?n est? respaldada ni establece causalidad. Sigue siendo una conexi?n
opcional: no se afirma que exista un LLM activo sin configurar el servicio.

Los dossiers de f?rmacos conservan todo el mecanismo/farmacolog?a recuperados,
sin el antiguo recorte de 1.500 caracteres, y todos los ensayos recuperados. Se
filtra identidad gen?rica FDA y se explicitan candidatos; no se demuestra por
ello titularidad del activo, eficacia ni relaci?n econ?mica con el emisor.

Fuentes metodol?gicas: IAS 7 (https://www.ifrs.org/issued-standards/list-of-standards/ias-7-statement-of-cash-flows.html/)
y referencias macro oficiales BCE/FRED. Las alertas de caja son reglas de
investigaci?n, no umbrales prescritos por IAS 7 ni probabilidades de fraude.
