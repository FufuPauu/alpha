# Alojamiento gratuito y menor consumo local

Fecha de comprobación: 24 de noviembre de 2026. Presupuesto autorizado: **0 EUR**.
Estado: configuración preparada; no hay cuenta, máquina, despliegue ni traslado remoto confirmados.

## Alternativa compatible con el gestor completo

Oracle Always Free documenta actualmente 1.500 horas OCPU y 9.000 horas GB mensuales de Ampere A1, equivalentes a **2 OCPU y 12 GB de memoria**, y 200 GB compartidos entre discos de arranque y bloques. Deben comprobarse la etiqueta Always Free, el total de la cuenta, la región principal y la disponibilidad antes de crear recursos. No usar dimensiones antiguas de 4 OCPU / 24 GB ni recursos temporales pagados con créditos de prueba. Mantener la cuenta sin actualizar a pago.

El registro exige verificación de tarjeta y puede producir retenciones temporales. La disponibilidad de capacidad no está garantizada y las instancias inactivas pueden recuperarse. El plan gratuito no incluye SLA. No se provisiona nada sin la cuenta y la participación del usuario.

Fuentes oficiales comprobadas:

- [Recursos Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm).
- [Registro, tarjeta y condiciones](https://www.oracle.com/cloud/free/faq/).
- [Límites de Render gratuito](https://render.com/docs/free): suspensión por inactividad, disco efímero y caducidad de su PostgreSQL gratuito; no sirve como sustitución permanente directa de este gestor.

## Preparación ya disponible

`python scripts/configure_runtime.py --mode low` guarda el perfil local: dos trabajadores, uno reservado para control de cartera y uno para trabajo de fondo, y un hilo por biblioteca numérica. Los lanzadores Windows usan prioridad inferior a la normal. Se conserva el número de simulaciones, las valoraciones y los controles. `--mode balanced` recupera tres trabajadores y dos hilos numéricos. Las variables explícitas `ALPHAS_WORKERS` y `ALPHAS_NUMERIC_THREADS` tienen prioridad sobre los valores guardados. Los cambios requieren reiniciar el servidor.

`python scripts/prepare_cloud_source.py` genera un ZIP con manifiesto SHA-256 usando una lista de rutas permitidas. Excluye `.runtime`, credenciales, base de datos, histórico, copias, `.git`, dependencias y compilaciones locales. No sube nada ni crea recursos. Los datos se trasladan por separado durante el corte definitivo.

En la raíz del paquete, para un host Linux con Docker Engine y Compose ya instalados:

```bash
docker compose -f docker-compose.yml -f ops/compose.cloud.yml config --quiet
docker compose -f docker-compose.yml -f ops/compose.cloud.yml build api
docker compose -f docker-compose.yml -f ops/compose.cloud.yml up -d db
```

Definir antes `ALPHAS_DB_PASSWORD` como secreto del host. Las escrituras de cartera quedan desactivadas por defecto (`ALPHAS_ENABLE_PAPER_WRITES=0`). El override configura límites de CPU/RAM, salud, rotación de registros y espera de cierre. Los puertos web siguen en loopback y PostgreSQL no se publica. Solo debe existir un trabajador de cartera con autoridad.

Para habilitar GRU, atención causal, LSTM y la red convolucional temporal, compila en el host remoto con `ALPHAS_WITH_NEURAL=1 docker compose -f docker-compose.yml -f ops/compose.cloud.yml build api`. La imagen instala PyTorch para CPU y se comparte entre API y trabajador. El entrenamiento usa la CPU y los datos del host que ejecuta Docker.

La configuración Compose se puede validar sin arrancar Docker. Esto no acredita que una imagen se haya construido ni ejecutado, y la variante ARM requiere validación en el destino real.

## Traslado sin reiniciar el historial

1. Comprobar el host gratuito, espacio y acceso autenticado. Preparar la imagen y PostgreSQL destino, sin iniciar trabajador ni escritor.
2. Detener API, trabajador y reinicios automáticos del origen. Capturar el inventario con `scripts/verify_manager_preservation.py`.
3. Exportar **todo PostgreSQL** con `pg_dump --format=custom`, y copiar íntegro `ALPHAS_STORAGE`: precios Parquet, informes, legado y archivos de validación. Las copias anteriores de tablas seleccionadas prueban preservación del libro, pero no sustituyen esta copia completa para migración.
4. Guardar SHA-256, tamaños y recuentos; restaurar con `pg_restore --exit-on-error` en el destino vacío y comprobar todos los archivos y el libro frente al inventario. No ejecutar `init` ni una importación SQLite sobre este traslado PostgreSQL.
5. Iniciar solo API en modo sin autoridad y verificar salud, informes, precios, eventos, efectivo, lotes y mandato. Resolver cualquier discrepancia antes de continuar.
6. Mantener el origen detenido y activar una única autoridad y trabajador en destino. Configurar copias fuera de la VM dentro de las cuotas gratuitas; el disco persistente por sí solo no es una copia.
7. Cambiar el acceso directo a modo remoto únicamente tras validar el destino. Un túnel SSH autenticado conserva la aplicación privada sin comprar dominio ni exponer el puerto web:

```bash
ssh -N -L 127.0.0.1:8518:127.0.0.1:8517 usuario@servidor
```

```powershell
.venv/Scripts/python.exe scripts/configure_runtime.py --remote-url http://127.0.0.1:8518/
```

El acceso directo remoto solo abre esa dirección; no arranca PostgreSQL ni un trabajador local. El servidor sigue calculando aunque el PC se apague. Para volver a un origen local, coordinar primero la autoridad y usar `--local`; no habilitar dos escritores. No usar `docker compose down -v`, que elimina los volúmenes.
