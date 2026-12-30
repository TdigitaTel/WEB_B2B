"""Reintentos con IA: solo pendientes, histórico y una petición por PDF."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from test_extraccion_unificada import documento_ficticio
from app.documentos_ia import cabeceras, configuracion, extraccion_ia, materiales, pipeline
from app.documentos_ia.almacenamiento import sha256
from app.documentos_ia.reintentos import seleccionar_reintentos
from app.documentos_ia.revisiones import preparar_revisiones, cargar_ronda, guardar_ronda


class TestReintentos(TestCase):
    def test_otro_manual_no_se_analiza_ni_sin_cache(self):
        from app.documentos_ia.revisiones import registrar_cambios, aplicar_revisiones
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta).resolve()
            entrada, salida = raiz/"entrada", raiz/"salida"
            entrada.mkdir()
            salida.mkdir()
            archivo = entrada/"TARIFA.pdf"
            archivo.write_bytes(b"fixture tarifa")
            raw = factura(sha256=sha256(archivo), archivo_original=archivo.name,
                          clasificacion="pendiente", tipo_documento="desconocido",
                          estado="Pendiente", motivo="Tipo documental sin evidencia suficiente")
            db = preparar_cache_pruebas(salida/"estado_documentos.sqlite3")
            preparar_revisiones(db)
            guardar_ronda(db, [raw], {})
            registrar_cambios(db, raw, "", {"clasificacion_manual":"otro"})
            db.close()
            with patch.object(pipeline, "preparar_cache", preparar_cache_pruebas), \
                 patch.object(cabeceras, "leer_pdf") as ocr, \
                 patch.object(cabeceras, "analizar_documento_completo") as ia, \
                 patch.object(materiales, "analizar_materiales_ia") as segunda:
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 100,
                                             pdf_visual=True, detalle_materiales=True, reprocesar_pendientes=True)
                self.assertEqual(resumen["llamadas_api_intentadas"], 0)
                ia.assert_not_called()
                segunda.assert_not_called()
                ocr.assert_not_called()
            db = preparar_cache_pruebas(salida/"estado_documentos.sqlite3")
            filas, _ = cargar_ronda(db)
            self.assertEqual(filas[0]["clasificacion"], "pendiente")
            self.assertEqual(aplicar_revisiones(db, filas)[0]["clasificacion"], "otro")
            db.close()

    def test_seleccion(self):
        filas = [factura("a"), factura("b", estado="Pendiente"), factura("c", estado="Clasificado - revisar"),
                 factura("d", estado="Duplicado equivalente"),
                 factura("e", estado="Clasificado - revisar", estado_versiones="Versiones con diferencias"),
                 factura("f", estado_versiones="Equivalencia por comprobar"),
                 factura("g", estado_detalle="Detalle no analizado")]
        self.assertEqual(seleccionar_reintentos(filas), {"b"*64, "c"*64, "g"*64})

    def test_reintenta_cache_actual_solo_pendiente_una_vez(self):
        texto, datos = documento_ficticio()
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta).resolve()
            entrada, salida = raiz/"entrada", raiz/"salida"
            entrada.mkdir()
            a, b = entrada/"a.pdf", entrada/"b.pdf"
            a.write_bytes(b"fixture-a")
            b.write_bytes(b"fixture-b")
            with patch.object(pipeline, "preparar_cache", preparar_cache_pruebas), \
                 patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), \
                 patch.object(materiales, "leer_pdf", return_value=(texto, "Texto PDF")), \
                 patch.object(cabeceras, "analizar_documento_completo",
                              return_value=(datos["cabecera"], datos["detalle"], extraccion_ia.uso_api({}))) as ia, \
                 patch.object(materiales, "analizar_materiales_ia") as segunda:
                pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 100,
                                   pdf_visual=True, detalle_materiales=True)
                self.assertEqual(ia.call_count, 2)
                db = preparar_cache_pruebas(salida/"estado_documentos.sqlite3")
                preparar_revisiones(db)
                filas, resumen = cargar_ronda(db)
                # Reproduce una incidencia de extracción guardada en la última ronda.
                for f in filas:
                    f.update(estado="Clasificado", estado_detalle="Detalle corroborado")
                    if f["sha256"] == sha256(b):
                        f.update(estado="Pendiente", motivo="No se ha identificado")
                guardar_ronda(db, filas, resumen)
                db.close()
                ia.reset_mock()
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 100,
                                             pdf_visual=True, detalle_materiales=True, reprocesar_pendientes=True)
                # La extracción previa incluye propuestas por corroborar;
                # debe esperar revisión humana sin volver a consumir IA.
                ia.assert_not_called()
                segunda.assert_not_called()
                self.assertEqual(resumen["llamadas_api_intentadas"], 0)
                db = preparar_cache_pruebas(salida/"estado_documentos.sqlite3")
                historicos = db.execute("SELECT COUNT(*) FROM analisis WHERE sha256=? AND version LIKE ?", (sha256(b), "%-historico-%")).fetchone()[0]
                self.assertEqual(historicos, 0)
                db.close()
