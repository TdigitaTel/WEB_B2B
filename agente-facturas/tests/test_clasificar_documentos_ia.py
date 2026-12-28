"""Pruebas del piloto sin consumir API ni utilizar documentos de la empresa.

Incluyen separación emisor/receptor, facturas, albaranes, citas inventadas,
colisiones, caché, duplicados, manejo de respuestas y consumo estimado.
"""
import base64
import csv
import io
import json
import tempfile
import unittest
from cache_pruebas import preparar_cache_pruebas
from pathlib import Path
from unittest.mock import patch

from app.documentos_ia import (
    almacenamiento,
    cabeceras,
    configuracion,
    esquemas_ia,
    exportar_excel,
    extraccion_ia,
    identidad,
    informes,
    materiales,
    pedidos,
    pipeline,
    reglas_locales,
    validacion,
)


def setUpModule():
    global parche_db
    parche_db = patch.object(pipeline, "preparar_cache", preparar_cache_pruebas)
    parche_db.start()

def tearDownModule():
    parche_db.stop()

def caso(tipo="factura", propio=False, sin_nif=False, sin_importes=False):
    """Genera texto y extracción ficticios para comprobar la lógica local."""
    proveedor = ("Proveedor de Prueba S.L.", "B12345678")
    empresa = ("Suministros Bermúdez Ulloa", configuracion.NIF_PROPIO)
    emisor, receptor = (empresa, proveedor) if propio else (proveedor, empresa)
    nif_e = "" if sin_nif else emisor[1]
    nif_r = "" if sin_nif else receptor[1]
    cita_e = f"Emisor: {emisor[0]}" + (f" NIF {nif_e}" if nif_e else "")
    cita_r = f"Destinatario: {receptor[0]}" + (f" NIF {nif_r}" if nif_r else "")
    etiqueta = "ALBARÁN" if tipo == "albaran" else "FACTURA RECTIFICATIVA" if tipo == "factura_rectificativa" else "FACTURA"
    cita_n = f"{etiqueta} Nº F-1001"
    texto = f"{cita_n}\n{cita_e}\n{cita_r}\nFecha de emisión 18/12/2026\n"
    datos = {campo: None for campo in esquemas_ia.CAMPOS_TEXTO}
    datos.update(tipo_documento=tipo, roles_claros=True, numeros_albaran=[],
                 emisor_nombre=emisor[0], emisor_nif=nif_e or None,
                 destinatario_nombre=receptor[0], destinatario_nif=nif_r or None,
                 numero_documento="F-1001", fecha_documento="2026-12-18",
                 fecha_original="18/12/2026", evidencia_tipo=etiqueta,
                 evidencia_numero=cita_n, evidencia_emisor=cita_e,
                 evidencia_destinatario=cita_r)
    if not sin_importes:
        texto += "Base imponible 150,00 €\nTotal IVA 31,50 €\nTotal factura 181,50 €\n"
        datos.update(base_imponible="150.00", base_original="150,00",
                     iva="31.50", iva_original="31,50",
                     importe_total="181.50", total_original="181,50", moneda="EUR")
    return texto, datos


class TestClasificacion(unittest.TestCase):

    def test_factura_proveedor(self):
        texto, datos = caso()
        r = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(r["clasificacion"], "factura_proveedor")
        self.assertEqual(r["cif_proveedor"], "B12345678")
        self.assertEqual(r["importe_total"], "181.50")
        self.assertEqual(r["validacion_importes"], "Cuadra")
        self.assertEqual(r["estado"], "Clasificado")

    def test_factura_propia(self):
        texto, datos = caso(propio=True)
        r = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(r["clasificacion"], "factura_propia")
        self.assertEqual(r["emisor_nif"], configuracion.NIF_PROPIO)
        self.assertEqual(r["proveedor"], "")

    def test_factura_propia_sin_nif_receptor(self):
        texto, datos = caso(propio=True)
        texto = texto.replace(" NIF B12345678", "")
        datos["evidencia_destinatario"] = datos["evidencia_destinatario"].replace(" NIF B12345678", "")
        datos["destinatario_nif"] = None
        r = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(r["clasificacion"], "factura_propia")
        self.assertEqual(r["estado"], "Clasificado - revisar")

    def test_albaran_proveedor_sin_importes(self):
        texto, datos = caso("albaran", sin_importes=True)
        r = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(r["clasificacion"], "albaran_proveedor")
        self.assertEqual(r["estado"], "Clasificado")
        self.assertEqual(r["importe_total"], "")

    def test_albaran_propio_sin_nif(self):
        texto, datos = caso("albaran", propio=True, sin_nif=True, sin_importes=True)
        r = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(r["clasificacion"], "albaran_propio")
        self.assertEqual(r["estado"], "Clasificado - revisar")
        self.assertEqual(r["emisor_nif"], "")

    def test_albaran_propio_con_nif(self):
        texto, datos = caso("albaran", propio=True, sin_importes=True)
        self.assertEqual(validacion.validar_y_clasificar(datos, texto)["clasificacion"], "albaran_propio")

    def test_no_inventar_emisor(self):
        texto, datos = caso()
        datos["evidencia_emisor"] = "Emisor inexistente B99999999"
        self.assertEqual(validacion.validar_y_clasificar(datos, texto)["estado"], "Pendiente")

    def test_nif_correcto_en_papel_incorrecto(self):
        texto, datos = caso()
        datos["emisor_nif"], datos["destinatario_nif"] = datos["destinatario_nif"], datos["emisor_nif"]
        self.assertEqual(validacion.validar_y_clasificar(datos, texto)["clasificacion"], "pendiente")

    def test_roles_intercambiados_con_citas(self):
        texto, datos = caso()
        for campo in ("nombre", "nif"):
            datos[f"emisor_{campo}"], datos[f"destinatario_{campo}"] = datos[f"destinatario_{campo}"], datos[f"emisor_{campo}"]
        datos["evidencia_emisor"], datos["evidencia_destinatario"] = (
            datos["evidencia_destinatario"], datos["evidencia_emisor"])
        self.assertEqual(validacion.validar_y_clasificar(datos, texto)["clasificacion"], "pendiente")

    def test_fecha_inventada(self):
        texto, datos = caso()
        datos["fecha_documento"] = "2026-12-19"
        self.assertEqual(validacion.validar_y_clasificar(datos, texto)["estado"], "Pendiente")

    def test_importe_inventado(self):
        texto, datos = caso()
        datos["importe_total"] = "999.00"
        resultado = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(resultado["importe_total"], "")
        self.assertEqual(resultado["estado"], "Clasificado - revisar")

    def test_rectificativa(self):
        texto, datos = caso("factura_rectificativa")
        resultado = validacion.validar_y_clasificar(datos, texto)
        self.assertEqual(resultado["clasificacion"], "factura_proveedor")

    def test_fecha_y_decimal(self):
        self.assertEqual(validacion.fecha_normalizada("18 de diciembre de 2026"), "2026-12-18")
        self.assertEqual(str(validacion.decimal_impreso("1.234,56 €")), "1234.56")
        self.assertIsNone(validacion.decimal_impreso("1.234"))


class TestApiYProceso(unittest.TestCase):

    def test_respuesta_json_y_consumo(self):
        texto, datos = caso()
        respuesta = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(datos)}]}
        ], "usage": {"input_tokens": 2000, "input_tokens_details": {"cached_tokens": 1000},
                     "output_tokens": 300, "total_tokens": 2300}}
        class Respuesta(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
        with patch.object(extraccion_ia.urllib.request, "urlopen", return_value=Respuesta(json.dumps(respuesta).encode())) as llamado:
            resultado, uso = extraccion_ia.analizar_con_ia(texto, configuracion.MODELO_PREDETERMINADO, "clave-ficticia")
            solicitud = json.loads(llamado.call_args.args[0].data)
            self.assertFalse(solicitud["store"])
            self.assertTrue(solicitud["text"]["format"]["strict"])
            self.assertEqual(resultado["numero_documento"], "F-1001")
            self.assertEqual(uso["tokens_total"], 2300)
            self.assertEqual(extraccion_ia.coste_estimado(configuracion.MODELO_PREDETERMINADO, uso), "0.00217500")

    def test_procesamiento_deduplicacion_y_cache(self):
        texto, datos = caso()
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir()
            (entrada / "a.pdf").write_bytes(b"fixture")
            (entrada / "copia.pdf").write_bytes(b"fixture")
            uso = {"tokens_entrada": 100, "tokens_entrada_cache": 0,
                   "tokens_salida": 20, "tokens_total": 120}
            with patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), patch.object(
                    cabeceras, "analizar_con_ia", return_value=(datos, uso)) as ia:
                primero = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 11)
                segundo = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 11)
                self.assertEqual(ia.call_count, 1)
                self.assertEqual(primero["llamadas_api_intentadas"], 1)
                self.assertEqual(segundo["llamadas_api_intentadas"], 0)
                self.assertEqual(len(list(salida.rglob("*.pdf"))), 1)
                self.assertEqual((entrada / "a.pdf").read_bytes(), b"fixture")
                with (salida / "registro_documentos.csv").open(encoding="utf-8-sig") as f:
                    filas = list(csv.DictReader(f, delimiter=";"))
                self.assertEqual(len(filas), 2)
                self.assertEqual(filas[1]["estado"], "Duplicado contenido")


# Formatos sintéticos inspirados en la disposición real, sin datos de clientes.
def plantilla_propia():
    return """--- PÁGINA 1 ---
DELEGACIONES:
En Culleredo: oficina
En Vigo: oficina
SUMINISTROS BERMUDEZ ULLOA, S.L. CIF: B15794092
FACTURA 123456789                              CLIENTE DE PRUEBA, S L
Referencia:                                    CALLE EJEMPLO
Fecha: 15/06/2025                              15000 TEST
Cliente: 00123                                 A Coruña
CIF/DNI: B12345678
Comercial: COMERCIAL PRUEBA
REFERENCIA     DESCRIPCIÓN     CANTIDAD     IMPORTE
ALBARAN R-12345 FECHA 05/06/2025 REF: PRUEBA
TOTAL FACTURA 10,00
"""


def plantilla_proveedor(titulo="FACTURA FAC-123456"):
    return f"""--- PÁGINA 1 ---
Proveedor de Prueba, S.L.
NIF: B12345678
Calle de prueba
30009 Murcia
Teléfono:
test@example.com
{titulo}
NIF del cliente Divisa Cambio de divisas Fecha de factura Ref.
B15794092 EUR 0,00
18/12/2026 AL/6000000
% Desc. comercial % Desc. adicional % Cargo adicional Referencia pedido Cod. Cliente
0,00 0,00 0,00 AL/6000000 8120000
GIROS A 60 DIAS 1 Facturación Semanal
Fecha de vencimiento Importe
Forma de pago 16/02/2027 8.540,18
"""


class TestReglasDocumentales(unittest.TestCase):
    def test_factura_propia_columnas(self):
        r = reglas_locales.aplicar_reglas_documentales(plantilla_propia())
        self.assertEqual(r["clasificacion"], "factura_propia")
        self.assertEqual(r["emisor_nif"], configuracion.NIF_PROPIO)
        self.assertEqual(r["destinatario_nombre"], "CLIENTE DE PRUEBA, S L")
        self.assertEqual(r["destinatario_nif"], "B12345678")
        self.assertEqual(r["codigo_cliente"], "00123")
        self.assertEqual(r["comercial"], "COMERCIAL PRUEBA")
        self.assertEqual(r["numero_documento"], "123456789")
        self.assertEqual(r["fecha_documento"], "2025-06-15")
        self.assertEqual(r["numeros_albaran"], "R-12345")
        self.assertNotEqual(r["estado"], "Pendiente")

    def test_etiquetas_y_valores_verticales(self):
        texto = plantilla_propia().replace(
            "Fecha: 15/06/2025                              15000 TEST\nCliente: 00123                                 A Coruña\nCIF/DNI: B12345678",
            "Fecha:\nCliente:\nCIF/DNI:\n15/06/2025\n00123\nB12345678")
        r = reglas_locales.aplicar_reglas_documentales(texto)
        self.assertEqual(r["clasificacion"], "factura_propia")
        self.assertEqual(r["fecha_documento"], "2025-06-15")
        self.assertEqual(r["codigo_cliente"], "00123")

    def test_no_asumir_que_nif_propio_es_emisor(self):
        texto = plantilla_propia().replace("DELEGACIONES:", "Datos del destinatario:")
        self.assertIsNone(reglas_locales.reconocer_plantilla_bu(texto))

    def test_tabla_cliente_emisor_y_vencimiento(self):
        r = reglas_locales.aplicar_reglas_documentales(plantilla_proveedor())
        self.assertEqual(r["clasificacion"], "factura_proveedor")
        self.assertEqual(r["emisor_nif"], "B12345678")
        self.assertEqual(r["destinatario_nif"], configuracion.NIF_PROPIO)
        self.assertEqual(r["numero_documento"], "FAC-123456")
        self.assertEqual(r["fecha_documento"], "2026-12-18")
        self.assertEqual(r["codigo_cliente"], "8120000")
        self.assertEqual(r["referencia_pedido"], "AL/6000000")
        self.assertEqual(r["fecha_vencimiento"], "2027-02-16")
        self.assertEqual(r["importe_vencimiento"], "8540.18")
        self.assertEqual(r["importe_total"], "")

    def test_referencia_no_es_numero(self):
        r = reglas_locales.aplicar_reglas_documentales(plantilla_proveedor("FACTURA"))
        self.assertEqual(r["clasificacion"], "factura_proveedor")
        self.assertEqual(r["numero_documento"], "")
        self.assertEqual(r["estado"], "Pendiente")

    def test_solo_local_respeta_cache_anteriores(self):
        texto = plantilla_propia()
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir()
            salida.mkdir()
            archivo = entrada / "nombre-inventado.pdf"
            archivo.write_bytes(b"fixture local")
            huella = almacenamiento.sha256(archivo)
            anterior = {"clasificacion": "pendiente", "estado": "Pendiente", "tipo_documento": "factura", "metodo_lectura": "Texto PDF"}
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)", (huella, configuracion.MODELO_PREDETERMINADO,
                        configuracion.VERSION_PROMPT, json.dumps(anterior), json.dumps(extraccion_ia.uso_api({}))))
            db.commit()
            db.close()
            pendiente = salida / configuracion.CARPETAS["pendiente"]
            pendiente.mkdir()
            (pendiente / "copia.pdf").write_bytes(b"fixture local")
            with patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), patch.object(cabeceras, "analizar_con_ia") as ia:
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "", 11, solo_local=True)
                self.assertEqual(ia.call_count, 0)
                self.assertEqual(resumen["clasificaciones"].get("factura_propia"), 1)
                self.assertEqual(resumen["llamadas_api_intentadas"], 0)
                self.assertEqual(len(list(salida.rglob("*.pdf"))), 1)
                self.assertEqual(len(list((salida / configuracion.CARPETAS["factura_propia"]).rglob("*.pdf"))), 1)
                self.assertEqual(archivo.read_bytes(), b"fixture local")

def caso_visual(propio=False):
    """Caso de bloques separados: cada nombre y NIF tiene evidencia individual."""
    texto = plantilla_propia() if propio else plantilla_proveedor()
    datos = {c: None for c in esquemas_ia.CAMPOS_VISUALES}
    datos.update(tipo_documento="factura", roles_claros=True, numeros_albaran=[],
                 evidencia_tipo="FACTURA",
                 numero_documento="123456789" if propio else "FAC-123456",
                 evidencia_numero="123456789" if propio else "FAC-123456",
                 fecha_original="15/06/2025" if propio else "18/12/2026",
                 fecha_documento="2025-06-15" if propio else "2026-12-18",
                 pagina_numero="1", pagina_identidades="1",
                 codigo_cliente="00123" if propio else "8120000")
    if propio:
        datos.update(emisor_nombre=configuracion.NOMBRE_PROPIO, emisor_nif=configuracion.NIF_PROPIO,
                     destinatario_nombre="CLIENTE DE PRUEBA, S L", destinatario_nif="B12345678",
                     evidencia_emisor="SUMINISTROS BERMUDEZ ULLOA, S.L.",
                     evidencia_emisor_nombre="SUMINISTROS BERMUDEZ ULLOA, S.L.",
                     evidencia_emisor_nif="B15794092",
                     evidencia_destinatario="CIF/DNI",
                     evidencia_destinatario_nombre="CLIENTE DE PRUEBA, S L",
                     evidencia_destinatario_nif="B12345678",
                     comercial="COMERCIAL PRUEBA")
    else:
        datos.update(emisor_nombre="Proveedor de Prueba, S.L.", emisor_nif="B12345678",
                     destinatario_nif=configuracion.NIF_PROPIO,
                     evidencia_emisor="Proveedor de Prueba, S.L.",
                     evidencia_emisor_nombre="Proveedor de Prueba, S.L.",
                     evidencia_emisor_nif="B12345678",
                     evidencia_destinatario="NIF del cliente",
                     evidencia_destinatario_nif="B15794092",
                     referencia_pedido="AL/6000000", fecha_vencimiento="2027-02-16",
                     fecha_vencimiento_original="16/02/2027", importe_vencimiento="8540.18",
                     importe_vencimiento_original="8.540,18",
                     moneda="EUR")
    return texto, datos


class TestAnalisisVisual(unittest.TestCase):
    def test_partes_no_contiguas(self):
        for propio in (True, False):
            texto, datos = caso_visual(propio)
            r = validacion.extraer_resultado_visual(datos, texto)
            self.assertEqual(r["clasificacion"], "factura_propia" if propio else "factura_proveedor")
            self.assertEqual(r["numero_documento"], datos["numero_documento"])
            self.assertNotEqual(r["estado"], "Pendiente")

    def test_referencia_no_es_factura_visual(self):
        texto, datos = caso_visual()
        datos["numero_documento"] = datos["evidencia_numero"] = datos["referencia_pedido"]
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["numero_documento"], "")
        self.assertEqual(r["estado"], "Pendiente")

    def test_payload_visual_esquema_y_pdf(self):
        texto, datos = caso_visual()
        respuesta = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(datos)}]}
        ], "usage": {"input_tokens": 2000, "output_tokens": 300, "total_tokens": 2300}}
        class Respuesta(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "nombre-no-usar.pdf"
            pdf.write_bytes(b"%PDF-1.4 fixture")
            with patch.object(extraccion_ia.urllib.request, "urlopen", return_value=Respuesta(json.dumps(respuesta).encode())) as llamado:
                resultado, uso = extraccion_ia.analizar_con_ia(texto, configuracion.MODELO_PREDETERMINADO, "ficticia", pdf=pdf)
                peticion = json.loads(llamado.call_args.args[0].data)
                self.assertEqual(peticion["input"][1]["content"][0]["type"], "input_file")
                self.assertEqual(peticion["input"][1]["content"][0]["filename"], "documento.pdf")
                self.assertTrue(peticion["input"][1]["content"][0]["file_data"].startswith("data:application/pdf;base64,"))
                self.assertFalse(peticion["store"])
                self.assertIn("evidencia_emisor_nif", peticion["text"]["format"]["schema"]["required"])
                self.assertEqual(resultado["numero_documento"], "FAC-123456")

    def test_reanaliza_solo_pendientes_y_cache_visual(self):
        texto, datos = caso_visual()
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            (entrada / "a.pdf").write_bytes(b"fixture pendiente")
            (entrada / "b.pdf").write_bytes(b"fixture clasificado")
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            for archivo, estado in ((entrada/"a.pdf","Pendiente"), (entrada/"b.pdf","Clasificado")):
                cache = {"tipo_documento":"factura", "clasificacion":"pendiente" if estado=="Pendiente" else "otro",
                         "estado":estado, "metodo_lectura":"Texto PDF"}
                db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                           (almacenamiento.sha256(archivo), configuracion.MODELO_PREDETERMINADO, configuracion.VERSION_PROMPT, json.dumps(cache), json.dumps(extraccion_ia.uso_api({}))))
            db.commit(); db.close()
            uso = {"tokens_entrada": 100, "tokens_entrada_cache": 0, "tokens_salida": 20, "tokens_total": 120}
            with patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), patch.object(cabeceras, "analizar_con_ia", return_value=(datos, uso)) as ia:
                primero = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 9, pdf_visual=True)
                segundo = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 9, pdf_visual=True)
                self.assertEqual(ia.call_count, 1)
                self.assertEqual(primero["llamadas_api_intentadas"], 1)
                self.assertEqual(segundo["llamadas_api_intentadas"], 0)


class TestRevisionEconomica(unittest.TestCase):
    """Pruebas de importes y reanálisis selectivo sin red ni facturas reales."""

    def datos_economicos(self):
        texto, datos = caso_visual(propio=True)
        texto += "\n--- PÁGINA 2 ---\nBase imponible   Total IVA   Total factura\n1.000,00    210,00    1.210,00 EUR\n"
        datos.update(base_imponible="1000.00", base_original="1000,00",
                     iva="210.00", iva_original="210,00",
                     importe_total="1210.00", total_original="1210,00",
                     evidencia_base="Base imponible", evidencia_iva="Total IVA",
                     evidencia_total="Total factura", pagina_base="2",
                     pagina_iva="2", pagina_total="2", moneda="EUR")
        return texto, datos

    def test_tabla_horizontal_y_miles(self):
        texto, datos = self.datos_economicos()
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["base_imponible"], "1000.00")
        self.assertEqual(r["iva"], "210.00")
        self.assertEqual(r["importe_total"], "1210.00")
        self.assertEqual(r["estado"], "Clasificado")
        self.assertEqual(r["diagnostico_importes"], "")

    def test_no_aceptar_subcifra_porcentaje_ni_columnas_unidas(self):
        for texto, valor in [("140,00", "40.00"), ("21 %", "21.00"),
                             ("1 210,00", "1210.00"), ("-40,00", "40.00"),
                             ("15/06/2025", "15.00")]:
            self.assertEqual(validacion.validar_importe(valor, valor, texto), "")

    def test_pagina_erronea_conserva_candidato(self):
        texto, datos = self.datos_economicos()
        datos["pagina_base"] = "1"
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["base_imponible"], "")
        self.assertIn("base_imponible: 1000.00", r["observacion_visual"])
        self.assertIn("página sin confirmar", r["diagnostico_importes"])
        self.assertEqual(r["estado"], "Clasificado - revisar")

    def test_no_confunde_vencimiento_con_total(self):
        texto, datos = caso_visual()
        datos.update(importe_total="8540.18", total_original="8.540,18",
                     evidencia_total="Importe", pagina_total="1",
                     evidencia_vencimiento="Fecha de vencimiento Importe",
                     pagina_vencimiento="1")
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["importe_total"], "")
        self.assertEqual(r["importe_vencimiento"], "8540.18")
        self.assertIn("importe_total", r["diagnostico_importes"])

    def test_total_y_vencimiento_iguales_con_etiquetas_distintas(self):
        texto, datos = self.datos_economicos()
        texto += "Fecha de vencimiento Importe\n16/02/2027 1.210,00\n"
        datos.update(importe_vencimiento="1210.00", importe_vencimiento_original="1.210,00",
                     evidencia_vencimiento="Fecha de vencimiento Importe",
                     pagina_vencimiento="2")
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["importe_total"], "1210.00")
        self.assertEqual(r["importe_vencimiento"], "1210.00")

    def test_etiqueta_total_no_dentro_de_subtotal(self):
        texto, datos = self.datos_economicos()
        # La página alternativa tiene subtotal, sin una etiqueta de total.
        texto += "\n--- PÁGINA 3 ---\nSubtotal 1.210,00\n"
        datos.update(evidencia_total="Total", pagina_total="3")
        self.assertEqual(validacion.extraer_resultado_visual(datos, texto)["importe_total"], "")

    def test_mismo_nif_en_las_dos_partes_sigue_pendiente(self):
        texto, datos = self.datos_economicos()
        datos.update(destinatario_nombre=configuracion.NOMBRE_PROPIO, destinatario_nif=configuracion.NIF_PROPIO,
                     evidencia_destinatario_nombre=configuracion.NOMBRE_PROPIO,
                     evidencia_destinatario_nif=configuracion.NIF_PROPIO)
        r = validacion.extraer_resultado_visual(datos, texto)
        self.assertEqual(r["estado"], "Pendiente")
        self.assertIn("mismo NIF", r["motivo"])

    def test_reanaliza_solo_viejos_incompletos_y_reutiliza_v2(self):
        texto, datos = self.datos_economicos()
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            for n, estado, version in (
                    ("a", "Clasificado", configuracion.VERSION_VISUAL_ANTERIOR),
                    ("b", "Clasificado - revisar", configuracion.VERSION_VISUAL_ANTERIOR),
                    ("c", "Pendiente", configuracion.VERSION_VISUAL_ANTERIOR),
                    ("d", "Clasificado - revisar", configuracion.VERSION_PROMPT)):
                pdf = entrada / (n + ".pdf")
                pdf.write_bytes(n.encode())
                previo = {"estado": estado, "clasificacion": "factura_propia",
                          "tipo_documento": "factura", "metodo_lectura": "Texto PDF"}
                db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                           (almacenamiento.sha256(pdf), configuracion.MODELO_PREDETERMINADO, version,
                            json.dumps(previo), json.dumps(extraccion_ia.uso_api({}))))
            db.commit(); db.close()
            with patch.object(cabeceras, "leer_pdf", return_value=(texto, "Texto PDF")), patch.object(
                    cabeceras, "analizar_con_ia", return_value=(datos, extraccion_ia.uso_api({}))) as ia:
                primero = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 8,
                                       pdf_visual=True, revisar_incompletos=True)
                segundo = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 8,
                                       pdf_visual=True, revisar_incompletos=True)
                self.assertEqual(ia.call_count, 3)
                self.assertEqual(primero["llamadas_api_intentadas"], 3)
                self.assertEqual(segundo["llamadas_api_intentadas"], 0)

    def test_limite_conserva_resultado_previo(self):
        texto, datos = self.datos_economicos()
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            pdf = entrada / "a.pdf"
            pdf.write_bytes(b"fixture")
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            previo = {"estado": "Clasificado - revisar", "clasificacion": "factura_propia",
                      "numero_documento": "TEST-123", "fecha_documento": "2025-01-01",
                      "tipo_documento": "factura", "metodo_lectura": "Texto PDF"}
            db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                       (almacenamiento.sha256(pdf), configuracion.MODELO_PREDETERMINADO, configuracion.VERSION_VISUAL_ANTERIOR,
                        json.dumps(previo), json.dumps(extraccion_ia.uso_api({}))))
            db.commit(); db.close()
            with patch.object(cabeceras, "analizar_con_ia") as ia:
                pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia",
                            0, pdf_visual=True, revisar_incompletos=True)
                ia.assert_not_called()
            with (salida / "registro_documentos.csv").open(encoding="utf-8-sig") as f:
                fila = next(csv.DictReader(f, delimiter=";"))
            self.assertEqual(fila["estado"], "Clasificado - revisar")
            self.assertEqual(fila["numero_documento"], "TEST-123")
            self.assertIn("Límite", fila["motivo"])


class TestConciliacionBase(unittest.TestCase):
    """Pruebas locales de recuperación de bases, sin invocar la API."""

    def pendiente(self, etiqueta="B.Imponible", base="100.00", iva="21.00", total="121.00"):
        return {
            "tipo_documento": "factura", "clasificacion": "factura_propia",
            "estado": "Clasificado - revisar", "base_imponible": "",
            "iva": iva, "importe_total": total, "motivo": "Importes incompletos",
            "validacion_importes": "Importes incompletos",
            "diagnostico_importes": f"base_imponible: {base} (etiqueta/página sin confirmar: {etiqueta}, pág. 1)",
            "observacion_visual": f"base_imponible: {base}",
            "numero_documento": "PRUEBA-001", "fecha_documento": "2026-01-01",
        }

    def test_confirma_abreviatura_universal(self):
        previo = self.pendiente()
        nuevo = validacion.reconciliar_base_visual(previo, "B.Imponible     IVA     Total factura\n100,00   21,00   121,00")
        self.assertEqual(nuevo["base_imponible"], "100.00")
        self.assertEqual(nuevo["estado"], "Clasificado")
        self.assertEqual(nuevo["validacion_importes"], "Cuadra")
        self.assertIn("Leída y validada", nuevo["origen_base_imponible"])
        self.assertEqual(previo["base_imponible"], "")

    def test_etiqueta_ambigua_se_acepta_con_origen_conciliado(self):
        for etiqueta in ("IVA", "Suma Total"):
            previo = self.pendiente(etiqueta)
            nuevo = validacion.reconciliar_base_visual(previo, f"{etiqueta}\n100,00   21,00   121,00")
            self.assertEqual(nuevo["base_imponible"], "100.00")
            self.assertEqual(nuevo["estado"], "Clasificado")
            self.assertEqual(nuevo["validacion_importes"], "Cuadra (base conciliada)")
            self.assertIn("Conciliada", nuevo["origen_base_imponible"])

    def test_sin_cifra_literal_no_calcula_base(self):
        previo = self.pendiente()
        self.assertIs(validacion.reconciliar_base_visual(previo, "B.Imponible 21,00 121,00"), previo)

    def test_no_ajusta_ni_redondea_para_cuadrar(self):
        previo = self.pendiente(base="99.99")
        self.assertIs(validacion.reconciliar_base_visual(previo, "B.Imponible 99,99 21,00 121,00"), previo)

    def test_no_confirma_cifra_en_otra_pagina(self):
        previo = self.pendiente()
        texto = "--- PÁGINA 1 ---\nB.Imponible 21,00 121,00\n--- PÁGINA 2 ---\n100,00"
        self.assertIs(validacion.reconciliar_base_visual(previo, texto), previo)

    def test_no_confirma_etiqueta_inexistente(self):
        previo = self.pendiente()
        self.assertIs(validacion.reconciliar_base_visual(previo, "Precios 100,00 21,00 121,00"), previo)

    def test_conserva_otras_causas_de_revision(self):
        previo = self.pendiente()
        previo["motivo"] = "Falta NIF del cliente; Importes incompletos"
        nuevo = validacion.reconciliar_base_visual(previo, "B.Imponible 100,00 21,00 121,00")
        self.assertEqual(nuevo["estado"], "Clasificado - revisar")
        self.assertEqual(nuevo["motivo"], "Falta NIF del cliente")

    def test_cache_visual_solo_local_y_persistencia(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            modelo = configuracion.MODELO_PREDETERMINADO
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            consumo = {"tokens_entrada": 200, "tokens_salida": 20}
            for nombre, previo, version in (
                    ("a", self.pendiente(), configuracion.VERSION_VISUAL),
                    ("b", {"tipo_documento":"albaran", "clasificacion":"albaran_propio",
                           "estado":"Clasificado"}, configuracion.VERSION_VISUAL_ANTERIOR),
                    ("c", None, None)):
                pdf = entrada / (nombre + ".pdf")
                pdf.write_bytes(nombre.encode())
                if previo:
                    db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                               (almacenamiento.sha256(pdf), modelo, version,
                                json.dumps(previo), json.dumps(consumo)))
            db.commit(); db.close()
            with patch.object(cabeceras, "leer_pdf", return_value=("B.Imponible 100,00 21,00 121,00", "Texto PDF")) as lectura, patch.object(cabeceras, "analizar_con_ia") as ia:
                primero = pipeline.procesar(entrada, salida, modelo, "", 8, solo_local=True, pdf_visual=True)
                segundo = pipeline.procesar(entrada, salida, modelo, "", 8, solo_local=True, pdf_visual=True)
                ia.assert_not_called()
                # Una lectura de conciliación y una de las plantillas
                # locales del PDF sin análisis; no se repiten en la segunda ronda.
                self.assertEqual(lectura.call_count, 2)
                self.assertEqual(primero["bases_revalidadas_localmente"], 1)
                self.assertEqual(primero["llamadas_api_intentadas"], 0)
                self.assertEqual(segundo["bases_revalidadas_localmente"], 0)
                self.assertEqual(segundo["analisis_reutilizados"], 2)
                self.assertEqual(segundo["estados"]["Clasificado"], 2)
                self.assertEqual(segundo["estados"]["Pendiente"], 1)
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            guardado = db.execute("SELECT resultado, uso FROM analisis WHERE version=?", (configuracion.VERSION_VISUAL,)).fetchone()
            db.close()
            self.assertEqual(json.loads(guardado[0])["base_imponible"], "100.00")
            self.assertEqual(json.loads(guardado[1]), consumo)


class TestInformeYPolitica(unittest.TestCase):
    """Pruebas del nuevo informe y aceptación controlada de conciliaciones."""

    def conciliada_antigua(self, **cambios):
        fila = {
            "tipo_documento": "factura", "clasificacion": "factura_proveedor",
            "estado": "Clasificado - revisar", "base_imponible": "100.00",
            "iva": "21.00", "importe_total": "121.00",
            "validacion_importes": "Cuadra (base conciliada; concepto por confirmar)",
            "origen_base_imponible": "Conciliada con cifra del PDF (pág. 1; etiqueta: IVA)",
            "diagnostico_importes": "Base conciliada: 100.00; base + IVA = total; etiqueta ambigua",
            "motivo": "Base conciliada; confirmar su concepto",
            "fecha_documento": "2026-01-01", "numero_documento": "PRUEBA-001",
            "emisor_nombre": "Proveedor de prueba SL", "emisor_nif": "B12345678",
            "destinatario_nombre": "Suministros Bermúdez Ulloa", "destinatario_nif": configuracion.NIF_PROPIO,
            "moneda": "EUR",
        }
        fila.update(cambios)
        return fila

    def test_acepta_conciliada_anterior_sin_perder_procedencia(self):
        previo = self.conciliada_antigua()
        nuevo = validacion.aceptar_base_conciliada_previa(previo)
        self.assertEqual(nuevo["estado"], "Clasificado")
        self.assertEqual(nuevo["validacion_importes"], "Cuadra (base conciliada)")
        self.assertEqual(nuevo["origen_base_imponible"], previo["origen_base_imponible"])
        self.assertEqual(nuevo["motivo"], "")
        self.assertIn("Conciliación aceptada", nuevo["diagnostico_importes"])
        self.assertIs(validacion.aceptar_base_conciliada_previa(nuevo), nuevo)

    def test_no_elimina_otras_incidencias(self):
        previo = self.conciliada_antigua(motivo="Falta NIF del cliente; Base conciliada; confirmar su concepto")
        nuevo = validacion.aceptar_base_conciliada_previa(previo)
        self.assertEqual(nuevo["estado"], "Clasificado - revisar")
        self.assertEqual(nuevo["motivo"], "Falta NIF del cliente")

    def test_no_acepta_sin_evidencia_o_descuadre(self):
        for cambios in ({"base_imponible": "99.99"}, {"diagnostico_importes": ""},
                        {"origen_base_imponible": ""}):
            previo = self.conciliada_antigua(**cambios)
            self.assertIs(validacion.aceptar_base_conciliada_previa(previo), previo)

    def test_migra_cache_y_genera_informe_sin_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            archivo = entrada / "prueba.pdf"
            archivo.write_bytes(b"fixture")
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                       (almacenamiento.sha256(archivo), configuracion.MODELO_PREDETERMINADO, configuracion.VERSION_VISUAL,
                        json.dumps(self.conciliada_antigua()), json.dumps(extraccion_ia.uso_api({}))))
            db.commit(); db.close()
            with patch.object(cabeceras, "leer_pdf") as lectura, patch.object(cabeceras, "analizar_con_ia") as ia:
                resumen = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "",
                                       8, solo_local=True, pdf_visual=True)
                lectura.assert_not_called(); ia.assert_not_called()
            self.assertEqual(resumen["estados"]["Clasificado"], 1)
            self.assertEqual(resumen["bases_conciliadas_aceptadas_desde_cache"], 1)
            self.assertEqual(resumen["bases_conciliadas"], 1)
            self.assertEqual(resumen["llamadas_api_intentadas"], 0)
            informe = (salida / "informe_procesamiento.html").read_text(encoding="utf-8")
            self.assertIn("Cuadra (base conciliada)", informe)
            self.assertIn("Ver PDF", informe)

    def test_informe_escapa_contenido_y_enlaza_solo_pdf_locales(self):
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp)
            pdf = salida / configuracion.CARPETAS["factura_proveedor"] / "F prueba.pdf"
            pdf.parent.mkdir()
            pdf.write_bytes(b"fixture")
            f = self.conciliada_antigua(
                emisor_nombre='<img src=x onerror=alert(1)>',
                ruta_destino=str(pdf.relative_to(salida)),
                archivo_original="F prueba.pdf")
            malo = self.conciliada_antigua(ruta_destino="../secreto.pdf")
            resumen = dict(fecha_procesamiento="2026-12-21T12:00:00+01:00",
                           zona_horaria="Europe/Madrid", solo_local=True)
            informe = informes.generar_informe_html(salida, [f, malo], resumen).read_text(encoding="utf-8")
            self.assertIn("&lt;img src=x onerror=alert(1)&gt;", informe)
            self.assertNotIn("<img src=x", informe)
            self.assertIn("F%20prueba.pdf", informe)
            self.assertNotIn('href="../secreto.pdf"', informe)
            self.assertIn("121,00 €", informe)
            self.assertIn("2 de 2 documentos", informe)
            self.assertIn("21/12/2026", informe)

    def test_enlace_no_admite_url_externa(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(informes.enlace_pdf_informe(Path(tmp), "https://ejemplo.invalid/f.pdf"), "")

class TestMateriales(unittest.TestCase):
    """Pruebas de líneas, cantidades, caché independiente y nombre corporativo."""

    def datos_material(self, **cambios):
        p = dict(referencia_material="00075", descripcion_material="TUBO DE PRUEBA",
                 cantidad="2.50", cantidad_original="2,50", unidad="M",
                 pagina="1", referencia_albaran="R-1234", pedido_cliente_linea=None)
        p.update(cambios)
        return p

    def texto(self):
        return "--- PÁGINA 1 ---\nALBARÁN R-1234\nReferencia Descripción Cantidad Unidad Precio\n00075 TUBO DE PRUEBA 2,50 M 12,00\n"

    def test_normaliza_solo_nif_propio(self):
        fila = dict(emisor_nombre="Proveedor ABC", emisor_nif="B12345678",
                    destinatario_nombre="STROS. BERMUDEZ ULLOA, S.L.",
                    destinatario_nif=configuracion.NIF_PROPIO, estado="Clasificado")
        identidad.normalizar_nombre_empresa(fila)
        self.assertEqual(fila["destinatario_nombre"], configuracion.NOMBRE_PROPIO)
        self.assertEqual(fila["destinatario_nombre_extraido"], "STROS. BERMUDEZ ULLOA, S.L.")
        self.assertEqual(fila["emisor_nombre"], "Proveedor ABC")
        identidad.normalizar_nombre_empresa(fila)
        self.assertEqual(fila["destinatario_nombre_extraido"], "STROS. BERMUDEZ ULLOA, S.L.")
        falta_nif = dict(emisor_nombre="STROS. BERMUDEZ ULLOA, S.L.")
        identidad.normalizar_nombre_empresa(falta_nif)
        self.assertEqual(falta_nif["emisor_nombre"], "STROS. BERMUDEZ ULLOA, S.L.")

    def test_detalle_no_agrupa_repeticiones(self):
        datos = {"tabla_completa": True, "motivo": None,
                 "lineas": [self.datos_material(), self.datos_material()]}
        r = materiales.validar_materiales(datos, self.texto())
        self.assertEqual(r["estado_detalle"], "Detalle corroborado")
        self.assertEqual([x["cantidad"] for x in r["lineas"]], ["2.50", "2.50"])
        self.assertEqual([x["posicion"] for x in r["lineas"]], [1, 2])
        self.assertEqual(r["lineas"][0]["referencia_material"], "00075")

    def test_cantidad_no_corroborada_se_conserva_como_propuesta(self):
        datos = {"tabla_completa": True, "motivo": None,
                 "lineas": [self.datos_material(cantidad="8", cantidad_original="8")]}
        r = materiales.validar_materiales(datos, self.texto())
        self.assertEqual(r["estado_detalle"], "Revisar detalle")
        self.assertEqual(r["lineas"][0]["cantidad"], "")
        self.assertEqual(r["lineas"][0]["cantidad_propuesta"], "8")

    def test_cantidad_decimal_y_negativa(self):
        self.assertEqual(materiales.cantidad_corrobora("2.125", "2,125", "00075 TUBO 2,125 M"), "2.125")
        self.assertEqual(materiales.cantidad_corrobora("-2.5", "-2,5", "TUBO -2,5 M"), "-2.5")
        self.assertEqual(materiales.cantidad_corrobora("5", "5", "TUBO 15 M"), "")
        self.assertEqual(materiales.cantidad_corrobora("21", "21", "IVA 21 %"), "")
        self.assertEqual(materiales.cantidad_corrobora("1000", "1.000", "TUBO 1.000 M"), "")

    def test_detalle_cache_independiente_y_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            entrada, salida = raiz / "entrada", raiz / "salida"
            entrada.mkdir(); salida.mkdir()
            pdf = entrada / "prueba.pdf"
            pdf.write_bytes(b"fixture")
            huella = almacenamiento.sha256(pdf)
            cabecera = dict(tipo_documento="factura", clasificacion="factura_proveedor",
                           estado="Clasificado", numero_documento="FAC-1", fecha_documento="2026-01-01",
                           emisor_nombre="Proveedor ABC", emisor_nif="B12345678",
                           destinatario_nombre="STROS. BERMUDEZ ULLOA, S.L.",
                           destinatario_nif=configuracion.NIF_PROPIO, moneda="EUR")
            db = preparar_cache_pruebas(salida / "estado_documentos.sqlite3")
            db.execute("INSERT INTO analisis VALUES (?,?,?,?,?)",
                       (huella, configuracion.MODELO_PREDETERMINADO, configuracion.VERSION_VISUAL,
                        json.dumps(cabecera), json.dumps(extraccion_ia.uso_api({}))))
            db.commit(); db.close()
            detalle = {"tabla_completa": True, "motivo": None, "lineas": [self.datos_material()]}
            uso = dict(tokens_entrada=100, tokens_entrada_cache=0, tokens_salida=20, tokens_total=120)
            with patch.object(materiales, "leer_pdf", return_value=(self.texto(), "Texto PDF")), patch.object(materiales, "analizar_materiales_ia", return_value=(detalle, uso)) as ia, patch.object(cabeceras, "analizar_con_ia") as cab:
                primero = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "ficticia", 11,
                                       pdf_visual=True, detalle_materiales=True)
                segundo = pipeline.procesar(entrada, salida, configuracion.MODELO_PREDETERMINADO, "", 11,
                                       pdf_visual=True, solo_local=True)
                ia.assert_called_once(); cab.assert_not_called()
            self.assertEqual(primero["llamadas_api_cabecera"], 0)
            self.assertEqual(primero["llamadas_api_detalle"], 1)
            self.assertEqual(primero["tokens_total"], 120)
            self.assertEqual(segundo["llamadas_api_intentadas"], 0)
            self.assertEqual(segundo["detalles_reutilizados"], 1)
            self.assertEqual(segundo["lineas_materiales"], 1)
            html = (salida / "informe_procesamiento.html").read_text(encoding="utf-8")
            self.assertIn("Detalle de factura FAC-1", html)
            self.assertNotIn("Materiales (1)", html)
            self.assertIn('aria-controls="materiales-1"', html)
            self.assertIn('id="materiales-1" class="detalle-inline" hidden', html)
            self.assertIn('data-detalle="materiales-1"', html)
            self.assertNotIn('href="#materiales-1"', html)
            self.assertIn("TUBO DE PRUEBA", html)
            self.assertIn("SUMINISTROS BERMUDEZ ULLOA, S.L.", html)
            with (salida / "detalle_materiales.csv").open(encoding="utf-8-sig", newline="") as f:
                filas = list(csv.DictReader(f, delimiter=";"))
            self.assertEqual(filas[0]["cantidad"], "2.50")
            self.assertEqual(filas[0]["referencia_material"], "00075")

    def test_payload_materiales(self):
        import io
        respuesta = {"status": "completed", "output": [{"type":"message", "content":[
            {"type":"output_text", "text":json.dumps({"tabla_completa":True,"motivo":None,"pedidos_cliente":[],"lineas":[self.datos_material()]})}]}],
            "usage": {"input_tokens":100, "output_tokens":20, "total_tokens":120}}
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "prueba.pdf"
            pdf.write_bytes(b"fixture")
            with patch.object(extraccion_ia.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(respuesta).encode())) as llamada:
                datos, uso = extraccion_ia.analizar_materiales_ia(pdf, configuracion.MODELO_PREDETERMINADO, "ficticia")
                payload = json.loads(llamada.call_args.args[0].data)
            self.assertEqual(payload["text"]["format"]["name"], "materiales_bu")
            self.assertFalse(payload["store"])
            self.assertEqual(datos["lineas"][0]["referencia_material"], "00075")
            self.assertEqual(uso["tokens_total"], 120)



class TestPedidosExcel(unittest.TestCase):
    """Pruebas de referencias compuestas y del formato Excel del exportador."""

    def test_pedido_compuesto_no_expande_intervalo(self):
        datos = [{"referencia":"6000001-6000006", "etiqueta":"No de pedido del cliente", "pagina":"1"}]
        texto = "--- PÁGINA 1 ---\nNo de pedido del cliente : 6000001-6000006\n"
        referencias = pedidos.validar_pedidos_cliente(datos, texto)
        self.assertTrue(referencias[0]["corroborado"])
        fila = dict(clasificacion="factura_proveedor", destinatario_nif=configuracion.NIF_PROPIO)
        pedidos.pedidos_para_exit(fila, referencias)
        self.assertEqual(fila["pedido_bermudez_impreso"], "6000001-6000006")
        self.assertEqual(fila["pedidos_bermudez_candidatos"], "6000001 | 6000006")
        self.assertIn("compuesta", fila["estado_pedidos_bermudez"])

    def test_pedido_propio_no_es_compra_bu(self):
        fila = dict(clasificacion="factura_propia", emisor_nif=configuracion.NIF_PROPIO, destinatario_nif="B12345678")
        pedidos.pedidos_para_exit(fila, [{"referencia":"6000001", "corroborado":True}])
        self.assertEqual(fila["estado_pedidos_bermudez"], "No aplica")
        self.assertNotIn("pedido_bermudez_impreso", fila)

    def test_pedido_candidato_sin_etiqueta(self):
        p = pedidos.validar_pedidos_cliente(
            [{"referencia":"6000001", "etiqueta":"Código cliente", "pagina":"1"}],
            "Código cliente: 6000001")[0]
        self.assertFalse(p["corroborado"])
        fila = dict(clasificacion="factura_proveedor", destinatario_nif=configuracion.NIF_PROPIO)
        pedidos.pedidos_para_exit(fila, [p])
        self.assertEqual(fila["estado_pedidos_bermudez"], "Sin pedido")
        self.assertEqual(fila["pedido_bermudez_impreso"], "")

    def test_excel_real_tipos_y_filtros_sin_dependencia(self):
        import zipfile
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp)
            fila = dict(numero_documento="00075", fecha_documento="2026-01-01",
                        pedido_bermudez_impreso="6000001-6000006", importe_total="121.00",
                        lineas_materiales=[dict(posicion=1, referencia_material="00024",
                                                  descripcion_material="=1+1", cantidad="2.125",
                                                  unidad="M", estado_linea="Corroborada")])
            ruta = exportar_excel.exportar_excel(salida,[fila])
            ns = {"x": exportar_excel.NS_XLSX}
            with zipfile.ZipFile(ruta) as z:
                self.assertIsNone(z.testzip())
                libro = ET.fromstring(z.read("xl/workbook.xml"))
                self.assertEqual([x.get("name") for x in libro.findall("x:sheets/x:sheet",ns)], ["Cabeceras","Materiales"])
                hoja = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
                celdas = {c.get("r"):c for c in hoja.findall("x:sheetData/x:row/x:c",ns)}
                col = {k:exportar_excel.columna_excel(i) for i,(k,*_) in enumerate(exportar_excel.COLUMNAS_EXCEL_MATERIALES,1)}
                ref = celdas[col["referencia_material"]+"2"]
                self.assertEqual(ref.find("x:is/x:t",ns).text, "00024")
                desc = celdas[col["descripcion_material"]+"2"]
                self.assertEqual(desc.get("t"), "inlineStr")
                self.assertEqual(desc.find("x:is/x:t",ns).text,"=1+1")
                cantidad = celdas[col["cantidad"]+"2"]
                self.assertEqual(cantidad.get("t"), "n")
                self.assertEqual(cantidad.find("x:v",ns).text,"2.125")
                self.assertIsNotNone(hoja.find("x:autoFilter",ns))
                self.assertEqual(hoja.find("x:sheetViews/x:sheetView/x:pane",ns).get("topLeftCell"), "A2")



if __name__ == "__main__":
    unittest.main()
