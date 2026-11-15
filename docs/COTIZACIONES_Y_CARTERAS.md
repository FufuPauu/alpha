# Cotizaciones, filtros y carteras

Los símbolos sin mercado no identifican necesariamente una empresa. La matriz
consulta Yahoo Search y muestra nombre y bolsa antes de usar símbolos cortos.
UCB puede ser un banco estadounidense o UCB en Bruselas; DMP puede ser una
empresa alemana o australiana. Se admite introducir otra cotización completa.
No se transforma silenciosamente UCB en UCB.BR. Cambiar la lista obliga a
resolver de nuevo sus identidades; elegirlas conserva el orden de los pesos.

Los 15 pesos del ejemplo del usuario suman 0,99. El motor conserva esos pesos
y registra 0,01 como efectivo sin remunerar. No normaliza a 100%. La frontera
de referencia sigue siendo una optimización totalmente invertida en activos
de riesgo, expresamente separada de esa cartera. El Excel comprueba suma
positiva hasta 1 y exporta el residual; si no hay agregación de divisas válida,
no muestra fórmulas de riesgo agregado.

Las carteras se convierten a EUR con referencias históricas diarias del BCE:
precio local dividido por unidades de moneda extranjera por EUR de la misma
fecha. GBp se convierte primero a GBP. No se utiliza el FX actual para todo
el pasado ni se rellenan días sin dato. Son referencias y cierres no
simultáneos; no representan precios intradía ejecutables. Si falta FX, se
explica el bloqueo. La API permite base_currency=LOCAL para comparaciones
locales sin atribuirles riesgo agregado multidivisa.

Un salto diario superior al 50% o un historial demasiado corto necesita
revisión: no se elimina la acción, no se sustituye el salto por cero y no se
redistribuye su peso. Se identifica activo y fecha. La comprobación respeta
la ventana solicitada, en vez de bloquearla por un salto anterior a ella.

## Descubrimiento

El modo de recorrido completo (pages=0) sigue cursores de Financial Hub y
añade un recorrido independiente de Yahoo por países compatibles. Si Hub
devuelve HTTP 403 o ningún dato, Yahoo sirve como alternativa también en las
búsquedas acotadas. No se intenta eludir un bloqueo del proveedor.

Se informa por país del total declarado, filas leídas y si el recorrido es
completo. Los límites de seguridad son 500 páginas por segmento Hub y 200
páginas de 250 filas por consulta Yahoo; si un país supera 10.000 filas, se
divide en intervalos disjuntos de capitalización del proveedor. Las cotizaciones
sin capitalización particionable pueden seguir pendientes. Los límites del servicio o una respuesta
repetida pueden cortar antes. No se afirma cobertura de todas las bolsas del
mundo. Yahoo clasifica por mercado de cotización, no por domicilio: el perfil
empresarial debe confirmar el domicilio antes de asignar la cuota regional
de una candidata. No se impone el ERP del país de cotización a una empresa
extranjera.

Los filtros admiten coma o punto decimal: 1,35 equivale a 1.35, y 7,5% a
0.075. No se aceptan separadores de miles ambiguos. Los datos desconocidos del
prefiltro alternativo quedan pendientes para el análisis anual; no se dan por
aprobados. ROE, crecimiento y cobertura se vuelven a comprobar tras obtener
las cuentas. El presupuesto de investigación profunda es distinto del número
de cotizaciones descubiertas y se mantiene visible.

Capex/ingresos máximo de 1% significa **0,01**, no 1. Ese requisito, junto con
PER <=10, ROIC-WACC >=3 puntos, liquidez y crecimiento, puede excluir muchas
empresas. No se relajan esas condiciones para fabricar finalistas. Se muestran
los motivos de exclusión y los datos pendientes; sus conteos pueden solaparse.
