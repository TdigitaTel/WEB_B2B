"""Acceso autenticado a la interfaz documental del agente de desarrollo."""
import hashlib
import json
import re
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .auth import require_roles
from .config import settings
from .models import User

router = APIRouter(prefix="/api/v1/store/agents/documentos", tags=["Agentes"])
BASE = "/api/v1/store/agents/documentos"
GET_PATHS = {"", "historial", "exclusiones", "memoria", "revisar", "version-informe",
             "estado-sincronizacion", "control-agente", "registro-agente", "informe_procesamiento.html", "registro_documentos.xlsx",
             "registro_documentos.csv", "detalle_materiales.csv"}
POST_PATHS = {"exclusiones", "guardar", "sincronizar", "correo-bu", "programacion-agente", "ejecutar-agente"}


def credencial_interna(secret: str) -> str:
    return hashlib.sha256(("bu-agente-facturas-v1:" + secret).encode()).hexdigest()


def adaptar_html(contenido: bytes) -> bytes:
    # El editor previo usaba rutas absolutas desde /. Se conservan bajo el
    # prefijo autenticado del B2B; las direcciones externas no se modifican.
    patron = rb'''((?:\bhref|\bsrc|\baction)\s*=\s*|\bfetch\s*\(\s*)(["'])/(?!/)'''
    return re.sub(patron, lambda m: m.group(1) + m.group(2) + BASE.encode() + b"/", contenido, flags=re.IGNORECASE)


@router.api_route("", methods=["GET"])
@router.api_route("/{ruta:path}", methods=["GET", "POST"])
async def documentos(request: Request, ruta: str = "", user: User = Depends(require_roles("ADMIN", "OPERADOR_TIENDA"))):
    if not settings.jwt_secret or settings.jwt_secret == "desarrollo_local_cambiar":
        raise HTTPException(503, "La conexión del agente no está configurada")
    if ".." in ruta.split("/") or "\\" in ruta or ruta.startswith("/"):
        raise HTTPException(404, "Documento no disponible")
    if request.method == "GET":
        if ruta not in GET_PATHS and not ruta.lower().endswith(".pdf"):
            raise HTTPException(404, "Documento no disponible")
    elif ruta not in POST_PATHS:
        raise HTTPException(404, "Acción no disponible")
    contenido = await request.body()
    if len(contenido) > 65536:
        raise HTTPException(413, "La solicitud es demasiado grande")
    cabeceras = {"Host": "127.0.0.1:8765", "X-BU-Agent-Token": credencial_interna(settings.jwt_secret)}
    for key in ("content-type", "accept"):
        if request.headers.get(key):
            cabeceras[key] = request.headers[key]
    if request.method == "POST":
        cabeceras["Origin"] = "http://127.0.0.1:8765"
    url = "http://agente-facturas:8765/" + quote(ruta, safe="/")
    if request.url.query:
        url += "?" + request.url.query
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
            respuesta = await client.request(request.method, url, content=contenido, headers=cabeceras)
    except httpx.RequestError as exc:
        raise HTTPException(503, "El agente no está disponible en este momento") from exc
    tipo = respuesta.headers.get("content-type", "application/octet-stream")
    cuerpo = respuesta.content
    if tipo.startswith("text/html"):
        cuerpo = adaptar_html(cuerpo)
    elif tipo.startswith("application/json"):
        try:
            data = respuesta.json()
            if isinstance(data, dict) and isinstance(data.get("url"), str) and data["url"].startswith("/") and not data["url"].startswith("//"):
                data["url"] = BASE + data["url"]
                cuerpo = json.dumps(data, ensure_ascii=False).encode()
        except (ValueError, TypeError):
            pass
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    location = respuesta.headers.get("location")
    if location and location.startswith("/") and not location.startswith("//"):
        headers["Location"] = BASE + location
    return Response(content=cuerpo, status_code=respuesta.status_code, media_type=tipo, headers=headers)
