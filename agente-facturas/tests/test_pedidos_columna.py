"""Prueba las referencias de pedido y la corrección de las cachés antiguas.

Los documentos son sintéticos: reproducen una disposición de columnas
que permite distinguir un campo vacío de otro valor impreso a su lado.
"""

import json
from pathlib import Path
import tempfile
import unittest
from cache_pruebas import preparar_cache_pruebas
from unittest.mock import patch

from app.documentos_ia import almacenamiento, configuracion, materiales, pedidos


def texto_tabla(pedido=""):
    """Tabla sintética con código de cliente a la derecha del pedido."""
    encabezado = f"{'% Cargo adicional':<32}{'Referencia pedido':<30}Cod. Cliente"
    valores = f"{'0,00':<32}{pedido:<30}8120244"
    return "--- PÁGINA 1 ---\n" + encabezado + "\n" + valores


class TestPedidosColumna(unittest.TestCase):
    def fila(self):
        return dict(clasificacion="factura_proveedor", destinatario_nif=configuracion.NIF_PROPIO,
                    codigo_cliente="8120244", referencia_pedido="8120244")

    def test_pedido_vacio_no_toma_codigo_cliente(self):
        self.assertEqual(pedidos.extraer_pedidos_locales(texto_tabla()), [])
        propuestas = [{"referencia":"8120244", "etiqueta":"Referencia pedido", "pagina":"1"}]
        datos = pedidos.validar_pedidos_cliente(propuestas, texto_tabla())
        self.assertFalse(datos[0]["corroborado"])
        fila = self.fila()
        pedidos.pedidos_para_exit(fila, datos)
        self.assertEqual(fila["estado_pedidos_bermudez"], "Sin pedido")
        self.assertEqual(fila["pedido_bermudez_impreso"], "")
        self.assertEqual(fila["referencia_pedido"], "")

    def test_columna_pedido_llena(self):
        resultado = pedidos.extraer_pedidos_locales(texto_tabla("AL/6002439"))
        self.assertEqual(resultado[0]["referencia"], "AL/6002439")
        fila = self.fila()
        pedidos.pedidos_para_exit(fila, resultado)
        self.assertEqual(fila["pedido_bermudez_impreso"], "AL/6002439")
        self.assertEqual(fila["pedidos_bermudez_candidatos"], "6002439")

    def test_tabla_compactada_con_pedido_y_cliente(self):
        for ref in ("AL/6002439", "FE/6001274", "6002411 - 6002416"):
            texto = ("--- PÁGINA 1 ---\n% Desc. comercial % Desc. adicional % Cargo adicional "
                     "Referencia pedido Cod. Cliente\n0,00 0,00 0,00 " + ref + " 8120244")
            resultado = pedidos.validar_pedidos_cliente([], texto, ref, "")
            fila = self.fila()
            pedidos.pedidos_para_exit(fila, resultado)
            self.assertEqual(fila["pedido_bermudez_impreso"], ref)

    def test_tabla_compactada_sin_pedido_ignora_codigo_aunque_cabecera_lo_proponga(self):
        texto = ("--- PÁGINA 1 ---\n% Desc. comercial % Desc. adicional % Cargo adicional "
                 "Referencia pedido Cod. Cliente\n0,00 0,00 0,00 8120244")
        fila = self.fila()
        fila["codigo_cliente"] = ""
        resultado = pedidos.validar_pedidos_cliente([], texto, "8120244", "")
        pedidos.pedidos_para_exit(fila, resultado)
        self.assertEqual(fila["estado_pedidos_bermudez"], "Sin pedido")
        self.assertEqual(fila["pedido_bermudez_impreso"], "")

    def test_no_se_usa_referencia_generica(self):
        fila = self.fila()
        fila["referencia_pedido"] = "AL/6002439"
        pedidos.pedidos_para_exit(fila, [])
        self.assertEqual(fila["estado_pedidos_bermudez"], "Sin pedido")

    def test_codigo_cliente_excluido_aunque_antes_corrobado(self):
        fila = self.fila()
        pedidos.pedidos_para_exit(fila, [{"referencia":"8120244", "corroborado":True}])
        self.assertEqual(fila["pedido_bermudez_impreso"], "")

    def test_cache_anterior_revalidada_sin_openai(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            pdf = raiz / "prueba.pdf"
            pdf.write_bytes(b"fixture")
            huella = almacenamiento.sha256(pdf)
            db = preparar_cache_pruebas(raiz / "estado.sqlite3")
            anterior = {
                "estado_detalle":"Detalle corroborado", "motivo_detalle":"",
                "lineas":[{"referencia_material":"ABC","estado_linea":"Corroborada",
                           "pedido_cliente_linea":"8120244"}],
                "pedidos_cliente":[{"referencia":"8120244", "etiqueta":"Referencia pedido",
                                    "pagina":"1","corroborado":True}],
            }
            modelo = configuracion.MODELO_PREDETERMINADO
            db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                       (huella, modelo, configuracion.VERSION_DETALLE, json.dumps(anterior), "{}"))
            db.commit()
            fila = {**self.fila(), "sha256":huella,"archivo_original":"prueba.pdf","estado":"Clasificado"}
            with patch.object(materiales, "leer_pdf", return_value=(texto_tabla(), "Texto PDF")) as lectura, \
                    patch.object(materiales, "analizar_materiales_ia") as ia:
                resumen = materiales.procesar_materiales([fila], raiz, db, modelo, "", 0, False, True, False, False)
                ia.assert_not_called()
                lectura.assert_called_once()
            self.assertEqual(resumen["llamadas"], 0)
            self.assertEqual(fila["estado_pedidos_bermudez"], "Sin pedido")
            self.assertEqual(fila["lineas_materiales"][0]["pedido_cliente_linea"], "")
            registro = json.loads(db.execute("SELECT resultado FROM analisis").fetchone()[0])
            self.assertEqual(registro["version_validacion_pedidos"], pedidos.VERSION_VALIDACION_PEDIDOS)
            db.close()


if __name__ == "__main__":
    unittest.main()
