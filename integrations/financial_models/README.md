# Modelos financieros y Qlib

Se conservan los árboles de trabajo completos de los seis repositorios en
`.runtime/vendor`, con revisión fijada en `catalog.json` y hashes de cada
fichero en `.runtime/financial-model-sources.json`. Son 1.224 ficheros: Kronos
92, finBERT 18, TSFM_Finance 14, Qlib 643, FinGPT 440 y FiNER 17. No se
importan todas sus dependencias dentro del gestor.

| Proyecto | Uso conectado | Recursos seleccionados |
|---|---|---|
| [Qlib](https://github.com/microsoft/qlib) | `DatasetH`, `DataHandlerLP` y LightGBM reales; train/valid/test cronológicos, purga de cinco sesiones, referencia en EUR y artefacto reproducible | Plataforma `pyqlib 0.9.7` completa en el entorno; árbol de código upstream completo fijado por separado. No se presenta el wheel como compilación del HEAD clonado. |
| [Kronos](https://github.com/shiyu-coder/Kronos) | Trayectorias OHLCV, 128 barras terminadas, tres muestras; calendario de días laborables identificado como aproximación | Kronos-small y su tokenizer base |
| [TSFM_Finance](https://github.com/DeepIntoStreams/TSFM_Finance) | Chronos y TimesFM sobre retornos observados EUR | FinText Chronos Small 2022 Global y TimesFM 8M 2023 Augmented |
| [finBERT](https://github.com/ProsusAI/finBERT) | Clasificación positiva/neutral/negativa de extractos corporativos fechados | ProsusAI/finbert; el tono no verifica hechos ni predice beneficio |
| [FinGPT](https://github.com/AI4Finance-Foundation/FinGPT) | Plantilla upstream de instrucciones e inferencia de tono con adaptador LoRA y comprobación de memoria | FinGPT multitarea BLOOM-7b1 LoRA y modelo base completo, unos 14,2 GB de pesos base |
| [FiNER](https://github.com/nlpaueb/finer) | Encoder SEC-BERT-shape y candidatos numéricos, con formas, posiciones y similitud documental | SEC-BERT-shape. El encoder no incluye el clasificador de 139 etiquetas XBRL: el entrenamiento original y sus configuraciones están conservados, pero no se inventa un cabezal entrenado. |

Todos los pesos seleccionados conservan revisión, model card, tamaños y SHA-256
en su `download-manifest.json`. Código, pesos y datasets pueden tener licencias
distintas. El código finBERT es Apache-2.0; los pesos seleccionados declaran
CC-BY-NC-SA-4.0. SEC-BERT-shape declara CC-BY-SA-4.0. El adaptador FinGPT no
declara licencia en sus metadatos y el modelo base incluye su licencia RAIL;
se conservan las fichas originales y no se extrapola la licencia del código.

## Reproducir en Windows

```powershell
.venv/Scripts/python.exe scripts/setup_financial_models.py --download-weights
.venv/Scripts/python.exe scripts/run_financial_models.py --engines qlib kronos tsfm finbert finer --symbols AAPL MSFT
.venv/Scripts/python.exe scripts/run_financial_models.py --engines fingpt --symbols AAPL
```

`--sources-only` verifica los árboles y escribe sus hashes sin instalar paquetes.
El instalador utiliza Python 3.11.15 privado, separado del Python 3.10 del
gestor. `requirements.txt` define las dependencias directas y
`environment.lock.txt` guarda las versiones completas verificadas en Windows.
La pila original TensorFlow 2.8 de entrenamiento FiNER permanece en el
repositorio; no se mezcla con las dependencias modernas de inferencia.

## Funcionamiento

`GET/POST /api/portfolio/financial-models` consulta recursos y encola trabajo.
La pantalla Gestor → Investigación permite elegir motores y hasta ocho
símbolos. El planificador solicita los seis motores diariamente y rota entre
posiciones y candidatas recientes. Cada decisión muestra qué motores aportaron
evidencia fechada para la empresa. Los modelos
pesados se ejecutan de uno en uno, con un hilo numérico, prioridad inferior
a la normal en Windows y timeout. La vía de precios/revisión del gestor queda
en su cola reservada. FinGPT exige 17 GiB disponibles antes de cargar su base.
Los pesos se descargan durante instalación;
la inferencia tiene red desactivada y no recibe credenciales de la aplicación.

Los nuevos históricos conservan apertura/máximo/mínimo además del cierre,
ajustado y volumen; siguen pudiéndose leer Parquet anteriores. Si faltan series
EUR se solicita su captura con FX anterior fechado y referencia ACWI. Las barras
Kronos permanecen en moneda de cotización: no se convierten silenciosamente en
retornos totales EUR. Si falla la lectura corporativa se informa `NO_DATED_TEXT`.

Las salidas se registran antes de evaluar y se archivan en `app_config`. Qlib,
TSFM y el tono FinBERT pueden aportar características a los siguientes dossiers,
con disponibilidad posterior a la inferencia y caducidad de siete días. Solo
los dossiers que ya tenían esas características pueden usarlas al aprender de
su resultado posterior. No se atribuyen retrospectivamente predicciones nuevas
a decisiones antiguas. Los modelos preentrenados pueden haber visto datos del
pasado: el benchmark local no certifica ausencia de contaminación.

Ninguno puede escribir en el libro, enviar órdenes o aprobarse mediante su
propia respuesta JSON. La aprobación de expectativas operativas conserva sus
pruebas temporales, costes y replay contable. En las comprobaciones iniciales
Kronos y TSFM funcionaron con mercado observado, Qlib se evaluó sobre 501 cierres
comunes y FinGPT completó una inferencia CPU en unos 67 segundos. Son pruebas
de funcionamiento, no resultados de alpha.
