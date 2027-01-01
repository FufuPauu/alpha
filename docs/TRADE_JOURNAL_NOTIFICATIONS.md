# Registro de operaciones, aprendizaje y avisos

Cada nueva compra o venta crea su expediente `trade_journal` y sus avisos pendientes en la misma transacción que el movimiento. Si la operación se revierte, se revierten también expediente y avisos. La clave única de operación evita generar otro expediente o correo por reintentos del gestor. Se incluyen compras autónomas, compras provisionales y ventas manuales/autónomas.

El expediente congela los motivos, tesis, perfil de umbrales, unidades/pesos anteriores y objetivo cuando estaban registrados, análisis y huella de origen, precio/FX, gastos, reserva fiscal, comprobaciones de capacidad de compra y ajuste de aprendizaje aplicado. Las alternativas no cuantificadas quedan identificadas como tales; no se inventa que el gestor calculó una comparación que no guardó. La integridad se comprueba contra el documento y el movimiento original. Los registros nuevos no sobrescriben el motivo original al conocerse el resultado.

El expediente guarda también una síntesis numérica del análisis utilizado: valoración condicionada, margen de seguridad, ROIC/ROIIC, conversión de caja, riesgo histórico y, cuando estaban disponibles, argumentos a favor/en contra, shocks adversos y condiciones de invalidación. El aviso incluye la brecha condicionada y adjunta esta memoria, además del motivo operativo. Nunca se presenta esa brecha como un retorno previsto.

Los movimientos anteriores se reconstruyen solo con sus datos guardados y se etiquetan como reconstruidos. No se reescribe `paper_event` ni se mandan correos históricos en esa reconstrucción. Si falta la explicación original, el expediente lo dice.

## Qué aprende y cuándo

Los seguimientos `trade_outcome` se guardan por separado, a 21, 63 y 252 sesiones comunes con el proxy World en EUR. Exigen precios comparables, fecha de captura disponible y ausencia de huecos largos. El cálculo compara comprar con conservar efectivo y vender con mantener las acciones. Cuando hay sustitución vinculada en el libro, incorpora sus unidades, coste y valor posterior. Para el efectivo sin sustitución vinculada se supone rendimiento cero. Los resultados son descriptivos y los valores finales se marcan a mercado.

El resultado de un trade no modifica por sí solo el modelo. La calibración existente conserva sus comprobaciones de cohorte, madurez, separación temporal y mejora fuera de muestra; el feedback de ejecución alimenta sus costes observados. Un beneficio aislado no se etiqueta automáticamente como acierto, ni una subida después de vender demuestra que la reducción de riesgo fuera un error. La interfaz muestra cuántas calibraciones están realmente validadas y qué ajuste se aplicó al decidir. En la revisión inicial no había calibraciones validadas: el sistema no afirma que ya haya aprendido una ventaja económica.

La experiencia de compras ejecutadas usa `trade_learning:current`, con linaje de modelo, política, señales y filtros congelado al ejecutar. Usa el resultado relativo a 63 sesiones, los gastos observados de compra y una hipótesis de costes de salida. `sale_learning:current` usa las salidas discrecionales con evidencia comparable a 63 sesiones, por separado para sustituciones y ventas a caja. Si una calibración válida identifica evidencia adversa, puede elevar hasta un punto porcentual la ventaja exigida para rotar o vender a caja. Se exigen al menos 60 observaciones no solapadas por emisor, 12 emisores, 9 meses de entrada, purga temporal y mejora en validación. Las compras aplican un ajuste propio máximo de ±0,01 y un ajuste combinado máximo de ±0,025. Un movimiento anterior entra en el entrenamiento si conserva los datos y la procedencia requeridos.

## Memoria de inversión y búsqueda primaria

Cada nuevo análisis guarda una memoria con argumentos contables trazables, objeciones, escenarios condicionados, invalidadores y tareas de obtención de datos. La búsqueda primaria admite expedientes SEC asociados al CIK y sitios HTTPS del emisor y sus subdominios con resolución pública. Cada consulta se limita a cuatro intentos y conserva fallos, fecha de recepción y huella. La lectura PDF se limita a 30 páginas seleccionadas entre la apertura y el resto del informe, incluidas sus notas finales; se registran sus números, sin atribuir una lectura completa. Una mención no demuestra que un riesgo ocurra. Una página institucional no satisface por sí sola la necesidad de un informe financiero. Las cifras extraídas del texto no sustituyen automáticamente estados conciliados. No hay lectura completa de todas las fuentes ni analista lingüístico general instalado en esta capa.

El trabajador consulta fuentes cuando faltan documentos financieros, con cola y presupuesto acotados. La evidencia recibida se incorpora a un análisis nuevo; se conservan los análisis originales. En Investigación puede solicitarse **Buscar evidencia actualizada**. Los PDF añaden memoria, escenarios adversos y tareas pendientes. Las operaciones tienen una memoria PDF breve descargable y adjunta a su correo: compra, recompra, ampliación, reducción, venta o recuperación de capital. La última conserva riesgo en el remanente; «free call» no implica un beneficio garantizado.

Los expedientes antiguos permanecen inmutables. Si la decisión original ejecutada conserva unidades y pesos que faltan en el movimiento, el PDF los muestra como suplemento identificado de aquella decisión y exige coincidencia del análisis de origen; no utiliza datos posteriores para completarlos.

## Avisos internos y correo

La pestaña **Gestor → Actividad** muestra el registro ampliado y la configuración de correo. Los avisos internos se consultan mientras se usa el gestor, con lectura independiente de los envíos por correo. El historial completo se descarga como JSON para conservar estructura y evidencias.

Los correos de cada nueva compra o venta indican expresamente simulación, fecha, empresa, acciones, importe, precio, comisión, motivos guardados y estado del aprendizaje. Se procesan en una vía de E/S separada, para no detener la revisión o liquidación. La cola persiste en PostgreSQL. El ordenador y el gestor deben estar ejecutándose y tener conexión; la cola permite continuar después de un cierre.

Estados de entrega:

| Estado | Significado |
|---|---|
| `WAITING_CONFIG` | Falta activar o autorizar la cuenta |
| `READY` | Pendiente de enviar |
| `SENDING` | Entrega reclamada por un único trabajador con lease |
| `SENT` | Aceptado por SMTP; no certifica lectura ni llegada a la bandeja principal |
| `FAILED` | Fallo confirmado, por ejemplo credenciales rechazadas |
| `UNKNOWN` | Entrega incierta o proceso interrumpido; no se reenvía automáticamente |

SMTP no permite prometer entrega exactamente una vez ante una caída posterior a la aceptación. Se usa un Message-ID estable, se evita el doble reclamo y se conservan las entregas inciertas para revisión, sin reenvíos ciegos. Los errores almacenados son códigos y no respuestas que puedan exponer credenciales.

En Windows, la configuración privada se guarda en `.runtime/email-notifications.dpapi`, cifrada con DPAPI para el usuario actual. No se envía la contraseña al navegador en consultas ni se guarda en PostgreSQL o Git. Las respuestas de validación de la configuración omiten los valores de entrada para no reflejar una contraseña en un error.

Para Gmail se ha dejado el destino solicitado y `smtp.gmail.com:465`, todavía desactivado sin credenciales. La autorización se introduce en la aplicación, nunca en el chat. El formulario admite una contraseña de aplicación cuando la cuenta la permita y ofrece comprobar autenticación sin enviar un correo de prueba. [Google explica los requisitos y límites de las contraseñas de aplicación](https://support.google.com/accounts/answer/185833); requieren verificación en dos pasos y no están disponibles en todas las cuentas. Conectar Gmail a ChatGPT no entrega automáticamente una credencial SMTP al proceso local desatendido.

El acceso directo local es `http://127.0.0.1:8517/#correo`. La guía enlaza a Seguridad de Google y a Contraseñas de aplicación. **Guardar, comprobar y activar** elimina los espacios de los grupos de una clave de Gmail y comprueba la autorización antes de guardar o habilitar el envío. Si la autorización falla, conserva la configuración anterior. No envía un mensaje de prueba ni afirma entrega en bandeja; activa los avisos nuevos y pendientes únicamente después de una autenticación correcta.

En otros despliegues pueden usarse `ALPHAS_SMTP_HOST`, `ALPHAS_SMTP_PORT`, `ALPHAS_SMTP_USERNAME`, `ALPHAS_SMTP_PASSWORD`, `ALPHAS_SMTP_FROM`, `ALPHAS_ALERT_EMAIL` y `ALPHAS_EMAIL_ALERTS=1` en el entorno privado del servicio. Solo se permiten TLS 465 o STARTTLS 587.

Las pruebas verifican atomicidad, idempotencia, reconstrucción sin mensajes históricos, detección de alteraciones, seguimiento maduro sin calibración prematura, lectura interna independiente, reclamo concurrente, fallo de autorización y entrega incierta sin duplicación. Los tests de correo usan un emisor simulado; no se envían mensajes reales durante las pruebas.
