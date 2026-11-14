# Segunda revisión: acciones online, warrants y Excel

Se ha usado `C:\Users\Pau\Desktop\DFC empresas.xlsx` como referencia de formato
y contenido, sin modificarlo y sin tratar sus notas como instrucciones de ejecución.
Se inspeccionaron sus cuatro hojas y fórmulas con openpyxl.

## Problemas concretos del Excel de referencia

- `2_Modelo_DCF_y_Métricas!B49` llama P/E a precio dividido por NOPAT por acción.
  NOPAT no descuenta intereses y no es beneficio neto para el accionista.
- `3_Diagnóstico_Value_Trap!B19/B23` compara deuda/gastos actuales con EBITDA/EBIT
  del último año proyectado, pudiendo ocultar el apalancamiento actual.
- `3_Diagnóstico_Value_Trap!B46` emplea NI−FCF como accruals; el indicador de
  conversión de beneficio debe distinguir NI−CFO de la reinversión en Capex.
- Muchos `IFERROR(...,0)` convierten ausencia de datos en valores aparentemente
  seguros. Beneish puede aparentar seguridad con todos los inputs a cero.
- Sus doce escenarios contienen inicialmente los mismos shocks y probabilidades
  0,0833, que suman 0,9996. No son doce tesis diferentes ni probabilidades calibradas.
- g derivado con capitalización de mercado como capital invertido no es un ROIC
  operativo contable; un tope arbitrario no resuelve la inconsistencia.
- Restar SBC nuevamente después de EBIT puede duplicar un gasto ya reconocido.
- El terminal se descuenta con un factor mid-year sin explicar una convención
  terminal coherente. La entrega usa terminal al cierre y mid-year para flujos.

## Cambios implementados

La pantalla inicial permite buscar acciones con datos reales bajo demanda.
Se explicitan retraso, fecha, moneda, supuestos y métodos sin evidencia. Se
añadió un módulo de warrants vanilla bancarios con paridad explícita, BSM
europeo y árbol CRR americano, inversión de IV, exposición, break-even al
vencimiento y escenarios contra ask. Turbos, barreras, inline, quanto y
warrants corporativos dilutivos se rechazan como contratos no soportados.

Fuentes gratuitas verificables: Yahoo/yfinance para cotización y estados,
SEC XBRL para contraste por moneda/cierre y disponibilidad de filing, Treasury
10Y como proxy Rf con fallback identificado a Yahoo ^TNX, y BCE para FX.
No todas respondieron igual en esta sesión: SEC y BCE respondieron; Treasury
y FRED tuvieron timeouts. El fallo no se convierte en un dato observado falso.
La búsqueda online limita la reutilización del snapshot de mercado a cinco
minutos y permite forzar actualización. Eso no elimina el retraso del proveedor.
En el ejemplo AAPL, Yahoo etiqueta algunos años al 30 de septiembre mientras
SEC muestra un cierre fiscal en otro día de esa semana. Se marca la discrepancia
y reduce fiabilidad: no se transforma automáticamente en una coincidencia exacta.
Las cinco coincidencias comprobadas corresponden al cierre común de 2023.

Se corrige el tratamiento de impuestos en pérdidas (sin devolución inmediata
automática), la identidad EVA/DCF a cierre y los límites de escenario que podían
hacer que un bear mejorase artificialmente un margen negativo. MC y macro se
excluyen del promedio de precios por defecto; la opinión tampoco se convierte
arbitrariamente en una prima o descuento. Los scores de confianza son heurísticos,
no probabilidades calibradas de precisión o beneficio.

El Excel empresarial tiene 20 hojas: resumen, inputs, históricos, tres DCF,
terminal/bridge, capital, doce stresses con proyecciones por conductor,
sensibilidad, calidad, comparables, MC, nodos, opinión, fuentes, conciliación,
guía, control de cambios y ensemble. Las fórmulas tienen valores cacheados para
lectores sin recálculo; al abrir Excel se recalculan. Si cambian inputs, el resumen
avisa de regenerar MC, bot y verificaciones externas. No son resultados vivos
dentro de Excel ni una conexión RTD a mercado.

El bot utiliza un modelo local Qwen mediante un servidor llama.cpp portable en
loopback. No necesita una API de pago y no envía cuentas ni documentos privados
a terceros. Los modelos y binarios se descargan de sus repositorios oficiales
y se verifican con SHA256 cuando el proveedor lo publica. El modelo pequeño
inicial no superó los controles de formato/citas y fue sustituido por 7B Q4
(unos 4,7GB). La opinión se genera desde un dossier del análisis; se valida que
los IDs citados existan, pero eso no certifica semánticamente lo que escribe.
Una salida inválida se guarda como error y no como opinión aprobada.
Las salidas cacheadas vuelven a pasar los controles. Estos controles detectan
algunas contradicciones verificables, no toda posible interpretación errónea.
En el Excel de ejemplo final, las interpretaciones locales problemáticas se
conservaron como borrador rechazado y la revisión narrativa fue generada por
Codex en esta conversación, identificada como tal. No se atribuye ese texto a
Qwen ni se presenta la revisión de esta sesión como un servicio automático futuro.
`--review-file` permite incorporar revisiones de otros bots con autor e IDs de
evidencia, sin introducir textos subjetivos en las fórmulas o el código.

## Uso

```powershell
.\.venv\Scripts\python.exe launcher.py --dashboard-only
.\.venv\Scripts\python.exe main.py --ticker AAPL --rf 0.04 --kd 0.055 --years 8 --exit-multiple 10 --cik 320193 --bot
```

API: `POST /api/v1/research/company`, `/company/excel` y `/warrant`.
Para instalar el modelo en otra máquina: `python scripts/setup_local_analyst.py`.
No se instala un servicio del sistema: el proceso local se cierra tras generar.

La cotización de un warrant concreto requiere bid/ask y condiciones finales de
su emisor; no se afirman cotizaciones gratuitas completas de BME ni de un broker.
Los datos públicos no reemplazan una base point-in-time licenciada y completa.
