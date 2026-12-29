"""Comprueba que el editor interno acepta conexiones autenticadas."""
import hashlib
import os
import urllib.request

secreto = os.getenv("JWT_SECRET", "")
if not secreto or secreto == "desarrollo_local_cambiar":
    raise SystemExit(1)
token = hashlib.sha256(("bu-agente-facturas-v1:" + secreto).encode()).hexdigest()
solicitud = urllib.request.Request("http://127.0.0.1:8765/salud", headers={"X-BU-Agent-Token": token})
with urllib.request.urlopen(solicitud, timeout=3) as respuesta:
    if respuesta.status != 200:
        raise SystemExit(1)
