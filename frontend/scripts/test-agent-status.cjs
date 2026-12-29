const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
const {JSDOM} = require('jsdom');
const dom = new JSDOM('<div id="root"></div>', {url:'https://example.test', pretendToBeVisual:true});
for (const key of ['window','document','HTMLElement','Event','CustomEvent']) global[key] = dom.window[key];
global.IS_REACT_ACT_ENVIRONMENT = true;
const timers = new Map(); let timerId = 0;
window.setInterval = fn => {timers.set(++timerId, fn); return timerId;};
window.clearInterval = id => timers.delete(id);
for (const ext of ['.ts','.tsx']) require.extensions[ext] = (m,f) => m._compile(ts.transpileModule(fs.readFileSync(f,'utf8'), {compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText,f);
const React = require('react');
const {createRoot} = require('react-dom/client');
const AgentSettings = require('../app/AgentSettings.tsx').default;
let estado = {ok:true,token:'prueba',activa:false,intervalo_minutos:60,en_curso:true,fecha_desde:null,fecha_hasta:null,ultimo_codigo:null,ultima_ejecucion:null,servicio_configurado:true};
let log = 'Primera línea'; let fallar = false; let consultasLog = 0;
global.fetch = async url => {
  if (String(url).endsWith('/control-agente')) {
    if (fallar) return {ok:false,json:async()=>({detail:'Conexión interrumpida'})};
    return {ok:true,json:async()=>({...estado})};
  }
  if (String(url).endsWith('/registro-agente')) {consultasLog++; return {ok:true,text:async()=>log};}
  throw Error('Solicitud inesperada');
};
const root = createRoot(document.getElementById('root'));
(async()=>{
  await React.act(async()=>{root.render(React.createElement(AgentSettings,{active:true}));});
  assert.match(document.body.textContent,/Estado del proceso:\s*En ejecución/);
  const detalle = document.querySelector('details');
  await React.act(async()=>{detalle.open=true; detalle.dispatchEvent(new Event('toggle'));});
  assert.match(detalle.textContent,/Primera línea/);
  assert.ok(consultasLog >= 1);
  log = 'Primera línea\nSegunda línea';
  await React.act(async()=>{for(const tick of [...timers.values()]) tick();});
  assert.match(detalle.textContent,/Segunda línea/);
  estado = {...estado,en_curso:false,ultimo_codigo:0};
  const consultar = [...document.querySelectorAll('button')].find(b=>b.textContent.includes('Consulta de estado'));
  await React.act(async()=>{consultar.click();});
  assert.match(document.body.textContent,/Estado del proceso:\s*Finalizado correctamente/);
  assert.match(document.body.textContent,/Última consulta:/);
  fallar = true;
  await React.act(async()=>{consultar.click();});
  assert.match(document.body.textContent,/estado mostrado puede estar desactualizado/i);
  await React.act(async()=>root.unmount());
  assert.equal(timers.size,0);
  dom.window.close();
  console.log('Estado y registro en directo: correcto');
})().catch(error=>{console.error(error);process.exitCode=1;dom.window.close();});
