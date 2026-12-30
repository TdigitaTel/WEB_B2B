from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_versiones_documento import factura
from app.documentos_ia.destinos_sharepoint import plan_proveedor, estado_y_carpeta, PROCESADAS, NO_IDENTIFICADAS
from app.documentos_ia.informes import generar_informe_html, pedido_sin_confirmar
from app.documentos_ia.revisiones import preparar_revisiones, guardar_ronda, registrar_cambios, aplicar_revisiones, huellas_pendientes_sync
from app.documentos_ia.marcas_reproceso import marcar, plan
from cache_pruebas import preparar_cache_pruebas
from app.documentos_ia.memoria_proveedores import guardar_observacion
from app.documentos_ia.corroborar_bu import candidatos


class TestRevisionTipificada(TestCase):
    def test_nifs_propuestos_se_usan_solo_provisionalmente(self):
        fila = factura(clasificacion="pendiente", estado="Pendiente", emisor_nif="", destinatario_nif="",
                       motivo="Identificación por nombre; falta NIF impreso en alguna parte",
                       origen_analisis="OpenAI PDF completo",
                       observacion_visual="emisor_nif: B88117940 | destinatario_nif: B15794092")
        self.assertEqual(estado_y_carpeta(fila)[2], PROCESADAS)
        self.assertEqual(fila["emisor_nif"], "")
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
        self.assertIn('data-estado="Clasificado"', html)
        self.assertIn("B88117940", html)
        self.assertIn("Por corroborar", html)

    def test_procesado_actualiza_valores_y_mantiene_aviso(self):
        fila = factura(clasificacion="pendiente", estado="Pendiente", emisor_nif="", destinatario_nif="",
                       numero_documento="", motivo="Identificación por nombre; falta NIF impreso en alguna parte",
                       observacion_visual="emisor_nif: B88117940 | destinatario_nif: B15794092 | numero_documento: F-33")
        db = preparar_cache_pruebas(Path(':memory:'))
        try:
            preparar_revisiones(db)
            vista = aplicar_revisiones(db, [fila])[0]
            self.assertEqual(vista['numero_documento'], 'F-33')
            self.assertEqual(vista['emisor_nif'], 'B88117940')
            self.assertEqual(vista['estado'], 'Clasificado')
            self.assertIn('numero_documento', vista['campos_provisionales'])
            self.assertEqual(fila['numero_documento'], '')
            with TemporaryDirectory() as carpeta:
                html = generar_informe_html(Path(carpeta), [vista], {}).read_text()
            self.assertIn('data-corroborar="true"', html)
            self.assertIn('data-estado="Clasificado"', html)
            self.assertIn('Por corroborar', html)
        finally:
            db.close()

    def test_documento_antes_pendiente_se_encola_para_traslado(self):
        fila = factura(estado='Clasificado - revisar', estado_sharepoint='02. Pendientes Revision')
        db = preparar_cache_pruebas(Path(':memory:'))
        try:
            preparar_revisiones(db)
            self.assertIn(fila['sha256'], huellas_pendientes_sync(db, [fila], {}))
            fila['estado_sharepoint'] = '01. Procesadas'
            self.assertNotIn(fila['sha256'], huellas_pendientes_sync(db, [fila], {}))
        finally:
            db.close()

    def test_sin_propuesta_o_con_error_no_se_procesa(self):
        fila = factura(clasificacion="pendiente", estado="Pendiente", emisor_nif="", destinatario_nif="",
                       observacion_visual="destinatario_nif: B15794092")
        self.assertNotEqual(estado_y_carpeta(fila)[2], PROCESADAS)
        fila.update(observacion_visual="emisor_nif: B88117940 | destinatario_nif: B15794092",
                    origen_analisis="Error API visual")
        self.assertNotEqual(estado_y_carpeta(fila)[2], PROCESADAS)

    def test_importes_propuestos_deben_cuadrar(self):
        fila = factura(estado="Clasificado - revisar", base_imponible="", iva="", importe_total="",
                       validacion_importes="Importes incompletos",
                       observacion_visual="base_imponible: 100 | iva: 21 | importe_total: 121")
        self.assertEqual(estado_y_carpeta(fila)[2], PROCESADAS)
        self.assertEqual(fila['importe_total'], '')
        fila['observacion_visual'] = "base_imponible: 100 | iva: 21 | importe_total: 130"
        self.assertNotEqual(estado_y_carpeta(fila)[2], PROCESADAS)

    def test_sin_pedido_procesado_se_muestra_en_rojo_y_se_puede_confirmar(self):
        fila = factura(estado_pedidos_bermudez="Sin pedido")
        self.assertEqual(estado_y_carpeta(fila)[2], PROCESADAS)
        self.assertTrue(pedido_sin_confirmar(fila))
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
        self.assertIn("Pedido no localizado · revisar", html)
        self.assertIn("Documentos por revisar, agrupados por motivo", html)
        db = preparar_cache_pruebas(Path(':memory:'))
        try:
            preparar_revisiones(db)
            guardar_ronda(db, [fila], {})
            registrar_cambios(db, fila, "", {"pedido_bermudez_impreso": ""})
            self.assertFalse(pedido_sin_confirmar(aplicar_revisiones(db, [fila])[0]))
        finally:
            db.close()

    def test_recomendacion_pendiente_bloquea_reproceso_incluso_marcado(self):
        fila = factura(estado="Clasificado - revisar", emisor_nif="",
                       motivo="Identificación por nombre; falta NIF impreso en alguna parte",
                       observacion_visual="emisor_nif: B88117940")
        db = preparar_cache_pruebas(Path(':memory:'))
        try:
            preparar_revisiones(db)
            guardar_ronda(db, [fila], {})
            marcar(db, fila['sha256'], 'sí')
            self.assertNotIn(fila['sha256'], plan(db)[1])
        finally:
            db.close()

    def test_memoria_exige_dos_facturas_distintas_confirmadas(self):
        db = preparar_cache_pruebas(Path(':memory:'))
        try:
            preparar_revisiones(db)
            revisados = 'emisor_nif | destinatario_nif'
            primera = factura('a', 'F1', campos_revisados_manualmente=revisados)
            segunda = factura('b', 'F2', campos_revisados_manualmente=revisados)
            actual = factura('c', 'F3', clasificacion='pendiente', estado='Pendiente',
                             emisor_nif='', destinatario_nif='',
                             motivo='Identificación por nombre; falta NIF impreso en alguna parte',
                             observacion_visual='emisor_nif: B88117940 | destinatario_nif: B15794092')
            guardar_observacion(db, primera)
            self.assertIn('emisor_nif', candidatos(aplicar_revisiones(db, [actual])[0]))
            guardar_observacion(db, segunda)
            vista = aplicar_revisiones(db, [actual])[0]
            self.assertEqual(vista['emisor_nif'], 'B88117940')
            self.assertEqual(vista['destinatario_nif'], 'B15794092')
            self.assertNotIn('emisor_nif', candidatos(vista))
            self.assertNotIn('destinatario_nif', candidatos(vista))
            self.assertNotIn('emisor_nif', vista.get('campos_revisados_manualmente', ''))
            # Otra copia de F1 no es una tercera factura independiente.
            repetida = dict(actual, numero_documento='F1')
            self.assertIn('emisor_nif', candidatos(aplicar_revisiones(db, [repetida])[0]))
            distinta = dict(actual, observacion_visual='emisor_nif: B12345678 | destinatario_nif: B15794092')
            self.assertIn('emisor_nif', candidatos(aplicar_revisiones(db, [distinta])[0]))
            self.assertIn('emisor_nif', candidatos(aplicar_revisiones(db, [actual], hasta_id=0)[0]))
        finally:
            db.close()
