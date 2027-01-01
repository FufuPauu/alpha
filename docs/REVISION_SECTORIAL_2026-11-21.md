# Revisión sectorial y del gestor - 21 de noviembre de 2026

**Versión:** 1.1 de esta revisión documental; aplicación 2.0.0; ediciones de dossier `sector-v3`.

**Fecha de corte:** 21 de noviembre de 2026, 21:27 CET (20:27 UTC), para la verificación nueva. Cada snapshot conserva su propia fecha de observación; este corte no actualiza sus datos.

**Qué se ha ejecutado:** 55 pruebas en una base PostgreSQL temporal, comprobación de límites de texto en 157 páginas y revisión visual de cuatro páginas. Véanse los registros y el alcance en «Validación».

**Qué no se ha comprobado:** exactitud independiente de entradas de proveedores, capacidad predictiva de las valoraciones, cobertura exhaustiva del pipeline farmacológico, recuperación operativa y calidad visual de las otras 153 páginas. No se ha repetido la compilación del frontend: `npm` no está disponible en el entorno de esta revisión.

**Variables o cifras dependientes de proveedores:** precios, FX, acciones, estados y fechas de cierre, inversiones corrientes, identidad de emisores y patrocinadores, registros de ensayos y etiquetas. Los precios de modelo, potenciales y pesos terminales se calculan con esas entradas y con supuestos editables.

## Cómo interpretar la evidencia

- **Comprobación ejecutada:** resultado fechado con comando, salida o artefacto identificable; prueba solo el alcance indicado.
- **Ejemplo histórico:** snapshot o informe archivado. Una reproducción aritmética no valida independientemente los datos originales.
- **Descripción de implementación:** comportamiento previsto por el código; las pruebas cubren casos concretos, no todas las situaciones posibles.
- **Criterio económico:** marco de diligencia o supuesto de valoración; no constituye una demostración empírica ni una predicción.

## Definiciones

FCFF (*free cash flow to the firm*) es el flujo de caja libre para la empresa; SBC (*stock-based compensation*), la remuneración en acciones; PK/PD, farmacocinética y farmacodinámica; NAV (*net asset value*), el valor neto de activos; ARR (*annual recurring revenue*), los ingresos recurrentes anualizados; RPO (*remaining performance obligations*), las obligaciones de desempeño pendientes; FFO/AFFO (*funds from operations / adjusted funds from operations*), los fondos de operaciones y su medida ajustada. ARR, RPO y AFFO requieren comprobar la definición del emisor. RPO tiene un significado distinto en el runbook: objetivo de punto de recuperación.

**«AJUSTADO»** designa un escenario de supuestos con crecimiento y margen más prudentes y mayor descuento; no una cotización ajustada por dividendos o inflación.

## Descripción de implementación y alcance sectorial

El dossier incorpora cuatro bloques nuevos para acciones: especialización sectorial, partidas adicionales, mapa de evidencia e integridad. Mantiene las fuentes y el snapshot originales; la carpeta `dossiers/sector-v3` conserva separadas las nuevas ediciones. La longitud es variable y el servicio cuenta las páginas reales. Tablas y párrafos continúan automáticamente, con encabezados y marcadores de navegación.

## Cobertura

`research/context.py` define 21 grupos: farmacia/biotecnología, banca, seguros, inmobiliario/REIT, semiconductores, software, hardware, energía, utilities, minería, química/materiales, automóvil, distribución/consumo discrecional, consumo básico, transporte/logística, aeroespacial/defensa, industria, telecomunicaciones, medios/plataformas, servicios/equipamiento sanitario y servicios financieros. Son marcos de diligencia; las preguntas pendientes no se presentan como hechos verificados.

Los tipos de activo incluyen acciones, ETF, fondos, bonos, índices, criptoactivos, divisas, futuros, opciones, warrants, materias primas y entidades no cotizadas. Las fichas de instrumentos distintos de acciones explican sus términos y métodos específicos. No implementan una valoración contractual completa de todos ellos: si faltan términos, queda pendiente y se bloquea el FCFF empresarial y la elegibilidad para compras automáticas.

## Fuentes y contabilidad

Se amplían las observaciones de la SEC y Yahoo Finance con beneficio bruto, investigación y desarrollo (I+D), SBC, intereses, inventarios, cuentas por cobrar e inversiones financieras corrientes, conservando las reglas de conciliación, unidad y fecha. Se amplían hasta 40 documentos SEC. Las inversiones corrientes observadas se excluyen del circulante operativo y capital invertido y se incorporan al puente de deuda neta. Si faltan, se declara la limitación; no se arrastra el dato de otro ejercicio.

Farma consulta ClinicalTrials.gov y openFDA, con caché, límites de tiempo y tamaño, y coincidencia conservadora del patrocinador principal o fabricante. La muestra es de hasta 12 registros de ensayo y cuatro etiquetas, antes de filtrar identidad; no representa todo el pipeline. Filiales, licencias y propiedad económica requieren conciliación adicional. No se deducen aprobaciones de fases clínicas ni de etiquetas SPL. Los mecanismos, PK, PD, indicaciones y advertencias se reproducen como extractos de la fuente, que puede estar en inglés. No se traducen automáticamente ni se inventan campos ausentes.

## Ejemplo histórico: captura de NVIDIA

El registro archivado identifica el snapshot `a8265d98-f51a-4ea1-b5f2-fb1124ac04ef`. Precio observado: 125,53 USD; modelo: 57,71377156458537 USD; potencial: -54,02392132192673 %. La [auditoría archivada de la captura](../output/pdf/sector_2026-11-21/NVDA-auditoria-captura.json) recoge cuatro precios y proporciones de escenarios y una reproducción con diferencia absoluta cero. Esta revisión documental consulta ese registro, sin repetir la comparación con la captura original ni ejecutar nuevamente ese cálculo histórico. El resultado archivado respalda la coherencia aritmética con las entradas guardadas; no certifica que el valor razonable sea 57,71 USD ni la exactitud independiente de todas las entradas. El descuento es un supuesto editable y el crecimiento se normaliza con historia anual.

El 90 % corresponde a disponibilidad de nueve de diez indicadores. No expresa precisión ni confianza. El peso del terminal es valor presente terminal / valor de empresa (EV). El informe incluye el cuarto escenario, «AJUSTADO», definido arriba. La captura no incorporaba inversiones financieras corrientes: se señalan expresamente como revisión pendiente en el informe, preservando el análisis histórico.

## Gestor: descripción de comportamiento implementado

- La caché de FX amplía el intervalo cuando otro activo de la misma moneda requiere una historia más larga.
- El percentil P10 se compara en moneda de cuentas antes de aplicar el movimiento relativo de la cotización.
- Los cambios materiales de FX solicitan investigación nueva; las marcas inválidas producen espera documentada.
- El redondeo de tickets respeta el límite de entrada del 3 % y el límite por posición del 6 %, incluidos costes. El límite de entrada se vuelve a verificar al liquidar la orden dentro de la transacción.
- La integridad fallida y los instrumentos incompatibles bloquean nuevas compras. Las posiciones con análisis de una versión anterior solicitan actualización y esperan; no se reescribe su evidencia histórica.

## Validación

Ejecución nueva del 21 de noviembre de 2026, de 21:27:07 a 21:27:14 CET: **55 pruebas superadas, cero omitidas y una advertencia**, salida `55 passed, 1 warning in 5.16s`, código de salida 0. Entorno: Windows, Python 3.10.11, PostgreSQL 17.6 en `127.0.0.1:55438`. La base `sector_review_dd4f3a5984c94897bf8adb6252a68ac6_test` se creó para esta ejecución y se eliminó al terminar; las pruebas usaron almacenamiento temporal. No se ejecutaron órdenes de prueba sobre la cartera del usuario.

Desde la raíz del repositorio, el comando reproducible es:

```powershell
.\.venv\Scripts\python.exe scripts/verify_sector_revision.py
```

El script crea una base nueva con sufijo `_test`, configura `ALPHAS_TEST_DATABASE_URL` solo en el subproceso y ejecuta exactamente `.\.venv\Scripts\python.exe -m pytest -q -ra`. Requiere permiso para crear y eliminar esa base aislada; no debe apuntar a un servidor sin autorización. La [salida completa](evidence/sector_2026-11-21/pytest.txt) y los [metadatos con comando absoluto y hash SHA-256 de la salida](evidence/sector_2026-11-21/pytest.json) permiten comprobar el resultado. La advertencia procede de la integración de `httpx` con `starlette.testclient` y permanece pendiente de resolver.

La afirmación anterior sobre TypeScript y Vite queda como antecedente sin salida verificable aportada. En esta revisión, el intento `npm run build` desde `frontend` no llegó a ejecutarse porque PowerShell no encontró `npm`; no se declara aprobada la compilación.

Comprobación de los informes existentes, sin regenerar ni modificar sus datos:

| Documento | Páginas comprobadas automáticamente | Páginas revisadas visualmente |
| --- | --- | --- |
| `AAPL.pdf` | 1–29 | Ninguna |
| `MSFT.pdf` | 1–29 | Ninguna |
| `ITX.MC.pdf` | 1–29 | Ninguna |
| `NVDA-captura-revisada.pdf` | 1–29 | 1 y 29 |
| `LLY-biologia-y-ensayos.pdf` | 1–41 | 1 y 41 |

Automatismo: PyMuPDF extrajo todos los bloques de texto y comparó sus rectángulos con el de cada página: cero bloques fuera de página en 157 páginas. Se renderizaron las cuatro páginas indicadas a PNG a 100 ppp con `get_pixmap(dpi=100)` y se inspeccionaron las imágenes. Se comprobaron legibilidad, tablas, encabezados, pies, avisos de datos ausentes y continuidad de extractos. El [registro por archivo](evidence/sector_2026-11-21/pdf.json) conserva fecha, páginas, método y SHA-256. Este control geométrico no detecta todos los solapamientos ni valida cifras o contenido científico.

**Incidencia visual pendiente:** la portada de Lilly muestra signos «?» en palabras acentuadas del aviso de ejemplo biomédico. En la página 29 de NVIDIA el identificador `LIQUID_INVESTMENTS` se parte entre líneas. No se certifica calidad tipográfica completa de estas copias históricas.

La muestra biomédica archivada de Eli Lilly se describe como seis ensayos y cuatro etiquetas conciliadas; ese recuento y la conciliación no se han repetido contra los proveedores en esta revisión. Es una demostración de contenido científico sin cotización ni cuentas incorporadas, no una valoración económica ni una validación clínica. Las salidas están en `output/pdf/sector_2026-11-21`; las nuevas ediciones se almacenan bajo `dossiers/sector-v3`, relativo a la raíz de almacenamiento configurada.
