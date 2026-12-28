"""Registro por ejecución. Solo metadatos seleccionados, nunca cuerpos, URL o excepciones completas."""
import json
import os
import threading
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from functools import wraps
from hashlib import sha256

_local = threading.local()


def clave(valor):
    return sha256(str(valor).encode()).hexdigest()[:12]


class Traza:
    def __init__(self, carpeta, nombre):
        self.id = uuid.uuid4().hex[:12]
        self.inicio = self.ultimo = time.monotonic()
        self.lock = threading.RLock()
        self.parar = threading.Event()
        self.n = 0
        self.fase = nombre
        self.objeto = ''
        self.accion = ''
        self.conteo = {}
        self.tiempos = {}
        self.lecturas = {}
        ruta = Path(carpeta)
        ruta.mkdir(parents=True, exist_ok=True)
        self.archivo = ruta / (self.fecha()[:19].replace(':','-')+'_'+self.id+'.jsonl')
        self.f = self.archivo.open('x', encoding='utf8')
        self.hilo = threading.Thread(target=self.vigilar, daemon=True)

    @staticmethod
    def fecha():
        return datetime.now(ZoneInfo('Europe/Madrid')).isoformat(timespec='milliseconds')

    def guardar(self, evento, descripcion, **datos):
        with self.lock:
            ahora = time.monotonic()
            if evento == 'fase':
                self.fase, self.objeto = descripcion, ''
            if 'objeto' in datos:
                self.objeto = datos.pop('objeto')
            if evento != 'espera':
                self.ultimo, self.accion = ahora, descripcion
            if 'duracion_s' in datos and descripcion.startswith(('IA ·','Graph ·','Lectura y OCR ·')):
                grupo = descripcion.split(' ·')[0]
                self.tiempos[grupo] = round(self.tiempos.get(grupo,0)+datos['duracion_s'],3)
            self.n += 1
            fila = dict(fecha=self.fecha(), ejecucion=self.id, paso=self.n,
                        segundos=round(ahora-self.inicio,3), fase=self.fase,
                        objeto=self.objeto, evento=evento, descripcion=descripcion, **datos)
            try:
                self.f.write(json.dumps(fila, ensure_ascii=False, default=str)+'\n')
                self.f.flush()
            except OSError:
                if not getattr(self,'fallo',False):
                    print('Error al escribir el registro. Comprueba el espacio disponible.', flush=True)
                    self.fallo = True
            if evento in ('inicio','fase','fin','espera','alerta','reintento','error','recuperar'):
                print(f"[{self.id} #{self.n} +{fila['segundos']}s] {self.fase} | {descripcion} {self.objeto} {datos}",flush=True)

    def vigilar(self):
        while not self.parar.wait(15):
            with self.lock:
                espera = int(time.monotonic()-self.ultimo)
                if espera >= 30:
                    self.guardar('espera',self.accion, sin_eventos_s=espera,
                                 accion='Comprobar la operación en curso. Este aviso no inicia otro intento.')


def evento(*args, **datos):
    t = getattr(_local,'t',None)
    if t:
        t.guardar(*args, **datos)


def error(exc, operacion='Operación fallida', **datos):
    if getattr(exc,'_bu_registrado',False):
        return
    if getattr(_local,'t',None):
        exc._bu_registrado = True
    estado = getattr(exc,'estado',None) or getattr(exc,'code',None)
    tb = exc.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    sitio = f'{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}' if tb else ''
    accion = {401:'Revisar credenciales y renovación del token.',403:'Revisar permisos del sitio o buzón.',
              404:'Comprobar si se movió o eliminó el archivo.',429:'Esperar el plazo del servicio antes de repetir.'}.get(estado)
    if not accion:
        accion = ('Comprobar conexión y disponibilidad de Graph.' if type(exc).__name__=='ConexionGraph'
                  else 'Revisar la operación anterior y la línea indicada antes de repetir.')
    evento('error',operacion, tipo=type(exc).__name__, http=estado, origen=sitio, accion=accion, **datos)


def registrar(funcion):
    @wraps(funcion)
    def ejecutar(*args, **kwargs):
        carpeta = os.getenv('BU_LOG_DIR')
        if not carpeta or getattr(_local,'t',None):
            return funcion(*args, **kwargs)
        t = _local.t = Traza(carpeta,funcion.__name__)
        t.hilo.start()
        resultado = 'Interrumpido'
        try:
            evento('inicio','Inicio del proceso',archivo=t.archivo.name)
            r = funcion(*args, **kwargs)
            resultado = ('Con diferencias' if isinstance(r,dict) and not r.get('coincide',True)
                         else r if isinstance(r,int) else 'Finalizado')
            return r
        except SystemExit as exc:
            resultado = exc.code
            if exc.code:
                error(exc)
            raise
        except BaseException as exc:
            error(exc)
            raise
        finally:
            t.parar.set()
            t.hilo.join()
            evento('fin','Fin del proceso',resultado=resultado,tiempos_s=t.tiempos)
            _local.t = None
            t.f.close()
    return ejecutar


def paginas():
    vistos = set()
    def comprobar(ruta):
        if ruta in vistos:
            evento('alerta','Paginación circular detenida',pagina=len(vistos)+1,
                   accion='Revisar el enlace de continuación de Graph y el último lote recibido.')
            raise RuntimeError('Graph devolvió una página ya recorrida.')
        vistos.add(ruta)
        evento('pagina','Leer página de Graph',pagina=len(vistos),recurso=clave(ruta))
    return comprobar


def operacion(nombre):
    def decorar(funcion):
        @wraps(funcion)
        def ejecutar(*args, **kwargs):
            t = getattr(_local,'t',None)
            if not t:
                return funcion(*args, **kwargs)
            datos = {}
            if nombre == 'Graph':
                datos['tarea'] = kwargs.get('operacion','Descargar archivo' if funcion.__name__=='descargar_archivo' else 'Solicitud de Graph')
                datos['recurso'] = clave(args[0] if args else kwargs.get('url'))
                datos['metodo'] = (kwargs.get('metodo',args[1] if len(args)>1 else 'GET')
                                   if funcion.__name__=='solicitar' else 'GET')
                k = (t.fase,datos['metodo'],datos['recurso'])
                datos['visita'] = t.conteo[k] = t.conteo.get(k,0)+1
                if t.conteo[k] in (5,10,20,50,100):
                    evento('alerta','Recurso repetido en esta fase',**datos,
                           accion='Comparar objetos y reintentos. Una carpeta compartida puede consultarse varias veces.')
            inicio = time.monotonic()
            accion = nombre+' · '+funcion.__name__
            evento('operacion',accion,**datos)
            try:
                resultado = funcion(*args, **kwargs)
            except Exception as exc:
                error(exc,accion,duracion_s=round(time.monotonic()-inicio,3), **datos)
                raise
            evento('ok',accion,duracion_s=round(time.monotonic()-inicio,3), **datos)
            return resultado
        return ejecutar
    return decorar


def reutilizar_texto(funcion):
    """Solo durante una ejecución. Los enlaces duros del mismo PDF comparten inodo."""
    @wraps(funcion)
    def leer(ruta, ocr_total=False, idioma='spa+eng', escala_ocr=2400):
        t = getattr(_local,'t',None)
        if not t:
            return funcion(ruta,ocr_total,idioma,escala_ocr)
        st = ruta.stat()
        k = (st.st_dev,st.st_ino,st.st_mtime_ns,st.st_ctime_ns,st.st_size,ocr_total,idioma,escala_ocr)
        if k not in t.lecturas:
            resultado = funcion(ruta,ocr_total,idioma,escala_ocr)
            if len(t.lecturas)>=100:
                t.lecturas.pop(next(iter(t.lecturas)))
            t.lecturas[k] = resultado
        else:
            evento('reuso','Texto ya extraído en esta ejecución')
        return t.lecturas[k]
    return leer
