from app.documentos_ia.arias_nadela import detalle_arias_nadela


def texto_factura():
    return """ARIAS NADELA
FACTURA DE VENTA
FACTURA 11682
Fecha 21/12/2026
C.I.F. Cliente B15794092
Albarán: P / 62006695 (15/12/2026) Pedido P / 6222558
Nº PEDIDO FE/6.001.277
A344V04000 VICTORIA-N TAZA T/A S/V RIMLES BCO 2,00 70,80 37,00 89,21
Albarán: P / 62006696 (15/12/2026) Pedido 0
ALMEIRAS
A35945J000 URINARIO CHIC ALIMENT. POSTER. BLANCO 1,00 127,00 37,00 80,01
Albarán: P / 62006722 (16/12/2026) Pedido P / 6222563
Nº PEDIDO SD/6.000.868
A347737000 THE GAP SQUARE TAZA T/ALTO S/DUAL C/RIMLES BLANCO 3,00 188,00 37,00 355,32
Albarán: P / 62006765 (17/12/2026) Pedido P / 6222579
Nº PEDIDO FE/6.001.282
A3740HR000 PLA-DUC ITALIA-N 120X70 BLANCO 1,00 193,00 37,00 121,59
"""


def test_extrae_cuatro_lineas_y_asocia_albaran_pedido_por_bloque():
    fila = {"destinatario_nif": "B15794092", "emisor_nombre": "ARIAS NADELA S.L.", "base_imponible": "646.13"}
    datos = detalle_arias_nadela(texto_factura(), fila)
    assert datos is not None
    assert len(datos["lineas"]) == 4
    assert [x["referencia_material"] for x in datos["lineas"]] == [
        "A344V04000", "A35945J000", "A347737000", "A3740HR000"]
    assert [x["referencia_albaran"] for x in datos["lineas"]] == [
        "P / 62006695", "P / 62006696", "P / 62006722", "P / 62006765"]
    assert [x["pedido_cliente_linea"] for x in datos["lineas"]] == [
        "FE/6.001.277", "", "SD/6.000.868", "FE/6.001.282"]
    assert datos["tabla_completa"] is True


def test_no_inventa_lineas_si_falta_albaran():
    texto = texto_factura().replace("Albarán: P / 62006695 (15/12/2026) Pedido P / 6222558", "Cabecera sin referencia")
    assert detalle_arias_nadela(texto, {"destinatario_nif": "B15794092"}) is None


def test_sin_base_conciliada_recupera_lineas_pero_no_confirma_tabla():
    datos = detalle_arias_nadela(texto_factura(), {"destinatario_nif": "B15794092"})
    assert datos is not None
    assert len(datos["lineas"]) == 4
    assert datos["tabla_completa"] is False


def test_no_se_activa_para_otro_proveedor():
    texto = texto_factura().replace("ARIAS NADELA", "OTRO PROVEEDOR")
    assert detalle_arias_nadela(texto, {"destinatario_nif": "B15794092", "emisor_nombre": "OTRO PROVEEDOR"}) is None


def test_validacion_local_corrobora_las_cuatro_lineas():
    from app.documentos_ia.materiales import validar_materiales
    fila = {"destinatario_nif": "B15794092", "emisor_nombre": "ARIAS NADELA S.L.",
            "base_imponible": "646.13"}
    texto = texto_factura()
    datos = detalle_arias_nadela(texto, fila)
    resultado = validar_materiales(datos, texto, fila)
    assert resultado["estado_detalle"] == "Detalle corroborado"
    assert all(linea["estado_linea"] == "Corroborada" for linea in resultado["lineas"])
