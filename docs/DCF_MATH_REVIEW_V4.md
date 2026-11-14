# Revisión del núcleo FCFF y Monte Carlo — versión 4

La versión `fcff-v4-normalized-terminal` diferencia errores de cálculo,
supuestos de proyección y expectativas que no están representadas en el modelo.
Un upside negativo no se transforma artificialmente en positivo.

## Correcciones matemáticas

1. El primer flujo perpetuo se reconstruye con ratios operativos estables:
   `FCFF_(n+1) = (NOPAT_n + D&A_n − Capex_n) × (1+g) − NWC_n × g`.
   El saldo NWC es neto de ingresos diferidos cuando corresponde. El cambio de
   NWC del último año explícito puede ser una inversión transitoria o proceder
   de un crecimiento distinto de g; no se perpetúa esa transición para siempre.
2. El terminal se valora con `FCFF_(n+1)/(WACC−g)` y se descuenta a cierre. Las
   convenciones year-end, mid-year y stub se conservan para los flujos explícitos.
3. Monte Carlo utiliza el mismo primer flujo estable, recalcula uso de NOL inicial
   por trayectoria y descuenta cada escudo con su WACC. Antes congelaba el PV del
   NOL del caso base, incluso en trayectorias sin EBIT positivo.
4. La matriz WACC/g redesconta el NOL a la tasa de cada celda. Los casos, los doce
   stresses y el Excel usan la misma definición de terminal.
5. Inputs finitos que produzcan desbordamiento de proyección o precio se rechazan
   antes de emitir una valoración no finita.

El NOL sigue siendo un supuesto fiscal simplificado: no se infieren nuevas pérdidas
compensables futuras, caducidad ni límites jurisdiccionales sin evidencia.

## Supuestos de proyección transparentes

- Cuando existe margen EBIT de consenso válido, el último dato disponible ancla
  la extrapolación posterior. Ya no se revierte silenciosamente a un régimen
  histórico incompatible, por ejemplo pérdidas previas a un cambio de negocio.
- Sin consenso utilizable, la mediana histórica es una hipótesis explícita y
  revisable, no un dato futuro observado.
- `annual_forecasts(..., overrides=None)` permite especificar los ratios finales
  `terminal_operating_margin`, `terminal_da_pct`, `terminal_capex_pct` y
  `terminal_nwc_pct`. El origen analista queda registrado en `forecast_basis`.
- `valuation.explanation.build_valuation_explanation` entrega una descomposición
  de valor por acción, FCFF año a año, sensibilidades, reverse DCF, cobertura y
  riesgos de alcance. No sustituye a una opinión generativa revisada.

En replay de snapshots existentes, la política de margen mueve MOD desde 95,72
hasta 166,80 por acción frente a una cotización de referencia 139,04. También
reduce TSLA desde 26,71 hasta 11,02 porque su último margen de consenso disponible
es inferior al antiguo ancla histórico. No se elige la política según el signo
del upside. Esos números son replay de fuentes fechadas, no nuevas cotizaciones.

## Alcance de la simulación

El bootstrap financiero usa pares anuales crecimiento/margen, mantiene su
dependencia observada y presupone independencia respecto a WACC/g. No ignora
silenciosamente una matriz completa de correlaciones incompatible: solicita usar
normal/Student-t para ese supuesto alternativo.

`mc_historical_shock_scale` controla la escala histórica; los sigmas normales no
describen los residuos históricos. Un valor cero permite reconciliar el caso
determinista al eliminar también la incertidumbre de WACC/g. Se declaran el floor
de crecimiento de −95%, la fracción afectada, el rechazo WACC−g ≤10bps y el posible
recorte de colas Student-t. Son distribuciones condicionadas de valoración, no
probabilidades calibradas del precio bursátil futuro.

APV/EVA se conservan como diagnósticos parciales del análisis WACC. Seleccionarlos
como método de precio produce un error explícito en lugar de devolver WACC de
forma silenciosa. El escudo terminal de deuda no está completo en APV; no se
anuncia como alternativa de precio institucional.

## Verificación

- Regresiones: un build transitorio de NWC ya no convierte por sí solo el terminal
  en una perpetuidad negativa; cada celda de sensibilidad concuerda con la
  reevaluación completa; NOL por trayectoria coincide con el motor determinista.
- Las tres distribuciones, con incertidumbre explícitamente nula, reconcilian el
  DCF bajo las tres convenciones de descuento.
- Excel de escritorio aislado: 45 celdas WACC/g con NOL y precio base recalculan sin
  errores. Diferencia máxima observada inferior a `4e-14`.
- Replays AAPL, TSLA, MOD y HTFL: ningún checkpoint matemático FAIL y Monte Carlo
  calculado. La revisión no certifica las estimaciones del proveedor ni precios
  futuros, y los snapshots antiguos no se reinterpretan con fórmulas nuevas de
  forma silenciosa; hay que reanalizar para exportar el modelo nuevo.

Pruebas reproducibles en `tests/test_dcf_audit_and_explanation.py`. Evidencias
locales en `reports/verification/dcf_v4_native_qa.json` y
`reports/verification/valuation_v4_replay_summary.json`.
