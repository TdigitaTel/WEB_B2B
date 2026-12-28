"""Resuelve enlaces autenticados a los PDF del repositorio corporativo.

No crea enlaces compartidos ni utiliza @microsoft.graph.downloadUrl.
Si Graph no aporta webUrl, reconstruye la ruta desde el nombre real y
la ubicación confirmada por Graph, nunca desde datos extraídos de la factura.
"""
from urllib.parse import quote, unquote, urlsplit, urlunsplit

HOST_CORPORATIVO = "bermudezulloa.sharepoint.com"
SITIO_CORPORATIVO = "/sites/administracion/"


def enlace_sharepoint(url):
    """Admite exclusivamente HTTPS del sitio corporativo autorizado."""
    if not isinstance(url, str):
        return ""
    enlace = url.strip()
    try:
        p = urlsplit(enlace)
        ruta = unquote(p.path)
    except ValueError:
        return ""
    if (p.scheme != "https" or p.netloc.lower() != HOST_CORPORATIVO
            or not ruta.lower().startswith((SITIO_CORPORATIVO, "/:b:/r" + SITIO_CORPORATIVO))
            or any(t in (".", "..") for t in ruta.split("/"))
            or "\\" in ruta or any(ord(c) < 32 for c in enlace)):
        return ""
    # No conservar parámetros de enlace de descarga o autenticación.
    # webUrl directo de SharePoint no necesita estos secretos.
    from urllib.parse import parse_qsl
    secretos = {"authkey", "access_token", "token", "sig", "tempauth", "downloadtoken"}
    if any(k.lower() in secretos for k, _ in parse_qsl(p.query)):
        return ""
    return enlace


def nombre_valido(nombre):
    """Un segmento de carpeta/archivo no debe introducir otras rutas."""
    return (isinstance(nombre, str) and bool(nombre)
            and nombre not in (".", "..")
            and not any(c in nombre for c in ("/", "\\"))
            and not any(ord(c) < 32 for c in nombre))


def anexar_segmentos(base, segmentos):
    """Codifica por separado cada nombre real, incluidos %, # y espacios."""
    if not enlace_sharepoint(base) or not all(nombre_valido(s) for s in segmentos):
        return ""
    partes = urlsplit(base)
    # La URL de la carpeta debe ser una ruta normal, no Doc.aspx ni un link
    # de compartición. Se descartan sus parámetros de interfaz.
    ruta = partes.path.rstrip("/")
    if not unquote(ruta).lower().startswith(SITIO_CORPORATIVO):
        return ""
    final = ruta + "".join("/" + quote(s, safe="") for s in segmentos)
    return enlace_sharepoint(urlunsplit((partes.scheme, partes.netloc, final, "", "")))


class ResolutorEnlaces:
    """Resuelve enlace web, con alternativas basadas en metadatos de Graph.

    Se usa una instancia por ejecución: la caché temporal de carpetas evita
    pedir varias veces la misma ubicación. El usuario abre el PDF con su
    sesión Microsoft y sigue necesitando sus permisos de SharePoint.
    """
    def __init__(self, sp):
        self.sp = sp
        self.carpetas = {}
        # La URL raíz procede de la carpeta verificada durante conectar().
        raiz_url = getattr(sp, "url", None)
        carpeta = getattr(sp, "carpeta", None)
        self.raiz_url = ""
        if enlace_sharepoint(raiz_url) and isinstance(carpeta, str):
            ruta_final = unquote(urlsplit(raiz_url).path).rstrip("/").rsplit("/", 1)[-1]
            if ruta_final.casefold() == carpeta.casefold():
                self.raiz_url = raiz_url
                self.carpetas[sp.raiz] = raiz_url

    def segmentos_parent(self, item):
        """Interpreta parentReference.path solo dentro de la raíz configurada."""
        referencia = item.get("parentReference") or {}
        ruta = referencia.get("path")
        if not isinstance(ruta, str) or not self.raiz_url or "/root:/" not in ruta:
            return None
        if referencia.get("driveId") and referencia["driveId"] != self.sp.drive:
            return None
        prefijo, relativa = ruta.split("/root:/", 1)
        if prefijo.startswith("/drives/") and unquote(prefijo[len("/drives/"):]) != self.sp.drive:
            return None
        # Graph entrega los segmentos codificados. Una barra codificada
        # dentro de un nombre no se interpreta como un separador legítimo.
        segmentos = [unquote(s) for s in relativa.split("/") if s]
        if (len(segmentos) < 2 or not all(nombre_valido(s) for s in segmentos)
                or segmentos[0].casefold() != self.sp.carpeta.casefold()
                or segmentos[1] not in self.sp.estados):
            return None
        return segmentos[1:]

    def url_carpeta(self, identificador):
        """Reconstruye la ruta por los padres reales hasta la raíz aprobada."""
        if not self.raiz_url or not identificador:
            return ""
        if identificador in self.carpetas:
            return self.carpetas[identificador]
        pendientes, visitados = [], set()
        actual = identificador
        for _ in range(20):
            if actual in self.carpetas:
                url = self.carpetas[actual]
                for id_carpeta, nombre in reversed(pendientes):
                    url = anexar_segmentos(url, [nombre])
                    if not url:
                        return ""
                    self.carpetas[id_carpeta] = url
                return url
            if not actual or actual in visitados:
                return ""
            visitados.add(actual)
            carpeta = self.sp.obtener(actual)
            referencia = carpeta.get("parentReference") or {}
            if (carpeta.get("id") != actual or "folder" not in carpeta
                    or not nombre_valido(carpeta.get("name"))
                    or (referencia.get("driveId") and referencia["driveId"] != self.sp.drive)):
                return ""
            pendientes.append((actual, carpeta["name"]))
            actual = referencia.get("id")
        return ""

    def resolver(self, item, estado_verificado=False):
        """Devuelve (URL, motivo), sin leer ni descargar el contenido del PDF."""
        if "file" not in item:
            return "", "no_es_archivo"
        # Los llamadores solo obtienen IDs registrados del drive configurado.
        # Si no han comprobado el estado, la ruta de Graph o sus padres
        # deben confirmar que el archivo pertenece al repositorio autorizado.
        segmentos = self.segmentos_parent(item)
        if not estado_verificado and segmentos is None:
            if self.sp.estado_de_item(item) not in self.sp.estados:
                return "", "fuera_de_carpeta"
        directa = enlace_sharepoint(item.get("webUrl"))
        if directa:
            return directa, "webUrl"
        nombre = item.get("name")
        if not nombre_valido(nombre) or not nombre.lower().endswith(".pdf"):
            return "", "nombre_no_valido"
        if segmentos is not None:
            enlace = anexar_segmentos(self.raiz_url, [*segmentos, nombre])
            if enlace:
                return enlace, "ruta_graph"
        referencia = item.get("parentReference") or {}
        url_padre = self.url_carpeta(referencia.get("id"))
        enlace = anexar_segmentos(url_padre, [nombre])
        if enlace:
            return enlace, "padres_graph"
        return "", "sin_ruta_verificable"


def carpeta_estado_enlace(url):
    """Reconoce la carpeta de estado en una URL directa del repositorio BU.

    No deduce la ubicación a partir del nombre del PDF ni de la clasificación.
    Para enlaces opacos se devuelve vacío: debe consultarse el ID en Graph.
    """
    if not enlace_sharepoint(url):
        return ""
    from .destinos_sharepoint import CARPETAS_ESTADO
    segmentos = unquote(urlsplit(url).path).split("/")
    for i, segmento in enumerate(segmentos[:-2]):
        if segmento.casefold() == "03. facturas proveedores":
            return next((e for e in CARPETAS_ESTADO
                         if e.casefold() == segmentos[i+1].casefold()), "")
    return ""
