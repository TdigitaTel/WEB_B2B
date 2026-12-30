// Prueba la interacción del modal sin navegador ni servidores externos.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function elemento(extra = {}) {
    return Object.assign({
        listeners: {},
        addEventListener(tipo, fn) { this.listeners[tipo] = fn; },
        focus() {},
        select() {},
        hidden: false,
        value: '',
        disabled: false
    }, extra);
}

async function probar() {
    const campo = elemento({selectedOptions: [{dataset: {valor: '40,00', modo: 'decimal'}}]});
    const valor = elemento({value: '40,00', inputMode: 'decimal'});
    const decision = elemento({hidden: true, disabled: true});
    const tipo = elemento({hidden: true, disabled: true});
    const ayudaTipo = elemento({hidden: true});
    const error = elemento({hidden: true});
    const ayuda = elemento();
    const guardar = elemento();
    const cancelar = elemento();
    const cerrar = elemento();
    const formulario = elemento({
        querySelector(selector) {
            return {'select[name="campo"]': campo, 'input[name="valor"]': valor,
                '.valor-decision': decision, '.valor-tipo': tipo, '.ayuda-tipo': ayudaTipo,
                '.error-modificacion': error, '.ayuda-valor': ayuda,
                '.guardar-modificacion': guardar, '.cancelar-modificacion': cancelar}[selector];
        }
    });
    let abierto = false;
    const dialogo = elemento({
        showModal() { abierto = true; },
        close() { abierto = false; this.listeners.close(); },
        querySelector(selector) {
            return {'form': formulario, '.cerrar-editor': cerrar, 'input[name="valor"]': valor, '.valor-decision': decision, '.valor-tipo': tipo}[selector];
        }
    });
    const boton = elemento({dataset: {editor: 'editar-linea-1-1'}});
    let destino = '';
    let resultado = {ok: false, mensaje: 'Introduce un número válido.'};
    const contexto = vm.createContext({
        document: {
            querySelectorAll(selector) {
                return selector === '.boton-modificar' ? [boton] : [dialogo];
            },
            getElementById() { return dialogo; }
        },
        window: {location: {protocol: 'http:', origin: 'http://localhost:8765',
            assign(url) { destino = url; }}},
        URL, URLSearchParams, Date,
        FormData: class { constructor() { return [['valor', !tipo.disabled ? tipo.value : valor.disabled ? decision.value : valor.value]]; } },
        async fetch(url, opciones) {
            assert.equal(url, '/guardar');
            assert.equal(opciones.headers.Accept, 'application/json');
            assert.equal(opciones.body.get('valor'), !tipo.disabled ? tipo.value : valor.disabled ? decision.value : valor.value);
            return {ok: resultado.ok, json: async () => resultado};
        }
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/documentos_ia/plantillas/editor.js'), 'utf8'), contexto);
    boton.listeners.click({stopPropagation() {}});
    assert(abierto, 'abre un diálogo, no el detalle');
    valor.value = 'cuarenta';
    await formulario.listeners.submit({preventDefault() {}});
    assert(abierto && !error.hidden && valor.value === 'cuarenta');
    assert.equal(destino, '');
    assert(!guardar.disabled);
    campo.selectedOptions = [{dataset: {valor:'no', modo:'booleano'}}];
    campo.listeners.change();
    assert(valor.hidden && valor.disabled && !decision.hidden && !decision.disabled);
    assert.equal(decision.value, 'no');
    decision.value = 'sí';
    campo.selectedOptions = [{dataset: {valor:'factura', modo:'tipo'}}];
    campo.listeners.change();
    assert(valor.hidden && valor.disabled && decision.disabled && !tipo.hidden && !tipo.disabled);
    assert(!ayudaTipo.hidden);
    assert.equal(tipo.value, 'factura');
    tipo.value = 'otro';
    resultado = {ok: true, url: '/?guardado=1#detalle-huella'};
    await formulario.listeners.submit({preventDefault() {}});
    assert(guardar.disabled);
    assert(destino.startsWith('http://localhost:8765/?guardado=1&v='));
    assert(destino.endsWith('#detalle-huella'));
    console.log('Modal: apertura, error in situ, guardado y regreso al detalle: OK');
}

async function probarSync() {
    const form = elemento({id:'form-sync'});
    const boton = elemento();
    const estado = elemento();
    const panel = elemento({hidden:true});
    const actualizar = elemento({hidden:true});
    const elementos = {'form-sync':form,'boton-sync':boton,'estado-sync':estado,'panel-estado-sync':panel,'actualizar-informe-sync':actualizar};
    let estadoRemoto = {ok:true,en_curso:false,pendientes:2};
    let siguiente = null;
    let peticiones = 0;
    const contexto = vm.createContext({
        document:{querySelectorAll:()=>[],getElementById:id=>elementos[id]},
        window:{location:{protocol:'http:',assign(){throw new Error('No debe navegar');}},
                setTimeout(fn){siguiente=fn; return 1;},clearTimeout(){siguiente=null;}},
        URLSearchParams, FormData:class {constructor(){return [['token','prueba']];}},
        async fetch(url) {
            if (url === '/sincronizar') {
                peticiones++;
                estadoRemoto={ok:true,en_curso:true,pendientes:2};
                return {ok:true,json:async()=>({ok:true,iniciada:true})};
            }
            return {ok:true,json:async()=>estadoRemoto};
        }
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/documentos_ia/plantillas/editor.js'),'utf8'),contexto);
    await form.listeners.submit({preventDefault(){}});
    assert.equal(peticiones,1);
    assert(!panel.hidden && boton.disabled && estado.textContent.includes('segundo plano'));
    assert(siguiente);
    estadoRemoto={ok:true,en_curso:false,pendientes:1,coincide:false};
    await siguiente();
    assert(!boton.disabled && !actualizar.hidden);
    assert(estado.textContent.includes('1 PDF'));
    console.log('Sincronización: petición de lote, seguimiento y fin sin navegar: OK');
}

probar().then(probarSync).catch(error => { console.error(error); process.exitCode = 1; });
