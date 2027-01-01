# Operación de Finding Alphas

**Versión:** 1.1 del runbook; aplicación 2.0.0.

**Fecha de corte:** 21 de noviembre de 2026.

**Qué se ha ejecutado:** revisión documental de este procedimiento y de la configuración de Compose. La [revisión sectorial](../docs/REVISION_SECTORIAL_2026-11-21.md) documenta pruebas de software en una base aislada.

**Qué no se ha comprobado:** no se ha realizado aquí un backup, restauración, traslado de autoridad, rotación de credenciales ni medición de recuperación. Las instrucciones siguientes son requisitos operativos, no evidencia de un simulacro superado.

**Variables o cifras dependientes de proveedores:** disponibilidad y límites de las fuentes, fechas de observación y cotizaciones. Los objetivos de copia y recuperación de este runbook son una política propuesta para la operación local y requieren validación mediante simulacro.

## Modo local

El lanzador inicia API y trabajador con la configuración local. PostgreSQL queda limitado a loopback. Los registros están en `.runtime`. El trabajador renueva cada minuto la reserva de los trabajos en curso. Tras una interrupción, al volver a arrancar la cola puede retomar los trabajos cuya reserva haya vencido y que aún tengan intentos disponibles. En **Gestor → Resumen** aparecen por separado la actividad reciente del planificador, la última revisión y el estado de la cartera simulada.

## Host privado

Define `ALPHAS_DB_PASSWORD` en el entorno de Compose. Configura también `ALPHAS_SEC_USER_AGENT` con el nombre y contacto desde el que se harán las consultas. El puerto web se publica en loopback del host. Para acceder desde otro dispositivo, usa un túnel autenticado hacia ese puerto local.

**No expongas el puerto web ni PostgreSQL fuera de loopback.** Mantén la publicación web en `127.0.0.1:8517:8517`; Compose no publica el puerto de PostgreSQL en el host. Usa un túnel autenticado hacia loopback para acceso remoto, sin cambiar el enlace a `0.0.0.0` ni a una interfaz pública o de la LAN.

Ejecuta los servicios con una cuenta dedicada sin privilegios de administrador del sistema. Limita el acceso a `.runtime`, volúmenes, credenciales, copias y checkpoints al operador autorizado y a la cuenta de servicio (ACL en Windows; directorios `0700` y archivos sensibles `0600` en sistemas POSIX). Separa los permisos de administración/migración de los permisos ordinarios de ejecución; verifica los privilegios SQL requeridos antes de reducirlos. No publiques secretos en Git, registros ni manifiestos de copia.

Rota `ALPHAS_DB_PASSWORD` al instalar, ante una exposición, al cambiar de operador y al menos cada 90 días como política propuesta. Detén los escritores, cambia la contraseña del rol PostgreSQL por un canal seguro, actualiza el secreto utilizado por API y trabajador, recrea ambos servicios y comprueba conexión y salud antes de reanudar. Cambiar solo la variable de Compose **no cambia** la contraseña de un volumen PostgreSQL ya inicializado. Actualiza también los clientes y las copias de configuración autorizadas; revoca el secreto anterior y no lo incluyas en comandos que se guarden en el historial.

```bash
docker compose build api
docker compose up -d db
docker compose run --rm api finding-alphas init
docker compose up -d api worker
```

Para un traslado desde la versión anterior, monta la copia autorizada del repositorio con su checkpoint, informes y resultados en `/legacy` y ejecuta `finding-alphas migrate --root /legacy` con esa copia accesible. Cuando el escritor anterior esté detenido y su última ronda haya terminado, transfiere mediante `finding-alphas transfer-paper-authority --previous-writer-stopped --checkpoint RUTA_SQLITE --revision SHA_GIT` con `ALPHAS_ENABLE_PAPER_WRITES=1`. El comando reconcilia efectivo, lotes y movimientos y activa el gestor. En el clúster Windows del workspace, `--local-persistence` guarda el permiso para el arranque local.

**No inicies dos escritores de cartera simultáneamente** sobre la misma autoridad: ni el gestor anterior junto al nuevo, ni dos despliegues del gestor. Deshabilita también tareas programadas y reinicios automáticos del anterior. Comprueba procesos, servicios y última ronda terminada antes de transferir. La opción `--previous-writer-stopped` es una declaración del operador, no prueba por sí sola que el otro proceso se haya detenido. Mantén desactivadas las escrituras del destino hasta verificar completamente la copia y la conciliación; después habilita una única autoridad.

## Copia y recuperación

Política propuesta: copia diaria y otra inmediatamente antes de migraciones o transferencias. Conserva 7 copias diarias, 4 semanales y 12 mensuales, cifradas y con al menos una copia fuera del host. No elimines la última copia restaurada y verificada ni evidencias sujetas a conservación por un incidente. Registra quién puede leer, restaurar y eliminar copias, y aplica la retención a los repositorios remotos y sus versiones. La política debe configurarse; no se afirma que exista un automatismo activo.

El **RPO** (*recovery point objective*, objetivo de punto de recuperación) propuesto es un máximo de 24 horas de datos perdidos; el **RTO** (*recovery time objective*, objetivo de tiempo de recuperación) propuesto es de 4 horas desde la declaración del incidente hasta recuperar servicio validado. No son tiempos medidos ni garantizados. Registra los tiempos reales de cada simulacro y reduce el intervalo de copia si no cumple el RPO.

1. Detén los escritores y la ingesta, deja terminar la ronda en curso y registra fecha UTC, revisión Git y versiones. Realiza `pg_dump` en formato custom y copia íntegra del volumen de investigación, incluidos Parquet, archivos importados y `dossiers/sector-v3`. Mantén la pausa durante ambas capturas para obtener un conjunto coherente. Registra los códigos de salida y no aceptes una copia parcial.
2. Para SQLite, detén el escritor anterior y genera un checkpoint autónomo con la API de backup de SQLite o un checkpoint WAL completado antes de copiar. No copies únicamente el `.sqlite` mientras haya cambios en `-wal`. Ejecuta `PRAGMA integrity_check` sobre la copia: debe devolver `ok`.
3. Genera un manifiesto con rutas relativas, tamaños y SHA-256 de **todos** los ficheros del conjunto, incluido dump y checkpoint. Para este último, `Get-FileHash -Algorithm SHA256 -LiteralPath RUTA_SQLITE` en PowerShell o `sha256sum RUTA_SQLITE` en POSIX. Guarda el hash real, fecha y revisión Git en el manifiesto protegido; no hay un hash universal del checkpoint. Vuelve a calcularlos en destino y exige coincidencia completa, sin archivos ausentes o adicionales inesperados.
4. Inspecciona el dump con `pg_restore --list`, pero no lo consideres una restauración verificada. Restaura todo el dump con `pg_restore --exit-on-error` en una base vacía de un clúster aislado compatible; restaura también todo el volumen de investigación y verifica nuevamente el manifiesto. Nunca uses producción como destino de ensayo ni habilites escritores en la copia aislada.
5. Verifica migraciones, tablas y recuentos frente al inventario de origen; concilia efectivo, lotes, movimientos, decisiones y autoridad, y comprueba que los archivos referenciados existen, se leen y tienen los hashes esperados. Abre muestras de Parquet e informes y registra alcance y errores. Una coincidencia de hash prueba integridad de transporte, no corrección contable: ambas comprobaciones son necesarias.
6. Registra resultado, operador, inicio y fin del simulacro, punto de datos recuperado y RPO/RTO observados. **No uses la copia para transferir autoridad ni reanudar escrituras hasta que todos los controles anteriores estén completos y sin discrepancias pendientes.** Si fallan, conserva la evidencia, mantén los escritores detenidos y utiliza otra copia verificada.

Ante un incidente del proveedor, revisa Actividad. HTTP 429 y errores transitorios se reintentan con espera y límite. Los datos sin respaldo observable permanecen pendientes. El control de Cartera pausa los movimientos automáticos y conserva la investigación y las marcas de mercado.
