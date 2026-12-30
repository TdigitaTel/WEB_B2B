const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('typescript');
require.extensions['.tsx'] = (m,f) => m._compile(ts.transpileModule(fs.readFileSync(f,'utf8'), {compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,esModuleInterop:true}}).outputText,f);
const React = require('react');
const {renderToStaticMarkup} = require('react-dom/server');
const Agents = require('../app/Agents.tsx').default;
const original = React.useState;
try {
  React.useState = () => ['documentos', () => {}];
  const documentos = renderToStaticMarkup(React.createElement(Agents));
  assert.match(documentos, /Procesados por corroborar/);
  assert.match(documentos, /src="\/api\/v1\/store\/agents\/documentos\/"/);
  React.useState = () => ['corroborar', () => {}];
  const revision = renderToStaticMarkup(React.createElement(Agents));
  assert.match(revision, /src="\/api\/v1\/store\/agents\/documentos\/\?vista=corroborar"/);
  assert.match(revision, /aria-pressed="true"/);
  console.log('Menú de documentos por corroborar: correcto');
} finally { React.useState = original; }
