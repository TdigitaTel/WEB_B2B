"""Configuración y constantes del piloto.

Concentra NIF, nombre de empresa, límites, categorías y versiones de caché.
Las credenciales se obtienen del entorno (.env), nunca de este archivo.
"""

from __future__ import annotations


NIF_PROPIO = "B15794092"


MODELO_PREDETERMINADO = "gpt-5.4-mini"


VERSION_PROMPT = "2026-12-21-v1"


API_URL = "https://api.openai.com/v1/responses"


MAX_BYTES = 15 * 1024 * 1024


MAX_PAGINAS = 12


MAX_TEXTO = 70_000


CARPETAS = {
    "factura_proveedor": "01. Facturas proveedores",
    "factura_propia": "02. Facturas propias",
    "albaran_proveedor": "03. Albaranes proveedores",
    "albaran_propio": "04. Albaranes propios",
    "otro": "05. Otros documentos",
    "pendiente": "06. Pendientes de identificar",
}


TIPOS = ["factura", "factura_rectificativa", "albaran", "factura_proforma",
         "presupuesto", "pedido", "otro", "desconocido"]


VERSION_VISUAL_ANTERIOR = "2026-12-21-visual-v1"


VERSION_VISUAL = "2026-12-21-visual-v2"


# Reglas documentales locales (independientes del prompt y de la caché OpenAI).
VERSION_REGLAS = "2026-12-21-reglas-v2"


NOMBRE_PROPIO = "SUMINISTROS BERMUDEZ ULLOA, S.L."


# Extracción de materiales independiente de la cabecera, con su propia caché.
VERSION_DETALLE = "2026-12-21-materiales-v1"
