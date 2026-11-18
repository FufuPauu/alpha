# Gestor local y ejecución simulada

El servidor inicia un trabajador persistente que explora mercados cada seis
horas. Conserva el identificador de la búsqueda, próximas fechas, decisiones
y bloqueos en `.cache/manager/autonomy.json`. No depende del navegador.
El monitor anterior de una lista de tickers sigue siendo un generador de alertas.

En modo cloud, `scripts/background_manager.py` termina inmediatamente. Se ha
retirado el acceso directo del Inicio de Windows: no queda un watchdog residente.
PLAY abre el visor bajo demanda, sincroniza el libro y ejecuta los subprocesos
sin consola. Tras cerrar todas las pesta?as, el servidor libera su memoria en
unos tres minutos, siempre que no queden solicitudes ni an?lisis pendientes.
El gestor de GitHub sigue ejecut?ndose independientemente del ordenador.

La cola prioriza mercados principales y empresas con menos investigaciones
previas, manteniendo los criterios de ranking y cuotas regionales. Los intentos
se registran en `.cache/manager/research_visits.json`; renovar el universo no
borra ese historial. Las cotizaciones secundarias siguen visibles en Universo.

En la modalidad documentada, una compra automática exige: selección cuantitativa superada, upside positivo,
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


## Compras provisionales autorizadas (16/11/2026)

La simulacion admite PROVISIONAL_PAPER_V1 sin convertir la tesis en VALIDATED.
Se recalculan los filtros originales sobre un analisis completo de menos de
24 horas. El permiso cubre carencias de revision cualitativa, nunca fallos
contables/matematicos, filtros numericos incumplidos o datos insuficientes para
esos filtros. Debe existir upside positivo del modelo y cotizacion observada
convertida a EUR. No se generan seis PASS ficticios: el diario registra dos
bloques separados, cuantitativo PASS y cualitativo PENDING con sus riesgos.

Limites conservadores de politica, no optimizados: 500 EUR por entrada,
2% del capital contable por ticker, 20% de exposicion provisional agregada y
10% de efectivo disponible tras la reserva fiscal. Se conservan los limites
regionales/estilo del ledger; no se fuerza invertir para cumplir cuotas.
El capital contable usa efectivo y coste de adquisicion, no un NAV observado.
Las compras documentadas conservan la ruta estricta anterior; los tickets
manuales no pueden activar esta excepcion mediante campos adicionales.
Puede pausarse el gestor; la API de control admite allow_provisional=false.
Ventas autonomas y aprendizaje de estrategia siguen pendientes.
