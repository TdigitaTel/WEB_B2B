"use client";
import {useState} from "react";

export default function Agents() {
  const [vista, setVista] = useState<"documentos" | "corroborar">("documentos");
  return <section className="page"><h1>Agentes</h1>
    <h2>Procesamiento de E-mails - Facturas y Albaranes</h2>
    <nav className="agent-tabs" aria-label="Secciones del agente">
      <button type="button" aria-pressed={vista === "documentos"} onClick={() => setVista("documentos")}>Documentos</button>
      <button type="button" aria-pressed={vista === "corroborar"} onClick={() => setVista("corroborar")}>Procesados por corroborar</button>
    </nav>
    <iframe key={vista} title={vista === "corroborar" ? "Procesados por corroborar" : "Procesamiento de E-mails - Facturas y Albaranes"}
      src={vista === "corroborar" ? "/api/v1/store/agents/documentos/?vista=corroborar" : "/api/v1/store/agents/documentos/"}
      style={{width:"100%", minHeight:"85vh", border:0, borderRadius:"8px", background:"white"}} />
  </section>;
}
