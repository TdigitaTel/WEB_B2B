// Prueba de la interacción del HTML sin servidor ni navegador externo.
// Ejecutar desde cualquier directorio: node tests/test_filtros_informe.js
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

// Simulamos los elementos del informe y su estado. De este modo ejecutamos
// el mismo JavaScript usado en producción sin depender de un navegador.
function crearBoton() {
    let expandido = 'false';
    return {
        getAttribute: () => expandido,
        setAttribute: (_, valor) => { expandido = valor; },
        focus: () => {}
    };
}
const botonDetalle = crearBoton();
const botonDetalleProveedor = crearBoton();
function crearDetalle(textContent) {
    return {hidden: true, textContent, querySelectorAll: () => []};
}
const detalle = crearDetalle('TUBO de prueba');
const detalleProveedor = crearDetalle('CODO de prueba');
let pulsarFila;
let pulsarProveedor;
const tipos = [
    'factura_proveedor', 'albaran_proveedor', 'factura_propia',
    'albaran_propio', 'otro', 'pendiente'
];
const casillas = tipos.map(valor => ({
    value: valor,
    checked: ['factura_proveedor', 'albaran_proveedor', 'pendiente'].includes(valor),
    addEventListener: () => {}
}));
const filas = tipos.map(categoria => ({
    dataset: {
        categoria, grupo: 'grupo-' + categoria, numero: categoria === 'factura_proveedor' ? 'F-123' : 'A-' + categoria,
        proveedor: categoria === "factura_proveedor" ? "B12345678" : categoria === "albaran_proveedor" ? "B87654321" : "",
        pedidos: categoria === 'factura_proveedor' ? '6002411-6002416 | 6002411 | 6002416 | AL / 6.002.365 | 6002365'
            : categoria === 'albaran_proveedor' ? '6002411' : '',
        estado: ['pendiente','factura_propia'].includes(categoria) ? 'Incidencia' : 'Clasificado',
        atencion: ['pendiente','factura_propia'].includes(categoria) ? 'true' : 'false',
        detalle: categoria === 'factura_propia' ? 'materiales-1' : categoria === 'factura_proveedor' ? 'materiales-2' : undefined
    },
    textContent: categoria,
    hidden: false,
    classList: {toggle: () => {}},
    scrollIntoView: () => {},
    querySelector: () => categoria === 'factura_propia' ? botonDetalle : categoria === 'factura_proveedor' ? botonDetalleProveedor : null,
    addEventListener: (_, listener) => {
        if (categoria === 'factura_propia') pulsarFila = listener;
        if (categoria === 'factura_proveedor') pulsarProveedor = listener;
    }
}));
const grupos = tipos.map(categoria => {
    const boton = crearBoton();
    boton.addEventListener = (_, listener) => { boton.click = listener; };
    const contador = {textContent: ''};
    return {dataset: {grupo: 'grupo-' + categoria, total: '1'}, hidden: false,
        querySelector: consulta => consulta === '.abrir-proveedor' ? boton : contador};
});
const buscarNumero = {value: '', addEventListener: () => {}};
const columnas = {hidden: true};
const buscar = {value: '', addEventListener: () => {}};
const buscarPedido = {value: '', addEventListener: () => {}};
const proveedor = {value: "", addEventListener: () => {}};
const estado = {value: '', addEventListener: () => {}};
const contador = {textContent: ''};
const vacio = {hidden: true};
const elementos = {buscar, 'buscar-numero': buscarNumero, 'columnas-documentos': columnas, 'buscar-pedido': buscarPedido, proveedor, estado, contador, 'sin-resultados': vacio, 'materiales-1': detalle, 'materiales-2': detalleProveedor};
for (const id of ['procesado-desde','procesado-hasta','correo-desde','correo-hasta']) {
    elementos[id] = {value:'', addEventListener() {}};
}
elementos['incluir-sin-fecha'] = {checked:true, addEventListener() {}};
const documento = {
    getElementById: id => elementos[id] || null,
    querySelectorAll: selector => {
        if (selector === '#filas .grupo-proveedor') return grupos;
        if (selector === '.filtro-documento') return casillas;
        if (selector === '.documento-expandible') return [filas[0], filas[2]];
        if (selector === '#filas tr[data-estado]') return filas;
        return [];
    }
};
const contexto = vm.createContext({document: documento});
const rutaScript = path.join(__dirname, '../app/documentos_ia/plantillas/informe.js');
vm.runInContext(fs.readFileSync(rutaScript, 'utf8'), contexto);
proveedor.value = "B87654321";
vm.runInContext("filtrar()", contexto);
assert.strictEqual(filas[1].hidden, false);
assert.strictEqual(filas[0].hidden, true);
proveedor.value = "";
vm.runInContext("filtrar()", contexto);
grupos[1].querySelector(".abrir-proveedor").click();


function actualizarFiltros() {
    // Ejecuta el manejador que se activa con cualquier cambio de filtro.
    vm.runInContext('filtrar()', contexto);
}

assert.equal(contador.textContent, '3 de 6 documentos coincidentes');
assert(filas[2].hidden && filas[3].hidden && filas[4].hidden && filas[5].hidden);
assert(!grupos[0].hidden && grupos[2].hidden);
grupos[0].querySelector('.abrir-proveedor').click();
assert(!filas[0].hidden && !columnas.hidden);
grupos[0].querySelector('.abrir-proveedor').click();
assert(filas[0].hidden && columnas.hidden);

// Buscar número abre únicamente el grupo que contiene ese documento.
buscarNumero.value = 'f-123';
actualizarFiltros();
assert(!filas[0].hidden && grupos[1].hidden);
buscarNumero.value = '6002411';
actualizarFiltros();
assert(!vacio.hidden); // Un pedido no es un número de documento.
buscarNumero.value = '';
actualizarFiltros();

// Activar facturas propias y desplegar una línea.
casillas[2].checked = true;
actualizarFiltros();
assert.equal(contador.textContent, '4 de 6 documentos coincidentes');
grupos[2].querySelector('.abrir-proveedor').click();
pulsarFila({target: {closest: () => null}});
assert.equal(detalle.hidden, false);

// Al ocultar la fila deben ocultarse también sus materiales.
casillas[2].checked = false;
actualizarFiltros();
assert(filas[2].hidden && detalle.hidden);
casillas[2].checked = true;
actualizarFiltros();
assert(filas[2].hidden && detalle.hidden);
grupos[2].querySelector('.abrir-proveedor').click();

// Al reactivar el filtro, abrir de nuevo el diálogo.
pulsarFila({target: {closest: () => null}});
// Ver PDF no debe cerrar ni abrir el detalle.
pulsarFila({target: {closest: () => true}});
assert(!detalle.hidden);

// Abrir otra cabecera cierra la anterior y mantiene solo su propio detalle.
if (filas[0].hidden) grupos[0].querySelector('.abrir-proveedor').click();
pulsarProveedor({target: {closest: () => null}});
assert(detalle.hidden && !detalleProveedor.hidden);
pulsarFila({target: {closest: () => null}});
assert(!detalle.hidden && detalleProveedor.hidden);

// La búsqueda incluye materiales y se combina con las casillas.
buscar.value = 'tubo';
actualizarFiltros();
assert.equal(contador.textContent, '1 de 6 documentos coincidentes');

buscar.value = '';
estado.value = 'Incidencia';
actualizarFiltros();
assert.equal(contador.textContent, '2 de 6 documentos coincidentes');

casillas[2].checked = false;
casillas[5].checked = false;
actualizarFiltros();
assert.equal(contador.textContent, '0 de 6 documentos coincidentes');
assert(!vacio.hidden);

// La consulta de pedido no busca cualquier texto: contrasta los campos BU.
// Una referencia compuesta coincide con sus extremos y su forma literal.
estado.value = '';
casillas[5].checked = true;
buscarPedido.value = '6002411';
actualizarFiltros();
assert.equal(contador.textContent, '2 de 6 documentos coincidentes');
buscarPedido.value = '6002416';
actualizarFiltros();
assert.equal(contador.textContent, '1 de 6 documentos coincidentes');
buscarPedido.value = '6002411 - 6002416';
actualizarFiltros();
assert.equal(contador.textContent, '1 de 6 documentos coincidentes');
buscarPedido.value = '6002412';
actualizarFiltros();
assert.equal(contador.textContent, '0 de 6 documentos coincidentes');
for (const query of ['6002365', '6.002.365', 'AL/6002365', 'AL / 6.002.365']) {
    buscarPedido.value = query;
    actualizarFiltros();
    assert.equal(contador.textContent, '1 de 6 documentos coincidentes');
}
for (const query of ['6', '002', '365']) {
    buscarPedido.value = query;
    actualizarFiltros();
    assert.equal(contador.textContent, '0 de 6 documentos coincidentes');
}
filas[1].textContent += ' 6002370';
buscarPedido.value = '6002370';
actualizarFiltros();
assert.equal(contador.textContent, '0 de 6 documentos coincidentes');
buscarPedido.value = '6002411';
casillas[0].checked = false;
actualizarFiltros();
assert.equal(contador.textContent, '1 de 6 documentos coincidentes');

// Mostrar incidencias incluye las facturas propias que deban revisarse,
 // aunque su casilla estuviera desmarcada.
casillas[2].checked = false;
casillas[5].checked = false;
vm.runInContext('mostrarIncidencias()', contexto);
assert(casillas[2].checked && casillas[5].checked);
assert.equal(estado.value, 'Incidencia');
assert.equal(contador.textContent, '2 de 6 documentos coincidentes');
assert(!filas[2].hidden && !filas[5].hidden && filas[1].hidden);

// El filtro por duplicadas encuentra el PDF alternativo sin repetir la factura.
filas[0].dataset.estadosPdf = JSON.stringify({Clasificado: 1, Duplicado: 1});
filas[5].dataset.estadosPdf = JSON.stringify({'No identificada': 1});
estado.value = 'Duplicado';
vm.runInContext('activarCategoriasEstado(estado.value); filtrar()', contexto);
assert(!filas[0].hidden);
assert.equal(contador.textContent, '1 de 6 documentos coincidentes · 1 PDF del estado seleccionado');
estado.value = 'No identificada';
vm.runInContext('activarCategoriasEstado(estado.value); filtrar()', contexto);
assert(!filas[5].hidden && filas[0].hidden);
assert.equal(contador.textContent, '1 de 6 documentos coincidentes · 1 PDF del estado seleccionado');
vm.runInContext('mostrarIncidencias()', contexto);
assert(filas[5].hidden); // No identificadas no pertenece a Pendientes Revision.

console.log('Casillas, detalle exclusivo, consulta, navegación de incidencias y contador: OK');

filas[0].dataset.fechasPdf = JSON.stringify([{procesado:'2026-12-23', correo:['2026-12-21','2026-12-22']}]);
filas[1].dataset.fechasPdf = JSON.stringify([{procesado:'2026-12-10', correo:['2026-12-09']}]);
elementos['procesado-desde'].value = '2026-12-16';
elementos['correo-desde'].value = '2026-12-22';
elementos['correo-hasta'].value = '2026-12-23';
assert(vm.runInContext('coincideFechas(filas[0])', contexto));
assert(!vm.runInContext('coincideFechas(filas[1])', contexto));
filas[0].dataset.fechasPdf = JSON.stringify([{procesado:'2026-12-23',correo:[]}]);
assert(vm.runInContext('coincideFechas(filas[0])', contexto));
elementos['incluir-sin-fecha'].checked = false;
assert(!vm.runInContext('coincideFechas(filas[0])', contexto));
vm.runInContext('quitarFechas()', contexto);
assert(vm.runInContext('coincideFechas(filas[0])', contexto));
console.log('Fechas independientes y fechas desconocidas: OK');

// El acceso desde el resumen global debe incluir pendientes antiguos y
// contar sus dos PDF sin crear una segunda fila comercial.
filas[2].dataset.estadosPdf = JSON.stringify({Incidencia: 2});
filas[2].dataset.fechasPdf = JSON.stringify([{procesado:'2026-12-10',correo:['2026-12-09']}]);
elementos['procesado-desde'].value = '2026-12-16';
elementos['correo-desde'].value = '2026-12-16';
vm.runInContext('mostrarIncidencias()', contexto);
assert(!filas[2].hidden);
assert.equal(elementos['procesado-desde'].value, '');
assert.equal(contador.textContent, '1 de 6 documentos coincidentes · 2 PDF del estado seleccionado');
console.log('Pendientes globales: 1 documento y 2 PDF, sin limitar por fechas: OK');

// La sección de corroboración muestra solo procesados con avisos.
buscar.value = buscarNumero.value = buscarPedido.value = proveedor.value = estado.value = '';
filas.forEach(f => { f.dataset.corroborar = 'false'; });
filas[0].dataset.corroborar = 'true';
documento.querySelector = () => null;
const vista = vm.createContext({document: documento, window:{location:{search:'?vista=corroborar',hash:''}}, URLSearchParams});
vm.runInContext(fs.readFileSync(rutaScript, 'utf8'), vista);
assert.equal(contador.textContent, '1 de 6 documentos coincidentes');
assert.equal(filas[0].hidden, false);
assert(filas.slice(1).every(f => f.hidden));
console.log('Sección de procesados por corroborar: OK');
