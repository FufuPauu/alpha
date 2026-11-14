# Espacio de trabajo integrado

## Uso

Inicia `python launcher.py --dashboard-only` con el entorno del proyecto y abre
`http://127.0.0.1:8501`. El tema es claro, con controles secundarios plegados y
descargas próximas al resultado. No hay un análisis demo precargado al entrar.

La navegación contiene Acciones, Warrants, Otros instrumentos, Backtesting y
Funciones y límites. Esta última pantalla documenta qué existe, qué requiere
datos adicionales y qué productos todavía no están soportados.

## Acciones

Cuatro entradas comparten la misma vista de resultados:

- Mercado online: precio y cuentas gratuitos bajo demanda, contraste SEC
  opcional y proxy Rf USD con fallback identificado. Rf de otra moneda, ERP,
  Kd, crecimiento perpetuo y múltiplo son supuestos explícitos.
- Manual: estados iniciales y supuestos del analista en millones compatibles.
- Snapshot JSON: abre un resultado completo sin recalcularlo, o vuelve a
  ejecutar todas las capas desde el contexto. El JSON puede contener peers,
  macro, opciones, bonos, evidencia cualitativa y datos ML. Consulta el esquema
  de `valuation/input_loader.py` y el ejemplo de `valuation/demo.py`.
- Demo ilustrativa: ejemplo separado, identificado como tal en los informes.

Cinco pestañas reúnen todas las capas:

| Vista | Contenido |
|---|---|
| Resumen | Valoración, rangos por método, capas ejecutadas, pesos y motivos de activación |
| Valoración | Tres escenarios FCFF, Gordon y múltiplo separados, bridge, proyecciones, sensibilidad, DDM/RI, CAPM/WACC y comparables |
| Riesgo y mercado | MC, GBM, convergencia, stresses, opciones/IV, macro y crédito |
| Señales y bots | Seis módulos de señales, evidencia L0, scores/ML L7 y revisión redactada si se solicita |
| Validación y fuentes | Diez nodos, contabilidad, fuentes, conciliación fiscal, checkpoints y reproducción |

El editor de previsiones permite modificar crecimiento y margen por año,
ERP/Rf/Kd/beta, g terminal y múltiplo de salida. El botón recalcula el pipeline
completo. Las cuentas y cotización conservan su fecha original. La prosa del
bot anterior no se arrastra a otra valoración.

Un método sin inputs aparece como no ejecutado, con su motivo. Comparables,
macro, opciones, crédito o ML no se consideran conectados automáticamente al
introducir un ticker. Los scores contables no se presentan como predicciones ML.

### Informes de acciones

Cada análisis terminado ofrece Excel empresarial de 20 hojas y JSON. El PDF
se prepara bajo demanda. Se usan los resultados mostrados, sin otra consulta
de mercado durante la descarga. El Excel conserva sus fórmulas DCF, históricos,
escenarios, control de cambios, diagnóstico, fuentes y revisión del bot cuando
existe. MC, evidencia y opinión son snapshots: editar celdas no los vuelve a
ejecutar. El propio archivo explica qué debe regenerarse.

## Warrants

Soporta warrants bancarios vanilla europeos (BSM) y americanos (árbol CRR), con
paridad y FX explícitos. Calcula precio teórico, intrínseco/temporal, IV del mid,
delta y vega por warrant, elasticidad, cobertura y cinco stresses de spot.

La consulta gratuita solo obtiene el subyacente. El contrato, ISIN, emisor,
bid/ask, volatilidad, dividendos y tipos requieren datos del analista. La consulta
queda asociada a su ticker: no se atribuye a otro símbolo al cambiarlo. Si se
modifica el spot consultado, el informe lo identifica como manual/modificado.
La consulta usa TTL de cinco minutos; los datos de la fuente pueden retrasarse.

Sin bid/ask se conserva la valoración teórica, pero IV, spread, coste máximo y
P&L de compra aparecen como no disponibles. El break-even de compra usa el
ask, mientras que la elasticidad de la cotización observada usa el mid. Las
unidades y estas convenciones se explican junto al resultado.

Cada cálculo terminado permite descargar:

- Excel de tres hojas: Resumen, Escenarios e Inputs. Incluye fórmulas de
  exposición/P&L, payoff a vencimiento, gráfico, contrato, fuentes y fecha.
- JSON `warrant-1.0` con contrato, spot, volatilidad, tasa efectiva, dividendos,
  bid/ask, cantidad y observación del subyacente. Puede reproducirse con
  `data.warrant_service.analyze_warrant(WarrantContract(**p['contract']), **p['inputs'])`.

Los precios son snapshots calculados por el núcleo compartido. El Excel no
implementa un segundo árbol CRR ni recalcula primas al editar inputs. Recalcula
en la aplicación y descarga otro archivo para un contrato o fecha nuevos.
El estado del informe advierte si se modifica cualquiera de los inputs de
precio, contrato o cantidad dentro del Excel.

API: `POST /api/v1/research/warrant` y `/warrant/excel` aceptan los mismos
inputs; la segunda devuelve XLSX. `underlying_ticker` es opcional.

## Historial y procedencia

Los últimos ocho análisis de acciones/warrants permanecen en la sesión de
Streamlit. Abrir uno restaura su resultado y sus descargas. No equivale a una
base de datos permanente: guarda el JSON si lo necesitas después de cerrar la
sesión. Los nombres de informe incluyen el hash del resultado para distinguir
varios análisis del mismo instrumento. Un intento fallido conserva el último
resultado terminado con su identidad y fecha, sin reemplazarlo por datos ficticios.

## Otras funciones y límites

Otros instrumentos usa el mismo núcleo para bonos regulares, opciones europeas,
NAV y P&L de cartera con posiciones largas/cortas. Son herramientas manuales.
Backtesting conserva el runner momentum, costes, selección top N y artefactos.
No hay ejecución real de órdenes, gestor completo de fondos ni optimizador
profesional conectado.

Turbos, barreras, inline, quanto, warrants corporativos dilutivos y bonos
callable/OAS necesitan motores específicos. No se valoran fingiendo que son
vanilla. Las fuentes gratuitas no ofrecen cobertura ni tiempo real garantizados.

El redactor local es experimental y requiere revisión semántica. Los seis
módulos de señales tampoco son seis analistas autónomos con fuentes completas.
La prosa y los votos derivados del mismo DCF no multiplican por defecto la
evidencia independiente del precio. ERP 2% es un supuesto, no un error prometido.

## Validación de esta revisión

Se prueban navegación, entrada manual/demo, las nueve capas visibles, cambio y
restauración de instrumento, revisión de g con recálculo y preservación del
snapshot original, exportación API/UI, inputs de warrants completos, ausencia
de cotización, fórmulas y cachés del Excel para ejercicio europeo y americano.
La revisión visual por navegador no pudo completarse: el control de escritorio
no pudo verificar la URL. No se afirma que haya pasado una inspección visual.
Se comprobó además el recálculo en una instancia aislada de Microsoft Excel:
las tres hojas de warrants no presentan errores de fórmula, el P&L coincide
con el motor y el aviso de inputs modificados reacciona al cambiar la cantidad.
La pantalla online completó también una consulta AAPL con datos Yahoo reales,
sin bot ni contraste SEC en esa comprobación, y preparó las dos descargas.
