#!/usr/bin/env bash
# Migración local. No llama a Graph, no ejecuta extracciones y no toca volúmenes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v python3 >/dev/null || { echo "Se necesita python3 en el Mac."; exit 1; }
python3 - <<'PY'
from pathlib import Path
import os, re, subprocess, tempfile, shutil, datetime

def ejecutar(*args):
    return subprocess.check_output(args, text=True).strip()

def comprobar(condicion, mensaje):
    if not condicion:
        raise SystemExit(mensaje)

def instalar(ruta, contenido):
    with tempfile.NamedTemporaryFile(dir=ruta.parent, delete=False) as f:
        f.write(contenido)
        temporal=Path(f.name)
    try:
        if ruta.name != '.env':
            shutil.copymode(ruta,temporal)
        os.replace(temporal,ruta)
    finally:
        if temporal.exists():
            temporal.unlink()

compose=Path('docker-compose.yml')
env=Path('.env')
flujo=Path('scripts/procesar_buzones.sh')
comprobar(flujo.is_file() and 'app.documentos_ia.flujo_sharepoint' in flujo.read_text() and Path('app/documentos_ia/flujo_sharepoint.py').is_file(), 'Falta el motor avanzado.')
comprobar(not env.is_symlink() and env.is_file(), 'Comprueba el archivo .env.')
comprobar('SHAREPOINT_PUBLICAR=true' in env.read_text().splitlines(),'Falta SHAREPOINT_PUBLICAR=true.')
ejecutar('docker','image','inspect','bu-facturas-local','--format','{{.Id}}')
servicios=set(ejecutar('docker','compose','config','--services').splitlines())
base=compose.read_text()
if servicios=={'db'} and not re.search(r'(?m)^  agent:',base):
    print('El agente anterior ya está retirado.')
    raise SystemExit(0)
comprobar(servicios=={'db','agent'},'La configuración de servicios es distinta de la prevista. No se modificó nada.')
bloque=re.search(r'(?ms)^  agent:[ \t]*\n.*?(?=^(?:[^ \t\n]|  [^ \t\n])|\Z)',base)
comprobar(bloque and 'build: .' in bloque[0] and 'volumes:' not in bloque[0], 'Servicio antiguo distinto del esperado.')
nuevo=base[:bloque.start()]+base[bloque.end():]
cambios={compose:nuevo.encode()}
for nombre in ['recuperar_publicacion.sh','procesar_buzon.sh','sharepoint_facturas.sh']:
    ruta=Path('scripts')/nombre
    if not ruta.exists(): continue
    texto=ruta.read_text()
    if nombre=='recuperar_publicacion.sh':
        texto=texto.replace('docker compose stop agent\n','')
    elif '--entrypoint python agent' in texto:
        # Conservar las utilidades puntuales sin arrancar el sondeo antiguo.
        texto=texto.replace('docker compose run --rm --no-deps','bash "$RAIZ/scripts/utilidad_bu.sh"').replace('--entrypoint python agent','--')
    if texto!=ruta.read_text():
        subprocess.run(['bash','-n'],input=texto,text=True,check=True)
        cambios[ruta]=texto.encode()
main=Path('app/main.py')
if main.exists() and 'run_once(settings)' in main.read_text() and 'settings.dry_run' in main.read_text():
    cambios[main]=b'"""El agente antiguo se ha retirado."""\nif __name__ == "__main__":\n    raise SystemExit("Usa bash scripts/procesar_buzones.sh desde el Mac.")\n'
# Quitar solo el indicador del agente retirado. No copiar secretos al respaldo.
limpio=re.sub(rb'(?m)^DRY_RUN=true[ \t]*(?:\r?\n|\Z)',b'',env.read_bytes())
with tempfile.NamedTemporaryFile(dir='.',suffix='.yml') as tmp:
    tmp.write(nuevo.encode());tmp.flush()
    comprobar(ejecutar('docker','compose','-f',tmp.name,'config','--services')=='db','No se pudo validar la configuración nueva.')
db=ejecutar('docker','compose','ps','-q','db')
comprobar(db,'PostgreSQL debe estar activo.')
respaldo=Path.home()/'Library'/'Application Support'/'bu-mail-automation'/datetime.datetime.now().strftime('antes-retirada-%Y%m%d-%H%M%S-%f')
respaldo.mkdir(mode=0o700,parents=True)
for ruta in cambios:
    comprobar(not ruta.is_symlink(),'Hay un enlace simbólico en el proyecto.')
    destino=respaldo/ruta
    destino.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(ruta,destino)
print('Respaldo del código en',respaldo,flush=True)
subprocess.run(['docker','compose','rm','--stop','--force','agent'],check=True)
try:
    for ruta,contenido in cambios.items():
        instalar(ruta,contenido)
    comprobar(ejecutar('docker','compose','config','--services')=='db','Queda otro servicio configurado.')
    comprobar(ejecutar('docker','compose','ps','-q','db')==db,'Cambió el contenedor de PostgreSQL.')
    if limpio!=env.read_bytes(): instalar(env,limpio)
except BaseException:
    for ruta in cambios:
        instalar(ruta,(respaldo/ruta).read_bytes())
    raise
print('Agente antiguo retirado. PostgreSQL sigue activo. Motor disponible: scripts/procesar_buzones.sh')
PY
