# Verificación de la entrega · 12 noviembre 2026

Entorno real de la sesión: Windows, Python 3.10.11, Streamlit 1.60.0.
Las versiones de las librerías utilizadas también se exportan dentro de cada
snapshot, junto con semilla, hash del código y hash de inputs.

La línea base fue **10 tests aprobados**. La suite ampliada tras la segunda revisión comprende **69 tests**
y verifica fórmulas, invariantes financieros, nodos, degradación, reproducción,
API, export y la navegación/ejecución de inputs de Streamlit.

Comando de comprobación:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

Resultados comprobados:

- BSM contra precio analítico conocido, put-call parity, IV round-trip y Greeks
  contrastadas con diferencias finitas independientes.
- Bono a par, inversión YTM, duración contra derivada numérica, dirty/clean y
  rechazo de curvas en moneda distinta.
- Merton recupera parámetros conocidos a partir de equity/vol sintéticos
  identificados como fixture de prueba; probabilidades bajo Q explícitas.
- Puente EV→equity, caja una sola vez, terminal al cierre, WACC con pesos objetivo.
- DCF coincide con Monte Carlo de incertidumbre cero en year-end, mid-year y stub.
- Los diez nodos activan las condiciones esperadas; se distingue dato faltante,
  warning y fail. El mapeo de penalizaciones es explícito.
- DDM constante coincide con Gordon; RI sin exceso de ROE coincide con book value.
- Etiquetas ML se purgan por su fecha final antes de entrenar cada fold.
- Cache TTL/reintentos, fallback stale y falta de precios sin datos ficticios.
- Extractor legado y downloader común dan el mismo precio al escalar todos los
  importes y acciones; los ceros se preservan; una extracción fallida no crea demo.
- JSON reproduce capas y consolidado; PDF tiene 24 páginas; Excel y HTML offline
  se generan; API responde y rechaza payloads incompletos.
- AppTest abre seis pestañas, ejecuta inputs manuales y navega al laboratorio.
  Se comprobaron también las pantallas DCF y alphas existentes sin excepciones.
- Servidor Streamlit real: HTTP 200 en la página y en `/_stcore/health` sobre
  un puerto de verificación. El proceso de prueba se detuvo al acabar.

Pruebas operativas adicionales realizadas:

- `main.py --demo --exit-multiple 10`: nueve capas y seis bots con evidencia
  ilustrativa, más export completo. No es un resultado de inversión real.
- Yahoo/yfinance: descarga real de AAPL completada y ejecución del análisis con
  Rf/Kd explícitos. L2/L3/L4 calculan; otras capas requieren sus inputs y aparecen
  SKIPPED. Eso no verifica cobertura histórica, exactitud del proveedor ni licencia.
- `main.py --research --provider synthetic`: el pipeline anterior sigue generando
  Parquet y resumen; fuente marcada como synthetic.
- Opcionales GARCH y SVI: ejecutados sobre fixture ilustrativo; ajuste disponible
  y sin ERROR de capa. Heston se contrasta contra BSM en el límite de varianza fija.

Hay un aviso de deprecación de Starlette/httpx en el adaptador TestClient de las
dependencias instaladas; no impide los tests. Algunas pantallas conservan la API
Streamlit `use_container_width`, funcional en este entorno pero deprecada.

La validación de UI se ha realizado con AppTest. No se ha inspeccionado una
captura real del navegador. No se ha publicado una web, conectado un bróker ni
verificado servicios que requieren claves no configuradas.

Segunda revisión: se recalculó un workbook de 20 hojas con Microsoft Excel COM,
en una instancia propia oculta, sobre cuentas reales descargadas. No hubo
errores de fórmula. El precio base coincidió con Python hasta precisión de
coma flotante; los 12 stresses devolvieron precios distintos, y editar el
crecimiento inicial movió el valor y activó el aviso de snapshot modificado.
El fichero de referencia del usuario no se abrió para escritura.

Se probaron SEC companyfacts y ECB FX (HTTP 200); Treasury/FRED tuvieron timeouts,
y el fallback gratuito de Rf ^TNX devolvió dato y fecha con procedencia explícita.
Se obtuvieron cinco comparaciones de magnitudes/periodos coincidentes entre SEC
y Yahoo. Eso no acredita todos los datos, vintages, ni todos los emisores.

La narrativa local se generó con Qwen 7B y se contrastó; se detectaron errores de
interpretación y se reforzaron el dossier, las citas y los controles de
contradicción. Es una opinión generada no certificada, nunca auditoría contable.
El host de navegador de revisión no estuvo disponible; no se afirma inspección
visual con screenshot. Las pantallas nuevas y sus formularios pasan AppTest.

No hay medición ni garantía de un error predictivo de valoración del 2%.
El inventario completo, los métodos parciales y el trabajo pendiente constan en
[LAYER_SYSTEM.md](LAYER_SYSTEM.md).
