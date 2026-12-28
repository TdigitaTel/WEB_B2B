"""Vista de auditoría de la memoria por proveedor, sin ejecutar ninguna IA.

Muestra las pistas que se usarían en un análisis nuevo y los contextos
realmente registrados en llamadas anteriores. No muestra texto de PDF,
credenciales ni información financiera histórica.
"""
from html import escape
import json
from .memoria_proveedores import preparar_memoria, perfil_proveedor


NOMBRES = {
    "razon_social_leida": "Razón social leída",
    "razon_social_revisada": "Razón social revisada",
    "nombre_alternativo_leido": "Nombre alternativo leído",
    "formato_numero": "Formato de documento",
    "formato_pedido_BU": "Formato de pedido BU",
    "etiqueta_pedido_BU": "Etiqueta de pedido BU",
    "orden_columnas_materiales": "Orden de columnas",
    "formato_referencia_material": "Formato material",
    "campo_revisado": "Campo revisado manualmente",
}


def h(valor):
    """Escapa valores de terceros en la página, incluidos los nombres."""
    return escape(str(valor), quote=True)


def tabla_pistas(contexto):
    """Renderiza el perfil con su frecuencia, no con cifras históricas."""
    cuerpo = []
    for p in contexto.get("pistas", []):
        campo = p["campo"]
        etiqueta = NOMBRES.get(campo, campo.replace("etiqueta_", "Etiqueta de ").replace("_", " "))
        cuerpo.append(f'<tr><td>{h(p["tipo"])}</td><td>{h(etiqueta)}</td>'
                      f'<td>{h(p["pista"])}</td><td>{h(p["documentos"])}</td></tr>')
    return ("<table><thead><tr><th>Tipo</th><th>Dato aprendido</th><th>Pista</th>"
            "<th>Documentos</th></tr></thead><tbody>" + "".join(cuerpo) + "</tbody></table>")


def generar_memoria(db):
    """Consulta perfiles y los últimos 30 usos registrados; no genera llamadas."""
    preparar_memoria(db)
    proveedores = db.execute("""SELECT nif,COUNT(DISTINCT identidad)
        FROM memoria_proveedor_observaciones GROUP BY nif ORDER BY nif""").fetchall()
    bloques = []
    for nif, total in proveedores:
        perfil = perfil_proveedor(db, nif)
        if not perfil:
            continue
        nombres = [p for p in perfil["pistas"] if p["campo"] in ("razon_social_revisada", "razon_social_leida")]
        nombre = nombres[0]["pista"] if nombres else nif
        bloques.append(f'<details><summary><strong>{h(nombre)}</strong> · {h(nif)}'
                       f'<span>{h(total)} documentos · {len(perfil["pistas"])} pistas seleccionadas</span></summary>'
                       f'{tabla_pistas(perfil)}</details>')
    usos = db.execute("""SELECT fecha,nif,fase,sha256,contexto FROM memoria_proveedor_usos
        ORDER BY fecha DESC LIMIT 30""").fetchall()
    historico = []
    for fecha,nif,fase,huella,d in usos:
        contexto = json.loads(d)
        historico.append(f'<details><summary>{h(fecha)} · {h(nif)} · {h(fase)}'
                         f'<span>PDF {h(huella[:12])}…</span></summary>{tabla_pistas(contexto)}</details>')
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Memoria de proveedores</title><style>
*{{box-sizing:border-box}} body{{margin:0;padding:24px;background:#f4f6f8;color:#182a38;font:15px system-ui,sans-serif}}
main{{max-width:1180px;margin:auto}} header{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}}
h1{{font-size:26px;margin:0}} h2{{font-size:20px;margin-top:30px}} p{{color:#526372;line-height:1.55}}
a{{color:#155e70;text-decoration:none;font-weight:650;border:1px solid #155e70;border-radius:6px;padding:9px 14px}}
details{{background:#fff;border:1px solid #ccd8df;border-radius:8px;margin:8px 0;padding:12px 16px;overflow:auto}}
summary{{cursor:pointer;color:#155e70;font-weight:600;line-height:1.7}} summary span{{float:right;color:#536774;font-size:13px;font-weight:400}}
table{{width:100%;border-collapse:collapse;margin:12px 0;min-width:500px}} td,th{{padding:10px;text-align:left;border-bottom:1px solid #e1e6e9;overflow-wrap:anywhere}}
th{{background:#e5eef2;font-size:13px}} @media(max-width:600px){{body{{padding:12px}}summary span{{float:none;display:block}}}}
</style><main><header><h1>Memoria de proveedores</h1><a href="/">Volver al informe</a></header>
<p>{len(proveedores)} proveedores con conocimiento guardado. Las pistas son orientativas: cada dato se valida en su PDF actual.
Los patrones usan 9 para cifra y A para letra. La frecuencia cuenta documentos independientes, no copias.</p>
<h2>Conocimiento por proveedor</h2>{''.join(bloques) or '<p>Aún no hay perfiles; procesa documentos para crearlos.</p>'}
<h2>Últimas llamadas con memoria</h2><p>Contextos registrados antes de intentar cada consulta, hasta 30 registros.</p>
{''.join(historico) or '<p>Todavía no se ha intentado un análisis con memoria.</p>'}</main></html>"""
