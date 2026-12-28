"""Exportación local y segura de adjuntos de los 100 correos más recientes.

OBJETIVO
    Leer únicamente los 100 mensajes más recientes de la bandeja de entrada
    de un buzón autorizado de Microsoft 365 y guardar sus adjuntos de tipo
    archivo en una carpeta del ordenador.

FUNCIONAMIENTO
    1. Obtiene un token con las credenciales ya definidas en .env.
    2. Consulta Microsoft Graph, ordenando los mensajes por fecha descendente.
    3. Examina como máximo 100 mensajes de Inbox, incluidos los que no tienen adjuntos.
    4. Descarga los adjuntos fileAttachment, sin alterar los mensajes.
    5. Guarda cada adjunto en una subcarpeta identificada por el mensaje.
    6. Crea un CSV con los resultados y posibles errores.

SEGURIDAD Y LÍMITES
    - No envía, mueve, borra ni marca mensajes como leídos.
    - No utiliza SharePoint, PostgreSQL ni OpenAI.
    - No imprime tokens ni secretos.
    - Omite adjuntos incrustados (inline), referencias y elementos Outlook.
    - El límite de tamaño se aplica a cada adjunto antes de guardarlo.
    - No sobreescribe archivos ya existentes.
    - Requiere Mail.Read de aplicación para el buzón consultado.

EJECUCIÓN
    python -m app.export_attachments --mailbox usuario@empresa.es --output /export
"""

import argparse
import base64
import csv
import hashlib
import logging
import re
from pathlib import Path
from urllib.parse import quote

from app.config import Settings
from app.microsoft.auth import GraphAuth
from app.microsoft.graph import Graph

LOGGER = logging.getLogger(__name__)
GRAPH_BASE = 'https://graph.microsoft.com/v1.0'
CSV_FIELDS = ('correo', 'fecha', 'asunto', 'id_mensaje', 'nombre_original', 'ruta', 'bytes', 'estado')


def nombre_seguro(nombre: str) -> str:
    """Devuelve un nombre de archivo sin rutas ni caracteres problemáticos.

    PARÁMETROS: nombre original comunicado por Microsoft Graph.
    DEVUELVE: nombre limpio, limitado a 150 caracteres, nunca vacío.
    SEGURIDAD: elimina separadores de rutas y evita nombres especiales.
    """
    nombre = str(nombre or 'adjunto').replace('\\', '/').split('/')[-1]
    nombre = re.sub(r'[\x00-\x1f<>:"|?*]', '_', nombre).strip(' .')
    return (nombre[:150].strip(' .') or 'adjunto')


def ruta_disponible(carpeta: Path, nombre: str) -> Path:
    """Obtiene una ruta libre para no sobrescribir una descarga anterior.

    PARÁMETROS: carpeta de destino y nombre seguro del archivo.
    DEVUELVE: ruta disponible; agrega sufijos _2, _3, etc. si hace falta.
    """
    candidato = carpeta / nombre
    contador = 2
    while candidato.exists():
        candidato = carpeta / f'{Path(nombre).stem}_{contador}{Path(nombre).suffix}'
        contador += 1
    return candidato


def primeros_mensajes(graph: Graph, correo: str, limite: int = 100):
    """Consulta los mensajes más recientes de Inbox sin cambiar su estado.

    PARÁMETROS: cliente Graph, correo autorizado y número máximo de mensajes.
    DEVUELVE: generador de mensajes (máximo ``limite``).
    DETALLE: sigue la paginación de Graph y se detiene al alcanzar el límite.
    """
    usuario = quote(correo, safe='')
    consulta = (
        f'/users/{usuario}/mailFolders/inbox/messages'
        '?$select=id,subject,receivedDateTime,hasAttachments'
        '&$orderby=receivedDateTime%20desc&$top=50'
    )
    total = 0
    for mensaje in graph.pages(consulta):
        if total >= limite:
            break
        total += 1
        yield mensaje


def guardar_adjunto(graph: Graph, correo: str, mensaje: dict, adjunto: dict,
                    carpeta_base: Path, max_bytes: int) -> dict:
    """Descarga un adjunto de archivo y registra su resultado.

    PARÁMETROS:
        graph: cliente autenticado de Microsoft Graph.
        correo: dirección del buzón autorizado.
        mensaje: metadatos del correo original.
        adjunto: metadatos del adjunto devueltos por Graph.
        carpeta_base: directorio local donde se guardarán los archivos.
        max_bytes: tamaño máximo admitido por archivo.
    DEVUELVE: diccionario para el manifiesto CSV, incluso si se omite.
    ERRORES: las excepciones se registran en el proceso principal sin secretos.
    """
    registro = {
        'correo': correo, 'fecha': mensaje.get('receivedDateTime', ''),
        'asunto': mensaje.get('subject', ''), 'id_mensaje': mensaje.get('id', ''),
        'nombre_original': adjunto.get('name', ''), 'ruta': '',
        'bytes': adjunto.get('size', 0), 'estado': '',
    }
    if adjunto.get('@odata.type') != '#microsoft.graph.fileAttachment' or adjunto.get('isInline'):
        registro['estado'] = 'omitido_tipo_o_inline'
        return registro
    if int(adjunto.get('size') or 0) > max_bytes:
        registro['estado'] = 'omitido_tamano'
        return registro

    contenido = adjunto.get('contentBytes')
    if contenido is None:
        usuario = quote(correo, safe='')
        msg_id = quote(mensaje['id'], safe='')
        adj_id = quote(adjunto['id'], safe='')
        detalle = graph.request('GET', f'/users/{usuario}/messages/{msg_id}/attachments/{adj_id}')
        contenido = detalle.get('contentBytes')
    if contenido is None:
        registro['estado'] = 'sin_contenido'
        return registro

    datos = base64.b64decode(contenido, validate=True)
    if len(datos) > max_bytes:
        registro['estado'] = 'omitido_tamano'
        return registro

    # El hash del identificador crea una carpeta estable sin usar el asunto
    # del mensaje como nombre de directorio.
    identificador = hashlib.sha256(mensaje['id'].encode('utf-8')).hexdigest()[:16]
    carpeta = carpeta_base / identificador
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = ruta_disponible(carpeta, nombre_seguro(adjunto.get('name', 'adjunto')))
    with destino.open('xb') as archivo:
        archivo.write(datos)
    registro['ruta'] = str(destino)
    registro['bytes'] = len(datos)
    registro['estado'] = 'descargado'
    return registro


def exportar(correo: str, carpeta_base: Path, limite: int = 100) -> tuple[int, int]:
    """Orquesta la consulta y exportación local de adjuntos.

    PARÁMETROS: buzón autorizado, carpeta de destino y límite de mensajes.
    DEVUELVE: (mensajes examinados, adjuntos descargados).
    ERRORES: fallos individuales se anotan en CSV y no detienen el resto.
    IMPORTANTE: se ejecuta una sola vez; no activa el agente periódico.
    """
    ajustes = Settings()
    if not all((ajustes.tenant_id, ajustes.client_id, ajustes.client_secret)):
        raise ValueError('Faltan TENANT_ID, CLIENT_ID o CLIENT_SECRET en .env')
    if correo.lower() not in {x.lower() for x in ajustes.mailboxes}:
        raise ValueError('El buzón solicitado debe figurar en MAILBOXES del archivo .env')

    graph = Graph(GraphAuth(ajustes))
    carpeta_base.mkdir(parents=True, exist_ok=True)
    registros = []
    mensajes = 0
    descargados = 0
    for mensaje in primeros_mensajes(graph, correo, limite):
        mensajes += 1
        if not mensaje.get('hasAttachments'):
            continue
        try:
            adjuntos = graph.attachments(correo, mensaje['id'])
            for adjunto in adjuntos:
                try:
                    registro = guardar_adjunto(
                        graph, correo, mensaje, adjunto, carpeta_base,
                        ajustes.max_attachment_mb * 1024 * 1024,
                    )
                    if registro['estado'] == 'descargado':
                        descargados += 1
                except Exception as error:
                    LOGGER.warning('No se pudo guardar un adjunto del mensaje %d: %s', mensajes, type(error).__name__)
                    registro = {
                        'correo': correo, 'fecha': mensaje.get('receivedDateTime', ''),
                        'asunto': mensaje.get('subject', ''), 'id_mensaje': mensaje.get('id', ''),
                        'nombre_original': adjunto.get('name', ''), 'ruta': '',
                        'bytes': adjunto.get('size', 0), 'estado': f'error_{type(error).__name__}',
                    }
                registros.append(registro)
        except Exception as error:
            LOGGER.warning('No se pudieron consultar adjuntos del mensaje %d: %s', mensajes, type(error).__name__)
            registros.append({
                'correo': correo, 'fecha': mensaje.get('receivedDateTime', ''),
                'asunto': mensaje.get('subject', ''), 'id_mensaje': mensaje.get('id', ''),
                'nombre_original': '', 'ruta': '', 'bytes': 0,
                'estado': f'error_consulta_{type(error).__name__}',
            })

    manifiesto = ruta_disponible(carpeta_base, 'registro_adjuntos.csv')
    with manifiesto.open('x', newline='', encoding='utf-8-sig') as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=CSV_FIELDS)
        escritor.writeheader()
        escritor.writerows(registros)
    LOGGER.info('Mensajes revisados: %d | Adjuntos descargados: %d', mensajes, descargados)
    LOGGER.info('Registro CSV: %s', manifiesto)
    return mensajes, descargados


def main() -> None:
    """Interpreta los argumentos de consola y ejecuta una exportación puntual."""
    parser = argparse.ArgumentParser(description='Descargar adjuntos de 100 correos a una carpeta local')
    parser.add_argument('--mailbox', required=True, help='Buzón autorizado que se consultará')
    parser.add_argument('--output', type=Path, required=True, help='Carpeta donde guardar los archivos')
    parser.add_argument('--limit', type=int, default=100, help='Máximo de mensajes; por defecto 100')
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        parser.error('El límite debe estar entre 1 y 100')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    exportar(args.mailbox, args.output, args.limit)


if __name__ == '__main__':
    main()
