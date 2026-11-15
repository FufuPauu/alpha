# Coste de capital y calibración

## Nuevos datos públicos

Se consultan las tablas de [betas globales por industria](https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/BetasGlobal.html)
y [cobertura de intereses y spreads](https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/ratings.html)
de NYU Stern, sin claves ni suscripción. Cada descarga conserva URL, fecha de
publicación con precisión mensual, fecha de consulta y hash. La caché dura 24
horas; una publicación futura o de más de 550 días se rechaza. Un fallo de
conexión queda como UNAVAILABLE, sin inventar una observación sustituta.

Para Rf USD, Treasury es la primera fuente. Si falla o su dato no supera la
validación, se consulta [FRED DGS10](https://fred.stlouisfed.org/series/DGS10)
mediante CSV sin clave, antes del respaldo Yahoo. Se divide el porcentaje
por 100 una sola vez; los días sin dato no se rellenan con cero. Fechas
futuras, observaciones de más de 14 días y cambios de esquema se rechazan.
Es una rentabilidad a vencimiento constante de 10 años, no una curva cero.

La beta sectorial es un **contraste**, con correspondencias explícitas de
industria, no un reemplazo automático de la beta del emisor. Se desapalanca y
reapalanca coherentemente con el D/E actual y objetivo. Industrias sin
correspondencia y financieras quedan fuera de este contraste industrial.

La tabla de crédito se aplica automáticamente únicamente a industriales con
domicilio estadounidense, cuentas/cotización USD y capitalización de al menos
10.000 millones USD. Este umbral es una política de aplicación conservadora,
no una clasificación crediticia publicada por la fuente. Exige EBIT e
intereses positivos en denominador del mismo cierre fiscal y divisa.
Un EBIT negativo sí puede producir el tramo de mayor riesgo. El Kd resultante
es Rf + spread sintético; **no es una rentabilidad observada de bonos propios**.
El Kd manual siempre prevalece. Fuera de cobertura sigue existiendo el supuesto
Rf + 200 pb, identificado como UNVALIDATED_FALLBACK: requiere revisión.

CAPM utiliza ERP maduro × beta + prima de país una sola vez. El domicilio
sigue siendo una aproximación a la exposición geográfica real. No se añaden
coeficientes inventados de PIB, inflación o noticias para aparentar un WACC
predictivo. Las sensibilidades de Rf, ERP, beta, Kd y prima de país no tienen
probabilidades asignadas; sustituyen los antiguos percentiles arbitrarios de
la Capa 3. El Monte Carlo DCF mantiene dispersiones explícitas asumidas de
WACC y crecimiento terminal: todavía requieren calibración adicional.

## Errores históricos y simulación

La calibración automática de crecimiento y margen necesita al menos ocho
errores anuales emparejados, después de tres observaciones de calentamiento.
Cada predicción de referencia es la mediana de los tres drivers anteriores;
el error es observado menos predicción. Ningún año posterior interviene en
esa predicción. Los huecos de cierres o de EBIT impiden unir segmentos. Se
conservan predicciones, observaciones, fechas, sesgo medio y RMSE.
El bootstrap utiliza esos errores centrados por su media histórica; el sesgo
se muestra por separado. No se corrige automáticamente la previsión central
con el sesgo de este modelo de referencia. Ese centrado usa todo el historial
disponible para la simulación actual, no para evaluar un backtest histórico.

Son cuentas de la versión disponible hoy, posiblemente revisadas. No equivalen
a un backtest con los documentos que se conocían en cada fecha. Además, el
bootstrap por bloques, el desvanecimiento de shocks y la extrapolación terminal
son supuestos. Con menos historial, se declara INSUFFICIENT_HISTORY y el modo
automático no activa el bootstrap. No se relaja el mínimo para aparentar cobertura.

Se informa por separado de convergencia numérica y validación predictiva. El
IC95 Wilson de la fragilidad describe error de muestreo de la simulación bajo
sus supuestos; no incluye error de datos, modelo o estimación de parámetros.
WACC−g, rechazos, recortes y límites de crecimiento siguen siendo visibles.
Ni ese intervalo ni el rango del DCF son probabilidades calibradas de la
cotización bursátil futura. La beta sectorial, el crédito y estas distinciones
se muestran en Valoración/Escenarios; el Excel conserva fuentes y sensibilidades.
