"""Registro por correo. Solo conserva asunto y extracto, sin guardar el cuerpo."""
import re
from functools import lru_cache
from urllib.parse import quote
from .procedencia import buzones_configurados
from .cola_sharepoint import clave_destino
from .sharepoint_graph import SharePoint, GRAPH, solicitar, token_graph

def resumir(texto):
    t=re.split(r'(?im)^\s*(?:de:|from:|aviso legal|confidencialidad|--\s*$|un saludo|saludos cordiales|atentamente|enviado desde)',texto or '')[0]
    t=re.sub(r'https?://\S+', '',t)
    t=re.sub(r'(?i)^\s*(?:hola|buenos dias|buenos días|buenas tardes|buenas noches)[,.:!\s]+','',t)
    partes=[' '.join(x.split()) for x in re.split(r'(?<=[.!?])\s+|[\r\n]+',t) if x.strip()]
    if not partes:return ''
    def valor(i):
        return (bool(re.search(r'factur|pedido|albar|abono|adjunt|entrega|env[ií]|rectific|vencimiento',partes[i],re.I)), -i)
    s=' '.join(partes[i] for i in sorted(sorted(range(len(partes)),key=valor,reverse=True)[:2]))
    return s if len(s)<=155 else s[:154].rsplit(' ',1)[0]+'…'

@lru_cache(maxsize=1)
def destino():
    sp=SharePoint()
    sp.conectar()
    return clave_destino(sp)

def consultar(db,ids):
    from .recepcion_outlook import preparar_recepcion
    from .revisiones import cargar_ronda
    if not ids or any(not re.fullmatch('[a-f0-9]{64}',h) for h in ids):
        raise ValueError('Documento inválido')
    if not set(ids).issubset({f.get('sha256') for f in cargar_ronda(db)[0]}):
        raise ValueError('Actualiza el informe')
    if not db.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='recepcion_outlook' AND column_name='resumen_bu'").fetchone():
        preparar_recepcion(db)
    d=destino()
    datos=db.execute("""SELECT buzon,mensaje_id,recibido,asunto,resumen_bu,nombre FROM recepcion_outlook
        WHERE destino=? AND sha256 IN ("""+','.join('?' for h in ids)+") ORDER BY recibido DESC",
        (d,*ids)).fetchall()
    db.commit()
    vistos=set()
    salida=[]
    token=None
    for b,m,fecha,asunto,res,nombre in datos:
        if b.casefold() not in buzones_configurados() or (b,m) in vistos:continue
        vistos.add((b,m))
        if res is None:
            try:
                token=token or token_graph()
                url=GRAPH+'/users/'+quote(b,safe='')+'/messages/'+quote(m,safe='')+'?$select=subject,bodyPreview'
                ms=solicitar(url,cabeceras={'Authorization':'Bearer '+token,'Prefer':'IdType="ImmutableId"'},operacion='Resumen de correo')
                asunto=ms.get('subject') or asunto
                res=resumir(ms.get('bodyPreview'))
            except (ValueError,RuntimeError,OSError,KeyError):
                res='Outlook no disponible o mensaje eliminado. Vuelve a intentarlo.'
            else:
                db.execute("""UPDATE recepcion_outlook SET asunto=?,resumen_bu=?
                    WHERE destino=? AND buzon=? AND mensaje_id=? AND resumen_bu IS NULL""",(asunto,res,d,b,m))
                db.commit()
        salida.append(dict(buzon=b,fecha=fecha,asunto=asunto or '(Sin asunto)',resumen=res or 'Sin texto disponible.',archivo=nombre))
    return salida
