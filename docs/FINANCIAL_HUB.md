# Financial Hub MCP

## Conexión

La aplicación inicia OAuth 2.0 con PKCE desde **Conectar FinancialHub** o desde `http://127.0.0.1:8517/api/sources/financial-hub-mcp/login`. Tras autorizar, el callback vuelve a Finding Alphas. En Windows, los tokens quedan cifrados con DPAPI. No copies tokens al chat.

`GET /api/sources/financial-hub-mcp` consulta el catálogo y los esquemas publicados por Financial Hub. `POST /api/sources/financial-hub-mcp/read` admite solo herramientas de lectura; archiva el paquete MCP original sin limpiarlo en `.runtime/storage/financial-hub/raw/` y devuelve la referencia y su SHA-256. Las transformaciones posteriores deben crear vistas derivadas y conservar esa captura.

## Política de datos y estado del análisis

La política del proyecto es `FINANCIAL_HUB_MCP_ONLY`. Las antiguas rutas HTTP de proveedores, sus cachés y el sondeo directo a Coinbase están cerrados. Los trabajos de investigación, aprendizaje, gestión y cálculo quedan bloqueados hasta mapear campos a partir de respuestas reales del MCP, comprobar unidades, moneda, fechas, identidad y procedencia, y conectar ese flujo a los modelos.

Consulta `GET /api/sources/financial-hub-mcp/pipeline` para ver el estado. `model_pipeline_ready: false` significa que no se entregan decisiones calculadas desde entradas heredadas ni se ejecutan modelos dependientes de fuentes. La autorización del MCP por sí sola no activa el análisis: primero se valida el mapeo y las trazas.

Cuando se active el pipeline, el orden requerido es: capturar y verificar el original; filtrar y cancelar ruido en una copia derivada antes de calcular; ejecutar cada familia de modelos por separado; reunir resultados tipados con agentes sin mezclar unidades u horizontes incompatibles; y aprobar aritmética, tesis, supuestos, subjetividad, fallos y procedencia antes de emitir. El filtro debe preservar eventos extremos para el análisis de riesgo. El PDF debe incluir las fórmulas, entradas, pasos, resultados y trazas de los cálculos.

Las decisiones EV+ requieren una expectativa positiva neta de costes y una aprobación matemática válida. Ningún filtro puede garantizar rentabilidad ni una esperanza matemática futura; si faltan datos o la incertidumbre impide justificar el EV, la decisión debe quedar bloqueada.

El material de Financial Hub se debe usar de acuerdo con sus permisos y [términos de servicio](https://financial-hub.es/terms-of-service).
