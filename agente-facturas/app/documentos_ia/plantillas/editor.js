// Edición independiente de cabeceras y materiales. El diálogo nativo se
// abre sobre el informe; nunca desplaza ni sustituye la tabla de detalle.
const editoresInicializados = new WeakSet();
for (const boton of document.querySelectorAll('.boton-modificar')) {
    boton.addEventListener('click', evento => {
        evento.stopPropagation();
        let editor = document.getElementById(boton.dataset.editor);
        if (!editor) {
            const plantilla = document.getElementById('plantilla-' + boton.dataset.editor);
            if (!plantilla || !plantilla.content) return;
            document.body.appendChild(plantilla.content.cloneNode(true));
            editor = document.getElementById(boton.dataset.editor);
        }
        if (!editor) return;
        inicializarEditor(editor);
        if (window.location.protocol === 'file:') {
            const huella = editor.querySelector('input[name="sha"]').value;
            const linea = editor.querySelector('input[name="linea"]').value;
            // El HTML guardado no permite escribir en PostgreSQL.
            window.location.href = 'http://127.0.0.1:8765/#' + (linea ? 'detalle-' : 'documento-') + encodeURIComponent(huella);
            return;
        }
        // El diálogo está fuera de la tabla; permanece centrado aunque la
        // tabla principal tenga desplazamiento horizontal.
        editor.showModal();
        enfocarValor(editor);
    });
}

function enfocarValor(editor) {
    const campo = editor.querySelector('input[name="valor"]');
    const decision = editor.querySelector('.valor-decision');
    const tipo = editor.querySelector('.valor-tipo');
    if (!campo) return;
    if (decision && !decision.disabled) decision.focus();
    else if (tipo && !tipo.disabled) tipo.focus();
    else {
        campo.focus();
        campo.select();
    }
}

function inicializarEditor(editor) {
    // Solo los formularios abiertos por el usuario se incorporan al DOM activo.
    if (editoresInicializados.has(editor)) return;
    editoresInicializados.add(editor);
    const formulario = editor.querySelector('form');
    const campo = formulario.querySelector('select[name="campo"]');
    const valor = formulario.querySelector('input[name="valor"]');
    const decision = formulario.querySelector('.valor-decision');
    const tipo = formulario.querySelector('.valor-tipo');
    const restaurar = formulario.querySelector('.restaurar-tipo');
    const activarRestauracion = restaurar?.querySelector('input');
    const valorRestaurar = formulario.querySelector('.valor-restaurar');
    activarRestauracion?.addEventListener('change', () => {
        tipo.disabled = activarRestauracion.checked;
        valorRestaurar.disabled = !activarRestauracion.checked;
    });
    const ayudaTipo = formulario.querySelector('.ayuda-tipo');
    const error = formulario.querySelector('.error-modificacion');
    const ayuda = formulario.querySelector('.ayuda-valor');
    const guardar = formulario.querySelector('.guardar-modificacion');
    const cancelar = formulario.querySelector('.cancelar-modificacion');
    const cerrar = editor.querySelector('.cerrar-editor');
    let ocupado = false;
    let registrado = false;

    function mostrarError(mensaje) {
        error.textContent = mensaje;
        error.hidden = false;
    }

    function limpiarError() {
        error.hidden = true;
        error.textContent = '';
    }

    function ajustarCampo() {
        if (!campo) return;
        const opcion = campo.selectedOptions[0];
        const esDecision = opcion.dataset.modo === 'booleano';
        const esTipo = opcion.dataset.modo === 'tipo';
        valor.hidden = valor.disabled = esDecision || esTipo;
        valor.value = esDecision || esTipo ? '' : (opcion.dataset.valor || '');
        valor.inputMode = esDecision || esTipo ? 'text' : (opcion.dataset.modo || 'text');
        if (decision) {
            decision.hidden = decision.disabled = !esDecision;
            decision.value = opcion.dataset.valor === 'sí' ? 'sí' : 'no';
        }
        if (tipo) {
            tipo.hidden = tipo.disabled = !esTipo;
            tipo.value = esTipo ? opcion.dataset.valor || '' : '';
            if (restaurar) {
                restaurar.hidden = !esTipo;
                activarRestauracion.checked = false;
                valorRestaurar.disabled = true;
            }
        }
        if (ayudaTipo) ayudaTipo.hidden = !esTipo;
        ayuda.hidden = esDecision || esTipo || valor.inputMode !== 'decimal';
        limpiarError();
    }

    campo?.addEventListener('change', () => {
        ajustarCampo();
        enfocarValor(editor);
    });

    ajustarCampo();
    cancelar.addEventListener('click', () => { if (!ocupado) editor.close(); });
    cerrar.addEventListener('click', () => { if (!ocupado) editor.close(); });
    editor.addEventListener('cancel', evento => {
        if (ocupado) evento.preventDefault();
    });
    editor.addEventListener('close', () => {
        if (!registrado) ajustarCampo();
    });

    // El servidor valida y guarda la modificación. Las respuestas de error
    // se muestran aquí sin navegar ni perder el valor escrito por la persona.
    formulario.addEventListener('submit', async evento => {
        evento.preventDefault();
        if (ocupado || registrado) return;
        ocupado = true;
        guardar.disabled = cancelar.disabled = cerrar.disabled = true;
        const etiquetaOriginal = guardar.textContent;
        guardar.textContent = 'Guardando…';
        limpiarError();
        try {
            const respuesta = await fetch('/guardar', {
                method: 'POST',
                headers: {'Accept': 'application/json'},
                body: new URLSearchParams(new FormData(formulario))
            });
            const resultado = await respuesta.json();
            if (!respuesta.ok || !resultado.ok) {
                registrado = Boolean(resultado.guardado);
                mostrarError(resultado.mensaje || 'No se pudo completar la modificación.');
                return;
            }
            registrado = true;
            const destino = new URL(resultado.url, window.location.origin);
            if (new URLSearchParams(window.location.search).get('vista') === 'corroborar') destino.searchParams.set('vista', 'corroborar');
            destino.searchParams.set('v', Date.now().toString());
            window.location.assign(destino.href);
        } catch (fallo) {
            mostrarError('No se pudo confirmar el resultado. Recarga el informe antes de reintentar.');
        } finally {
            ocupado = false;
            cancelar.disabled = cerrar.disabled = false;
            guardar.disabled = registrado;
            guardar.textContent = etiquetaOriginal;
        }
    });
}

// Conciliación de lote: se inicia en el servidor y se consulta su estado.
// Nunca recarga la página mientras el usuario pueda estar modificando datos.
if (typeof document !== 'undefined' && typeof document.getElementById === 'function') {
    const formSync = document.getElementById('form-sync');
    if (formSync && formSync.id === 'form-sync') {
        const boton = document.getElementById('boton-sync');
        const estado = document.getElementById('estado-sync');
        const panel = document.getElementById('panel-estado-sync');
        const actualizar = document.getElementById('actualizar-informe-sync');
        let versionConsulta = 0;
        let seguimiento = false;
        let temporizador = null;
        function mostrarEnCurso() {
            if (panel) panel.hidden = false;
            boton.disabled = true;
            boton.textContent = 'Sincronizando…';
            actualizar.hidden = true;
            estado.textContent = 'Sincronización en segundo plano. Puedes seguir revisando y guardando documentos.';
        }
        async function consultar() {
            const version = ++versionConsulta;
            try {
                const respuesta = await fetch('/estado-sincronizacion', {cache: 'no-store', headers: {'Accept':'application/json'}});
                const datos = await respuesta.json();
                if (version !== versionConsulta) return;
                if (!respuesta.ok || !datos.ok) throw new Error('consulta');
                if (datos.en_curso) {
                    seguimiento = true;
                    mostrarEnCurso();
                    temporizador = window.setTimeout(consultar, 3000);
                    return;
                }
                boton.disabled = false;
                boton.textContent = 'Sincronizar SharePoint';
                if (seguimiento) {
                    seguimiento = false;
                    estado.textContent = datos.error || (datos.pendientes
                        ? 'Lote terminado. Quedan ' + datos.pendientes + ' PDF con cambios nuevos pendientes de sincronizar.'
                        : (datos.coincide ? 'Sincronización de cambios terminada.' : 'Sincronización terminada con diferencias.'));
                    // Los enlaces y recuentos corresponden al último informe
                    // generado; el usuario elige cuándo actualizar la vista.
                    estado.textContent += ' Actualiza el informe para consultar los enlaces y recuentos actuales.';
                    actualizar.hidden = false;
                }
            } catch (fallo) {
                if (version !== versionConsulta) return;
                if (seguimiento) {
                    estado.textContent = 'No se pudo consultar el progreso. Puedes volver a pulsar Sincronizar SharePoint; no inicia un segundo trabajo.';
                    boton.disabled = false;
                    boton.textContent = 'Sincronizar SharePoint';
                }
            }
        }
        formSync.addEventListener('submit', async (evento) => {
            evento.preventDefault();
            if (panel) panel.hidden = false;
            if (window.location.protocol === 'file:') {
                estado.textContent = 'Abre el informe desde localhost:8765 para sincronizar.';
                return;
            }
            ++versionConsulta; // descarta una respuesta anterior al inicio del lote
            if (temporizador !== null) window.clearTimeout(temporizador);
            mostrarEnCurso();
            try {
                const respuesta = await fetch('/sincronizar', {method:'POST',
                    headers:{'Accept':'application/json'},
                    body:new URLSearchParams(new FormData(formSync))});
                const datos = await respuesta.json();
                if (!respuesta.ok || !datos.ok) {
                    estado.textContent = datos.mensaje || 'No se pudo iniciar la sincronización.';
                    boton.disabled = false;
                    boton.textContent = 'Sincronizar SharePoint';
                    return;
                }
                seguimiento = true;
                await consultar();
            } catch (error) {
                estado.textContent = 'No se pudo confirmar el inicio. Vuelve a pulsar Sincronizar SharePoint; no se duplicará el trabajo.';
                boton.disabled = false;
                boton.textContent = 'Sincronizar SharePoint';
            }
        });
        // Si hubo una modificación mientras el lote estaba en ejecución, la
        // página se vuelve a abrir y recupera automáticamente el seguimiento.
        if (window.location.protocol !== 'file:') consultar();
    }
}
