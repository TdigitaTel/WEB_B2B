"""Prueba las versiones de facturas, sus enlaces y el estado de SharePoint."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock
from app.documentos_ia.almacenamiento import archivar, sha256
from app.documentos_ia.destinos_sharepoint import DUPLICADAS, REVISION
from app.documentos_ia.estado_informe import estado_documento_informe
from app.documentos_ia.informes import generar_informe_html, estado_visible
from app.documentos_ia.procedencia import BUZONES, documentos_unicos
from app.documentos_ia.repositorio_sharepoint import resolver_remoto
from app.documentos_ia.versiones_documento import (
    relacionar_versiones, quitar_colision_archivo, EQUIVALENTES, DIFERENTES,
    INCOMPLETOS, DUPLICADO, COLISION_ANTERIOR,
)

BASE = "https://bermudezulloa.sharepoint.com/sites/Administracion/Documentos%20compartidos/03.%20Facturas%20Proveedores/"


def factura(h="a", numero="FK26/050022", **cambios):
    """Datos ficticios de prueba; no son los PDF reales del proveedor."""
    fila = dict(sha256=h*64, archivo_original=f"{h}.pdf", sharepoint_url=BASE+"02.%20Pendientes%20Revision/"+h+".pdf",
                emisor_nif="B88117940", emisor_nombre="Proveedor de prueba",
                destinatario_nif="B15794092", destinatario_nombre="SUMINISTROS BERMUDEZ ULLOA, S.L.",
                numero_documento=numero, fecha_documento="2026-12-18",
                tipo_documento="factura", clasificacion="factura_proveedor",
                estado="Clasificado", base_imponible="310.00", iva="65.10",
                importe_total="375.10", moneda="EUR", validacion_importes="Cuadra",
                estado_detalle="Detalle corroborado", tabla_completa_detalle=True,
                estado_pedidos_bermudez="Sin pedido",
                lineas_materiales=[dict(referencia_material="REF1", descripcion_material="Material 1",
                                        cantidad="2.00", unidad="U", estado_linea="Corroborada", pagina="1")],
                buzon_origen=BUZONES[0], buzones_documento=BUZONES[0], repositorio_consolidado=True)
    fila.update(cambios)
    return fila


class TestVersiones(TestCase):
    def test_dashboard_siete_documentos_ocho_pdf_pendientes(self):
        # Seis facturas con un PDF cada una, una factura con dos versiones
        # distintas aún por revisar y una factura con dos PDF equivalentes.
        a = factura("a", "F-7")
        b = factura("b", "F-7", base_imponible="320.00", iva="67.20", importe_total="387.20")
        singles = [factura(h, f"F-{i}", estado="Clasificado - revisar",
                           motivo="Fecha por verificar", tabla_completa_detalle=False) for i, h in enumerate("cdef01", 1)]
        procesada = factura("2", "F-8")
        duplicada = factura("3", "F-8")
        filas = relacionar_versiones([a, b, *singles, procesada, duplicada])
        conteo = {"Clasificado": 1, "Incidencia": 8, "Duplicado": 1, "No identificada": 0}
        resumen = {"sincronizacion_sharepoint": {"fisicos": conteo, "deseados": conteo, "coincide": True}}
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), filas, resumen).read_text()
        self.assertIn('<span>Pendientes Revision</span>\n<strong>8</strong>', html)
        self.assertIn('<small class="documentos-unicos">7 documentos únicos</small><small>SharePoint: 8 PDF</small>', html)
        self.assertIn("7 documentos requieren atención (8 PDF en Pendientes Revision).", html)
        self.assertIn("Desplegar documentos que requieren atención (7 documentos · 8 PDF)", html)
        self.assertEqual(html.count('<li class="incidencia-item">'), 7)
        self.assertIn("2 PDF en Pendientes Revision", html)
        self.assertEqual(html.count('data-numero="F-7"'), 1)
        self.assertEqual(html.count('data-numero="F-8"'), 1)

    def test_dashboard_no_identificadas_separadas_de_pendientes(self):
        pendiente = factura("a", "F-1", estado="Clasificado - revisar", motivo="Fecha por verificar", tabla_completa_detalle=False)
        no_identificada = factura("b", "F-2", estado="Pendiente", emisor_nif="")
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [pendiente, no_identificada], {}).read_text()
        self.assertIn('<span>Pendientes Revision</span>\n<strong>1</strong><small class="documentos-unicos">1 documento único</small>', html)
        self.assertIn('<span>No identificadas</span>\n<strong>1</strong><small class="documentos-unicos">1 documento único</small>', html)
        self.assertIn("2 documentos requieren atención (1 PDF en Pendientes Revision · 1 PDF en No identificadas).", html)
        self.assertIn('data-estado-atencion="No identificada"', html)

    def test_numero_distinto_jamas_se_fusiona(self):
        filas = relacionar_versiones([factura(), factura("b", "FK26/050023")])
        self.assertEqual(len(documentos_unicos(filas)), 2)
        self.assertNotIn("estado_versiones", filas[0])

    def test_equivalentes_dos_enlaces_un_documento_y_dos_buzones(self):
        a, b = factura(), factura("b", buzon_origen=BUZONES[1], buzones_documento=BUZONES[1])
        b["lineas_materiales"][0].update(cantidad="2", pagina="2")
        filas = relacionar_versiones([b, a])
        self.assertEqual(len(documentos_unicos(filas)), 1)
        self.assertEqual(a["estado_versiones"], EQUIVALENTES)
        self.assertEqual(b["estado"], DUPLICADO)
        self.assertEqual(b["sha256_documento_principal"], a["sha256"])
        self.assertIn(BUZONES[1], a["buzones_documento"])
        self.assertEqual(len(a["versiones_pdf"]), 2)
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), filas, {}).read_text()
            self.assertIn("Ver PDF 1", html)
            self.assertIn("Ver PDF 2", html)
            self.assertIn(a["sharepoint_url"], html)
            self.assertIn(b["sharepoint_url"], html)
            self.assertEqual(html.count('data-numero="FK26/050022"'), 1)

    def test_kassandra_descripcion_sin_corroborar_y_moneda_vacia(self):
        """Dos PDF con los datos del ejemplo: un documento, sin falsa incidencia."""
        from cache_pruebas import preparar_cache_pruebas
        from app.documentos_ia.revisiones import preparar_revisiones, aplicar_revisiones
        comunes = dict(base_imponible="262.43", iva="55.11", importe_total="317.54",
                       moneda="", estado_detalle="Revisar detalle",
                       pedido_bermudez_impreso="SD/6.000.878", fecha_vencimiento="2027-01-17",
                       importe_vencimiento="317.54")
        a = factura("a", "FK26/050023", **comunes)
        b = factura("b", "FK26/050023", buzon_origen=BUZONES[1], **comunes)
        for f, descripcion in ((a, "MAMPARA DE DUCHA 2 FIJOS"), (b, "MAMPARA DUCHA - 2 FIJOS")):
            f["lineas_materiales"][0].update(referencia_material="TR1311616S086086",
                            descripcion_material=descripcion, cantidad="1.00", unidad="",
                            estado_linea="Revisar", motivo_linea="Descripción no corroborada")
        with TemporaryDirectory() as carpeta:
            db = preparar_cache_pruebas(Path(carpeta)/"estado.sqlite3")
            preparar_revisiones(db)
            filas = aplicar_revisiones(db, [a,b])
            db.close()
            self.assertEqual(len(documentos_unicos(filas)), 1)
            principal = documentos_unicos(filas)[0]
            self.assertEqual(principal["estado_versiones"], EQUIVALENTES)
            self.assertEqual(estado_documento_informe(principal)[0], "Clasificado")
            self.assertEqual(principal["moneda"], "")
            self.assertEqual(principal["lineas_materiales"][0]["estado_linea"], "Corroborada")
            self.assertIn("descripción no verificada", principal["lineas_materiales"][0]["aviso_linea"])
            self.assertEqual(a["lineas_materiales"][0]["estado_linea"], "Revisar")
            self.assertEqual(filas[1]["estado"], DUPLICADO)
            html = generar_informe_html(Path(carpeta), filas, {}).read_text()
            self.assertIn("Archivos PDF originales", html)
            self.assertIn("Procesadas: 1 PDF", html)
            self.assertIn("Duplicadas: 1 PDF", html)
            self.assertIn('data-estados-pdf=', html)
            self.assertEqual(html.count("Detalle de factura FK26/050023"), 1)
            self.assertIn(a["sharepoint_url"], html)
            self.assertIn(b["sharepoint_url"], html)

    def test_diferencia_explicita_moneda_sigue_revisable(self):
        a,b = factura(), factura("b", moneda="USD")
        relacionar_versiones([a,b])
        self.assertEqual(a["estado_versiones"], DIFERENTES)
        self.assertIn("Moneda", a["motivo_versiones"])

    def test_no_relajar_cantidad_no_corroborada_o_tabla_incompleta(self):
        from app.documentos_ia.politica_materiales import validar_descripciones
        a = factura(estado_detalle="Revisar detalle", tabla_completa_detalle=False)
        a["lineas_materiales"][0].update(estado_linea="Revisar", motivo_linea="Descripción no corroborada")
        validar_descripciones(a)
        self.assertEqual(a["estado_detalle"], "Revisar detalle")
        b = factura(estado_detalle="Revisar detalle")
        b["lineas_materiales"][0].update(estado_linea="Revisar", motivo_linea="Descripción no corroborada; Cantidad no corroborada")
        validar_descripciones(b)
        self.assertEqual(b["lineas_materiales"][0]["estado_linea"], "Revisar")
        self.assertEqual(b["estado_detalle"], "Revisar detalle")

    def test_diferencias_no_se_ocultan(self):
        a, b = factura(), factura("b", importe_total="999.00")
        relacionar_versiones([a, b])
        self.assertEqual(a["estado_versiones"], DIFERENTES)
        self.assertIn("Total", a["motivo_versiones"])
        self.assertEqual(estado_documento_informe(a)[0], "Revisar")
        self.assertEqual(len(documentos_unicos([a,b])), 1)
        self.assertEqual(len(a["versiones_pdf"]), 2)
        self.assertNotEqual(b["estado"], DUPLICADO)
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [a,b], {}).read_text()
            self.assertEqual(html.count('data-numero="FK26/050022"'), 1)
            self.assertIn("Comparar versiones PDF", html)
            self.assertIn("999,00", html)
            self.assertIn(b["sharepoint_url"], html)
            self.assertIn('data-versiones="' + a["sha256"] + " " + b["sha256"], html)
            self.assertIn("editar-linea-1-pdf-2-1", html)

    def test_lineas_diferentes_y_repetidas_no_se_fusionan(self):
        for modificar in (lambda f: f["lineas_materiales"][0].update(cantidad="3"),
                          lambda f: f["lineas_materiales"].append(deepcopy(f["lineas_materiales"][0]))):
            a,b = factura(),factura("b")
            modificar(b)
            relacionar_versiones([a,b])
            self.assertEqual(a["estado_versiones"], DIFERENTES)

    def test_no_asume_equivalencia_de_cantidades_propuestas(self):
        a,b = factura(),factura("b")
        b["lineas_materiales"][0].update(cantidad="", cantidad_propuesta="2", estado_linea="Revisar")
        relacionar_versiones([a,b])
        self.assertEqual(a["estado_versiones"], INCOMPLETOS)
        self.assertEqual(len(documentos_unicos([a,b])), 1)
        self.assertIn("Línea 1 (REF1, pág. 1)", a["motivo_versiones"])
        self.assertNotEqual(b["estado"], DUPLICADO)

    def test_davaterm_misma_identidad_tabla_sin_confirmar(self):
        """Reproduce la diferencia de validación visible en las capturas."""
        from app.documentos_ia.exportar_excel import exportar_excel
        from zipfile import ZipFile
        from xml.etree import ElementTree as ET
        comunes = dict(emisor_nif="B05524095", emisor_nombre="Davaterm, S.L.",
                       base_imponible="400.00", iva="0.00", importe_total="400.00")
        a = factura("a", "23A 0.2026/269049", archivo_original="LOTERIA.pdf",
                    buzon_origen=BUZONES[1], buzones_documento=BUZONES[1], **comunes)
        b = factura("b", "23A 0.2026/269049", archivo_original="DAV_0_23_A_269049_2026.pdf",
                    tabla_completa_detalle=False, estado_detalle="Revisar detalle", **comunes)
        for f in (a,b):
            f["lineas_materiales"][0].update(referencia_material="LOTERIA",
                descripcion_material="LOTERIA", cantidad="40", referencia_albaran="22 0.2026/2610330")
        relacionar_versiones([a,b])
        self.assertEqual(documentos_unicos([a,b]), [a])
        self.assertEqual(a["estado_versiones"], EQUIVALENTES)
        self.assertEqual(a["buzones_documento"], " | ".join(sorted(BUZONES)))
        self.assertEqual(len(a["versiones_pdf"]), 2)
        self.assertEqual(b["estado"], DUPLICADO)
        with TemporaryDirectory() as carpeta:
            salida = Path(carpeta)
            html = generar_informe_html(salida, [a,b], {}).read_text()
            self.assertEqual(html.count('data-numero="23A 0.2026/269049"'), 1)
            self.assertIn("LOTERIA.pdf", html)
            self.assertIn(b["archivo_original"], html)
            self.assertEqual(html.count("Detalle de factura 23A 0.2026/269049"), 1)
            self.assertEqual(estado_documento_informe(a)[0], "Clasificado")
            ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            with ZipFile(exportar_excel(salida, [a,b])) as z:
                filas = lambda n: ET.fromstring(z.read(f"xl/worksheets/sheet{n}.xml")).findall(".//x:row", ns)
                self.assertEqual(len(filas(1)), 2)  # cabecera + una factura
                self.assertEqual(len(filas(2)), 2)  # cabecera + un material
                self.assertEqual(len(filas(3)), 3)  # cabecera + dos PDF
                self.assertEqual(len(filas(4)), 3)  # cabecera + dos líneas físicas

    def test_doble_tabla_incompleta_no_equivale_y_no_manual_prevalece(self):
        for cambios in (
            {"origen_integridad_detalle": "Integridad pendiente según revisión manual"},
            {"motivo_detalle": "Falta la segunda página"},
        ):
            a, b = factura(), factura("b", tabla_completa_detalle=False, estado_detalle="Revisar detalle", **cambios)
            relacionar_versiones([a, b])
            self.assertEqual(a["estado_versiones"], INCOMPLETOS)
            self.assertNotEqual(b["estado"], DUPLICADO)
        a,b = factura(tabla_completa_detalle=False), factura("b", tabla_completa_detalle=False)
        relacionar_versiones([a,b])
        self.assertEqual(a["estado_versiones"], INCOMPLETOS)

    def test_cabecera_resuelta_por_detalle_y_alerta_real_se_conserva(self):
        a = factura(estado="Clasificado - revisar", estado_detalle="Revisar detalle", motivo="Tabla completa sin confirmar")
        b = factura("b", numero="OTRA", estado="Clasificado - revisar", motivo="Fecha no corroborada")
        relacionar_versiones([a,b])
        self.assertEqual(a["estado"], "Clasificado")
        self.assertEqual(a["estado_detalle"], "Detalle corroborado")
        self.assertEqual(b["estado"], "Clasificado - revisar")

    def test_colision_de_nombre_no_es_incidencia(self):
        fila = factura(estado="Pendiente", motivo=COLISION_ANTERIOR)
        quitar_colision_archivo(fila)
        self.assertEqual(fila["estado"], "Clasificado")
        fila = factura(estado="Pendiente", motivo=COLISION_ANTERIOR+"; Otro motivo")
        quitar_colision_archivo(fila)
        self.assertEqual(fila["estado"], "Clasificado - revisar")
        self.assertEqual(fila["motivo"], "Otro motivo")
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            a, b = raiz/"a.pdf", raiz/"b.pdf"
            a.write_bytes(b"uno")
            b.write_bytes(b"dos")
            f = factura()
            copia1 = archivar(raiz/"salida", a, f, sha256(a), {})
            copia2 = archivar(raiz/"salida", b, f, sha256(b), {})
            self.assertNotEqual(copia1, copia2)
            self.assertEqual(f["estado"], "Clasificado")
            self.assertEqual(copia1.read_bytes(), b"uno")

    def test_no_identificada_visible_por_identidad_no_por_estado_remoto_anterior(self):
        fila = factura(estado="Clasificado - revisar", emisor_nif="", sharepoint_url=BASE+"04.%20No%20identificadas/a.pdf")
        self.assertEqual(estado_visible(fila)[0], "No identificada")
        with TemporaryDirectory() as carpeta:
            html = generar_informe_html(Path(carpeta), [fila], {}).read_text()
            self.assertIn('data-estado="No identificada"', html)
            self.assertIn('value="No identificada">No identificadas', html)
            self.assertIn('data-categoria="pendiente"', html)
        self.assertEqual(estado_visible(dict(fila, sharepoint_url=BASE+"02.%20Pendientes%20Revision/a.pdf"))[0], "No identificada")
        self.assertEqual(estado_visible(dict(fila, emisor_nif="B88117940"))[0], "Clasificado")

    def test_mueve_copia_equivalente_sin_borrar_o_subir(self):
        with TemporaryDirectory() as carpeta:
            archivo = Path(carpeta) / "alt.pdf"
            archivo.write_bytes(b"otra representacion")
            huella = sha256(archivo)
            fila = factura(estado=DUPLICADO, sha256=huella)
            db, sp = MagicMock(), MagicMock()
            sp.drive, sp.raiz = "drive", "root"
            sp.estados = {REVISION: "revision", DUPLICADAS: "duplicadas"}
            sp.estado_de_item.return_value = REVISION
            sp.hijos.return_value = []
            sp.huella_remota.return_value = huella
            item = {"id": "objeto", "name": "alt.pdf", "parentReference": {"id": "revision"}}
            sp.obtener.return_value = dict(item, parentReference={"id": "duplicadas"})
            resolver_remoto(db, sp, fila, item, archivo, BUZONES[0])
            sp.trasladar_pdf.assert_called_once_with(item, "duplicadas", "Documento_"+huella+".pdf")
            sp.retirar_pdf.assert_not_called()
            sp.subir.assert_not_called()
