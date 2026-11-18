# Búsqueda, fuentes y pruebas de integridad

## Patrimonio y balance

El balance consolidado se comprueba con patrimonio consolidado. En Yahoo se
prioriza `Total Equity Gross Minority Interest`; `Common Stock Equity` sigue
separado para ratios de accionistas comunes. No se rellena una diferencia
inventando minoritarios. El comprobador puede utilizar patrimonio de la matriz
más minoritarios cuando ambos importes están observados y etiquetados.
La tolerancia de cuadre se mantiene en 0,1%.

El caso MPC reproducido mostraba 83.955 millones de activos, 59.869 de pasivos,
24.086 de patrimonio consolidado y 17.314 de patrimonio de accionistas. La
diferencia de 6.772 eran minoritarios publicados, no un balance descuadrado.
Esto corrige el control contable; no certifica el valor de mercado del negocio.

## Historial oficial

Las búsquedas nuevas activan la consulta SEC cuando hay cobertura. El histórico
puede ampliarse con ejercicios anteriores si coinciden moneda, cierre fiscal
(o alias de hasta siete días) y al menos dos importes independientes. Ninguno
de los importes comparables compartidos puede discrepar. No se sustituyen las
cuentas actuales ni se atraviesan años ausentes. Las revisiones incompatibles
se identifican como `CONFLICTING_VINTAGES` y no se combinan.

Se conservan hasta 16 FY de Company Facts para cálculos de ciclo, sin confundir
esta versión actual de las cuentas con un backtest point-in-time. Cada importe
conserva unidad, moneda, periodo, fecha de publicación, tag, accession y URL.
Datos no finitos, booleanos o fechas inválidas/futuras se rechazan. Los errores
de acceso se declaran; no se reintenta la misma adquisición fallida durante el
contraste del mismo análisis.

Una respuesta SEC 403/429 activa una pausa compartida por los procesos de la
misma ronda, respetando el bloqueo sin cambiar de identidad ni inventar datos.
Una caché oficial todavía válida puede seguir utilizándose. Se mantiene visible
la cobertura no disponible; no se afirma que todas las empresas tengan 16 FY.

La deuda total solo se deriva cuando se observan deuda LP corriente, deuda LP
no corriente y financiación CP, todos en la misma presentación identificada.
Un componente ausente no se toma como cero. Si no hay información suficiente,
ROIIC y otros filtros permanecen sin medir, sin fabricar una aprobación.

## Diversidad de investigación

Se conserva cada cotización. Para ordenar la investigación se agrupan nombres
normalizados como indicio de variantes del mismo emisor; esto no constituye
identidad legal ni permite fusionar cuentas. Se da prioridad a emisores no
visitados y se evita gastar una ronda en varias variantes del mismo nombre
cuando existen alternativas. ADR/OTC y determinados mercados secundarios
reciben menor prioridad. Las cuotas siguen siendo de investigación y los
filtros económicos no se relajan.

## Verificación

Pruebas específicas cubren balances consolidados frente a patrimonio común,
errores reales de cuadre, revisiones contradictorias, huecos FY, monedas,
NaN/infinito, publicación futura, derivación de deuda incompleta y diversidad
sin borrar cotizaciones. Las cachés del extractor cambian de versión para no
seguir sirviendo la antigua definición del patrimonio.

Fuentes de referencia:
[SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)
y [presentación de minoritarios, IFRS Foundation](https://www.ifrs.org/content/dam/ifrs/supporting-implementation/smes/module-09.pdf).
