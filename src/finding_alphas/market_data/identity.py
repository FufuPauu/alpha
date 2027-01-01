"""Share identifiers verified against the published listing records."""


VERIFIED_LISTINGS = {
    "NXT.MC": ("ES0126962069", "https://www.bolsasymercados.es/es/bme-exchange/mercados-y-cotizaciones/acciones/ficha.nueva-expresion-textil-es0126962069.html"),
    "AMP.MC": ("ES0109260291", "https://www.bolsasymercados.es/es/bme-exchange/mercados-y-cotizaciones/acciones/ficha.amper-es0109260291.html"),
    "G1A.DE": ("DE0006602006", "https://live.deutsche-boerse.com/equity/gea-group-aktiengesellschaft?mic=XETR"),
    "BZU.MI": ("IT0001347308", "https://live.euronext.com/en/product/equities/IT0001347308-MTAA"),
    "0NVQ.IL": ("IT0001347308", "https://es.marketscreener.com/cotizacion/accion/BUZZI-SPA-70838/cotizaciones/9676424"),
}


def listing_isin(record):
    isin, _ = VERIFIED_LISTINGS.get(record.get("symbol"), (None, None))
    return str(record["isin"]).strip().upper() if record.get("isin") else isin
