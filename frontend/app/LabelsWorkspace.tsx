'use client';
import {useState} from 'react';
import DeliveryLabels from './DeliveryLabels';
import PurchaseLabels from './PurchaseLabels';
import LocationLabels from './LocationLabels';
import InterchangeLabels from './InterchangeLabels';
export default function LabelsWorkspace(){
 const [tab,setTab]=useState('delivery');
 return <><nav className="labels-workspace-nav section" aria-label="Tipo de etiquetas"><button className={tab==='delivery'?'primary':'secondary'} aria-pressed={tab==='delivery'} onClick={()=>setTab('delivery')}>Albaranes</button><button className={tab==='purchase'?'primary':'secondary'} aria-pressed={tab==='purchase'} onClick={()=>setTab('purchase')}>Compras</button><button className={tab==='locations'?'primary':'secondary'} aria-pressed={tab==='locations'} onClick={()=>setTab('locations')}>Ubicaciones</button><button className={tab==='interchanges'?'primary':'secondary'} aria-pressed={tab==='interchanges'} onClick={()=>setTab('interchanges')}>Intercambios</button></nav>{tab==='delivery'?<DeliveryLabels/>:tab==='purchase'?<PurchaseLabels/>:tab==='locations'?<LocationLabels/>:<InterchangeLabels/>}</>;
}
