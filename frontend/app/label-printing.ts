export type QZ=typeof import('qz-tray')['default'];
let connection:Promise<QZ>|null=null;
export async function printerConnection():Promise<QZ>{
 if(!connection)connection=(async()=>{const {default:qz}=await import('qz-tray');if(!qz.websocket.isActive())await qz.websocket.connect();return qz})().catch(error=>{connection=null;throw error});
 const qz=await connection;if(!qz.websocket.isActive()){connection=null;return printerConnection()}return qz;
}
export const pdfBase64=(blob:Blob)=>new Promise<string>((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(new Error('No se pudo preparar el archivo de impresión'));reader.readAsDataURL(blob)});
export async function checked(response:Response){if(!response.ok){const body=await response.json().catch(()=>null);throw new Error(typeof body?.detail==='string'?body.detail:'No se pudo completar la solicitud. Revisa los datos e inténtalo de nuevo.')}return response}
export async function request<T>(url:string,method='GET',body?:unknown):Promise<T>{return (await checked(await fetch(url,{method,credentials:'include',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined}))).json()}
export type LabelConfig={movement:string;name:string;implemented:boolean;version:number;printer_name:string;dpi:203|300|600;label_size:string;copies:number;show_images:boolean;width_mm:number;height_mm:number};
export type PrinterPreferences=LabelConfig&{use_default_printer:boolean;default_printer_name:string;default_dpi:203|300|600;show_document_images:boolean};
