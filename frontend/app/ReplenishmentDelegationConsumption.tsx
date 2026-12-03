'use client';
import {useEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
type Item={delegation:string;name:string;sales_captured:boolean;gross_sales:number|null;returns:number|null;net_consumption:number|null;monthly_mean:number|null;days_with_sales:number|null;observed_days:number|null;stock:number|null;outgoing:number|null;available:number|null;status:string;months:{month:string;observed_days:number;sold:number;returned:number;consumption:number}[]};
type Comparison={sku:string;description:string;unit:string;window_start:string;window_end:string;captured_at:string|null;stock_history_available:boolean;items:Item[]};
const fmt=(n:number|null)=>n==null?'Sin datos':n.toLocaleString('es-ES',{maximumFractionDigits:3});
const day=(value:string)=>value.split('-').reverse().join('/');
const status=(item:Item)=>!item.sales_captured?'Histórico no incluido en esta captura':item.gross_sales===0?
 item.available==null?'Sin ventas; disponible sin datos':item.available<=0?'Sin ventas y sin disponible en la captura: revisar':'Sin ventas; con disponible en la captura':
 item.available==null?'Con ventas; disponible sin datos':item.available<=0?'Con ventas; sin disponible en la captura':'Con ventas; con disponible en la captura';
export default function ReplenishmentDelegationConsumption({endpoint,sku,onClose}:{endpoint:string;sku:string;onClose:()=>void}){
 const ref=useRef<HTMLDialogElement>(null),[data,setData]=useState<Comparison|null>(null),[error,setError]=useState(''),[attempt,setAttempt]=useState(0);
 useEffect(()=>{const dialog=ref.current;dialog?.showModal();return()=>dialog?.close()},[]);
 useEffect(()=>{const controller=new AbortController();setData(null);setError('');
  void(async()=>{try{const res=await fetch(endpoint,{credentials:'include',signal:controller.signal});if(res.status===401)window.dispatchEvent(new Event('session-expired'));
   const body=await res.json();if(!res.ok)throw Error(typeof body.detail==='string'?body.detail:'No se pudo cargar el consumo por delegación.');
   if(!Array.isArray(body.items)||!body.window_start||!body.window_end)throw Error('El servidor no ofrece todavía la comparación por delegación.');
   if(!controller.signal.aborted)setData(body);
  }catch(e){if(!controller.signal.aborted)setError(e instanceof Error?e.message:'No se pudo cargar la comparación.');}})();return()=>controller.abort();
 },[endpoint,attempt]);
 const months=[...new Set(data?.items.flatMap(item=>item.months.map(month=>month.month))||[])].sort();
 return createPortal(<dialog ref={ref} className="repl-dialog repl-consumption-comparison" aria-labelledby="repl-comparison-title" onCancel={event=>{event.preventDefault();onClose()}}>
 <header><div><small>{sku}</small><h2 id="repl-comparison-title">Consumo por delegación</h2>{data&&<p>{data.description}</p>}</div><button className="ghost" aria-label="Cerrar consumo por delegación" onClick={onClose}>×</button></header>
 {!data&&!error&&<p role="status">Cargando consumo y disponible guardados…</p>}
 {error&&<div role="alert"><p>{error}</p><button className="secondary" onClick={()=>setAttempt(n=>n+1)}>Reintentar</button></div>}
 {data&&<><p>Periodo común: <b>{day(data.window_start)} — {day(data.window_end)}</b>. Unidad: <b>{data.unit}</b>. Incluye Almeiras y las demás delegaciones capturadas, aunque estén ocultas por los filtros del resultado.</p>
 <p className="comparison-limits"><b>¿No se vende o faltaba material?</b> Esta captura no contiene el histórico diario de stock. Tener cero ventas y cero disponible es una señal para revisar, no confirma que se perdieran ventas por falta de stock. Tener stock en la captura tampoco demuestra que lo hubiera durante todo el periodo.</p>
 <p className="small">Stock consultado al calcular: {data.captured_at?new Date(data.captured_at).toLocaleString('es-ES',{timeZone:'Europe/Madrid'}):'Fecha no registrada'}. Son los datos guardados; no se consulta stock en vivo.</p>
 <div className="repl-daily"><table><caption>Consumo y disponibilidad por delegación · {data.unit}</caption><thead><tr><th>Delegación</th><th>Cons./mes</th><th>Vendido</th><th>Devuelto</th><th>Neto del periodo</th><th>Días con ventas / analizados</th><th>Stock capturado</th><th>Disponible capturado</th><th>Lectura orientativa</th></tr></thead><tbody>{data.items.map(item=><tr key={item.delegation} className={item.status==='NO_SALES_NO_AVAILABLE'?'needs-review':!item.sales_captured?'comparison-unknown':''}><th scope="row">{item.delegation} · {item.name}</th><td>{fmt(item.monthly_mean)}</td><td>{fmt(item.gross_sales)}</td><td>{fmt(item.returns)}</td><td>{fmt(item.net_consumption)}</td><td>{item.sales_captured?`${item.days_with_sales} / ${item.observed_days}`:'Sin datos'}</td><td>{fmt(item.stock)}</td><td>{fmt(item.available)}</td><td>{status(item)}</td></tr>)}</tbody></table></div>
 <p className="small">Cons./mes = (ventas − devoluciones) ÷ días reales del periodo × 30, incluyendo días sin ventas y conservando netos negativos. Es una media comparable para todas las delegaciones, independientemente de elegir media, mediana o moda para reponer. No cambia el cálculo guardado. Disponible capturado = máximo entre 0 y (stock − pendiente de servir, incluidos tránsitos salientes). No suma entradas futuras ni descuenta reservas propias.</p>
 <details><summary>Ver consumo neto por mes y delegación</summary><div className="repl-daily"><table><caption>Ventas menos devoluciones de cada mes · {data.unit}</caption><thead><tr><th>Mes</th>{data.items.map(item=><th key={item.delegation}>{item.delegation} · {item.name}</th>)}</tr></thead><tbody>{months.map(month=><tr key={month}><th scope="row">{month}</th>{data.items.map(item=>{const value=item.months.find(value=>value.month===month);return <td key={item.delegation}>{value?fmt(value.consumption):'Sin datos'}{value&&<small> · {value.observed_days} días</small>}</td>})}</tr>)}</tbody></table></div><p className="small">Cantidades reales de los días incluidos, sin extrapolar meses incompletos. No son existencias históricas. «Sin datos» no equivale a cero ventas.</p></details>
 </>}
 <footer><button className="primary" onClick={onClose}>Cerrar</button></footer></dialog>,document.body);
}
