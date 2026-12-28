"""Añade el modo de rescate sin sustituir el resto del lanzador instalado."""
from pathlib import Path
import subprocess, shutil
p = Path("scripts/procesar_buzones.sh")
s = p.read_text()
if "# BU detalle independiente" not in s:
    at = 'RAIZ="$(pwd -P)"'
    if s.count(at)!=1:
        raise SystemExit("Lanzador desconocido. Usa bash scripts/solo_detalle.sh --solo-detalle")
    code = '''
# BU detalle independiente
for opcion in "$@"; do
    case "$opcion" in
        --solo-detalle|--solo-factura) exec bash "$RAIZ/scripts/solo_detalle.sh" "$@" ;;
    esac
done
'''
    tmp=p.with_suffix(".sh.nuevo")
    tmp.write_text(s.replace(at,at+code).replace("Uso: bash scripts/procesar_buzones.sh ","Uso: bash scripts/procesar_buzones.sh [--solo-detalle] "))
    subprocess.run(["bash","-n",str(tmp)],check=True)
    shutil.copymode(p,tmp)
    shutil.copy2(p,p.with_suffix(".sh.antes-detalle"))
    tmp.replace(p)
print("Instalado --solo-detalle")
p=Path("app/documentos_ia/informes.py")
s=p.read_text()
if 'bu-conteo-lineas' not in s:
    at='        emisor_extraido = " · ".join'
    if s.count(at)!=1:
        raise SystemExit('Plantilla de informe distinta. Se conserva el original.')
    code='''
        if lineas or str(tipo).casefold().startswith(("factura","albar")) or editable(fila):
            n_bu=len(lineas or [])
            aviso_bu="1 línea" if n_bu==1 else f"{n_bu} líneas"
            color_bu="#175e6b"
            if not n_bu:
                aviso_bu+=" · Revisar"
                color_bu="#a32b22"
            elif not fila.get("tabla_completa_detalle") or fila.get("lineas_por_revisar"):
                aviso_bu+=" · Verificar"
                color_bu="#875000"
            numero_html+=f'<small class="bu-conteo-lineas" style="display:inline-block;margin-left:.5em;color:{color_bu};font-weight:600">{aviso_bu}</small>'
'''
    nuevo=s.replace(at,code+at)
    compile(nuevo,str(p),'exec')
    shutil.copy2(p,p.with_suffix('.py.antes-conteo'))
    tmp=p.with_suffix('.py.nuevo')
    tmp.write_text(nuevo)
    tmp.replace(p)
print('Instalado contador de líneas')

def ajustar(nombre, marca, cambios):
    p=Path('app/documentos_ia')/nombre
    texto=p.read_text()
    if marca in texto:
        return
    for antes,despues in cambios:
        if texto.count(antes)!=1:
            raise SystemExit('Versión diferente en '+nombre+'. No se ejecutó el reproceso.')
        texto=texto.replace(antes,despues)
    compile(texto,str(p),'exec')
    shutil.copy2(p,p.with_suffix('.py.antes-v3'))
    tmp=p.with_suffix('.py.nuevo')
    tmp.write_text(texto)
    tmp.replace(p)

ajustar('estado_informe.py','from .control_detalle import problema',[
('    motivos = []\n    estado_versiones', '''    from .control_detalle import problema
    falta = problema(fila)
    motivos = [falta] if falta else []
    estado_versiones'''),
('    elif (estado == "Clasificado - revisar"', '    elif (falta or estado == "Clasificado - revisar"')])
ajustar('flujo_sharepoint.py','from .solo_detalle import completar_vacios',[
('                errores += resumen_analisis["errores_api"]','''                errores += resumen_analisis["errores_api"]
                if not args.sin_ia:
                    from .solo_detalle import completar_vacios
                    restantes=max(0,args.max_llamadas-resumen_analisis["llamadas_api_intentadas"])
                    completar_vacios(db,objetos,restantes)''')])
print("Control de detalle v3 instalado")
