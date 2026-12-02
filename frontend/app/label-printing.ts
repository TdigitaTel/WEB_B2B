export async function checked(response:Response){if(!response.ok){const body=await response.json().catch(()=>null);throw new Error(typeof body?.detail==='string'?body.detail:'No se pudo completar la solicitud. Revisa los datos e inténtalo de nuevo.')}return response}
export async function request<T>(url:string,method='GET',body?:unknown):Promise<T>{return (await checked(await fetch(url,{method,credentials:'include',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined}))).json()}
export type LabelConfig={movement:string;name:string;implemented:boolean;version:number;printer_name:string;dpi:203|300|600;label_size:string;copies:number;show_images:boolean;width_mm:number;height_mm:number};
export type PrinterPreferences=LabelConfig&{use_default_printer:boolean;default_printer_name:string;default_dpi:203|300|600;show_document_images:boolean};

export async function fetchLabelPdf(url:string,init?:RequestInit){
 const response=await checked(await fetch(url,{...init,credentials:'include'}));
 const content=await response.blob();
 if(await content.slice(0,5).text()!=='%PDF-')throw new Error('No se recibió un PDF válido. Vuelve a generar el documento.');
 const blob=content.type==='application/pdf'?content:new Blob([content],{type:'application/pdf'});
 return {response,blob};
}
