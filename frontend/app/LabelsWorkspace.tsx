'use client';
import {useState} from 'react';
import DeliveryLabels from './DeliveryLabels';
import LocationLabels from './LocationLabels';
export default function LabelsWorkspace(){
 const [tab,setTab]=useState('delivery');
 return <><nav className="labels-workspace-nav section" aria-label="Tipo de etiquetas"><button className={tab==='delivery'?'primary':'secondary'} aria-pressed={tab==='delivery'} onClick={()=>setTab('delivery')}>Albaranes</button><button className={tab==='locations'?'primary':'secondary'} aria-pressed={tab==='locations'} onClick={()=>setTab('locations')}>Ubicaciones</button></nav>{tab==='delivery'?<DeliveryLabels/>:<LocationLabels/>}</>;
}
