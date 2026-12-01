"use client";
import {useEffect,useState} from "react";
export default function MaterialThumbnail({sku}:{sku:string}){
  const [failed,setFailed]=useState(false);
  const [family,setFamily]=useState("Sin clasificar");
  useEffect(()=>{setFailed(false);setFamily("Sin clasificar")},[sku]);
  async function missing(){setFailed(true);try{const response=await fetch(`/api/v1/products/by-sku/${encodeURIComponent(sku)}/visual`,{credentials:"include"});if(response.ok){const data=await response.json();setFamily(data.family||"Sin clasificar")}}catch{}}
  return <span className={`material-thumbnail catalog-thumbnail ${failed?"image-missing":""}`}>
    <span className="thumbnail-reference">Ref. {sku}</span>
    {failed?<span className="thumbnail-placeholder" aria-label={`Sin imagen: ${family}`}><span aria-hidden="true">{family.slice(0,2).toUpperCase()}</span><small>{family}</small></span>:<img src={`/api/v1/products/by-sku/${encodeURIComponent(sku)}/image`} alt={`Material ${sku}`} loading="lazy" decoding="async" onError={()=>void missing()}/>}
  </span>;
}
