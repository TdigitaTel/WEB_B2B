"""Control sobre las líneas efectivas, incluidas las correcciones manuales."""
from decimal import Decimal, InvalidOperation

def problema(f):
    clase=f.get("clasificacion")
    tipo=f.get("clasificacion_manual") or f.get("tipo_documento")
    if clase=="otro" or tipo=="otro" or str(f.get("estado","")).startswith("Duplicado"):
        return ""
    if clase not in ("factura_proveedor","factura_propia","albaran_proveedor","albaran_propio") and tipo not in ("factura","albaran","albarán"):
        return ""
    lineas=f.get("lineas_materiales") or []
    if not lineas:
        return "0 líneas de detalle. Recuperar desde el PDF o añadir las líneas."
    malas=[]
    for i,l in enumerate(lineas,1):
        try:
            ok=Decimal(str(l.get("cantidad")).replace(",",".")).is_finite()
        except InvalidOperation:
            ok=False
        if not ok or not any(str(l.get(k) or "").strip() for k in ("referencia_material","descripcion_material")) or l.get("estado_linea")!="Corroborada":
            malas.append(str(i))
    if malas:
        return "Detalle incompleto o sin validar en líneas " + ", ".join(malas)
    if f.get("tabla_completa_detalle") is False:
        return "Falta verificar que la tabla esté completa."
    return ""
