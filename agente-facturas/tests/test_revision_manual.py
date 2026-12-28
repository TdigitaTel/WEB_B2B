"""Pruebas de revisión, persistencia, procedencia y migración sin API.

Se utiliza únicamente un doble SQLite en memoria/temporal; la conexión
de producción requiere PostgreSQL. Las facturas de prueba son ficticias.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import os

from cache_pruebas import preparar_cache_pruebas
from app.documentos_ia import revisiones, base_datos, informes
from app.documentos_ia.configuracion import NIF_PROPIO
from app.documentos_ia.servidor_revision import regenerar


def factura():
    return dict(sha256="b"*64, archivo_original="prueba.pdf",
                clasificacion="factura_proveedor", tipo_documento="factura",
                estado="Clasificado - revisar", motivo="Importes incompletos",
                numero_documento="F-101", fecha_documento="2026-12-18",
                emisor_nombre="Proveedor prueba", emisor_nif="B12345678",
                destinatario_nombre="Bermúdez Ulloa", destinatario_nif=NIF_PROPIO,
                base_imponible="", iva="21.00", importe_total="121.00",
                observacion_visual="base_imponible: 100.00",
                validacion_importes="Importes incompletos", codigo_cliente="8120244",
                estado_detalle="Revisar detalle", tabla_completa_detalle=True,
                fecha_procesamiento="2026-12-21T16:45:17+01:00",
                lineas_materiales=[dict(posicion=1, pagina="1", referencia_material="ABC",
                    descripcion_material="Tubo", cantidad="", cantidad_propuesta="2",
                    estado_linea="Revisar", motivo_linea="Cantidad no corroborada")])


class TestRevisionManual(unittest.TestCase):
    def test_otro_manual_retira_incidencia_y_restaura_original(self):
        from app.documentos_ia.estado_informe import estado_documento_informe
        from app.documentos_ia.filtros_informe import categoria_visibilidad
        from app.documentos_ia.reintentos import seleccionar_reintentos
        from app.documentos_ia.destinos_sharepoint import estado_y_carpeta, PROCESADAS
        raw = dict(factura(), tipo_documento="desconocido", clasificacion="pendiente",
                   estado="Pendiente", motivo="Tipo documental sin evidencia suficiente",
                   origen_analisis="Error API visual")
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db = preparar_cache_pruebas(raiz / "db")
            revisiones.preparar_revisiones(db)
            revisiones.guardar_ronda(db, [raw], {})
            html = informes.generar_informe_html(raiz,[raw],{}).read_text()
            self.assertIn('value="clasificacion_manual" data-valor="" data-modo="tipo"', html)
            for clave, nombre in revisiones.TIPOS_MANUALES.items():
                self.assertIn(f'<option value="{clave}">{nombre}</option>', html)
            self.assertEqual(list(revisiones.TIPOS_MANUALES.values()), ["Factura","Albarán","Otro"])
            with self.assertRaises(ValueError):
                revisiones.registrar_cambios(db, raw, "", {"clasificacion_manual":"factura_proveedor"})
            revisiones.registrar_cambios(db, raw, "", {"clasificacion_manual":"otro"})
            db.close()
            db = preparar_cache_pruebas(raiz / "db")
            originales, _ = revisiones.cargar_ronda(db)
            [efectivo] = revisiones.aplicar_revisiones(db, originales)
            self.assertEqual(efectivo["clasificacion"], "otro")
            self.assertEqual(efectivo["estado"], "Clasificado")
            self.assertEqual(categoria_visibilidad(efectivo), "otro")
            self.assertEqual(estado_documento_informe(efectivo), ("Clasificado", ""))
            self.assertEqual(estado_y_carpeta(efectivo)[2], PROCESADAS)
            self.assertEqual(seleccionar_reintentos([efectivo]), set())
            self.assertEqual(revisiones.otros_manuales(db), {raw["sha256"]})
            self.assertEqual(efectivo["lineas_materiales"], [])
            self.assertEqual(efectivo["importe_total"], "")
            self.assertEqual(originales[0], raw)
            revisiones.registrar_cambios(db, raw, "", {"clasificacion_manual":"automatica"})
            self.assertEqual(revisiones.otros_manuales(db), set())
            restaurado = revisiones.aplicar_revisiones(db, originales)[0]
            self.assertEqual(restaurado["clasificacion"], "pendiente")
            self.assertEqual(restaurado["importe_total"], raw["importe_total"])
            self.assertEqual(restaurado["lineas_materiales"][0]["cantidad"], "")
            db.close()

    def test_tipos_comerciales(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = preparar_cache_pruebas(Path(tmp)/"db")
            revisiones.preparar_revisiones(db)
            raw = dict(factura(), clasificacion="pendiente", tipo_documento="desconocido",
                       estado="Pendiente", motivo="Tipo documental sin evidencia suficiente",
                       estado_detalle="No aplica", lineas_materiales=[])
            for tipo in ("factura", "albaran"):
                revisiones.registrar_cambios(db, raw, "", {"clasificacion_manual":tipo})
                f = revisiones.aplicar_revisiones(db,[raw])[0]
                self.assertEqual(f["clasificacion"],tipo+"_proveedor")
                self.assertNotIn("Tipo documental",f["motivo"])
                self.assertEqual(f["estado_detalle"],"Detalle no analizado")
                self.assertIn("restaurar-tipo", informes.generar_informe_html(Path(tmp),[f],{}).read_text())
            db.close()

    def test_persistencia_y_exportaciones(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db = preparar_cache_pruebas(raiz / "db-pruebas")
            revisiones.preparar_revisiones(db)
            raw = factura()
            self.assertEqual(revisiones.propuesta(raw, "base_imponible"), "100.00")
            revisiones.guardar_ronda(db, [raw], {})
            revisiones.registrar_cambios(db, raw, "", {"base_imponible": "100,00"})
            revisiones.registrar_cambios(db, raw, revisiones.clave_linea(raw["lineas_materiales"][0]), {"cantidad": "3"})
            db.close()
            db = preparar_cache_pruebas(raiz / "db-pruebas")
            originales, _ = revisiones.cargar_ronda(db)
            resultado = revisiones.aplicar_revisiones(db, originales)[0]
            self.assertEqual(resultado["base_imponible"], "100.00")
            self.assertEqual(resultado["estado"], "Clasificado")
            self.assertEqual(resultado["lineas_materiales"][0]["cantidad"], "3")
            self.assertEqual(resultado["estado_detalle"], "Detalle corroborado")
            self.assertEqual(resultado["fecha_procesamiento"], raw["fecha_procesamiento"])
            self.assertTrue(resultado["fecha_revision_manual"])
            self.assertEqual(originales[0]["base_imponible"], "")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisiones_manuales").fetchone()[0], 2)
            regenerar(db, raiz)
            self.assertTrue((raiz / "registro_documentos.xlsx").is_file())
            html = (raiz / "informe_procesamiento.html").read_text()
            self.assertIn("21/12/2026 16:45:17", html)
            self.assertIn("Revisión humana guardada", html)
            self.assertIn("Proveedor prueba", html)
            self.assertIn('data-proveedor="B12345678"', html)
            self.assertEqual(resultado["lineas_materiales"][0]["clave_revision"], revisiones.clave_linea(raw["lineas_materiales"][0]))
            db.close()

    def test_modificacion_modal_de_una_linea(self):
        raw = factura()
        raw["lineas_materiales"].append(dict(raw["lineas_materiales"][0],
                                             posicion=2, referencia_material="DEF",
                                             descripcion_material="Codo exclusivo"))
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            html = informes.generar_informe_html(raiz, [raw], {}).read_text()
            self.assertIn('<tr id="materiales-1" class="detalle-inline" hidden', html)
            self.assertLess(html.index('id="documento-1"'), html.index('id="materiales-1"'))
            self.assertIn('aria-label="Modificar línea 1"', html)
            self.assertIn('aria-label="Modificar línea 2"', html)
            self.assertIn('id="editar-linea-1-2"', html)
            self.assertIn('class="ancho-visible"', html)
            self.assertIn('name="campo"', html)
            self.assertIn('Guardar cambio', html)
            self.assertIn('<dialog id="editar-linea-1-2"', html)
            self.assertGreater(html.index('<dialog id="editar-linea-1-2"'), html.index('</main>'))
            self.assertIn("Cantidad (por revisar)", html)
            self.assertNotIn("Dato a corregir", html)
            self.assertNotIn('class="editor-linea editor-correccion"', html)
            self.assertNotIn("Aceptar / corregir", html)
            self.assertNotIn('name="aceptar"', html)
            self.assertIn(revisiones.clave_linea(raw["lineas_materiales"][1]), html)

    def test_modificar_disponible_en_clasificados_y_duplicado_al_original(self):
        raw = factura()
        raw["estado"] = "Clasificado"
        raw["motivo"] = ""
        raw["estado_detalle"] = "Detalle corroborado"
        raw["lineas_materiales"][0].update(estado_linea="Corroborada", motivo_linea="", cantidad="40")
        duplicado = dict(raw, estado="Duplicado contenido", lineas_materiales=[])
        pendiente = dict(raw, estado="Pendiente", sha256="c"*64, lineas_materiales=[])
        with tempfile.TemporaryDirectory() as tmp:
            html = informes.generar_informe_html(Path(tmp), [raw, duplicado, pendiente], {}).read_text()
            self.assertEqual(html.count('aria-label="Modificar datos del documento"'), 2)
            self.assertIn('aria-label="Modificar documento original"', html)
            self.assertIn('aria-label="Modificar línea 1"', html)
            self.assertNotIn('class="boton-corregir', html)

    def test_guardar_cantidad_y_exportar_propuesta_no_numerica(self):
        from app.documentos_ia.detalle_postgres import leer_lineas, COLUMNAS
        from decimal import Decimal
        raw = factura()
        raw["lineas_materiales"][0]["cantidad_propuesta"] = "40,00 unidades"
        raw["lineas_materiales"][0]["motivo_linea"] = "Cantidad no corroborada; Unidad no corroborada"
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            db = preparar_cache_pruebas(raiz / "db")
            revisiones.preparar_revisiones(db)
            revisiones.guardar_ronda(db, [raw], {})
            clave = revisiones.clave_linea(raw["lineas_materiales"][0])
            revisiones.registrar_cambios(db, raw, clave, {"cantidad": "40,00"})
            resultado = revisiones.aplicar_revisiones(db, [raw])[0]
            linea = resultado["lineas_materiales"][0]
            self.assertEqual(linea["cantidad"], "40.00")
            self.assertEqual(linea["motivo_linea"], "Unidad no corroborada")
            self.assertEqual(linea["estado_linea"], "Revisar")
            regenerar(db, raiz)
            lineas = leer_lineas(raiz / "detalle_materiales.csv", {raw["sha256"]})
            valores = dict(zip(COLUMNAS, lineas[raw["sha256"]][0]))
            self.assertEqual(valores["cantidad"], Decimal("40.00"))
            self.assertIsNone(valores["cantidad_propuesta"])
            self.assertIn("40,00 unidades", (raiz / "detalle_materiales.csv").read_text())
            db.close()

    def test_identidad_estable_tras_corregir_referencia(self):
        raw = factura()
        with tempfile.TemporaryDirectory() as tmp:
            db = preparar_cache_pruebas(Path(tmp) / "db")
            revisiones.preparar_revisiones(db)
            clave = revisiones.clave_linea(raw["lineas_materiales"][0])
            revisiones.registrar_cambios(db, raw, clave, {"referencia_material": "ABC-NEW"})
            resultado = revisiones.aplicar_revisiones(db, [raw])[0]
            self.assertEqual(resultado["lineas_materiales"][0]["clave_revision"], clave)
            revisiones.registrar_cambios(db, raw, clave, {"cantidad": "7"})
            corregida = revisiones.aplicar_revisiones(db, [raw])[0]["lineas_materiales"][0]
            self.assertEqual(corregida["referencia_material"], "ABC-NEW")
            self.assertEqual(corregida["cantidad"], "7")
            db.close()

    def test_no_acepta_codigo_cliente(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = preparar_cache_pruebas(Path(tmp) / "db")
            revisiones.preparar_revisiones(db)
            with self.assertRaises(ValueError):
                revisiones.registrar_cambios(db, factura(), "", {"pedido_bermudez_impreso":"8120244"})
            db.close()

    def test_cambio_no_elimina_incidencia_de_otro_campo(self):
        raw = factura()
        revisiones.aplicar_linea(raw["lineas_materiales"][0], {"unidad":"U"})
        self.assertEqual(raw["lineas_materiales"][0]["estado_linea"], "Revisar")

    def test_migracion_cache_conserva_origen_y_no_repite(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            sqlite = raiz/"legado.sqlite3"
            antigua = preparar_cache_pruebas(sqlite)
            antigua.execute("INSERT INTO analisis VALUES (?,?,?,?,?)", ("a"*64,"modelo","version","{}","{}"))
            antigua.commit()
            antigua.close()
            antes = sqlite.read_bytes()
            db = preparar_cache_pruebas(raiz/"destino")
            self.assertEqual(base_datos.migrar_cache_anterior(db, sqlite),1)
            self.assertEqual(base_datos.migrar_cache_anterior(db, sqlite),0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM analisis").fetchone()[0],1)
            self.assertEqual(sqlite.read_bytes(), antes)
            db.close()

    def test_produccion_no_crea_sqlite_si_falta_postgres(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp)/"estado_documentos.sqlite3"
            with patch.dict(os.environ, {"DATABASE_URL":""}):
                with self.assertRaisesRegex(ValueError, "PostgreSQL"):
                    base_datos.preparar_cache(ruta)
            self.assertFalse(ruta.exists())

    def test_parametros_postgres(self):
        conexion = MagicMock()
        db = base_datos.ConexionDocumental(conexion, "repositorio")
        db.execute("SELECT resultado FROM analisis WHERE sha256=?", ("prueba",))
        conexion.execute.assert_called_once_with("SELECT resultado FROM analisis WHERE sha256=%s", ("prueba",))
