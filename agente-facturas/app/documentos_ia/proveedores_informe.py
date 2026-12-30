"""Agrupa los documentos del informe sin cambiar la clasificación ni el archivo.

El NIF del emisor es la identidad principal del proveedor. Si no está
disponible, se utiliza su nombre normalizado; los documentos propios,
otros y sin proveedor identificado conservan grupos independientes.
"""

from collections import Counter
from .identidad import compacto, normalizar_nif
from .nombres_proveedores import nombre_visual


def identidad_grupo(fila):
    """Devuelve (grupo, nombre, NIF) según el tipo y el emisor del documento."""
    tipo = fila.get("clasificacion")
    if tipo in ("factura_proveedor", "albaran_proveedor"):
        nombre = str(fila.get("emisor_nombre") or "").strip()
        nif = normalizar_nif(fila.get("emisor_nif"))
        clave = nif or compacto(nombre)
        if clave:
            return ("proveedor:" + clave, nombre or nif, nif)
    if tipo in ("factura_propia", "albaran_propio"):
        return ("propios", "Documentos propios", "")
    if tipo=="otro" and fila.get("tipo_documento")=="factura_terceros" and fila.get("emisor_nombre"):
        nif=normalizar_nif(fila.get("emisor_nif"))
        return ("terceros:"+(nif or compacto(fila["emisor_nombre"])),fila["emisor_nombre"],nif)
    if tipo == "otro":
        return ("otros", "Otros documentos", "")
    return ("sin-identificar", "Sin proveedor identificado", "")


def agrupar_documentos(filas):
    """Agrupa por identidad, elige el nombre más frecuente y ordena por nombre.

    Conserva todas las filas, incluso las duplicadas, para su auditoría.
    El contador de cada grupo cuenta huellas únicas, no adjuntos repetidos.
    """
    grupos = {}
    for fila in filas:
        clave, nombre, nif = identidad_grupo(fila)
        grupo = grupos.setdefault(clave, {"clave": clave, "nif": nif,
                                         "nombres": Counter(), "filas": [], "nombres_vistos": set()})
        # No dejar que un CIF sin nombre ni copias repetidas ganen la elección.
        identidad = (fila.get("sha256") or len(grupo["filas"]), nombre)
        if identidad not in grupo["nombres_vistos"]:
            grupo["nombres"][nombre] += 1
            grupo["nombres_vistos"].add(identidad)
        grupo["filas"].append(fila)
    for grupo in grupos.values():
        nombres_validos = [n for n in grupo["nombres"] if n and n != grupo["nif"]]
        candidatos = nombres_validos or list(grupo["nombres"])
        grupo["nombre"] = sorted(candidatos, key=lambda n: (
            -grupo["nombres"][n], -len(n), n.casefold()))[0]
        grupo["nombre_propuesto"] = False
        # Si el único nombre visible era el NIF, el candidato consistente
        # puede titular el grupo sin alterar su identidad ni su validación.
        if grupo["nif"] and not nombres_validos and grupo["clave"].startswith("proveedor:"):
            propuestos = {compacto(n): n for f in grupo["filas"] if (n := nombre_visual(f))}
            if len(propuestos) == 1:
                grupo["nombre"] = next(iter(propuestos.values()))
                grupo["nombre_propuesto"] = True
        grupo.pop("nombres_vistos")
    return sorted(grupos.values(), key=lambda g: (
        not g["clave"].startswith("proveedor:"), g["nombre"].casefold(), g["clave"]))


def contar_documentos(filas):
    """Cuenta una sola vez cada SHA-256; los registros sin huella son distintos."""
    return len({f.get("sha256") or ("fila", i) for i, f in enumerate(filas)})
