"""Reglas compartidas por los buzones de recepción, editables en PostgreSQL."""
import re
from uuid import uuid4
from .filtro_asuntos import normalizar_asunto, asunto_permitido

TIPOS={'omitir':'Excluir','proteger':'Proteger','privada':'Bloqueo privado'}
MODOS={'frase':'Palabra o frase','prefijo':'Inicio de palabra','codigo':'Código con dígitos opcionales','extension':'Extensión del archivo','literal':'Contiene el texto'}

def texto(s):
    return ' '.join(re.findall(r'[^\W_]+',normalizar_asunto(s or '')))

def validar(t,m,v):
    v=' '.join(v.split())
    if t not in TIPOS or m not in MODOS:raise ValueError('Tipo o modo desconocido.')
    if t=='privada':m='literal'
    if m=='extension' and t!='proteger':raise ValueError('Las extensiones solo protegen adjuntos.')
    n=normalizar_asunto(v) if m=='literal' else texto(v)
    if not n or len(v)>180:raise ValueError('Introduce un texto válido de hasta 180 caracteres.')
    if m=='extension' and not n.isalnum():raise ValueError('Indica una sola extensión.')
    return t,m,v,n

def instalar(db,iniciales):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS reglas_correo(
            id TEXT PRIMARY KEY, tipo TEXT NOT NULL, modo TEXT NOT NULL, termino TEXT NOT NULL,
            normal TEXT NOT NULL, activa INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
            UNIQUE(tipo,modo,normal))""")
        db.execute("CREATE TABLE IF NOT EXISTS reglas_correo_migracion(version INTEGER PRIMARY KEY)")
        if db.execute("SELECT 1 FROM reglas_correo_migracion WHERE version=1").fetchone():return
        for t,m,v in iniciales:
            db.execute("INSERT INTO reglas_correo(id,tipo,modo,termino,normal) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",(uuid4().hex,*validar(t,m,v)))
        db.execute("INSERT INTO reglas_correo_migracion VALUES(1)")

def leer(db):
    return [dict(zip(('id','tipo','modo','termino','normal','activa','revision'),r)) for r in db.execute(
        'SELECT id,tipo,modo,termino,normal,activa,revision FROM reglas_correo ORDER BY tipo,normal').fetchall()]

def cambiar(db,d):
    op=d.get('accion')
    with db:
        if op in ('alta','editar'):
            t,m,v,n=validar(d['tipo'],d['modo'],d['termino'])
            if db.execute('SELECT 1 FROM reglas_correo WHERE tipo=? AND modo=? AND normal=? AND id<>?',(t,m,n,d['id'] if op=='editar' else '')).fetchone():
                raise ValueError('Esta regla ya existe. Comprueba también las inactivas.')
            if op=='alta':
                db.execute("INSERT INTO reglas_correo(id,tipo,modo,termino,normal) VALUES(?,?,?,?,?)",(uuid4().hex,t,m,v,n))
                return
            sql='UPDATE reglas_correo SET tipo=?,modo=?,termino=?,normal=?,revision=revision+1'
            args=(t,m,v,n)
        elif op=='alternar':
            sql='UPDATE reglas_correo SET activa=1-activa,revision=revision+1'
            args=()
        elif op=='eliminar':
            sql='DELETE FROM reglas_correo'
            args=()
        else:raise ValueError('Operación no válida.')
        if db.execute(sql+' WHERE id=? AND revision=?',(*args,d['id'],int(d['revision']))).rowcount!=1:
            raise ValueError('Otra ventana modificó la regla. Recarga la página.')

class Filtro:
    def __init__(self,reglas):
        self.privadas=[]
        self.omitir=[]
        self.proteger=[]
        for r in reglas:
            if not r['activa']:continue
            t,m,v=r['tipo'],r['modo'],r['normal']
            if t=='privada':
                self.privadas.append(v)
                continue
            exp=r'(?<!\w)'+re.escape(v)+{'codigo':r'\d*(?!\w)','prefijo':'','frase':r'(?!\w)'}.get(m,'')
            (self.omitir if t=='omitir' else self.proteger).append((m,v,re.compile(exp),r['termino']))
    @staticmethod
    def buscar(reglas,s,archivo=False):
        a,b=normalizar_asunto(s or ''),texto(s)
        for m,v,p,original in reglas:
            if m=='extension':ok=archivo and a.endswith('.'+v)
            elif m=='literal':ok=v in a
            else:ok=p.search(b)
            if ok:return original
        return ''
    def decidir(self,asunto,adjuntos):
        if not asunto_permitido(asunto,self.privadas):return True,'Bloqueo privado'
        motivo=self.buscar(self.omitir,asunto)
        if not motivo:return False,'Sin exclusión aplicable'
        protege=self.buscar(self.proteger,asunto)
        for a in adjuntos:
            if protege:break
            if a.get('isInline'):continue
            nombre=a.get('name')
            if not nombre:return False,'Adjunto sin nombre'
            protege=self.buscar(self.proteger,nombre,True)
        if protege:return False,'Protegido por «'+protege+'»'
        return True,'Coincide con «'+motivo+'»'

def filtro(db,sp):
    actual=getattr(sp,'filtro_bu',None)
    if not isinstance(actual,Filtro):
        actual=Filtro(leer(db))
        sp.filtro_bu=actual
    return actual

def pagina(db,token):
    import json
    from pathlib import Path
    def seguro(obj):
        return json.dumps(obj,ensure_ascii=True).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    html=Path(__file__).with_name('reglas_bu.html').read_text(encoding='utf8')
    return html.replace('__TIPOS__',seguro(TIPOS)).replace('__MODOS__',seguro(MODOS)).replace('__TOKEN__',token).replace('__REG__',seguro(leer(db))).encode()

def atender(db,form):
    d={k:v[0] for k,v in form.items()}
    if d.get('accion')=='probar':
        omitido,razon=Filtro(leer(db)).decidir(d.get('asunto',''),[{'name':s.strip()} for s in d.get('archivos','').split(';') if s.strip()])
        return {'resultado':('Se excluiría · ' if omitido else 'Se admitiría · ')+razon}
    cambiar(db,d)
    return {'reglas':leer(db)}
