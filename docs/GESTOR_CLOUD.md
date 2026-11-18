# Gestor sin ordenador local

`paper-cloud.yml` ejecuta rondas en runners de GitHub cada seis horas, minuto
23 UTC, y admite ejecución manual. Es un planificador por rondas, no un servidor
continuo ni una garantía de horario exacto. GitHub puede retrasar ejecuciones;
si no hay cuota disponible, pueden no ejecutarse. El repositorio y la rama
`paper-state` permanecen privados. No se cambia el plan ni se habilita facturación.
El consumo comparte la cuota de Actions de la cuenta; no se promete uso ilimitado
ni coste cero en cualquier configuración de facturación existente.

## Un único libro de cartera

La rama privada `paper-state` conserva `state.tar.gz`, la política `config.json`
y el resumen `latest.json`. El archivo incluye el SQLite, historial de visitas,
universo y decisiones; conserva los análisis de compras para su auditoría.
La concurrencia del workflow impide dos escritores cloud simultáneos.
La terminal local bloquea sus propias compras cuando existe el marcador de
autoridad cloud; no crea otra cartera independiente. El libro se sincroniza al abrir PLAY, sin watchdog residente ni arranque
autom?tico de Windows. El visor local se cierra tras unos tres minutos sin
pesta?as abiertas ni trabajos pendientes. La pausa desde la terminal controla la variable
GitHub `CLOUD_PAPER_ENABLED`; una ronda ya iniciada puede terminar.

Los checkpoints solo permiten nombres de archivo concretos: no incluyen `.env`,
credenciales, claves, código ejecutable ni `.git`. Se rechazan rutas relativas
que escapan, enlaces y archivos excesivos. Se valida SQLite antes de sustituir
el libro. Un checkpoint sin ledger provoca error, nunca reinicia los 25.000 EUR.
La copia de SQLite usa su API de backup, no una copia inconsistente en caliente.

## Trabajo acotado y controles

Cada ronda dispone de 210 segundos de trabajo, más instalación y publicación;
el job completo tiene un máximo de diez minutos. Refresca una muestra de mercado
y conserva las identidades del universo previo como directorio de investigacion,
no como precios de ejecución. Aplica los filtros originales y prioriza empresas
menos visitadas. La antiguedad de esas observaciones se declara: no son precios actuales ni autorizan compras. La capitalizacion se verifica de nuevo antes de ejecutar. Las consultas acotadas no certifican cobertura global completa.

Los análisis se ejecutan en subprocesos con timeout. Las cotizaciones y cuentas
de cada candidata se consultan nuevamente; los precios de ejecución proceden
del control de marcas observadas, no de la cola antigua. Se conserva la política
provisional autorizada (máximo 500 EUR, 2% por ticker, 20% agregado provisional,
10% de efectivo tras reserva fiscal). Los fallos matemáticos, datos inválidos,
filtros incumplidos y ausencia de precios bloquean compras. No se compra por
obligación. El resumen muestra los filtros y errores de cada intento.

El enlace de Actions permite consultar las rondas desde otro dispositivo con
acceso al repositorio. La terminal y sus exportaciones locales necesitan PC
para abrirse; el cálculo programado cloud funciona aunque esté apagado.
Las ventas autónomas no forman parte de esta entrega.
