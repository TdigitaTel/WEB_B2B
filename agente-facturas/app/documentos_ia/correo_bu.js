(()=>{
 const modal=document.createElement('dialog');
 modal.style.cssText='width:min(610px,85vw);max-height:75vh;overflow:auto;border:1px solid #bdd4d8;border-radius:12px;padding:20px;color:#192838';
 document.body.append(modal);
 function add(parent,tag,text){
   const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
 }
 const cerrar=add(modal,'button','Cerrar');
 cerrar.style.float='right';cerrar.onclick=()=>modal.close();
 add(modal,'h3','Correos de origen');
 const panel=add(modal,'div','');panel.style.overflowWrap='anywhere';
 let sec=0;
 for(const fila of document.querySelectorAll('tr[data-sha]')){
   const celda=fila.querySelector('td.numero-documento');if(!celda)continue;
   const boton=add(celda,'button','Ver correo');boton.type='button';
   boton.style.cssText='display:block;color:#126275;background:white;border:1px solid #97b6be;border-radius:5px;padding:4px 8px;cursor:pointer;margin-top:5px;font-weight:600';
   boton.onclick=async ev=>{
     ev.stopPropagation();const n=++sec;panel.textContent='Consultando…';modal.showModal();
     try{
       const ids=[...new Set([fila.dataset.sha,...(fila.dataset.versiones||'').split(' ')].filter(Boolean))];
       const r=await fetch('/correo-bu',{method:'POST',headers:{Accept:'application/json'},body:new URLSearchParams({token:'TOKEN_CORREO_BU',ids:ids.join(' ')})});
       const data=await r.json();if(n!==sec)return;
       if(!r.ok)throw Error();
       panel.textContent=data.length?'':'Sin correo asociado a este documento.';
       for(const c of data){
         const box=add(panel,'section','');box.style.cssText='border-top:1px solid #cee1e4;padding:12px 0';
         add(box,'small',[c.buzon,c.fecha?new Date(c.fecha).toLocaleString('es-ES',{timeZone:'Europe/Madrid'}):'',c.archivo].filter(Boolean).join(' · '));
         add(box,'div','Asunto · '+c.asunto).style.cssText='font-weight:bold;margin:8px 0';
         add(box,'p',c.resumen).style.cssText='display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;line-height:1.4;max-height:2.8em;margin:0';
       }
     }catch{if(n===sec)panel.textContent='No se pudo consultar el correo. Recarga el informe y comprueba la conexión.';}
   };
 }
})();
