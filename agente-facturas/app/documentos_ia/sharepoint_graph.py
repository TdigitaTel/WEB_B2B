"""Cliente mínimo de Microsoft Graph para el sitio concedido.

Utiliza los tres valores de Entra del .env. Localiza la biblioteca por
su URL o nombre real y exige que la carpeta raíz ya exista. Las peticiones
de escritura se limitan a descendientes de esa carpeta. No usa Mail.Read
para escribir; no cambia correos ni permisos. Solo permite trasladar
archivos PDF registrados previamente y comprobados por SHA-256.
"""

from . import traza
import hashlib
from functools import wraps
from time import sleep, time
from http.client import IncompleteRead
from email.utils import parsedate_to_datetime
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
from pathlib import Path

GRAPH = "https://graph.microsoft.com/v1.0"
TAMANO_BLOQUE = 10 * 1024 * 1024


class ErrorGraph(RuntimeError):
    """Error sin URL de sesión, token, secreto ni contenido de la factura."""

    def __init__(self, estado, operacion):
        self.estado = estado
        super().__init__(f"{operacion}: HTTP {estado}. " +
                         ("Revisar permiso de escritura del sitio." if estado == 403 else ""))


class ConexionGraph(RuntimeError):
    """Fallo de lectura recuperable, sin datos de sesión."""


def espera_graph(valor):
    try:
        return max(0, int(valor))
    except (ValueError, TypeError):
        try:
            return max(0, int(parsedate_to_datetime(valor).timestamp() - time()) + 1)
        except (ValueError, TypeError, OverflowError, AttributeError):
            return 0


def lectura_resiliente(funcion):
    @wraps(funcion)
    def ejecutar(*args, **kwargs):
        metodo = kwargs.get("metodo", args[1] if len(args) > 1 else "GET") if funcion.__name__ == "solicitar" else "GET"
        for intento in range(4):
            try:
                return funcion(*args, **kwargs)
            except (ConexionGraph, ErrorGraph) as error:
                if metodo != "GET" or intento == 3:
                    raise
                if isinstance(error, ErrorGraph) and error.estado not in (408, 429, 500, 502, 503, 504):
                    raise
                pausa = max(2 ** (intento + 1), getattr(error, "espera", 0))
                if pausa > 120:
                    raise
                print(f"Lectura de Microsoft Graph interrumpida. Reintento {intento+1}/3 en {pausa} s.", flush=True)
                traza.evento("reintento","Repetir lectura de Graph",intento=intento+2,maximo=4,espera_s=pausa,http=getattr(error,"estado",None))
                sleep(pausa)
    return ejecutar


@lectura_resiliente
@traza.operacion("Graph")
def solicitar(url, metodo="GET", cuerpo=None, cabeceras=None, binario=False,
              operacion="Microsoft Graph", timeout=120):
    """Envía una petición HTTPS y devuelve JSON o el SHA-256 de una descarga.

    Las URL preautorizadas de subida/descarga jamás reciben el token Graph.
    Los errores no reproducen cuerpos ni URL que puedan contener secretos.
    """
    if urlsplit(url).scheme != "https":
        raise ValueError("Solo se admiten conexiones HTTPS.")
    try:
        with urlopen(Request(url, data=cuerpo, headers=cabeceras or {},
                             method=metodo), timeout=timeout) as respuesta:
            if binario:
                return hashlib.file_digest(respuesta, "sha256").hexdigest()
            contenido = respuesta.read()
            return json.loads(contenido) if contenido else {}
    except HTTPError as error:
        fallo = ErrorGraph(error.code, operacion)
        fallo.espera = espera_graph((error.headers or {}).get("Retry-After"))
        raise fallo from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        raise ConexionGraph(f"{operacion}: no se pudo completar la conexión.") from None


class RedireccionSegura(HTTPRedirectHandler):
    """Permite HTTPS y nunca reenvía OAuth a un host distinto."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Redirección no HTTPS.")
        nueva = super().redirect_request(req, fp, code, msg, headers, newurl)
        if nueva and urlsplit(req.full_url).netloc != urlsplit(newurl).netloc:
            nueva.remove_header("Authorization")
        return nueva


@lectura_resiliente
@traza.operacion("Graph")
def descargar_archivo(url, archivo, cabeceras=None, max_bytes=100*1024*1024):
    """Descarga en un fichero temporal, imponiendo un límite real de bytes.

    En caso de error se elimina exclusivamente el fichero parcial creado
    por esta función. Nunca registra URL preautorizadas, cabeceras o tokens.
    """
    if urlsplit(url).scheme != "https":
        raise ValueError("Solo se admiten descargas HTTPS.")
    archivo = Path(archivo)
    if archivo.exists():
        raise ValueError("Ya existe el fichero temporal.")
    try:
        with build_opener(RedireccionSegura()).open(Request(url, headers=cabeceras or {}), timeout=120) as respuesta:
            total = 0
            with archivo.open("xb") as salida:
                while bloque := respuesta.read(1024*1024):
                    total += len(bloque)
                    if total > max_bytes:
                        raise ValueError("El adjunto supera el límite configurado.")
                    salida.write(bloque)
            longitud = respuesta.headers.get("Content-Length") if hasattr(respuesta, "headers") else None
            if isinstance(longitud, str) and longitud.isdigit() and total < int(longitud):
                raise IncompleteRead(b"")
            if not total:
                raise ValueError("El archivo descargado está vacío.")
    except HTTPError as error:
        archivo.unlink(missing_ok=True)
        fallo = ErrorGraph(error.code, "Descarga de archivo")
        fallo.espera = espera_graph((error.headers or {}).get("Retry-After"))
        raise fallo from None
    except (URLError, TimeoutError, ConnectionError, IncompleteRead):
        archivo.unlink(missing_ok=True)
        raise ConexionGraph("No se pudo completar la descarga.") from None
    except Exception:
        archivo.unlink(missing_ok=True)
        raise


def token_graph():
    """Solicita un token de aplicación reutilizando TENANT_ID y CLIENT_ID."""
    variables = ("TENANT_ID", "CLIENT_ID", "CLIENT_SECRET")
    faltan = [nombre for nombre in variables if not os.getenv(nombre)]
    if faltan:
        raise ValueError("Faltan valores en .env: " + ", ".join(faltan))
    tenant = quote(os.environ["TENANT_ID"], safe="")
    cuerpo = urlencode({"client_id": os.environ["CLIENT_ID"],
                        "client_secret": os.environ["CLIENT_SECRET"],
                        "grant_type": "client_credentials",
                        "scope": "https://graph.microsoft.com/.default"}).encode()
    resultado = solicitar(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                         "POST", cuerpo, {"Content-Type": "application/x-www-form-urlencoded"},
                         operacion="Autenticación Entra")
    return resultado["access_token"]


class SharePoint:
    """Resuelve la biblioteca y conserva los identificadores del destino."""

    def __init__(self):
        self.token = token_graph()
        self.sitio = os.environ["SHAREPOINT_SITE_ID"]
        self.biblioteca = os.environ["SHAREPOINT_LIBRARY"]
        self.carpeta = os.environ["SHAREPOINT_FOLDER"]
        if not all((self.sitio, self.biblioteca, self.carpeta)) or "/" in self.carpeta:
            raise ValueError("Configura el sitio, biblioteca y una carpeta raíz en .env.")

    def graph(self, ruta, metodo="GET", datos=None, if_match=None):
        """Adjunta el token solo a la API Microsoft Graph, nunca a otras URL."""
        url = ruta if ruta.startswith("https://") else GRAPH + ruta
        if not url.startswith(GRAPH + "/"):
            raise ValueError("URL de Microsoft Graph inesperada.")
        cabeceras = {"Authorization": "Bearer " + self.token}
        if if_match:
            cabeceras["If-Match"] = if_match
        cuerpo = None
        if datos is not None:
            cuerpo = json.dumps(datos).encode()
            cabeceras["Content-Type"] = "application/json"
        return solicitar(url, metodo, cuerpo, cabeceras, operacion=metodo + " Graph")

    def listar(self, ruta):
        """Recorre todas las páginas de una colección Graph."""
        comprobar = traza.paginas()
        while ruta:
            comprobar(ruta)
            pagina = self.graph(ruta)
            yield from pagina.get("value", [])
            ruta = pagina.get("@odata.nextLink")

    def conectar(self):
        """Comprueba acceso de lectura al sitio, biblioteca y carpeta exactos."""
        sitio = self.graph("/sites/" + quote(self.sitio, safe=","))
        bibliotecas = list(self.listar("/sites/" + quote(self.sitio, safe=",") + "/drives"))
        objetivo = self.biblioteca.casefold()
        candidatas = [b for b in bibliotecas if b["name"].casefold() == objetivo
                      or unquote(urlsplit(b.get("webUrl", "")).path).rstrip("/").split("/")[-1].casefold() == objetivo]
        if len(candidatas) != 1:
            raise ValueError("Biblioteca no encontrada o ambigua: " + self.biblioteca)
        self.drive = candidatas[0]["id"]
        self.base = "/drives/" + quote(self.drive, safe="")
        raiz = self.graph(self.base + "/root:/" + quote(self.carpeta, safe=""))
        if "folder" not in raiz:
            raise ValueError("El destino no es una carpeta.")
        self.raiz = raiz["id"]
        self.url = raiz.get("webUrl", sitio.get("webUrl", ""))
        print("Sitio:", sitio.get("webUrl"))
        print("Biblioteca:", candidatas[0]["name"])
        print("Carpeta:", self.url)

    def ruta_item(self, item):
        """Codifica un identificador Graph, sin interpretarlo como ruta."""
        return self.base + "/items/" + quote(item, safe="")

    def hijos(self, padre):
        return list(self.listar(self.ruta_item(padre) + "/children"))

    def carpeta_hija(self, padre, nombre, existentes=None):
        """Reutiliza la carpeta existente o crea una sin reemplazar nada."""
        hijos = existentes if existentes is not None else self.hijos(padre)
        for hijo in hijos:
            if hijo["name"].casefold() == nombre.casefold():
                if "folder" not in hijo:
                    raise ValueError("Existe un archivo con el nombre de la carpeta.")
                return hijo["id"]
        try:
            creada = self.graph(self.ruta_item(padre) + "/children", "POST",
                                {"name": nombre, "folder": {},
                                 "@microsoft.graph.conflictBehavior": "fail"})
            return creada["id"]
        except ErrorGraph as error:
            if error.estado != 409:
                raise
            for hijo in self.hijos(padre):
                if hijo["name"].casefold() == nombre.casefold() and "folder" in hijo:
                    return hijo["id"]
            raise

    def resolver_estados(self, nombres):
        """Exige las cuatro carpetas de estado que creó Administración.

        Nunca crea una variante de su nombre ni publica en la raíz.
        Cualquier discrepancia se comunica antes de hacer escrituras.
        """
        hijos = self.hijos(self.raiz)
        estados = {}
        for nombre in nombres:
            candidatas = [h for h in hijos if h.get("name", "").casefold() == nombre.casefold()
                          and "folder" in h]
            if len(candidatas) != 1:
                raise ValueError(f"No se encontró exactamente una carpeta existente: {nombre}")
            estados[nombre] = candidatas[0]["id"]
        self.estados = estados
        print("Carpetas de estado verificadas:", ", ".join(estados))

    def buscar_proveedor(self, padre, nif):
        """Busca por NIF solamente dentro del padre indicado."""
        candidatos = [h for h in self.hijos(padre) if "folder" in h and
                      (h["name"].upper() == nif or h["name"].upper().endswith(" - " + nif))]
        if len(candidatos) > 1:
            raise ValueError("Hay varias carpetas para el mismo NIF; revisar en SharePoint.")
        return candidatos[0] if candidatos else None

    def carpeta_proveedor(self, padre, nif, nombre):
        """Reutiliza la carpeta de proveedor dentro del estado correspondiente."""
        proveedor = self.buscar_proveedor(padre, nif)
        if proveedor:
            return proveedor["id"]
        return self.carpeta_hija(padre, nombre)

    def estado_de_item(self, item):
        """Localiza su carpeta de estado actual por la cadena de padres.

        Si el archivo está fuera de las cuatro carpetas autorizadas,
        devuelve None: no se traslada automáticamente desde otras áreas.
        """
        ids = {carpeta: nombre for nombre, carpeta in self.estados.items()}
        visitados = set()
        for _ in range(20):
            referencia = item.get("parentReference") or {}
            padre = referencia.get("id")
            if not padre or padre in visitados or padre == self.raiz:
                return None
            if referencia.get("driveId") and referencia["driveId"] != self.drive:
                return None
            if padre in ids:
                return ids[padre]
            visitados.add(padre)
            item = self.obtener(padre)
        return None

    def trasladar_pdf(self, item, padre, nombre):
        """Mueve el mismo objeto dentro de la biblioteca, sin crear otra copia.

        Se llama solo después de comprobar el origen, SHA, estado y ausencia
        de conflicto. Si cambió desde que se verificó, If-Match lo impide.
        Microsoft Graph mueve mediante PATCH de parentReference.
        """
        if "file" not in item or not item.get("eTag"):
            raise ValueError("No se pudo verificar el archivo existente para trasladarlo.")
        destino = self.graph(self.ruta_item(item["id"]), "PATCH",
                             {"parentReference": {"id": padre}, "name": nombre},
                             if_match=item["eTag"])
        if destino.get("id") != item["id"]:
            raise RuntimeError("Graph no confirmó el mismo identificador al trasladar.")
        return destino

    def retirar_pdf(self, item):
        """Envía un PDF temporal verificado a la papelera; nunca una carpeta.

        If-Match protege frente a cambios desde la última comprobación.
        El llamador exige que el PDF local y su registro estén conservados.
        """
        if "file" not in item or not item.get("eTag"):
            raise ValueError("No se pudo verificar el PDF temporal.")
        return self.graph(self.ruta_item(item["id"]), "DELETE", if_match=item["eTag"])

    def obtener(self, item):
        return self.graph(self.ruta_item(item))

    def descargar(self, item, archivo):
        """Lee el objeto de SharePoint usando su URL temporal, sin OAuth."""
        if "file" not in item:
            raise ValueError("El objeto remoto no es un archivo.")
        item = self.obtener(item["id"]) if not item.get("@microsoft.graph.downloadUrl") else item
        url = item.get("@microsoft.graph.downloadUrl")
        if not url:
            raise ValueError("No se pudo obtener el contenido del archivo de SharePoint.")
        descargar_archivo(url, archivo)

    def huella_remota(self, item):
        """Compara bytes de archivos existentes; no confía solo en el nombre."""
        if "file" not in item:
            raise ValueError("El destino existente no es un archivo.")
        url = item.get("@microsoft.graph.downloadUrl")
        if not url:
            item = self.obtener(item["id"])
            url = item.get("@microsoft.graph.downloadUrl")
        if not url:
            raise ValueError("No se pudo verificar el archivo remoto.")
        return solicitar(url, binario=True, operacion="Verificación de PDF remoto")

    def subir_rapido(self, padre, nombre, archivo):
        """Sube archivos pequeños en una petición, sin sobrescribir.

        Para archivos de más de 10 MiB mantiene la sesión de carga anterior.
        Un timeout o conflicto se comunica al llamador, que conserva la
        fuente en PostgreSQL y comprueba la cola al reintentar.
        """
        tamano = archivo.stat().st_size
        if tamano > 10 * 1024 * 1024:
            return self.subir(padre, nombre, archivo)
        ruta = self.ruta_item(padre) + ":/" + quote(nombre, safe="") + ":/content"
        # Graph admite conflictBehavior en la URL (fail evita reemplazos).
        ruta += "?" + urlencode({"@microsoft.graph.conflictBehavior": "fail"})
        try:
            resultado = solicitar(GRAPH + ruta, "PUT", archivo.read_bytes(), {
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/octet-stream",
                "If-None-Match": "*",
            }, operacion="Carga directa del adjunto", timeout=45)
        except ErrorGraph as error:
            if error.estado not in (400, 405, 415, 501):
                raise
            # Algunas configuraciones pueden rechazar la carga directa.
            # Solo se utiliza la sesión protegida si la API rechazó la petición,
            # nunca ante una carga de resultado incierto o un conflicto.
            print("  Carga directa rechazada; se intenta una sesión protegida.", flush=True)
            return self.subir(padre, nombre, archivo)
        if not resultado.get("id"):
            raise RuntimeError("Graph no confirmó la carga directa.")
        return resultado

    def subir(self, padre, nombre, archivo):
        """Carga un PDF en bloques y exige que el nombre aún no exista.

        La sesión Graph utiliza conflictBehavior=fail. Un conflicto nunca
        renombra ni sobrescribe automáticamente. Si la transferencia falla,
        la próxima ejecución verifica si el archivo se terminó de publicar.
        """
        ruta = self.ruta_item(padre) + ":/" + quote(nombre, safe="") + ":/createUploadSession"
        sesion = self.graph(ruta, "POST", {"item": {"@microsoft.graph.conflictBehavior": "fail",
                                                    "name": nombre}})
        url = sesion["uploadUrl"]
        tamano = archivo.stat().st_size
        resultado = {}
        with archivo.open("rb") as pdf:
            inicio = 0
            while bloque := pdf.read(TAMANO_BLOQUE):
                fin = inicio + len(bloque) - 1
                resultado = solicitar(url, "PUT", bloque,
                                      {"Content-Length": str(len(bloque)),
                                       "Content-Range": f"bytes {inicio}-{fin}/{tamano}"},
                                      operacion="Carga de PDF", timeout=60)
                inicio = fin + 1
        if not resultado.get("id"):
            raise RuntimeError("Graph no confirmó la carga completa.")
        return resultado
