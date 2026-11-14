# Finding Alphas: revisión cuantitativa y de uso V5

14 de noviembre de 2026.

## Cambios comprobados

- El backtest usa una señal de una barra ya completada y separa el label multihorizonte del P&L diario. Los targets futuros no construyen carteras ni se presentan como retorno esperado.
- Turnover con deriva, costes de entrada/salida, atribución y drawdown desde el capital inicial. El IC es transversal por fecha; no se inventa una vida media del alfa.
- Sharpe con HAC de Newey–West/Bartlett y referencia IID separada. Rf es un umbral constante declarado; no una serie histórica de caja. El estimador se contrasta con statsmodels y series autocorrelacionadas.
- Concentración configurable por activo, frontera con restricciones y estrés de correlaciones. Los pesos que incumplen el límite se señalan sin modificarlos en silencio.
- Ingesta con rechazo explícito de datos inválidos, duplicados y productos no soportados. Un histórico Yahoo inválido se descarta completo y conserva por separado cotización y fundamentales válidos; Financial Hub puede aportar una serie independiente. Ninguna fila inválida se convierte en cero o desaparece por un filtro silencioso.
- Snapshots inmutables, checksums, UTC y artefactos con identificador único. El lanzador detecta también cambios en el pipeline y sustituye únicamente su propio servidor cuando está inactivo.

El terminal FCFF normalizado, los flujos NOL por trayectoria, la reconciliación
DCF/Excel/GeoGebra y el control del precio americano del warrant de TSLA se
mantienen cubiertos por las regresiones de la revisión V4. No se modifica el
upside para forzar una conclusión favorable.

## Interfaz, PDF y Excel

La guía presenta recorridos por resultado, ejemplos de unidades y un glosario.
La auditoría de 100 riesgos se puede filtrar dentro de la aplicación. Las descargas
informan del progreso y muestran el motivo de un error sin navegar a una página
JSON. Se conservan los inputs de Rf y concentración después de calcular.

El PDF completo tiene 14 páginas visuales y un anexo separado. Incluye resumen,
perfil, sector, macro, estados resumidos, fórmulas, proyecciones, riesgo y
DAFO/CAME condicionado. La evidencia disponible se evalúa en nueve bloques:
un proxy sectorial no sustituye competidores, y una inferencia financiera no
acredita por sí sola una tesis estratégica independiente. Los casos sin datos
suficientes producen un diagnóstico breve, sin rellenar páginas vacías.

El Excel de cartera recalcula volatilidad, concentración, HHI y activos efectivos
al editar los pesos. Marca límites inválidos y pesos incompatibles. Sharpe y
colas conservan la condición de snapshot; al cambiar pesos exige recalcularlos
en la aplicación. La comprobación nativa en una instancia aislada de Excel
incluyó pesos 60/20/20, límite 50%, entradas de texto y pesos cero.

## Verificación de esta revisión

Las regresiones cubren causalidad, integridad, identidades financieras, contratos,
restricciones, exportaciones y endpoints. La auditoría contiene 100 filas:
18 corregidas, 14 cubiertas por controles existentes, 48 limitaciones, 18 fuera
del alcance y 2 pendientes de medición operativa. Son riesgos contrastados con
el código, no 100 errores automáticamente confirmados.

La prueba HTTP con fuentes públicas obtuvo análisis de AAPL y SAN.MC, Excel de
20 y 18 hojas respectivamente y PDF de 14 páginas por empresa. TSLA permitió
tasar un call americano, ejecutar siete controles y comparar seis modelos, con
FX indicativo BCE fechado y Excel de ocho hojas. La cartera probó incumplimiento
del límite y exportación de todas las parejas/tríos del universo utilizado.
Los tiempos de esta ejecución dependen de las fuentes y de la caché.

Se inspeccionaron PDF renderizados de AAPL, Santander y Tesla. Las pruebas DOM
recorrieron siete apartados, las pestañas guardadas y recuperación de descargas.
No equivalen a verificar la apariencia en un navegador real; esa inspección no
pudo completarse por una limitación del acceso al navegador.

## Límites que permanecen

No hay un archivo completo de primeras publicaciones, revisiones, deslistadas y
acciones corporativas para certificar un universo PIT sin supervivencia. Tampoco
se acreditan fills, capacidad, costes históricos observados, margen intradiario,
bróker ni predictibilidad rentable fuera de muestra. La ERP inicial del 2% es
un supuesto editable, no un error predictivo del 2%.

Los warrants cubiertos son vanilla. Bid/ask y términos del emisor requieren
evidencia del contrato. Los escenarios Q y P tienen definiciones distintas;
ninguno se presenta como probabilidad real garantizada. Turbos, barreras, quanto
y dilución requieren otros modelos.

## Publicación reproducible

El repositorio excluye entornos, cachés, modelos locales, credenciales, logs,
análisis personales y exportaciones generadas. El inventario retiene la evidencia
de retirada de archivos vacíos. Las dependencias básicas están separadas de las
de experimentación, y las pruebas tienen un workflow con permisos de lectura.

Las muestras de verificación local no se publican automáticamente: cada usuario
genera sus análisis y descargas desde sus propias fuentes y supuestos.
