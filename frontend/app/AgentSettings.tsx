"use client";

import {useCallback, useEffect, useRef, useState} from "react";

type Estado = {ok:boolean; token:string; activa:boolean; intervalo_minutos:number; en_curso:boolean;
  fecha_desde:string|null; fecha_hasta:string|null; ultimo_codigo:number|null; ultima_ejecucion:string|null;
  servicio_configurado:boolean; mensaje?:string; error?:string|null};
const base = "/api/v1/store/agent-settings";

export default function AgentSettings({active = true}:{active?:boolean}) {
  const [estado, setEstado] = useState<Estado|null>(null);
  const [activa, setActiva] = useState(false);
  const [intervalo, setIntervalo] = useState(1);
  const [unidad, setUnidad] = useState<"horas"|"dias">("horas");
  const [desde, setDesde] = useState("");
  const [hasta, setHasta] = useState("");
  const [frecuenciaAntigua, setFrecuenciaAntigua] = useState(false);
  const [mensaje, setMensaje] = useState("");
  const [registro, setRegistro] = useState<string|null>(null);
  const [registroAbierto, setRegistroAbierto] = useState(false);
  const [errorRegistro, setErrorRegistro] = useState("");
  const [errorEstado, setErrorEstado] = useState("");
  const [ultimaConsulta, setUltimaConsulta] = useState<Date|null>(null);
  const [consultando, setConsultando] = useState(false);
  const [ocupado, setOcupado] = useState(false);
  const registroRef = useRef<HTMLPreElement>(null);
  const seguirRegistro = useRef(true);
  const cargar = useCallback(async () => {
    const respuesta = await fetch(`${base}/control-agente`, {credentials:"include", cache:"no-store"});
    const datos = await respuesta.json();
    if (!respuesta.ok || !datos.ok) throw new Error(datos.mensaje || datos.detail || "No se pudo consultar el agente.");
    setEstado(datos);
    setErrorEstado("");
    setUltimaConsulta(new Date());
    return datos as Estado;
  }, []);
  useEffect(() => {
    let vigente = true;
    cargar().then(d => {if (vigente) {
      setActiva(d.activa); setDesde(d.fecha_desde || ""); setHasta(d.fecha_hasta || "");
      if (d.intervalo_minutos % 1440 === 0) {setUnidad("dias"); setIntervalo(d.intervalo_minutos / 1440);}
      else if (d.intervalo_minutos % 60 === 0) {setUnidad("horas"); setIntervalo(d.intervalo_minutos / 60);}
      else {setFrecuenciaAntigua(true); setUnidad("horas"); setIntervalo(1);}
    }}).catch(e => {if (vigente) setMensaje(e.message)});
    return () => {vigente = false;};
  }, [cargar]);
  useEffect(() => {
    if (!active) return;
    let pendiente = false;
    const timer = window.setInterval(() => {
      if (document.hidden || pendiente) return;
      pendiente = true;
      void cargar().catch(e => setErrorEstado(e.message || "No se pudo consultar el estado."))
        .finally(() => {pendiente = false;});
    }, 5000);
    return () => window.clearInterval(timer);
  }, [active, cargar]);
  useEffect(() => {
    if (!active || !registroAbierto) return;
    let vigente = true, pendiente = false;
    async function actualizarRegistro() {
      if (document.hidden || pendiente) return;
      pendiente = true;
      try {
        const respuesta = await fetch(`${base}/registro-agente`, {credentials:"include", cache:"no-store"});
        if (!respuesta.ok) throw new Error("No se pudo consultar el registro.");
        const texto = await respuesta.text();
        if (vigente) {setRegistro(texto); setErrorRegistro("");}
      } catch (error) {
        if (vigente) setErrorRegistro(error instanceof Error ? error.message : "No se pudo consultar el registro.");
      } finally {pendiente = false;}
    }
    void actualizarRegistro();
    const timer = window.setInterval(() => {void actualizarRegistro();}, 5000);
    return () => {vigente = false; window.clearInterval(timer);};
  }, [active, registroAbierto]);
  useEffect(() => {
    if (seguirRegistro.current && registroRef.current) registroRef.current.scrollTop = registroRef.current.scrollHeight;
  }, [registro]);
  async function consultarEstado() {
    setConsultando(true);
    try {await cargar();}
    catch (error) {setErrorEstado(error instanceof Error ? error.message : "No se pudo consultar el estado.");}
    finally {setConsultando(false);}
  }
  const rangoValido = (!desde && !hasta) || (!!desde && !!hasta && desde <= hasta);
  const intervaloValido = Number.isInteger(intervalo) && intervalo >= 1 && intervalo <= (unidad === "horas" ? 168 : 7);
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
      if (accion === "programacion-agente") setFrecuenciaAntigua(false);
      await cargar();
    } catch (error) {setMensaje(error instanceof Error ? error.message : "No se pudo completar la operación.");}
    finally {setOcupado(false);}
  }
  return (
    <section>
      <h2>Procesamiento de E-mails - Facturas y Albaranes</h2>
      <p>Selecciona el rango de recepción. Para ejecutar manualmente los correos de ayer, deja ambas fechas vacías.</p>
      {estado && !estado.servicio_configurado && <p role="status">El procesamiento está desactivado en la configuración del servidor.</p>}
      <div style={{display:"flex", gap:"1rem", flexWrap:"wrap", alignItems:"end", margin:"1rem 0"}}>
        <label>Desde <input type="date" value={desde} onChange={e=>setDesde(e.target.value)} /></label>
        <label>Hasta <input type="date" value={hasta} onChange={e=>setHasta(e.target.value)} /></label>
        <button className="primary" disabled={!estado || !estado.servicio_configurado || estado.en_curso || ocupado || !rangoValido}
          onClick={()=>void enviar("ejecutar-agente", {desde, hasta})}>{estado?.en_curso ? "Procesamiento en curso" : "Ejecutar ahora"}</button>
        <button className="secondary" disabled={ocupado || consultando} onClick={()=>void consultarEstado()}>{consultando ? "Consultando…" : "Consulta de estado de proceso"}</button>
      </div>
      <p role="status" aria-live="polite">Estado del proceso: <strong>{!estado ? "Sin consultar" : estado.en_curso ? "En ejecución" : estado.ultimo_codigo === 0 ? "Finalizado correctamente" : estado.ultimo_codigo != null ? "Finalizado con incidencias" : "Sin ejecución en curso"}</strong></p>
      {ultimaConsulta && <p className="small">Última consulta: {ultimaConsulta.toLocaleTimeString("es-ES")}</p>}
      {errorEstado && <p className="error" role="alert">No se pudo actualizar el estado: {errorEstado}. El estado mostrado puede estar desactualizado.</p>}
      {!rangoValido && <p role="alert">Indica ambas fechas y comprueba que la fecha inicial no sea posterior a la final.</p>}
      <div style={{display:"flex", gap:"1rem", flexWrap:"wrap", alignItems:"end", marginBottom:"1rem"}}>
        <label><input type="checkbox" checked={activa} onChange={e=>setActiva(e.target.checked)} /> Ejecución periódica</label>
        <label>Cada <input type="number" min="1" max={unidad === "horas" ? 168 : 7} step="1" value={intervalo}
          onChange={e=>{setIntervalo(Number(e.target.value)); setFrecuenciaAntigua(false);}} /></label>
        <label>Unidad <select value={unidad} onChange={e=>{setUnidad(e.target.value as "horas"|"dias"); setFrecuenciaAntigua(false);}}>
          <option value="horas">Horas</option><option value="dias">Días</option>
        </select></label>
        <button className="secondary" disabled={!estado || ocupado || !intervaloValido || !rangoValido || frecuenciaAntigua || (activa && (!desde || !hasta))}
          onClick={()=>void enviar("programacion-agente", {activa:String(activa), intervalo:String(intervalo), unidad, desde, hasta})}>Guardar programación</button>
      </div>
      {frecuenciaAntigua && <p>Selecciona una nueva frecuencia en horas o días antes de guardar la programación anterior.</p>}
      {activa && (!desde || !hasta) && <p>Indica ambas fechas para activar la programación.</p>}
      {estado?.activa && estado.fecha_desde && estado.fecha_hasta && <p>Rango guardado para la programación: {estado.fecha_desde} a {estado.fecha_hasta}.</p>}
      {estado?.activa && (!estado.fecha_desde || !estado.fecha_hasta) && <p role="alert">La programación anterior necesita un rango de fechas; no se ejecutará hasta guardarlo.</p>}
      {activa && <p>La programación usa el rango guardado y puede comenzar inmediatamente cuando corresponda.</p>}
      {mensaje && <p role="status">{mensaje}</p>}
      <details onToggle={event=>setRegistroAbierto(event.currentTarget.open)}>
        <summary>Ver registro de ejecución</summary>
        <p className="small">El registro se actualiza automáticamente mientras esté abierto.</p>
        {errorRegistro && <p className="error" role="alert">{errorRegistro}</p>}
        <pre ref={registroRef} onScroll={event=>{const caja=event.currentTarget; seguirRegistro.current=caja.scrollHeight-caja.scrollTop-caja.clientHeight<60;}}
          style={{whiteSpace:"pre-wrap", maxHeight:"20rem", overflow:"auto"}}>{registro ?? "Cargando…"}</pre>
      </details>
    </section>
  );
}
