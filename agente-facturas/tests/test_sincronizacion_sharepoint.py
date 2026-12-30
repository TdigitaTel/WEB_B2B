"""Simula la biblioteca y las tablas para comprobar movimientos, no copias activas."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import hashlib

from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia.destinos_sharepoint import (
    CARPETAS_ESTADO, PROCESADAS, REVISION, NO_IDENTIFICADAS, DUPLICADAS, RESPALDO)
from app.documentos_ia.sincronizacion_sharepoint import sincronizar, inventario
from app.documentos_ia.revisiones import preparar_revisiones, guardar_ronda, cargar_ronda, registrar_cambios
from app.documentos_ia.informes import generar_informe_html
from app.documentos_ia.procedencia import BUZONES
from app.documentos_ia.pedidos import validar_pedidos_cliente, pedidos_para_exit


class Biblioteca:
    """Doble de Graph: respeta ID estable, carpeta y nombre únicos."""
    def __init__(self):
        self.drive, self.raiz, self.carpeta = "drive", "root", "03. Facturas Proveedores"
        self.url = "https://bermudezulloa.sharepoint.com/sites/Administracion/Documentos%20compartidos/03.%20Facturas%20Proveedores"
        self.items, self.bytes = {}, {}
        self.estados = {n: self.carpeta_hija("root", n) for n in (*CARPETAS_ESTADO, RESPALDO)}
        self.descargas = self.subidas = self.movimientos = 0

    def nuevo(self, padre, nombre, contenido=None):
        id = str(len(self.items) + 1)
        item = {"id": id, "name": nombre, "parentReference": {"id": padre}, "eTag": id,
                "webUrl": self.url + "/documento-" + id + ".pdf"}
        item["folder" if contenido is None else "file"] = {}
        self.items[id] = item
        if contenido is not None:
            self.bytes[id] = contenido
        return item.copy()

    def hijos(self, padre):
        return [v.copy() for v in self.items.values() if v["parentReference"]["id"] == padre]

    def carpeta_hija(self, padre, nombre):
        for h in self.hijos(padre):
            if h["name"].casefold() == nombre.casefold():
                assert "folder" in h
                return h["id"]
        return self.nuevo(padre, nombre)["id"]

    def carpeta_proveedor(self, padre, nif, nombre):
        return self.carpeta_hija(padre, nombre)

    def obtener(self, item):
        return self.items[item].copy()

    def descargar(self, item, archivo):
        self.descargas += 1
        archivo.write_bytes(self.bytes[item["id"]])

    def huella_remota(self, item):
        return hashlib.sha256(self.bytes[item["id"]]).hexdigest()

    def subir_rapido(self, padre, nombre, archivo):
        assert not any(h["name"] == nombre for h in self.hijos(padre))
        self.subidas += 1
        return self.nuevo(padre, nombre, archivo.read_bytes())

    def trasladar_pdf(self, item, padre, nombre):
        assert not any(h["name"] == nombre and h["id"] != item["id"] for h in self.hijos(padre))
        self.movimientos += 1
        self.items[item["id"]].update(parentReference={"id": padre}, name=nombre)
        return self.obtener(item["id"])


def db_prueba(ruta):
    db = preparar_cache_pruebas(ruta)
    db.conexion.create_function("NOW", 0, lambda: "2026-12-22 12:00:00")
    db.conexion.create_function("hashtext", 1, lambda x: x)
    db.conexion.create_function("pg_advisory_xact_lock", 2, lambda x, y: None)
    # DDL equivalente en SQLite, exclusivamente para probar sin credenciales.
    db.execute("CREATE TABLE publicaciones_sharepoint(destino TEXT, sha256 TEXT, item_id TEXT, PRIMARY KEY(destino,sha256))")
    db.execute("CREATE TABLE cola_sharepoint(destino TEXT, sha256 TEXT, buzon TEXT, item_id TEXT, estado TEXT DEFAULT 'pendiente', recibido_en TEXT, actualizado_en TEXT, PRIMARY KEY(destino,sha256))")
    db.execute("CREATE TABLE fuentes_cola_sharepoint(destino TEXT,sha256 TEXT,buzon TEXT,archivo_original TEXT,PRIMARY KEY(destino,sha256,buzon,archivo_original))")
    db.execute("CREATE TABLE respaldos_sharepoint(destino TEXT,sha256 TEXT,item_id TEXT,fecha TEXT,buzon TEXT,PRIMARY KEY(destino,sha256))")
    preparar_revisiones(db)
    return db


class TestSincronizacion(TestCase):
    def test_otro_manual_mueve_el_mismo_pdf_sin_perder_respaldo(self):
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db, sp = db_prueba(raiz/"prueba.db"), Biblioteca()
            item = sp.nuevo(sp.estados[REVISION], "TARIFA.pdf", b"fixture tarifa")
            h = sp.huella_remota(item)
            db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)",
                       ("drive:root",h,BUZONES[0],item["id"]))
            raw = factura(sha256=h, archivo_original="TARIFA.pdf", clasificacion="pendiente",
                          tipo_documento="desconocido", estado="Pendiente")
            guardar_ronda(db, [raw], {})
            registrar_cambios(db, raw, "", {"clasificacion_manual":"otro"})
            r = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r["coincide"],r)
            self.assertEqual(r["fisicos"], {"Clasificado":1})
            ruta = inventario(sp)[item["id"]][1]
            self.assertEqual(ruta[:2], (PROCESADAS, "2026"))
            self.assertEqual(ruta[-3:], ("12. Diciembre", "2026-12-18", "TARIFA.pdf"))
            respaldos = [ruta for _, ruta in inventario(sp).values() if ruta[0] == RESPALDO]
            self.assertTrue(any(ruta[-1] == "TARIFA.pdf" for ruta in respaldos), respaldos)
            self.assertEqual(sp.huella_remota(sp.obtener(item["id"])), h)
            db.close()

    def test_movimientos_dos_sentidos_respaldo_y_totales_idempotentes(self):
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db, sp = db_prueba(raiz/"prueba.db"), Biblioteca()
            emma = sp.carpeta_hija(sp.estados[REVISION], BUZONES[0])
            administracion = sp.carpeta_hija(sp.estados[REVISION], BUZONES[1])
            filas = []
            def documento(numero, padre, **kw):
                item = sp.nuevo(padre, numero + ".pdf", numero.encode())
                h = sp.huella_remota(item)
                db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)", ("drive:root",h,BUZONES[0],item["id"]))
                f = factura(numero=numero, sha256=h, **kw)
                filas.append(f)
                return item["id"], f
            id1, f1 = documento("F1", emma)
            id2, f2 = documento("F2", sp.estados[PROCESADAS], estado="Clasificado - revisar", fecha_documento="", motivo="Fecha no corroborada")
            id3, f3 = documento("F3", sp.estados[NO_IDENTIFICADAS], emisor_nif="", estado="Pendiente", motivo="Identificación por nombre; falta NIF impreso en alguna parte")
            id4, f4 = documento("F4", administracion, estado="Pendiente", fecha_documento="", motivo="Número o fecha sin evidencia")
            # Una variante distinta de F1 se conserva en 03 y no suma una segunda factura.
            item = sp.nuevo(emma, "otra-version.pdf", b"otra version")
            h = sp.huella_remota(item)
            db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)", ("drive:root",h,BUZONES[1],item["id"]))
            filas.append(dict(f1, sha256=h, archivo_original="otra-version.pdf"))
            # Adjuntos no analizados, incluso si nunca se registraron.
            imagen = sp.nuevo(emma, "foto.jpg", b"imagen")
            pdf_nuevo = sp.nuevo(administracion,"nuevo.pdf",b"nuevo")
            guardar_ronda(db, filas, {})
            r = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r["coincide"], r)
            self.assertEqual(r["fisicos"], {"Clasificado":1, "Incidencia":2,"No identificada":1,"Duplicado":1})
            self.assertEqual(r["respaldos_nuevos"], 5)
            self.assertEqual(inventario(sp)[id2][1][:1], (REVISION,))
            self.assertEqual(inventario(sp)[id2][1][1], BUZONES[0])
            self.assertEqual(inventario(sp)[id4][1][1], BUZONES[0])
            # Migración de la distribución anterior: las dos subcarpetas
            # existentes se vacían sin borrar ni crear copias activas.
            antigua_revision = sp.carpeta_hija(sp.estados[REVISION], "Por revisar")
            antiguo_pendiente = sp.carpeta_hija(sp.estados[REVISION], "Pendiente")
            for id_doc, padre in ((id2, antigua_revision), (id4, antiguo_pendiente)):
                objeto = sp.obtener(id_doc)
                sp.trasladar_pdf(objeto, padre, objeto["name"])
            migracion = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(migracion["coincide"], migracion)
            self.assertEqual(migracion["movidos"], 2)
            self.assertEqual(migracion["respaldos_nuevos"], 0)
            self.assertEqual(sp.hijos(antigua_revision), [])
            self.assertEqual(sp.hijos(antiguo_pendiente), [])
            self.assertEqual(migracion["fisicos"]["Incidencia"], 2)
            self.assertEqual(r["sin_analizar"], 1)
            self.assertEqual(r["adjuntos_no_pdf_respaldo"], 1)
            self.assertEqual({x["id"] for x in sp.hijos(emma)}, {id2,id4})
            self.assertEqual(sp.hijos(administracion), [])
            self.assertEqual(inventario(sp)[imagen["id"]][1][0], RESPALDO)
            self.assertEqual(inventario(sp)[pdf_nuevo["id"]][1][0], RESPALDO)
            # Guardar NIF correcto y fecha: desaparecen los archivos de 04 y pendiente.
            registrar_cambios(db, f3, "", {"emisor_nif": "B88117940"})
            registrar_cambios(db, f4, "", {"fecha_documento": "2026-12-18"})
            r2 = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r2["coincide"], r2)
            self.assertEqual(r2["fisicos"], {"Clasificado":3, "Incidencia":1,"Duplicado":1})
            self.assertEqual(r2["respaldos_nuevos"], 0)
            self.assertEqual(inventario(sp)[id3][1][0], PROCESADAS)
            self.assertEqual(inventario(sp)[id4][1][0], PROCESADAS)
            f, met = cargar_ronda(db)
            from app.documentos_ia.revisiones import aplicar_revisiones
            html = generar_informe_html(raiz, aplicar_revisiones(db,f), met).read_text()
            self.assertIn('id="panel-estado-sync" class="panel panel-sync" hidden', html)
            self.assertNotIn("Carpetas verificadas: coinciden con PostgreSQL", html)
            self.assertIn("Sincronizar SharePoint", html)
            self.assertIn("SharePoint: 3 PDF", html)
            self.assertIn("SharePoint: 0 PDF", html)
            self.assertIn('<span>Pendientes Revision</span>\n<strong>1</strong><small class="documentos-unicos">1 documento único</small><small>SharePoint: 1 PDF', html)
            self.assertNotIn("<span>Pendientes</span>", html)
            self.assertNotIn('<option value="Revisar">', html)
            self.assertNotIn('<option value="Atención">', html)
            for estado, etiqueta in (("Clasificado","Procesadas"), ("Incidencia","Pendientes Revision"),
                                      ("Duplicado","Duplicadas"), ("No identificada","No identificadas")):
                self.assertIn(f'<option value="{estado}">{etiqueta}</option>', html)
                self.assertIn(f'<span>{etiqueta}</span>', html)
            descargas = sp.descargas
            r3 = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r3["coincide"],r3)
            self.assertEqual(r3["movidos"],0)
            self.assertEqual(r3["respaldos_nuevos"],0)
            self.assertEqual(sp.descargas,descargas)
            self.assertEqual(sp.subidas,5)
            # Archivo ajeno sin registro: jamás se elimina ni se declara cuadrado.
            sp.nuevo(sp.estados[NO_IDENTIFICADAS], "ajeno.pdf",b"ajeno")
            r4 = sincronizar(db, sp, raiz, preparar=False)
            self.assertFalse(r4["coincide"])
            self.assertEqual(r4["sin_registro"],1)
            db.close()

    def test_cola_durable_y_revisiones_durante_sincronizacion(self):
        from app.documentos_ia.revisiones import huellas_pendientes_sync, aplicar_revisiones
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db, sp=db_prueba(raiz/"prueba.db"), Biblioteca()
            emma=sp.carpeta_hija(sp.estados[REVISION],BUZONES[0])
            item=sp.nuevo(emma,"F1.pdf",b"F1")
            h=sp.huella_remota(item)
            db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)",
                       ("drive:root",h,BUZONES[0],item["id"]))
            f=factura(numero="F1",sha256=h,archivo_original="F1.pdf")
            guardar_ronda(db,[f],{})
            registrar_cambios(db,f,"",{"numero_documento":"F2"})
            registrar_cambios(db,f,"",{"numero_documento":"F3"})
            self.assertEqual(huellas_pendientes_sync(db,[f],{}),{h})
            trasladar=sp.trasladar_pdf
            def revision_durante_graph(*args):
                resultado=trasladar(*args)
                registrar_cambios(db,f,"",{"numero_documento":"F4"})
                return resultado
            with patch.object(sp,"trasladar_pdf",side_effect=revision_durante_graph):
                r=sincronizar(db,sp,raiz,preparar=False)
            self.assertTrue(r["coincide"],r)
            self.assertEqual(r["revision_confirmada_hasta"],2)
            originales,meta=cargar_ronda(db)
            self.assertEqual(huellas_pendientes_sync(db,originales,meta),{h})
            self.assertEqual(aplicar_revisiones(db,originales)[0]["numero_documento"],"F4")
            self.assertIn("F3",sp.obtener(item["id"])["name"])
            # Reiniciar conexión no pierde la cola; simula un error remoto.
            db.close()
            db=preparar_cache_pruebas(raiz/"prueba.db")
            db.conexion.create_function("NOW",0,lambda:"2026-12-23 12:00:00")
            originales,meta=cargar_ronda(db)
            self.assertEqual(huellas_pendientes_sync(db,originales,meta),{h})
            # Una ausencia física impide declarar confirmado un lote.
            ajeno=sp.nuevo(sp.estados[NO_IDENTIFICADAS],"ajeno.pdf",b"ajeno")
            r=sincronizar(db,sp,raiz,preparar=False)
            self.assertFalse(r["coincide"])
            self.assertEqual(r["revision_confirmada_hasta"],2)
            # Retira el fixture ajeno de las carpetas activas (no se borra).
            sp.trasladar_pdf(ajeno,sp.raiz,ajeno["name"])
            r=sincronizar(db,sp,raiz,preparar=False)
            self.assertTrue(r["coincide"],r)
            originales,meta=cargar_ronda(db)
            self.assertEqual(huellas_pendientes_sync(db,originales,meta),set())
            self.assertIn("F4",sp.obtener(item["id"])["name"])
            respaldos = [(copia, ruta) for copia, ruta in inventario(sp).values()
                         if ruta[0] == RESPALDO]
            self.assertEqual(len(respaldos), 1)
            self.assertEqual(respaldos[0][0]["name"], "F1.pdf")
            self.assertEqual(sp.huella_remota(respaldos[0][0]), h)
            db.close()

    def test_respaldo_nombre_original_colision_y_fecha_correo(self):
        from app.documentos_ia.cola_sharepoint import IndiceRecepcion, registrar_entrada
        from app.documentos_ia.revisiones import aplicar_revisiones
        with TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db, sp = db_prueba(raiz/"prueba.db"), Biblioteca()
            db.execute("CREATE TABLE recepcion_outlook(destino TEXT, sha256 TEXT, buzon TEXT, nombre TEXT, recibido TEXT, estado TEXT)")
            fecha = "2026-12-23"
            dia = sp.carpeta_hija(sp.estados[RESPALDO], fecha)
            emma = sp.carpeta_hija(dia, BUZONES[0])
            indice = IndiceRecepcion(sp, {BUZONES[0]: emma})
            archivo = raiz / "Factura José 26.PDF"
            filas = []
            for numero in ("01", "02"):
                archivo.write_bytes(numero.encode())
                self.assertEqual(registrar_entrada(db, sp, archivo, BUZONES[0], "mensaje/"+archivo.name, indice=indice), "subido")
                h = hashlib.sha256(numero.encode()).hexdigest()
                db.execute("INSERT INTO recepcion_outlook VALUES (?,?,?,?,?,?)",
                           ("drive:root", h, BUZONES[0], archivo.name, "2026-12-21T23:30:00Z", "recibido"))
                filas.append(factura(numero=numero, sha256=h, archivo_original="mensaje/"+archivo.name,
                                    fecha_procesamiento="2026-12-23T09:00:00+01:00"))
            entradas = [ruta for item,ruta in inventario(sp).values() if ruta[0] == RESPALDO]
            self.assertEqual(len(entradas), 2)
            self.assertTrue(all(r[-1] == archivo.name for r in entradas))
            self.assertNotEqual(entradas[0][:-1], entradas[1][:-1])
            guardar_ronda(db, filas, {})
            r = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r["coincide"],r)
            copias = [(i,ruta) for i,(obj,ruta) in inventario(sp).items() if ruta[0] == RESPALDO]
            self.assertEqual(len(copias), 2)
            self.assertTrue(all(ruta[-1] == archivo.name for _,ruta in copias))
            # Simula un respaldo renombrado por la actualización antigua.
            id_copia = copias[0][0]
            anterior = sp.obtener(id_copia)
            sp.trasladar_pdf(anterior, anterior["parentReference"]["id"], "Respaldo - antiguo.pdf")
            r = sincronizar(db, sp, raiz, preparar=False)
            self.assertTrue(r["coincide"],r)
            self.assertEqual(r["nombres_respaldo_restaurados"], 1)
            self.assertEqual(sp.obtener(id_copia)["name"], archivo.name)
            originales, meta = cargar_ronda(db)
            self.assertEqual(originales[0]["fechas_correo"], ["2026-12-22"])
            html = generar_informe_html(raiz, aplicar_revisiones(db, originales), meta).read_text()
            self.assertIn("Fecha de correo recibido", html)
            self.assertIn("22/12/2026", html)
            self.assertIn('id="procesado-desde" type="date" value=', html)
            self.assertIn('data-fechas-pdf=', html)
            self.assertEqual(len([v for _,v in inventario(sp).values() if v[0] == RESPALDO]), 2)
            db.close()

    def test_etoos_no_puede_ser_bu_ni_con_correccion_anterior(self):
        from app.documentos_ia.revisiones import aplicar_revisiones
        with TemporaryDirectory() as tmp:
            db = db_prueba(Path(tmp)/"prueba.db")
            f = factura(emisor_nif="A20062188", emisor_nombre="SUMINISTROS BERMUDEZ ULLOA, S.L.",
                        numero="6679", observacion_visual="emisor_nombre: SUMINISTROS BERMUDEZ ULLOA, S.L.")
            # Corrección antigua contradictoria: el NIF confirmado prevalece.
            registrar_cambios(db, f, "", {"emisor_nombre": "SUMINISTROS BERMUDEZ ULLOA, S.L."})
            efectiva = aplicar_revisiones(db,[f])[0]
            self.assertEqual(efectiva["emisor_nombre"], "Sucesores de Juan Eizaguirre, S.A.")
            self.assertEqual(efectiva["emisor_nif"], "A20062188")
            self.assertEqual(efectiva["destinatario_nif"], "B15794092")
            self.assertEqual(efectiva["estado"], "Clasificado")
            desconocido = dict(f, sha256="d"*64, emisor_nif="B12345678")
            desconocido = aplicar_revisiones(db,[desconocido])[0]
            self.assertEqual(desconocido["emisor_nombre"], "")
            self.assertIn("Nombre del proveedor no corroborado", desconocido["motivo"])
            db.close()

    def test_referencia_generica_con_formato_bu_y_egb(self):
        f = factura(emisor_nombre="EGB", emisor_nif="")
        f["clasificacion"] = "albaran_proveedor"
        pedidos_para_exit(f, validar_pedidos_cliente([], "REFERENCIA          REFERENCIA AUXILIAR\n6002.433", fila=f))
        self.assertEqual(f["pedidos_bermudez_candidatos"],"6002433")
        f = factura(emisor_nombre="Proveedor distinto")
        pedidos_para_exit(f, validar_pedidos_cliente([], "REFERENCIA: AL/6.002.433", fila=f))
        self.assertEqual(f["pedidos_bermudez_candidatos"],"6002433")
        pedidos_para_exit(f, validar_pedidos_cliente([], "REFERENCIA AUXILIAR: AL/6.002.444", fila=f))
        self.assertEqual(f["pedidos_bermudez_candidatos"],"")

    def test_nombre_confirmado_aprende_sin_otra_llamada_ia(self):
        from app.documentos_ia.memoria_proveedores import guardar_observacion
        from app.documentos_ia.revisiones import aplicar_revisiones
        with TemporaryDirectory() as tmp:
            db = db_prueba(Path(tmp)/"prueba.db")
            anterior = factura("a", numero="ANTERIOR", emisor_nombre="Nombre fiscal confirmado, S.L.",
                               campos_revisados_manualmente="emisor_nombre")
            self.assertTrue(guardar_observacion(db, anterior))
            nueva = factura("b", numero="NUEVA", emisor_nombre="", estado="Clasificado - revisar",
                             motivo="Nombre del proveedor no corroborado; se agrupa por NIF",
                             observacion_visual="emisor_nombre: Nombre fiscal confirmado SL")
            efectiva = aplicar_revisiones(db, [nueva])[0]
            self.assertEqual(efectiva["emisor_nombre"], anterior["emisor_nombre"])
            self.assertEqual(efectiva["estado"], "Clasificado")
            # Una propuesta realmente discrepante no se resuelve por fuerza.
            discrepante = dict(nueva, observacion_visual="emisor_nombre: Otra empresa SL")
            propuesta = aplicar_revisiones(db,[discrepante])[0]
            self.assertEqual(propuesta["emisor_nombre"], "Otra empresa SL")
            self.assertIn("emisor_nombre", propuesta["campos_provisionales"])
            db.close()

class TestCuentasDinamicas(TestCase):
    def test_buzones_y_tipo_desconocido(self):
        import os
        from app.documentos_ia.informes import estado_visible
        from app.documentos_ia.procedencia import leer_buzones, buzon_revision
        nueva="compras@bermudezulloa.es"
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"BU_LOG_DIR":tmp}):
            raiz=Path(tmp)
            config=raiz/"buzones.config"
            config.write_text(",".join(BUZONES))
            db,sp=db_prueba(raiz/"prueba.db"),Biblioteca()
            sincronizar(db,sp,raiz,preparar=False)
            self.assertEqual({i["name"] for i in sp.hijos(sp.estados[REVISION])},set(BUZONES))
            config.write_text(",".join((*BUZONES,nueva.upper(),nueva)))
            self.assertEqual(len(leer_buzones(config.read_text())),3)
            self.assertEqual(buzon_revision("",{}),"")
            for invalida in ("Pendiente","Por revisar","../a@dominio.es",""):
                with self.assertRaises(ValueError):
                    leer_buzones(invalida)
            filas=[]
            ids=[]
            for numero in ("01941","114960","11682","F9"):
                item=sp.nuevo(sp.estados[REVISION],numero+".pdf",numero.encode())
                h=sp.huella_remota(item)
                ids.append(item["id"])
                db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)",("drive:root",h,nueva,item["id"]))
                fila=factura(sha256=h,numero=numero,archivo_original=numero+".pdf",estado="Clasificado - revisar",motivo="Fecha no corroborada",repositorio_consolidado=True)
                if numero!="F9":
                    fila.update(clasificacion="pendiente",tipo_documento="desconocido",estado="Pendiente")
                    self.assertEqual(estado_visible(fila)[0],"No identificada")
                filas.append(fila)
            guardar_ronda(db,filas,{})
            r=sincronizar(db,sp,raiz,preparar=False)
            self.assertTrue(r["coincide"],r)
            self.assertEqual({i["name"] for i in sp.hijos(sp.estados[REVISION])},set((*BUZONES,nueva)))
            for i in ids[:3]:
                self.assertEqual(inventario(sp)[i][1][0],NO_IDENTIFICADAS)
            self.assertEqual(inventario(sp)[ids[-1]][1][0],PROCESADAS)
            self.assertEqual(sincronizar(db,sp,raiz,preparar=False)["movidos"],0)
            db.close()
