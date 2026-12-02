'use client';

type Props={url:string;count:number;width:number;height:number;filename:string;title:string;onClose:()=>void};

export default function LabelPdfPreview({url,count,width,height,filename,title,onClose}:Props){
 return <section className="section label-pdf-preview">
  <h2>PDF generado · {count} etiquetas</h2>
  <div className="label-controls">
   <a className="primary" href={url} target="_blank" rel="noopener noreferrer">Abrir PDF para imprimir</a>
   <a className="secondary" href={url} download={filename}>Descargar PDF</a>
   <button className="secondary" onClick={onClose}>Cerrar vista previa</button>
  </div>
  <p>Abre el PDF y pulsa el icono de impresora del visor. Selecciona la impresora, papel {width} × {height} mm, tamaño real / 100 % y 1 copia, y confirma. Las copias configuradas ya están incluidas en el PDF.</p>
  <iframe key={url} title={title} src={url}/>
 </section>;
}
