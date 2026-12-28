from pathlib import Path
import shutil
cambios={}
def parche(nombre,antes,despues):
    p=Path('app/documentos_ia')/nombre
    s=p.read_text()
    if 'from .productos_qp import' in s:return
    if s.count(antes)!=1:raise SystemExit('Versión incompatible: '+nombre)
    nuevo=s.replace(antes,despues)
    compile(nuevo,str(p),'exec')
    cambios[p]=nuevo
parche('lectura_pdf.py','    return texto, metodo','    from .productos_qp import ampliar\n    return ampliar(ruta,texto), metodo')
parche('cabeceras.py','                        resultado = extraer_resultado_visual(datos, texto)','''                        resultado = extraer_resultado_visual(datos, texto)
                        from .productos_qp import corregir
                        corregir(resultado,texto)''')
parche('memoria_proveedores.py','    nifs = nif_en_texto(texto)\n    externos = nifs - {NIF_PROPIO}', '''    from .productos_qp import perfil as perfil_qp
    qp=perfil_qp(texto)
    if qp:return qp
    nifs = nif_en_texto(texto)
    externos = nifs - {NIF_PROPIO}''')
for p,nuevo in cambios.items():
    shutil.copy2(p,p.with_suffix('.py.antes-qp'))
    tmp=p.with_suffix('.py.tmp')
    tmp.write_text(nuevo)
    tmp.replace(p)
print('Perfil Productos QP instalado')
