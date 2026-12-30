;(() => {
 if(typeof document.querySelectorAll!=='function')return;
 for(const b of document.querySelectorAll('button.bu-corrobora')){
  b.addEventListener('click',ev=>{
   ev.stopPropagation();
   if(location.protocol==='file:'){alert('Abre el informe en localhost:8765 para guardar.');return;}
   const modal=document.createElement('dialog');
   modal.style.cssText='max-width:92vw;width:670px;border:1px solid #c5d3d9;border-radius:14px;padding:20px;color:#182537';
   document.body.append(modal);
   modal.addEventListener('close',()=>modal.remove());
   function add(parent,tag,text){
    const e=document.createElement(tag);e.textContent=text;parent.append(e);return e;
   }
   function btn(p,t,fn){
    const a=add(p,'button',t);a.type='button';a.onclick=fn;
    a.style.cssText='cursor:pointer;background:#136073;color:white;padding:7px 12px;border:0;border-radius:6px;font-weight:bold';
   }
   add(modal,'h3','Corroborar · '+b.dataset.doc);
   add(modal,'p','Comprueba los valores con este PDF. Puedes confirmar cada dato o todos los indicados a la vez.');
   const panel=add(modal,'div','');panel.style.cssText='max-height:47vh;overflow:auto';
   const opciones=JSON.parse(b.dataset.opciones);
   opciones.forEach(([et,v,ok],i)=>{
    const row=add(panel,'div','');row.style.cssText='display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;border-top:1px solid #ddd';
    const label=add(row,'div',et);label.style.overflowWrap='anywhere';
    add(label,'strong',v).style.cssText='color:#af1827;display:block';
    if(ok)btn(row,'Corroborar',()=>guardar(String(i)));
    else add(row,'small','Usa Modificar para corregirlo');
   });
   const error=add(modal,'p','');error.setAttribute('role','alert');error.style.color='#af1827';
   const pie=add(modal,'div','');pie.style.cssText='display:flex;justify-content:flex-end;gap:12px';
   btn(pie,'Cancelar',()=>modal.close());
   const n=opciones.filter(x=>x[2]).length;
   if(n)btn(pie,'Corroborar todo ('+n+')',()=>guardar('todo'));
   async function guardar(valor){
    const token=document.querySelector('input[name="token"]');
    if(!token){error.textContent='Recarga el informe en localhost.';return;}
    modal.querySelectorAll('button').forEach(x=>x.disabled=true);
    error.textContent='Guardando…';
    try{
     const r=await fetch('/guardar',{method:'POST',headers:{Accept:'application/json'},body:new URLSearchParams({campo:'corroborar_bu',valor,sha:b.dataset.shaBu,firma:b.dataset.firma,token:token.value})});
     const data=await r.json();
     if(!r.ok||!data.ok)throw Error(data.mensaje||'Recarga el informe.');
     const destino=new URL(data.url,location.origin);
     if(new URLSearchParams(location.search).get('vista')==='corroborar')destino.searchParams.set('vista','corroborar');
     location.assign(destino.href);
    }catch(e){error.textContent=e.message;modal.querySelectorAll('button').forEach(x=>x.disabled=false);}
   }
   modal.showModal();
  });
 }
})();
