# Auditoría transversal — 15 de noviembre de 2026

## Alcance real

Inventario y análisis de imports/estructura de todos los módulos Python del
repositorio, excluyendo entornos, cachés y resultados. Revisión detallada de
recorridos de datos, diagnóstico contable, DCF, selección, persistencia,
convenciones y exportación; batería completa de regresiones y prueba DOM.
Esto no es una certificación matemática línea por línea de todo el repositorio,
ni una auditoría de estados financieros o de seguridad externa.

El inventario no encontró scaffolding vacío no utilizado. No se han borrado
módulos funcionales basándose solo en falta de imports estáticos.

## Fallos demostrados y correcciones

| Hallazgo | Efecto | Corrección y comprobación |
|---|---|---|
| Diagnóstico contable dependiente del orden de entrada | Un array ascendente podía usar el ejercicio antiguo como actual | Orden por FY, rechazo de cierres duplicados/futuros; test de invariancia |
| NaN, infinito, booleanos e importes incompatibles | Ratios/alertas no fiables o fallos de comparación | Validación finita por operando, moneda, unidad, periodo y dominio; campos rechazados explícitos |
| CFO−Capex llamado flujo al accionista | Interpretación incorrecta de financiación disponible | `cash_after_capex`; no es FCFE ni FCFF; esquema `accounting-diagnostics-2` |
| Modelos industriales podían alcanzar entidades financieras | Falsos semáforos de solvencia/manipulación | Ruta banca/seguros explícita; sin Altman/Beneish/Piotroski industrial |
| Cada búsqueda volvía a las primeras páginas | Rotar países y orden no alcanzaba páginas interiores | Cursor persistente por ámbito, país, banda y orden; continuación/reinicio explícitos |
| Progreso de cursor tras error de transporte | Riesgo de omitir empresas | Solo guardar lotes con transporte completo; reintentar tras fallo |
| Presentación de arquitectura aspiracional como existente | Expectativas incorrectas sobre backtest/ejecución | Aclaración del estado de `ARCHITECTURE.md` |

No hay consumidores internos del antiguo nombre `fcf_to_equity_proxy`. Los
clientes externos deben pasar a `cash_after_capex`; las capturas antiguas se
conservan y no se reescriben.

## Búsqueda progresiva

La rotación geográfica se mantiene. Cada combinación de países, capitalización
y orden conserva un cursor independiente, con caducidad de siete días. Al
completar un segmento, el siguiente recorrido empieza de nuevo. El selector
«Recorrido del universo» permite reiniciar voluntariamente. Caché y estado de
continuación quedan en directorios locales ignorados por Git.

Prueba real del transporte público: 100 emisores en el primer lote y 100 en el
siguiente, con cero identificadores repetidos. Esto verifica la continuación,
no la exactitud económica de las cifras del proveedor ni cobertura exhaustiva.
Las páginas pueden pertenecer a instantes distintos: no se declara un universo
point-in-time congelado ni libre de sesgo de supervivencia.

Una invalidación del cursor por el proveedor puede exigir reiniciar; no se
avanza silenciosamente después de un error. La caducidad y los cambios de
composición limitan cualquier afirmación de exhaustividad entre ejecuciones.

## Decisiones de modelo pendientes de preferencia

- ERP: se conserva el 2% solicitado previamente. Pasar a estimaciones fechadas
  por mercado exige elegir metodología, fuentes y fallback explícitos.
- Candidatura provisional y tesis validada: el recuento de criterios y el
  porcentaje favorable actuales son reglas de política, no probabilidades
  calibradas. Se ha solicitado preferencia para separar ambos niveles.
- Los criterios de caja, rentabilidad y deuda están correlacionados. Un número
  de PASS no demuestra diversificación de la evidencia ni independencia.
- Contexto macro de referencia no mide la exposición geográfica de ingresos
  ni estima causalidad. Faltan series/exposición específicas para ese fin.
- Identidad de un fármaco, promotor de ensayo y titular económico del activo
  son relaciones distintas; faltan fuentes específicas para ligarlas de forma
  automática a todos los emisores. Ninguna se sustituye por texto genérico.
- Las curvas, convenciones y simulaciones verifican coherencia numérica dentro
  de sus supuestos. No garantizan error predictivo ni calidad de ejecución real.

## Verificación reproducible

`python -m pytest -q` ejecuta el conjunto de regresiones. Los casos nuevos están
en `tests/test_accounting_audit.py` y `tests/test_discovery_continuation.py`.
`web/qa_research.mjs` comprueba integración DOM, unidades y descarga, sin ser una
revisión visual en navegador. Los resultados de mercado utilizados para QA se
guardan localmente y no se incorporan al repositorio.
