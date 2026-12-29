"use client";

export default function Agents() {
  return <section className="page"><h1>Agentes</h1>
    <h2>Procesamiento de E-mails - Facturas y Albaranes</h2>
    <iframe title="Procesamiento de E-mails - Facturas y Albaranes"
      src="/api/v1/store/agents/documentos/"
      style={{width:"100%", minHeight:"85vh", border:0, borderRadius:"8px", background:"white"}} />
  </section>;
}
