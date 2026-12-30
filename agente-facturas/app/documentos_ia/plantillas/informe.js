// Interacción del informe local: filtros y apertura inmediata de materiales.
// El detalle es una fila inmediatamente debajo de su documento.
const buscar = document.getElementById('buscar');
const buscarNumero = document.getElementById('buscar-numero');
const buscarPedido = document.getElementById('buscar-pedido');
const estado = document.getElementById('estado');
const proveedor = document.getElementById('proveedor');
const fechasFiltro = ['procesado-desde', 'procesado-hasta', 'correo-desde', 'correo-hasta'].map(id => document.getElementById(id));
const incluirSinFecha = document.getElementById('incluir-sin-fecha');
function enRango(dia, desde, hasta) {
    if (!desde && !hasta) return true;
    if (!dia) return Boolean(incluirSinFecha?.checked);
    return (!desde || dia >= desde) && (!hasta || dia <= hasta);
}
function coincideFechas(fila) {
    const [pd, ph, cd, ch] = fechasFiltro.map(f => f?.value || '');
    if (!fila.dataset.fechasPdf) return true;
    const versiones = JSON.parse(fila.dataset.fechasPdf);
    return versiones.some(v => enRango(v.procesado, pd, ph) &&
        (v.correo.length ? v.correo.some(dia => enRango(dia, cd, ch)) : enRango('', cd, ch)));
}
function quitarFechas() {
    fechasFiltro.forEach(f => { if (f) f.value = ''; });
}
for (const campoFecha of fechasFiltro) campoFecha?.addEventListener('change', () => filtrar());
incluirSinFecha?.addEventListener('change', () => filtrar());
document.getElementById('todas-fechas')?.addEventListener('click', () => { quitarFechas(); filtrar(); });
const casillas = [...document.querySelectorAll('.filtro-documento')];
const filas = [...document.querySelectorAll('#filas tr[data-estado]')];
const vistaCorroborar = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('vista') === 'corroborar';

// Los grupos se mantienen plegados hasta que el usuario los abra o busque.
const grupos = [...document.querySelectorAll('#filas .grupo-proveedor')];
const gruposPorId = new Map(grupos.map(grupo => [grupo.dataset.grupo, grupo]));
const columnas = document.getElementById('columnas-documentos');

function abrirGrupo(grupo, abierto) {
    grupo.querySelector('.abrir-proveedor').setAttribute('aria-expanded', String(abierto));
}

function grupoAbierto(grupo) {
    return grupo.querySelector('.abrir-proveedor').getAttribute('aria-expanded') === 'true';
}

// Ignora las mayúsculas y los acentos al buscar.
function normalizar(texto) {
    return texto.toLocaleLowerCase('es').normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}

// Obtiene únicamente las categorías marcadas por el usuario.
// Desmarcar todas las casillas oculta todas las filas; no las elimina.
function categoriasSeleccionadas() {
    return new Set(casillas.filter(casilla => casilla.checked).map(casilla => casilla.value));
}

// Normaliza una referencia para comparar pedidos completos, ignorando
// mayúsculas y espacios alrededor de separadores, sin eliminar los ceros.
function normalizarPedido(referencia) {
    return normalizar(referencia.trim()).replace(/\s*([-\/])\s*/g, '$1')
        .replace(/(^|[^\d.])(6\d{3}\.\d{3}|\d{1,3}(?:\.\d{3})+)(?![\d.])/g,
            (_, prefijo, numero) => prefijo + numero.replace(/\./g, ''));
}

// Consulta las referencias impresas y los candidatos extraídos del PDF.
// Por ejemplo, 6002411-6002416 permite consultar cualquiera de sus dos
// extremos, pero no un número intermedio que no aparezca en el documento.
function coincidePedido(fila, consultaPedido) {
    if (!consultaPedido) return true;
    const referencias = (fila.dataset.pedidos || '').split('|');
    return referencias.some(referencia => normalizarPedido(referencia) === consultaPedido);
}

// Cada fila comercial puede representar varios archivos con estados distintos.
function pdfPorEstado(fila, estadoElegido) {
    if (!fila.dataset.estadosPdf) return !estadoElegido || fila.dataset.estado === estadoElegido ? 1 : 0;
    const estados = JSON.parse(fila.dataset.estadosPdf);
    return estadoElegido ? (estados[estadoElegido] || 0) : Object.values(estados).reduce((a,b) => a+b, 0);
}

function activarCategoriasEstado(estadoElegido) {
    if (!estadoElegido) return;
    const categorias = new Set(filas.filter(f => pdfPorEstado(f, estadoElegido) > 0).map(f => f.dataset.categoria));
    for (const casilla of casillas) {
        if (categorias.has(casilla.value)) casilla.checked = true;
    }
}

// Combina las casillas con la búsqueda general, pedido y estado.
// Si se oculta una cabecera, también se oculta su detalle de materiales.
function filtrar(abrirCoincidencias = true) {
    const consulta = normalizar(buscar.value.trim());
    const numero = normalizar(buscarNumero.value.trim());
    const consultaPedido = normalizarPedido(buscarPedido.value);
    const categorias = categoriasSeleccionadas();
    const busquedaActiva = Boolean(vistaCorroborar || consulta || numero || consultaPedido || estado.value || proveedor.value);
    const coincidencias = new Map(grupos.map(g => [g.dataset.grupo, []]));
    let visibles = 0;
    let pdfVisibles = 0;
    for (const fila of filas) {
        let texto = '';
        if (consulta) {
            const detalle = document.getElementById(fila.dataset.detalle);
            const materiales = detalle ? [...detalle.querySelectorAll('.linea-material')] : [];
            const textoDetalle = materiales.length ? materiales.map(l => l.textContent).join(' ')
                : (detalle ? detalle.textContent : '');
            texto = fila.textContent + ' ' + (fila.dataset.archivo || '') + textoDetalle;
        }
        const coincide = (!consulta || normalizar(texto).includes(consulta))
            && (!vistaCorroborar || fila.dataset.corroborar === 'true')
            && (!numero || normalizar(fila.dataset.numero || '').includes(numero))
            && categorias.has(fila.dataset.categoria)
            && pdfPorEstado(fila, estado.value) > 0
            && (!proveedor.value || fila.dataset.proveedor === proveedor.value)
            && coincidePedido(fila, consultaPedido) && coincideFechas(fila);
        fila.dataset.coincide = String(coincide);
        if (coincide) {
            visibles++;
            pdfVisibles += pdfPorEstado(fila, estado.value);
            coincidencias.get(fila.dataset.grupo).push(fila);
        }
    }
    for (const grupo of grupos) {
        const miembros = coincidencias.get(grupo.dataset.grupo);
        grupo.hidden = miembros.length === 0;
        if (grupo.hidden) abrirGrupo(grupo, false);
        else if (busquedaActiva && abrirCoincidencias) abrirGrupo(grupo, true);
        // Un adjunto repetido conserva su fila, sin incrementar el contador.
        const cantidad = new Set(miembros.map(f => f.dataset.sha || f)).size;
        const total = Number(grupo.dataset.total);
        grupo.querySelector('.contador-grupo').textContent =
            (cantidad === total ? total : cantidad + ' de ' + total)
            + (total === 1 ? ' documento' : ' documentos');
    }
    let algunaAbierta = false;
    for (const fila of filas) {
        const grupo = gruposPorId.get(fila.dataset.grupo);
        const mostrar = fila.dataset.coincide === 'true' && grupoAbierto(grupo);
        fila.hidden = !mostrar;
        algunaAbierta ||= mostrar;
        if (!mostrar) {
            establecerDetalle(fila, false);
        }
    }
    columnas.hidden = !algunaAbierta;
    document.getElementById('contador').textContent =
        visibles + ' de ' + filas.length + ' documentos coincidentes'
        + (estado.value && filas.some(f => f.dataset.estadosPdf) ? ' · ' + pdfVisibles + ' PDF del estado seleccionado' : '');
    document.getElementById('sin-resultados').hidden = visibles !== 0;
}

for (const grupo of grupos) {
    grupo.querySelector('.abrir-proveedor').addEventListener('click', () => {
        abrirGrupo(grupo, !grupoAbierto(grupo));
        filtrar(false);
    });
}

// Sincroniza el estado accesible, el resaltado de la cabecera y el panel.
function establecerDetalle(fila, abierto) {
    const detalle = document.getElementById(fila.dataset.detalle);
    if (!detalle) return;
    const boton = fila.querySelector('.abrir-detalle');
    const mostrar = abierto && !fila.hidden;
    boton.setAttribute('aria-expanded', String(mostrar));
    fila.classList.toggle('expandida', mostrar);
    detalle.hidden = !mostrar;
}

// Solo se abre un documento cada vez. Al cambiar de factura, cerrar el
// anterior evita mezclar sus materiales con la cabecera de la nueva.
function abrirDetalle(fila) {
    for (const otra of filas) {
        if (otra !== fila) establecerDetalle(otra, false);
    }
    establecerDetalle(fila, true);
}

function alternarDetalle(fila) {
    const boton = fila.querySelector('.abrir-detalle');
    if (boton.getAttribute('aria-expanded') === 'true') {
        establecerDetalle(fila, false);
    } else {
        abrirDetalle(fila);
    }
}

// La lista de incidencias puede incluir documentos de tipos inicialmente
// desmarcados. Selecciona solo las categorías necesarias para localizarlos.
function mostrarEstado(estadoElegido) {
    buscar.value = '';
    buscarNumero.value = '';
    buscarPedido.value = '';
    estado.value = estadoElegido;
    if (proveedor) proveedor.value = '';
    activarCategoriasEstado(estadoElegido);
    filtrar();
}

function mostrarIncidencias() {
    // El panel superior resume todas las fechas, no solo el rango inicial.
    quitarFechas();
    mostrarEstado('Incidencia');
}

function irAIncidencia(fila, estadoAtencion) {
    const panel = document.getElementById('panel-incidencias');
    if (panel) panel.open = false;
    quitarFechas();
    mostrarEstado(estadoAtencion || fila.dataset.estado);
    fila.scrollIntoView({block: 'center', behavior: 'smooth'});
    if (fila.dataset.detalle) abrirDetalle(fila);
}

buscar.addEventListener('input', () => filtrar());
buscarNumero.addEventListener('input', () => filtrar());
buscarPedido.addEventListener('input', () => filtrar());
estado.addEventListener('change', () => { activarCategoriasEstado(estado.value); filtrar(); });
if (proveedor) proveedor.addEventListener('change', () => filtrar());
for (const casilla of casillas) {
    casilla.addEventListener('change', () => filtrar());
}

for (const fila of document.querySelectorAll('.documento-expandible')) {
    fila.addEventListener('click', evento => {
        // El enlace al PDF conserva su acción y no abre el detalle.
        if (evento.target.closest('a, .boton-modificar, .lista-pedidos')) return;
        alternarDetalle(fila);
    });
}

const verIncidencias = document.getElementById('ver-incidencias');
if (verIncidencias) {
    verIncidencias.addEventListener('click', mostrarIncidencias);
}
for (const enlace of document.querySelectorAll('.ir-incidencia')) {
    enlace.addEventListener('click', evento => {
        evento.preventDefault();
        const fila = document.getElementById(enlace.dataset.documento);
        if (fila) irAIncidencia(fila, enlace.dataset.estadoAtencion);
    });
}
for (const cerrar of document.querySelectorAll('.cerrar-detalle')) {
    cerrar.addEventListener('click', () => {
        const fila = document.getElementById(cerrar.dataset.documento);
        if (fila) {
            establecerDetalle(fila, false);
            fila.querySelector('.abrir-detalle').focus({preventScroll: true});
        }
    });
}

// El panel se ajusta al ancho visible del contenedor, que puede ser menor
// que la tabla principal. ResizeObserver conserva el ancho al redimensionar.
const contenedorTabla = document.querySelectorAll('.scroll')[0];
if (contenedorTabla) {
    const ajustarAncho = () => contenedorTabla.style.setProperty(
        '--ancho-detalle', contenedorTabla.clientWidth + 'px');
    ajustarAncho();
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(ajustarAncho).observe(contenedorTabla);
}

if (vistaCorroborar) {
    quitarFechas();
    for (const casilla of casillas) casilla.checked = true;
    const listado = document.getElementById('revisiones-tipificadas');
    if (listado) listado.open = true;
    const encabezado = document.querySelector('h1');
    if (encabezado) encabezado.textContent = 'Procesados por corroborar';
}
// Mantiene el contador y la vista sincronizados con las casillas al abrir.
filtrar();

// Al regresar de la revisión de una línea, abre de nuevo su documento,
// aunque el filtro predeterminado oculte su categoría.
if (typeof window !== 'undefined' && /^#(?:detalle|documento)-/.test(window.location.hash)) {
    const abrirMateriales = window.location.hash.startsWith('#detalle-');
    const huella = window.location.hash.replace(/^#(?:detalle|documento)-/, '');
    const fila = filas.find(f => f.dataset.estado !== 'Duplicado' &&
        (f.dataset.sha === huella || (f.dataset.versiones || '').split(' ').includes(huella)));
    if (fila) {
        if (!coincideFechas(fila)) quitarFechas();
        for (const casilla of casillas) {
            if (casilla.value === fila.dataset.categoria) casilla.checked = true;
        }
        abrirGrupo(gruposPorId.get(fila.dataset.grupo), true);
        filtrar(false);
        if ((abrirMateriales || fila.dataset.sha !== huella) && fila.dataset.detalle) abrirDetalle(fila);
        if (fila.dataset.sha !== huella) {
            const detalle = document.getElementById(fila.dataset.detalle);
            const comparacion = detalle?.querySelector('.comparacion-versiones');
            if (comparacion) comparacion.open = true;
        }
        fila.scrollIntoView({block: 'start', inline: 'nearest'});
        if (new URLSearchParams(window.location.search).has('guardado')) {
            const mensaje = document.createElement('span');
            mensaje.className = 'cambio-guardado';
            mensaje.textContent = 'Cambio guardado';
            fila.querySelector('.numero-documento')?.appendChild(mensaje);
        }
    }
}
