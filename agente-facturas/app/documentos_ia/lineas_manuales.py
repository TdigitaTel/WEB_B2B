"""Altas y bajas auditables por PDF. Nunca se modifica la extracción original."""
import hashlib
import json
import re
from decimal import Decimal
from uuid import uuid4

from .tiempos import fecha_proceso


def editable(fila):
    return fila.get("clasificacion") in ("factura_proveedor", "factura_propia",
                                        "albaran_proveedor", "albaran_propio")


def version(fila):
    from .revisiones import clave_linea
    datos = [(l.get("clave_revision") or clave_linea(l), l.get("cantidad"), l.get("descripcion_material"),
              l.get("referencia_material")) for l in fila.get("lineas_materiales", [])]
    datos.extend(l["clave_revision"] for l in fila.get("lineas_retiradas", []))
    return hashlib.sha256(json.dumps(datos, default=str).encode()).hexdigest()


def firma(l):
    def normal(c):
        return " ".join(str(l.get(c) or "").casefold().split())
    try:
        cantidad = Decimal(normal("cantidad").replace(",", "."))
    except ArithmeticError:
        cantidad = normal("cantidad")
    return (normal("pagina"), normal("referencia_material"), normal("descripcion_material"),
            cantidad, normal("referencia_albaran"), normal("pedido_cliente_linea"))


def aplicar(fila, por_linea, fechas):
    from .revisiones import aplicar_linea, CAMPOS_LINEA
    if not any("alta" in v or "retirada" in v for v in por_linea.values()):
        return
    lineas = fila.setdefault("lineas_materiales", [])
    originales = list(lineas)
    retiradas = []
    for clave, cambios in por_linea.items():
        if "alta" not in cambios:
            continue
        datos = json.loads(cambios["alta"][0])
        base = datos["linea"]
        nueva = dict(base, clave_revision=clave, manual=True, aviso_linea="Añadida manualmente")
        aplicar_linea(nueva, {k:v[0] for k,v in cambios.items() if k in CAMPOS_LINEA})
        nueva["fecha_revision_manual_linea"] = max(v[1] for v in cambios.values())
        nueva["campos_revisados_manualmente_linea"] = " | ".join(k for k in nueva if k in CAMPOS_LINEA)
        # Una extracción posterior puede recuperar la línea que faltaba.
        if sum(firma(l) in (firma(base), firma(nueva)) for l in originales) > datos["anteriores"]:
            continue
        pos = base["posicion"]-1
        ancla = datos.get("antes")
        if ancla:
            pos = next((i for i,l in enumerate(lineas) if l["clave_revision"]==ancla),pos)
        else:
            pos = len(lineas)
        lineas.insert(pos, nueva)
    activas = []
    for l in lineas:
        cambios = por_linea.get(l["clave_revision"], {})
        if cambios.get("retirada", ("",))[0] == "sí":
            retiradas.append(l)
        else:
            activas.append(l)
    for i, l in enumerate(activas,1):
        l["posicion"] = i
    fechas.extend(v[1] for c in por_linea.values() for v in c.values())
    fila.update(lineas_materiales=activas, lineas_retiradas=retiradas, cantidad_lineas=len(activas))
    if not activas and retiradas:
        fila["campos_revisados_manualmente"] += " | detalle_vaciado_manualmente"
    if not activas or fila.get("tabla_completa_detalle") is not True:
        fila.update(estado_detalle="Revisar detalle", motivo_detalle=(
            "Comprueba el detalle y confirma la tabla completa en Modificar documento."
            if activas else "Sin líneas activas. Añade o restaura una línea."))
    elif not any(l.get("estado_linea")=="Revisar" for l in activas):
        fila.update(estado_detalle="Detalle corroborado",motivo_detalle="")


def registrar(db, original, accion, clave, datos):
    from .revisiones import aplicar_revisiones, normalizar_cambio, CAMPOS_LINEA
    fila = aplicar_revisiones(db,[original])[0]
    if not editable(fila) or datos.get("version") != version(fila):
        raise ValueError("El detalle ha cambiado. Recarga la factura antes de guardar.")
    lineas = fila.get("lineas_materiales", [])
    if accion == "alta":
        l = {k:normalizar_cambio(k,datos.get(k,"")) for k in CAMPOS_LINEA}
        if not (l["referencia_material"] or l["descripcion_material"]) or not l["cantidad"]:
            raise ValueError("Indica la cantidad y una referencia o descripción.")
        for k in ("posicion","pagina"):
            if not re.fullmatch(r"[1-9]\d{0,5}",datos.get(k,"")):
                raise ValueError("Revisa la posición y la página.")
        pos = int(datos["posicion"])
        if pos > len(lineas)+1:
            raise ValueError("La posición supera el final del detalle.")
        l.update(posicion=pos,pagina=datos["pagina"])
        clave = "manual-"+uuid4().hex
        antes = lineas[pos-1]["clave_revision"] if pos<=len(lineas) else ""
        valor = json.dumps(dict(linea=l,antes=antes,anteriores=sum(
            not x.get("manual") and firma(x)==firma(l) for x in lineas)),ensure_ascii=False)
        campo, anterior = "alta",""
    elif accion in ("eliminar","restaurar"):
        origen = lineas if accion=="eliminar" else fila.get("lineas_retiradas",[])
        if not any(l["clave_revision"]==clave for l in origen):
            raise ValueError("La línea ya no está disponible.")
        campo = "retirada"
        anterior,valor = ("no","sí") if accion=="eliminar" else ("sí","no")
    else:
        raise ValueError("Acción desconocida.")
    fecha = fecha_proceso()[0]
    with db:
        for ident,k,prev,nuevo in [(clave,campo,anterior,valor),
                ("","tabla_completa_detalle",str(fila.get("tabla_completa_detalle")),"no")]:
            db.execute("INSERT INTO revisiones_manuales(sha256,linea,campo,anterior,nuevo,fecha) VALUES (?,?,?,?,?,?)",
                       (original["sha256"],ident,k,prev,nuevo,fecha))
