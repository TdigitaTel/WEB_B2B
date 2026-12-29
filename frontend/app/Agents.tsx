"use client";

import {useCallback, useEffect, useState} from "react";

type Estado = {ok:boolean; token:string; activa:boolean; intervalo_minutos:number; en_curso:boolean;
  ultimo_codigo:number|null; ultima_ejecucion:string|null; servicio_configurado:boolean; mensaje?:string; error?:string|null};
const base = "/api/v1/store/agents/documentos";

export default function Agents() {
  const [estado, setEstado] = useState<Estado|null>(null);
  const [activa, setActiva] = useState(false);
  const [intervalo, setIntervalo] = useState(60);
  const [fecha, setFecha] = useState("");
  const [mensaje, setMensaje] = useState("");
  const [registro, setRegistro] = useState<string|null>(null);
  const [ocupado, setOcupado] = useState(false);
  const cargar = useCallback(async () => {
    const respuesta = await fetch(`${base}/control-agente`, {credentials:"include", cache:"no-store"});
    const datos = await respuesta.json();
    if (!respuesta.ok || !datos.ok) throw new Error(datos.mensaje || datos.detail || "No se pudo consultar el agente.");
    setEstado(datos);
    return datos as Estado;
  }, []);
  useEffect(() => {
    let vigente = true;
    cargar().then(d => {if (vigente) {setActiva(d.activa); setIntervalo(d.intervalo_minutos);}})
      .catch(e => {if (vigente) setMensaje(e.message)});
    return () => {vigente = false;};
  }, [cargar]);
  useEffect(() => {
    const timer = window.setInterval(() => {void cargar().catch(() => undefined);}, 10000);
    return () => window.clearInterval(timer);
  }, [cargar]);
  async function enviar(accion:string, datos:Record<string,string>) {
    if (!estado) return;
    setOcupado(true); setMensaje("");
    try {
      const respuesta = await fetch(`${base}/${accion}`, {method:"POST", credentials:"include",
        headers:{"Content-Type":"application/x-www-form-urlencoded", "Accept":"application/json"},
        body:new URLSearchParams({...datos, token:estado.token})});
      const resultado = await respuesta.json();
      if (!respuesta.ok || !resultado.ok) throw new Error(resultado.mensaje || resultado.detail || "No se pudo completar la operación.");
      setMensaje(resultado.mensaje || "Configuración guardada.");
      await cargar();
    } catch (error) {setMensaje(error instanceof Error ? error.message : "No se pudo completar la operación.");}
    finally {setOcupado(false);}
  }
  return (
    <section className="page">
      <h1>Agentes</h1>
      <h2>Procesamiento de E-mails - Facturas y Albaranes</h2>
      <p>Ejecuta el procesamiento o configura su frecuencia. Si no eliges fecha, se procesan los correos de ayer.</p>
      {estado && !estado.servicio_configurado && <p role="status">El procesamiento está desactivado en la configuración del servidor.</p>}
      <div style={{display:"flex", gap:"1rem", flexWrap:"wrap", alignItems:"end", margin:"1rem 0"}}>
        <label>Fecha de recepción <input type="date" value={fecha} onChange={e=>setFecha(e.target.value)} /></label>
        <button className="primary" disabled={!estado || !estado.servicio_configurado || estado.en_curso || ocupado}
          onClick={()=>void enviar("ejecutar-agente", {fecha})}>{estado?.en_curso ? "Procesamiento en curso" : "Ejecutar ahora"}</button>
        <button className="secondary" disabled={ocupado} onClick={()=>void cargar().catch(e=>setMensaje(e.message))}>Actualizar estado</button>
      </div>
      <div style={{display:"flex", gap:"1rem", flexWrap:"wrap", alignItems:"end", marginBottom:"1rem"}}>
        <label><input type="checkbox" checked={activa} onChange={e=>setActiva(e.target.checked)} /> Ejecución periódica</label>
        <label>Intervalo en minutos <input type="number" min="5" max="10080" value={intervalo}
          onChange={e=>setIntervalo(Number(e.target.value))} /></label>
        <button className="secondary" disabled={!estado || ocupado || intervalo < 5 || intervalo > 10080}
          onClick={()=>void enviar("programacion-agente", {activa:String(activa), intervalo:String(intervalo)})}>Guardar programación</button>
      </div>
      {activa && <p>Al activar la programación, la primera ejecución puede comenzar de inmediato.</p>}
      {mensaje && <p role="status">{mensaje}</p>}
      <details onToggle={event=>{if (event.currentTarget.open) void fetch(`${base}/registro-agente`, {credentials:"include", cache:"no-store"})
        .then(async r=>{if (!r.ok) throw new Error("No se pudo consultar el registro."); setRegistro(await r.text());})
        .catch(e=>setRegistro(e.message));}}>
        <summary>Ver registro de ejecución</summary>
        <pre style={{whiteSpace:"pre-wrap", maxHeight:"20rem", overflow:"auto"}}>{registro || "Cargando…"}</pre>
      </details>
      {estado?.ultimo_codigo != null && <p>Última ejecución: {estado.ultimo_codigo === 0 ? "finalizada" : "finalizada con error; consulta el historial"}.</p>}
      <iframe title="Procesamiento de E-mails - Facturas y Albaranes" src={`${base}/`}
        style={{width:"100%", minHeight:"85vh", border:0, borderRadius:"8px", background:"white"}} />
    </section>
  );
}
