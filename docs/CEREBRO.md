# Cerebro y aprendizaje

Abre el [panel local](http://127.0.0.1:8517/#cerebro). La primera consulta histórica reconstruye las capturas y puede tardar. La caché se renueva cada 15 minutos. Si el servicio está cerrado, utiliza el acceso directo del proyecto. El servidor aplica la migración de PostgreSQL al arrancar. La versión de referencia previa al panel es el commit e553d8f.

## Cómo leer el panel

- **Evolución** muestra el retorno local a 63 sesiones frente al observado y permite cambiar a errores absolutos. El RMSE del grupo pondera cada bloque. La comparación global de motores pondera cada cotización por igual. Las empresas sin correspondencia de sector se muestran aparte. El peso en precio es la influencia de la red en la estimación de corto plazo. No equivale al porcentaje de capital.
- **Motores** compara el error cuadrático contra la mejor referencia entre retorno cero y media histórica. La alerta por caída de más de cinco puntos porcentuales en los últimos cuatro bloques es descriptiva. La matriz de Pearson agrupa todos los bloques disponibles. Puede haber empresas expuestas a las mismas fechas y riesgos. Una correlación alta no demuestra que dos modelos sean idénticos.
- **Seguimiento** guarda la primera revisión de cada semana desde el inicio del mandato. Si el proceso estuvo apagado, las semanas sin revisión quedan sin datos. También muestra solicitudes de actualización y decisiones congeladas para empresas evaluables. La comparación de precios empieza al primer cierre posterior al día UTC del registro. Se evalúa al disponer de 63 retornos siguientes en otra revisión completa. Se registran errores de signo, comparación con el comité y movimientos superiores a la volatilidad prevista. Estas etiquetas no demuestran causalidad. No incluyen dividendos, divisa ni comisiones y no representan el resultado del libro.
- **Documentos** permite adjuntar, buscar, consultar y borrar textos. Elige la cotización con la que se identifica el documento o guarda una lectura general. La selección manual identifica al emisor. Si el archivo declara un ISIN mediante `ISIN: XX…`, debe coincidir. La detección de temas se basa en palabras clave. El panel sugiere comprobaciones sectoriales y muestra cifras junto al último informe.

## Lectura y privacidad

Se admiten PDF con texto, DOCX, PPTX, XLSX, CSV, TXT y Markdown. Máximo de 8 MiB, 600.000 caracteres, 20.000 líneas, 1.000 cifras y 400 páginas PDF. Se leen párrafos y celdas, sin OCR ni ejecución de macros o fórmulas. Para tablas usa CSV UTF-8 o Excel con fecha ISO guardada como texto, sin celdas combinadas ni columnas vacías. No se garantiza conservar el orden visual de PDF o presentaciones.

Cada fila usa cinco campos. La [plantilla](ejemplo_cifras.csv) contiene cifras ficticias. Se admiten ventas, beneficio neto, EBIT, efectivo y deuda. El importe usa punto decimal y ninguna separación de miles. Las unidades 1, K, M y BN equivalen a 1, mil, millón y mil millones. Se exige el mismo periodo y moneda sin conversiones implícitas. Se considera coincidencia con una tolerancia relativa del 0,1 % o absoluta de 0,01 unidades. Un dato no conciliado no sustituye al proveedor.

El original se procesa en memoria. PostgreSQL conserva el texto, nombre, SHA-256, fechas, empresa, temas y observaciones. Los duplicados exactos conservan su primera ficha. El borrado elimina esa ficha. Las comparaciones ya congeladas conservan las variables derivadas y las huellas necesarias para auditarlas. Copias de seguridad previas pueden contener datos. La instalación está pensada para uso local privado. Los usuarios que acceden al mismo servidor autorizado comparten la biblioteca. No expongas el puerto local a internet.

## Aprendizaje y límites

Un adjunto asociado puede solicitar una revisión de Financial Hub por símbolo y día. Solo se consulta el símbolo. Cada seis horas, con el gestor activo, se pueden revisar hasta dos símbolos adicionales con datos incompletos si hay menos de doce estudios pendientes. Se respetan las pausas, la autoridad del gestor y los reintentos. La integración usa el proveedor de lectura configurado y no rastrea fuentes externas arbitrarias.

La comparación documental usa el margen neto del último ejercicio únicamente si ventas y beneficio neto están conciliados. Si los registros de ese periodo se contradicen o hay más de 100 documentos para esa identidad, se excluye la variable. Se utiliza la cifra de referencia y la fecha de recepción. Sin etiquetas maduras la corrección empieza a cero. Después ajusta el residuo del retorno mediante una regresión regularizada sin intercepto, con penalización unitaria y corrección máxima de cinco puntos. Es un ensayo sobre la utilidad del margen corroborado. No incorpora texto libre a los pesos neuronales.

La comparación de una alternativa requiere 12 bloques prospectivos como mínimo, menor pérdida media, mejora en los últimos cuatro y p unilateral ≤ 0,025 en la prueba de signos por cotización. El umbral contempla dos candidatos, sin ajuste global por revisiones repetidas o múltiples emisores. Si la evidencia se deteriora se pierde la preferencia. Esta elección solo se registra en el experimento. No se promueven modelos a gestión de capital ni se modifica el código automáticamente. Los cambios de estrategia requieren una nueva validación.

## Verificación

Para repetir la comprobación ejecuta `python scripts/verify_manager_revision.py` con PostgreSQL local y permisos de crear una base de pruebas desechable. Para un ensayo sin escritura usa `python scripts/audit_hub_mandate.py`. En `frontend`, ejecuta `npm ci` y `npm run build`. Los datos de usuario, capturas, modelos descargados e informes generados se excluyen del repositorio.


## Fechas y lectura contable

Un cambio de año no invalida automáticamente el último ejercicio. Para un recorte de periodos se comprueban la ventana solicitada, la continuidad de las etiquetas y la antigüedad del cierre real, con un máximo de 550 días. Se exige que los cuatro estados compartan los mismos periodos. Si faltan filas esenciales por recorte se solicita una segunda ventana conjunta. Se conservan las capturas originales. Un trabajo parcial nunca se convierte en aprobación al repetir la lectura. El planificador solicita de nuevo los casos recuperables del cambio de año, uno por ronda mientras haya menos de tres investigaciones en curso o pendientes.

La fecha de publicación conjunta es la última confirmada entre componentes. Si falta, se buscan en Financial Hub los documentos anuales que sustentan las cuatro tablas. Se comprueban referencia del instrumento, identificadores, moneda, ejercicio, fecha de cierre y hora de aceptación o publicación. Si hay una revisión posterior se retrasa la disponibilidad hasta esa fecha. Una fecha desconocida permanece sin confirmar. No se usa el anuncio trimestral ni se reconstruye un histórico fundamental con las cuentas de hoy.

Las cifras por sector se calculan sobre ejercicios conciliados. En banca y seguros se separa el patrimonio del endeudamiento industrial. El ROE usa el beneficio sobre el promedio de los dos saldos de patrimonio. En energía y materiales se indica cuántos márgenes entran en la mediana. En innovación se muestra el peso de I+D si se conoce, y en infraestructura la inversión sobre el flujo operativo. Se suspende la valoración industrial para inmobiliarias e intermediarios que requieren otro método. La ausencia de una cifra no implica cero.

## Evaluación compartida

La red usa cinco variables derivadas de los retornos filtrados de forma causal y una capa de doce unidades con activación tanh. Las tres salidas se entrenan con retornos sin suavizar, en moneda local, en bloques de 63 sesiones por cotización. Cada sector con dos cotizaciones como mínimo ajusta el residuo del modelo común y cada cotización ajusta el residuo restante. Los ajustes necesitan cuatro observaciones como mínimo y usan regresión regularizada. Si falta un ajuste se conserva la predicción del nivel anterior. El modelo incremental individual sigue su propio seguimiento.

La prueba reserva el último año disponible y excluye bloques que cruzan el corte. Las métricas agrupan observaciones de empresas que pueden moverse juntas. El universo y los sectores son los disponibles hoy. El resultado histórico no mide el rendimiento de una estrategia que hubiera podido elegir ese universo en el pasado. Al reajustar para los pronósticos recientes se respetan los cierres de los mercados más rezagados. El seguimiento congela la previsión y cuenta 63 retornos a partir del primer cierre posterior al registro.

## Evidencia para compras simuladas

La prueba binomial unilateral contrasta la frecuencia de bloques netos positivos frente a 0,5. Usa al menos 12 bloques completos de 21 sesiones dentro de las últimas 504, en EUR, descontando costes en ambos extremos. Holm se aplica dentro de cada revisión, contando también las hipótesis sin contraste disponible. Se exige p ajustado como máximo 0,05 y rentabilidad neta compuesta positiva. Las reservas de compra sin ambas comprobaciones se cancelan. El segundo contraste compara el retorno neto con el promedio bruto de al menos tres instrumentos distintos con idénticos cierres. Se presenta por separado y no habilita compras.

La prueba de signos presupone independencia entre bloques. Separarlos evita contar las mismas sesiones dos veces, pero puede persistir dependencia temporal. El ajuste por revisión no controla una secuencia ilimitada de revisiones. Ninguno de estos contrastes acredita alfa ajustado por riesgo.
