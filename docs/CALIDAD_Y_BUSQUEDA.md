# Búsqueda regional y revisión empresarial

## Recorrido en la aplicación

1. Abre **Gestor simulado → Buscar empresas por región y calidad**.
2. Elige 1–5 páginas por región/tramo (100 registros por página) y hasta 15
   investigaciones profundas. Diez investigaciones buscan 6 europeas, 3 de EEUU
   y 1 emergente; se reserva amplitud small/mid. Son cuotas de investigación,
   no una cartera invertida ni pesos garantizados.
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
5. Abre el análisis, sus **62 criterios** o su PDF. Si falta Rf en una divisa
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

La búsqueda recorre capitalizaciones grandes y una banda small/mid de 50 millones
a 10.000 millones EUR. No interpreta una pequeña capitalización, un PER bajo ni
una caída como prueba de calidad o de value. El 60/20/20 de inversión se mantiene
como objetivo posterior; no se inventan posiciones para rellenarlo.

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
