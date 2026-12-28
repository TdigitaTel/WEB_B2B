"""Pruebas de memoria, aislamiento por NIF, correcciones y prompt adaptativo."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cache_pruebas import preparar_cache_pruebas
from test_extraccion_unificada import documento_ficticio
from app.documentos_ia import cabeceras, configuracion, extraccion_ia, materiales, pipeline
from app.documentos_ia.memoria_proveedores import (
    preparar_memoria, guardar_observacion, perfil_proveedor, contexto_para_pdf, formato,
    aprender_ronda, registrar_uso,
)
from app.documentos_ia.memoria_informe import generar_memoria

NIF = "A03037579"
TEXTO = """FACTURA FAC-998877
ALIAS DE PRUEBA, S.L. NIF: A03037579
NIF del cliente: B15794092
Fecha de factura: 18/12/2026
Artículo Descripción Cantidad Ud. Precio Importe
355169 TUBO DE PRUEBA 2,50 U 10,00 25,00
ORD. Nº: AL / 6.002.365 - 1000353697
Base imponible 25,00
Cuota IVA 5,25
Total factura 30,25
"""


def fila(h="a", **kwargs):
    f = dict(sha256=h*64, tipo_documento="factura", clasificacion="factura_proveedor",
             estado="Clasificado", emisor_nif=NIF, destinatario_nif=configuracion.NIF_PROPIO,
             emisor_nombre="ALIAS DE PRUEBA, S.L.", numero_documento="FAC-998877",
             fecha_documento="2026-12-18", base_imponible="25.00", iva="5.25", importe_total="30.25",
             pedido_bermudez_impreso="AL / 6.002.365",
             estado_pedidos_bermudez="Pedido comprobado",
             lineas_materiales=[dict(referencia_material="355169", cantidad="2.50", estado_linea="Corroborada")])
    f.update(kwargs)
    return f


class TestMemoria(TestCase):
    def setUp(self):
        self.temporal = TemporaryDirectory()
        self.db = preparar_cache_pruebas(Path(self.temporal.name)/"test.db")
        preparar_memoria(self.db)

    def tearDown(self):
        self.db.close()
        self.temporal.cleanup()

    def test_pistas_sin_valores_historicos(self):
        self.assertTrue(guardar_observacion(self.db, fila(), TEXTO))
        perfil = perfil_proveedor(self.db, NIF)
        pistas = {(p["campo"], p["pista"]) for p in perfil["pistas"]}
        self.assertIn(("formato_numero", "FAC-999999"), pistas)
        self.assertIn(("etiqueta_pedido_BU", "ORD. Nº"), pistas)
        self.assertIn(("formato_pedido_BU", "AL / 9.999.999"), pistas)
        self.assertTrue(any(c=="orden_columnas_materiales" for c,_ in pistas))
        serial = json.dumps(perfil, ensure_ascii=False)
        for anterior in ("998877", "6002365", "6.002.365", "1000353697", "30.25", "355169", "TUBO DE PRUEBA"):
            self.assertNotIn(anterior, serial)
        self.assertEqual(formato("AL/6.002.365"), "AL/9.999.999")

    def test_no_contamina_otro_proveedor_ni_documento_ambiguo(self):
        guardar_observacion(self.db, fila(), TEXTO)
        contexto = contexto_para_pdf(self.db, "ES-A03037579 NIF B15794092", "c"*64)
        self.assertIsNotNone(contexto)  # admite prefijo ES y guion
        self.assertIsNotNone(contexto_para_pdf(self.db, "ESA03037579 B15794092", "c"*64))
        self.assertIsNone(contexto_para_pdf(self.db, "B05524095 B15794092", "c"*64))
        self.assertIsNone(contexto_para_pdf(self.db, "A03037579 B05524095 B15794092", "c"*64))
        self.assertIsNone(contexto_para_pdf(self.db, "A03037579", "c"*64))
        self.assertIsNone(contexto_para_pdf(self.db, TEXTO, "a"*64))  # mismo PDF excluido

    def test_identidad_independiente_y_actualizacion_manual(self):
        guardar_observacion(self.db, fila("a"), TEXTO)
        guardar_observacion(self.db, fila("b"), TEXTO)
        self.assertEqual(perfil_proveedor(self.db, NIF)["documentos_independientes"], 1)
        guardar_observacion(self.db, fila("c", numero_documento="FAC-998878"), TEXTO)
        self.assertEqual(perfil_proveedor(self.db, NIF)["documentos_independientes"], 2)
        corregida = fila("a", emisor_nombre="RAZON FISCAL DE PRUEBA S.L.",
                         emisor_nombre_extraido="ALIAS DE PRUEBA, S.L.",
                         campos_revisados_manualmente="emisor_nombre | pedido_bermudez_impreso")
        self.assertTrue(guardar_observacion(self.db, corregida))
        self.assertFalse(guardar_observacion(self.db, corregida))
        p = perfil_proveedor(self.db, NIF)
        self.assertIn("RAZON FISCAL DE PRUEBA S.L.", json.dumps(p, ensure_ascii=False))
        self.assertIn("campo_revisado", json.dumps(p, ensure_ascii=False))
        self.assertIn("ORD. Nº", json.dumps(p, ensure_ascii=False))

    def test_conflicto_retira_pista_y_no_aprende_propios(self):
        guardar_observacion(self.db, fila(), TEXTO)
        guardar_observacion(self.db, fila(estado_versiones="Versiones con diferencias"))
        self.assertIsNone(perfil_proveedor(self.db, NIF))
        guardar_observacion(self.db, fila("b", clasificacion="factura_propia"), TEXTO)
        self.assertIsNone(perfil_proveedor(self.db, NIF))

    def test_vista_y_contexto_seguro(self):
        guardar_observacion(self.db, fila(), TEXTO)
        contexto = contexto_para_pdf(self.db, TEXTO, "b"*64)
        registrar_uso(self.db, "b"*64, "modelo", "completo", contexto)
        html = generar_memoria(self.db)
        self.assertIn("ORD. Nº", html)
        self.assertIn("Últimas llamadas con memoria", html)
        mensajes = extraccion_ia.entradas_con_memoria("Instrucciones base", "PDF actual", contexto)
        self.assertEqual([m["role"] for m in mensajes], ["developer", "user", "user"])
        self.assertIn("No copies nombres históricos", mensajes[0]["content"])
        self.assertIn("ORD. Nº", mensajes[1]["content"])
        self.assertEqual(mensajes[2]["content"], "PDF actual")

    def test_ronda_sin_pdf_no_relee(self):
        cambios = aprender_ronda(self.db, [fila()])
        self.assertEqual(cambios, 1)
        self.assertEqual(aprender_ronda(self.db, [fila()]), 0)


class TestAdaptacionEnMismaRonda(TestCase):
    def test_segundo_pdf_usa_memoria_una_llamada_por_documento_y_cache(self):
        texto1, datos1 = documento_ficticio()
        texto2 = texto1.replace("FAC-123456", "FAC-123457")
        datos2 = json.loads(json.dumps(datos1).replace("FAC-123456", "FAC-123457"))
        def respuesta(datos):
            return io.BytesIO(json.dumps({"status":"completed","output":[{"type":"message","content":[
                {"type":"output_text","text":json.dumps(datos)}]}],"usage":{"input_tokens":100,"output_tokens":20,"total_tokens":120}}).encode())
        def leer(pdf, **kwargs):
            return (texto1 if pdf.name=="a.pdf" else texto2, "Texto PDF")
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            entrada, salida = raiz/"entrada", raiz/"salida"
            entrada.mkdir()
            (entrada/"a.pdf").write_bytes(b"fixture A")
            (entrada/"b.pdf").write_bytes(b"fixture B")
            with patch.object(pipeline, "preparar_cache", preparar_cache_pruebas), \
                 patch.object(cabeceras, "leer_pdf", side_effect=leer), \
                 patch("app.documentos_ia.lectura_pdf.leer_pdf", side_effect=leer), \
                 patch.object(materiales, "analizar_materiales_ia") as segunda, \
                 patch.object(extraccion_ia.urllib.request, "urlopen", side_effect=[respuesta(datos1),respuesta(datos2)]) as http:
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO,
                                             "ficticia", 2, pdf_visual=True, detalle_materiales=True)
                self.assertEqual(http.call_count, 2)
                primero, otro = [json.loads(c.args[0].data) for c in http.call_args_list]
                self.assertEqual(len(primero["input"]), 2)
                self.assertEqual(len(otro["input"]), 3)
                self.assertIn("MEMORIA HISTÓRICA", otro["input"][1]["content"])
                self.assertNotIn("FAC-123456", otro["input"][1]["content"])
                self.assertEqual(resumen["llamadas_con_memoria"], 1)
                segunda.assert_not_called()
                cache = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO,
                                           "", 2, solo_local=True, pdf_visual=True, detalle_materiales=True)
                self.assertEqual(http.call_count, 2)
                self.assertEqual(cache["llamadas_api_intentadas"], 0)
