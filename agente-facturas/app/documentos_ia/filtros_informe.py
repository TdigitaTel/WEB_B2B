"""Visibilidad inicial y filtros del informe de administración.

Estos filtros son exclusivamente de presentación. No modifican la
clasificación, los PDF archivados, la caché ni los archivos CSV y Excel.
Los documentos recibidos y las incidencias se muestran inicialmente.
Las facturas y albaranes emitidos por BU y los otros documentos se
procesan igualmente, pero se muestran solo si el usuario los selecciona.
"""

from collections import Counter
import html


# Cada apartado contiene las casillas de sus correspondientes tipos.
# El último valor indica si la casilla está marcada al abrir el informe.
GRUPOS_FILTRO = (
    ("Documentos de proveedores", (
        ("factura_proveedor", "Facturas de proveedores", True),
        ("albaran_proveedor", "Albaranes de proveedores", True),
    )),
    ("Documentos emitidos por BU", (
        ("factura_propia", "Facturas propias", False),
        ("albaran_propio", "Albaranes propios", False),
    )),
    ("Sin clasificación definitiva", (
        ("pendiente", "Análisis incompleto o sin identificar", True),
    )),
    ("Otros documentos", (
        ("factura_terceros", "Facturas de terceros a terceros", True),
        ("otro", "Mostrar otros documentos", False),
    )),
)

TIPOS_FILTRO = {
    codigo: (etiqueta, marcado)
    for _, casillas in GRUPOS_FILTRO
    for codigo, etiqueta, marcado in casillas
}


def categoria_visibilidad(documento: dict) -> str:
    """Determina la casilla que controla la visibilidad de un documento.

    Utiliza el tipo ya clasificado; no analiza nombres ni NIF de nuevo.
    Una lectura fallida o un límite de API puede dejar un tipo provisional
    conocido. En ese caso prevalece la categoría de incidencias para que
    el archivo no quede oculto. Los duplicados conservan su categoría.
    Una clasificación correcta que requiere revisión no cambia de tipo.
    """
    tipo = documento.get("clasificacion") or "pendiente"
    # BU filtro terceros 1
    if tipo=="otro" and documento.get("tipo_documento")=="factura_terceros":
        tipo="factura_terceros"
    estado = documento.get("estado") or "Pendiente"
    origen = documento.get("origen_analisis") or ""
    detalle = documento.get("estado_detalle") or ""

    if estado == "Pendiente" or tipo not in TIPOS_FILTRO:
        return "pendiente"
    if estado == "Duplicado contenido":
        return tipo

    # Si hay una extracción fallida, mostrarla aunque el tipo anterior
    # fuese una factura propia u otro documento.
    if origen.startswith(("Error API", "Sin análisis")):
        return "pendiente"
    if detalle.startswith(("Error ", "Detalle pendiente:")):
        return "pendiente"

    return tipo


def visible_por_defecto(categoria: str) -> bool:
    """Devuelve el estado inicial de la casilla que controla una fila."""
    return TIPOS_FILTRO[categoria][1]


def html_filtros_documentos(documentos: list[dict], categorizar=categoria_visibilidad) -> str:
    """Construye las casillas con sus recuentos, incluso cuando son cero.

    Cada documento se cuenta una sola vez en la categoría de visibilidad.
    Se cuentan filas, incluidos duplicados, porque son las que puede ver
    y filtrar el usuario. Las estadísticas globales siguen independientes.
    """
    cantidades = Counter(categorizar(doc) for doc in documentos)
    apartados = []
    for titulo, casillas in GRUPOS_FILTRO:
        controles = []
        for codigo, etiqueta, marcado in casillas:
            atributo_marcado = " checked" if marcado else ""
            controles.append(
                '<label class="casilla-documento">'
                f'<input type="checkbox" class="filtro-documento" '
                f'value="{html.escape(codigo)}"{atributo_marcado}>'
                f'<span>{html.escape(etiqueta)}</span>'
                f'<strong>{cantidades[codigo]}</strong>'
                '</label>'
            )
        apartados.append(
            f'<fieldset class="grupo-documentos"><legend>{html.escape(titulo)}</legend>'
            + "".join(controles) + '</fieldset>'
        )
    return "".join(apartados)
