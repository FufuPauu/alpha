# Adaptación financiera de MCMCneuro

Origen: <https://github.com/brandimarte/MCMCneuro>, Pedro Brandimarte Mendonca.
Revisión fijada: `c4432c2592018751de0259c177a88caded6ff91f`.
Los hashes de los originales revisados están en `source.json`.

El original estudia conectividad neuronal mediante una distribución de Gibbs
sobre grafos y Metropolis. No implementa una mente humana, una red neuronal
predictiva financiera ni aprendizaje por refuerzo. Se adapta su método 2 a
coactivaciones binarias mensuales de características financieras del conjunto
de entrenamiento. El grafo resultante alimenta una red residual entrenable,
junto con las características originales. El modelo lineal conserva su señal.

`engine.py` es un puerto Python separado bajo GPL-3.0-or-later; la licencia
completa se distribuye en `LICENSE_GPL`. La aplicación intercambia JSON con el
proceso y no importa ni enlaza código GPL. El worker y la licencia se incluyen
en el contenedor y en los paquetes de código. No se ejecutan `linux.sh`,
`mac.sh` ni los binarios C originales. No hacen falta compilador ni WSL.

Se revisó y evitó el acceso fuera de límites de `gibbsEn` en `Neuro.c`:
`Vij[++g]` avanza antes de multiplicar, alcanzando memoria sin inicializar y
una posición después de la última arista. El puerto mantiene el índice de la
arista al calcular su energía. Cuenta también estados rechazados y usa
aceptación logarítmica. Se compara con las marginales exactas del modelo, que
factoriza por aristas. Esta comparación comprueba el cálculo; no acredita
mezcla de cadenas, causalidad económica ni rentabilidad.

Cuatro semillas fijas, ventanas de hasta 240 meses, hasta 64 señales y un
timeout de 25 segundos acotan el trabajo. Las columnas constantes no generan
conexiones. Si faltan meses, falla el worker o no pasa el diagnóstico, se
conserva la proyección identidad y el resultado queda identificado. El grafo
solo usa entrenamiento, permanece congelado en validación/test e inferencia
y nunca cambia límites de cartera ni envía órdenes.

La red necesita 180 resultados maduros y doce meses en entrenamiento. Utiliza
tres MLP pequeños, retropropagación, pérdida Huber y regularización, con hasta
4.096 filas por red y 100 iteraciones. Las capas macro usan solo información
disponible en la fecha de la señal. El reentrenamiento periódico con nuevos
resultados es aprendizaje supervisado con retroalimentación; no es RL online.
La selección cronológica, el test exterior, DSR/FDR y el replay contable
siguen siendo necesarios antes de publicar predicciones.
