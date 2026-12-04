'use client';
import {useEffect, useState} from 'react';
import {request} from './label-printing';

type Settings = {enabled:boolean; credentials_configured:boolean};
export default function ExitApiSettings(){
 const [data,setData]=useState<Settings|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 useEffect(()=>{request<Settings>('/api/v1/store/exit-api-settings').then(setData).catch(e=>setError(e.message))},[]);
 async function save(){if(!data)return;setBusy(true);setError('');try{setData(await request<Settings>('/api/v1/store/exit-api-settings','PUT',{enabled:!data.enabled}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <section><h2>Creación de pedidos en EXIT</h2><p>Elige cómo se envían los nuevos pedidos. Los pedidos anteriores mantienen su método de envío.</p>{error&&<p role="alert" className="error">{error}</p>}{data&&<><p>Estado: <strong>{data.enabled?'API EXIT activada':'Robot externo'}</strong></p>{!data.credentials_configured&&<p>Falta configurar la contraseña de la API en el servidor.</p>}<button type="button" className="primary" disabled={busy} onClick={save}>{data.enabled?'Usar robot externo':'Activar API EXIT'}</button><p>Si EXIT no confirma un envío, el pedido queda para revisión y no se envía de nuevo automáticamente.</p></>}</section>
}
