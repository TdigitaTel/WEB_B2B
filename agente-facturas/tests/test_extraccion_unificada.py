"""Verifica una petición HTTP por PDF único y reutilización de ambas secciones."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cache_pruebas import preparar_cache_pruebas
from test_clasificar_documentos_ia import caso_visual
from app.documentos_ia import cabeceras, configuracion, extraccion_ia, materiales, pipeline


def documento_ficticio():
    """Construye una respuesta conjunta sin datos empresariales reales."""
    texto, cabecera = caso_visual()
    texto += "\n00075 TUBO DE PRUEBA 2,50 M\nNo de pedido del cliente : 6002370\n"
    detalle = {
        "tabla_completa": True, "motivo": None,
        "pedidos_cliente": [{"referencia": "6002370", "etiqueta": "No de pedido del cliente", "pagina": "1"}],
        "lineas": [dict(referencia_material="00075", descripcion_material="TUBO DE PRUEBA",
                        cantidad="2.50", cantidad_original="2,50", unidad="M",
                        pagina="1", referencia_albaran=None, pedido_cliente_linea=None)],
    }
    return texto, {"cabecera": cabecera, "detalle": detalle}


class TestExtraccionUnificada(TestCase):
    def test_pdf_unico_dos_buzones_y_cache_siguiente_ronda(self):
        texto, datos = documento_ficticio()
        respuesta = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(datos)}]}],
            "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir()
            (entrada / "a.pdf").write_bytes(b"fixture")
            (entrada / "b.pdf").write_bytes(b"fixture")
            with patch.object(pipeline, "preparar_cache", preparar_cache_pruebas), \
                 patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), \
                 patch.object(materiales, "analizar_materiales_ia") as segunda, \
                 patch.object(extraccion_ia.urllib.request, "urlopen",
                              return_value=io.BytesIO(json.dumps(respuesta).encode())) as http:
                primera = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO,
                                             "ficticia", 1, pdf_visual=True, detalle_materiales=True)
                payload = json.loads(http.call_args.args[0].data)
                self.assertEqual(len([c for c in payload["input"][1]["content"] if c["type"] == "input_file"]), 1)
                self.assertEqual(payload["text"]["format"]["schema"]["required"], ["cabecera", "detalle"])
                self.assertFalse(payload["store"])
                siguiente = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO,
                                               "ficticia", 1, pdf_visual=True, detalle_materiales=True)
                http.assert_called_once()
                segunda.assert_not_called()
            self.assertEqual(primera["llamadas_api_intentadas"], 1)
            self.assertEqual(primera["llamadas_api_conjuntas"], 1)
            self.assertEqual(primera["documentos_consultados_api"], 1)
            self.assertEqual(primera["detalles_desde_respuesta_conjunta"], 1)
            self.assertEqual(primera["lineas_materiales"], 1)
            self.assertEqual(primera["tokens_total"], 120)
            self.assertEqual(siguiente["llamadas_api_intentadas"], 0)
            self.assertEqual(siguiente["lineas_materiales"], 1)

    def test_intento_incompleto_no_provoca_segunda_peticion(self):
        texto, datos = documento_ficticio()
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir()
            (entrada / "a.pdf").write_bytes(b"fixture")
            with patch.object(pipeline, "preparar_cache", preparar_cache_pruebas), \
                 patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), \
                 patch.object(cabeceras, "analizar_documento_completo",
                              side_effect=extraccion_ia.ErrorAPI("Respuesta incompleta")) as primera, \
                 patch.object(materiales, "analizar_materiales_ia") as segunda:
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO,
                                             "ficticia", 100, pdf_visual=True, detalle_materiales=True)
            primera.assert_called_once()
            segunda.assert_not_called()
            self.assertEqual(resumen["llamadas_api_intentadas"], 1)
            self.assertEqual(resumen["errores_api"], 1)
