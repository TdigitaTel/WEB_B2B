"""Punto de entrada del clasificador documental.

Ejecutar desde la raíz del proyecto:
    python -m app.clasificar_documentos_ia

Las actividades se encuentran separadas en app/documentos_ia/.
El flujo completo de correo y clasificación se coordina en
scripts/procesar_buzon.sh. No hay lógica fiscal ni de IA en este archivo.
"""

from app.documentos_ia.pipeline import main, procesar


if __name__ == "__main__":
    main()
