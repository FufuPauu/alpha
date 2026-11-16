# Gestor local y ejecución simulada

El servidor inicia un trabajador persistente que explora mercados cada seis
horas. Conserva el identificador de la búsqueda, próximas fechas, decisiones
y bloqueos en `.cache/manager/autonomy.json`. No depende del navegador.
El monitor anterior de una lista de tickers sigue siendo un generador de alertas.

`scripts/background_manager.py` mantiene el servidor disponible y evita dos
watchdogs mediante bloqueo de archivo. En este equipo se ha instalado un acceso
directo en Inicio de Windows para el usuario actual. No necesita CMD visible;
necesita ordenador encendido y sesión iniciada. No es un servicio cloud y no
opera durante apagado/suspensión. Puede pausarse desde Seguimiento.

La cola prioriza mercados principales y empresas con menos investigaciones
previas, manteniendo los criterios de ranking y cuotas regionales. Los intentos
se registran en `.cache/manager/research_visits.json`; renovar el universo no
borra ese historial. Las cotizaciones secundarias siguen visibles en Universo.

Una compra automática exige: selección cuantitativa superada, upside positivo,
tesis validada, evidencia sectorial y seis verificaciones documentadas vigentes
(macro, micro, empresa, sector, temática, noticias). La revisión de tesis admite
el campo opcional `paper_execution_checks`; no se generan PASS ni fuentes falsas.
El ejecutor usa el mismo endpoint interno y controles que un ticket manual,
precio observado convertido a EUR y reserva fiscal del ledger. Máximo 1.000 EUR
por entrada, unidades enteras, sin añadir a posiciones ya mantenidas. Los IDs
de orden son idempotentes. Esta política no es una optimización global de cartera.

Si no hay evidencia suficiente, el ciclo registra BLOCKED y su causa. La
instalación del trabajador no garantiza que existan acciones que cumplan los
filtros ni completa automáticamente una investigación cualitativa profesional.
Las ventas autónomas y la producción de los seis contrastes documentales por
agentes investigadores siguen pendientes. No se ha conectado ningún broker.
