# Revisión del gestor simulado · 1 de enero de 2027

La revisión cubre el flujo Financial Hub, el aprendizaje incremental, el comité de precios y la asignación del libro simulado. Las pruebas del repositorio incluyen otros módulos. No se verificó línea por línea todo el código ni todas las combinaciones de proveedores y sectores.

## Qué puede comprar el gestor

Se usa el patrimonio de la cuenta en EUR. El objetivo del 95 % a 42 días se calcula desde la primera revisión de la política. Un límite del 10 % por ISIN exige al menos diez ISIN para llegar al objetivo desde efectivo. La exposición puede superar ese límite tras variaciones de precio. El objetivo de plazo no autoriza compras sin evidencia.

El contraste se aplica a la frecuencia de retornos positivos de precio tras costes en EUR, en bloques de 21 sesiones. No es un contraste del alfa frente a un índice ni de la fiabilidad de una valoración. El ajuste de Holm es por revisión. Los filtros previos, la dependencia temporal y las revisiones sucesivas limitan la interpretación del umbral.

El ensayo previo a la actualización con 17 informes aprobados y los cambios de divisa archivados permitió contrastar 14. Ninguno superó el filtro. La simulación en memoria canceló una reserva anterior que carecía de contraste. La reducción pendiente se mantuvo.

## Comparación histórica

Se revisaron 152 cotizaciones únicas, con 2.145 bloques de 63 sesiones. Solo 16 tenían informe completo en la selección. Las otras 136 aportaron precios. Tres registros se excluyeron por identidad repetida o ausente. El cálculo pondera igual cada cotización. Las empresas pueden compartir fechas y riesgos. No hay 2.145 observaciones independientes.

La tabla muestra la reducción del error cuadrático medio respecto a la mejor referencia entre retorno cero y media histórica. Un valor negativo indica peor resultado.

| Modelo | Todas | Informes completos | Últimos cuatro bloques por cotización |
|---|---:|---:|---:|
| Red incremental | -2,82% | -1,31% | -9,26% |
| Heurística calibrada | -5,00% | -7,00% | -10,45% |
| Comité | -2,18% | -1,42% | 0,93% |
| Red alternativa en prueba | 0,96% | -1,05% | -2,23% |
| Heurística alternativa en prueba | 2,08% | 3,46% | 2,31% |

La comparación es retrospectiva. No se han completado bloques prospectivos de 63 sesiones en el registro incremental. Las señales auxiliares de riesgo permanecen en observación. No se promovieron los modelos alternativos por este resultado.

## Cobertura y reproducción

Bancos y aseguradoras con patrimonio aproximado se mantienen en investigación. Se requieren datos de identidad, estados y precios admisibles para valorar. Una serie parcial de precios puede entrenar sin habilitar compras. La operativa depende del trabajador local, de una sesión válida de Financial Hub y del equipo encendido.

El comando `python scripts/audit_hub_mandate.py` ensaya la revisión con las últimas 24 horas en modo de solo lectura y reutiliza los históricos de divisa archivados por el gestor. Puede diferir de una consulta nueva. El archivo `output/verification/hub-replay-20270101.json` conserva la comparación histórica.
