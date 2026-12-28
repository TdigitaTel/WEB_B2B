"""Actualiza solo las dos variables de modelo sin imprimir secretos."""
from pathlib import Path
import re, tempfile, os
root=Path(__file__).resolve().parents[1]
env=root/'.env'
if not env.is_file() or env.is_symlink():raise SystemExit('Se necesita un archivo .env local.')
if '# BU IA escalonada 1' not in (root/'scripts/procesar_buzones.sh').read_text():raise SystemExit('Instala primero el código.')
s=env.read_text()
for k,v in [('OPENAI_MODEL','gpt-5.4-mini'),('OPENAI_MODEL_FALLBACK','gpt-6.2-sol')]:
    p=r'(?m)^[ \t]*(?:export[ \t]+)?'+k+r'[ \t]*=.*$'
    if len(re.findall(p,s))>1:raise SystemExit('Clave duplicada en .env: '+k)
    s,n=re.subn(p,k+'='+v,s)
    if not n:s=s.rstrip('\n')+'\n'+k+'='+v+'\n'
with tempfile.NamedTemporaryFile(dir=root,delete=False,mode='w') as f:f.write(s)
os.replace(f.name,env)
print('OPENAI_MODEL=gpt-5.4-mini\nOPENAI_MODEL_FALLBACK=gpt-6.2-sol')
