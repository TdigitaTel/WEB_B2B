"""Lectura de documentos PDF y OCR.

Extrae texto conservando el número de página; aplica OCR local a escaneos.
No accede a Internet ni escribe sobre el PDF original.
"""

from __future__ import annotations
from . import traza

from pathlib import Path
import os
import re
import subprocess
import tempfile

from .configuracion import MAX_BYTES, MAX_PAGINAS, MAX_TEXTO


def ejecutar(argumentos: list[str]) -> str:
    """Ejecuta Poppler o Tesseract con timeout y sin transmitir la API key.

    Argumentos: lista de programa y parámetros (nunca shell).
    Devuelve: stdout UTF-8. Lanza error si falla o tarda más de 90 segundos.
    Las imágenes OCR se guardan en un directorio temporal que se elimina.
    """
    entorno = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "LC_ALL": "C", "HOME": "/tmp"}
    resultado = subprocess.run(
        argumentos, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=90, check=True, env=entorno,
    )
    return resultado.stdout


@traza.reutilizar_texto
@traza.operacion("Lectura y OCR")
def leer_pdf(ruta: Path, ocr_total: bool = False, idioma: str = "spa+eng",
             escala_ocr: int = 2400) -> tuple[str, str]:
    """Lee el texto página a página; aplica OCR local cuando el texto es escaso.

    Parámetros: ruta PDF, booleano OCR forzado e idiomas de Tesseract.
    Devuelve: texto con marcadores de página y método (Texto PDF, OCR o Mixto).
    No analiza parcialmente documentos largos: los manda a revisión.
    """
    if ruta.stat().st_size > MAX_BYTES:
        raise ValueError("PDF superior a 15 MiB")
    info = ejecutar(["pdfinfo", str(ruta)])
    match = re.search(r"^Pages:\s*(\d+)", info, re.M)
    if not match or not 1 <= int(match.group(1)) <= MAX_PAGINAS:
        raise ValueError("Número de páginas no válido o superior a 12")
    paginas = int(match.group(1))
    textos, ocr_paginas = [], 0
    with tempfile.TemporaryDirectory() as temporal:
        for i in range(1, paginas + 1):
            texto = ejecutar(["pdftotext", "-layout", "-enc", "UTF-8",
                              "-f", str(i), "-l", str(i), str(ruta), "-"])
            if ocr_total or sum(c.isalpha() for c in texto) < 60:
                imagen = Path(temporal) / f"pag_{i}"
                ejecutar(["pdftoppm", "-f", str(i), "-l", str(i),
                          "-scale-to", str(escala_ocr), "-png", "-singlefile",
                          str(ruta), str(imagen)])
                texto = ejecutar(["tesseract", str(imagen) + ".png",
                                  "stdout", "-l", idioma])
                ocr_paginas += 1
            textos.append(f"\n--- PÁGINA {i} ---\n{texto}")
    texto = "\n".join(textos)
    if sum(c.isalpha() for c in texto) < 40:
        raise ValueError("Texto insuficiente incluso después de OCR")
    if len(texto) > MAX_TEXTO:
        raise ValueError("Texto superior al límite del piloto")
    metodo = "Texto PDF" if not ocr_paginas else ("OCR" if ocr_paginas == paginas else "Mixto")
    from .productos_qp import ampliar
    return ampliar(ruta,texto), metodo


def pagina_texto(texto: str, numero: str | None) -> str:
    """Devuelve exclusivamente el texto local de la página indicada por GPT.

    Los marcadores los genera leer_pdf; si no existe página, no se acepta
    evidencia económica sin ubicación. En pruebas, el texto sin marcadores
    representa una única página.
    """
    numero = str(numero or "").strip()
    if not numero.isdigit() or not 1 <= int(numero) <= MAX_PAGINAS:
        return ""
    partes = re.split(r"(?m)^--- PÁGINA (\d+) ---\s*$", texto)
    if len(partes) == 1:
        return texto if int(numero) == 1 else ""
    return next((partes[i+1] for i in range(1, len(partes), 2)
                 if int(partes[i]) == int(numero)), "")
