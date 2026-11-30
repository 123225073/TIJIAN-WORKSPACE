import {useEffect,useState} from 'react';
import {imagePlan,readImageSize,readRatio} from './image-parameters';
export {imagePlan} from './image-parameters';

const presets=['1:1','2:3','3:2','3:4','4:3','4:5','5:4','9:16','16:9','21:9','9:21','2:1','1:2','3:1','1:3','2.35:1'];

export default function ImageParameters({choices,options,onChange,disabled=false}:{choices:any;options:any;onChange:(options:any)=>void;disabled?:boolean}){
 const requested=options.requested_ratio;
 const defaultMode=options.requested_size?'exact':requested&&!presets.includes(requested)?'custom':requested||'';
 const [mode,setMode]=useState(defaultMode);
 const [custom,setCustom]=useState(options.requested_size||requested||'');
 const [error,setError]=useState('');
 useEffect(()=>{setMode(defaultMode);setCustom(options.requested_size||requested||'');setError('')},[defaultMode,options.requested_size,requested]);
 const plan=imagePlan(choices,options);
 const apply=(key:string,value:string)=>{
  const next={...options};
  if(value)next[key]=value;
  else{delete next[key];delete next.size;delete next[key==='requested_ratio'?'aspect_ratio':'resolution']}
  if(key==='requested_size'){delete next.requested_ratio;delete next.requested_resolution}
  if(key==='requested_ratio'&&next.requested_size){delete next.requested_size;delete next.size;delete next.aspect_ratio;delete next.resolution}
  onChange(imagePlan(choices,next).options);
 };
 const commit=()=>{
  const value=custom.trim();
  if(mode==='exact'){
   const size=readImageSize(value);
   if(!size){setError('请输入有效宽高，例如 720×1280，宽高均须为 64 至 4096 像素。');return}
   const canonical=size.w+'x'+size.h;
   if(canonical!==options.requested_size)apply('requested_size',canonical);
  }else{
   if(!Number.isFinite(readRatio(value))){setError('请输入有效比例，例如 2.32:1。');return}
   if(value!==requested)apply('requested_ratio',value);
  }
  setError('');
 };
 return <div className="image-parameters">
  <div className="image-parameter-grid">
   <label>画面比例<select aria-label="画面比例" disabled={disabled} value={mode} onChange={event=>{
    const value=event.target.value;setMode(value);setError('');
    if(value==='custom'||value==='exact')setCustom(value==='custom'?requested||'':options.requested_size||'');
    else apply('requested_ratio',value);
   }}>
    <option value="">默认{plan.actual?' · '+plan.actual:''}</option>
    {presets.map(r=><option key={r}>{r}</option>)}
    <option value="custom">自定义比例</option><option value="exact">指定像素尺寸</option>
   </select></label>
   <label>分辨率<select aria-label="图片分辨率" disabled={disabled||mode==='exact'} value={options.requested_resolution||''} onChange={event=>apply('requested_resolution',event.target.value)}>
    <option value="">默认{plan.actualResolution?' · '+plan.actualResolution:''}</option>
    {Object.entries({'1K':1280,'2K':2560,'4K':4096}).map(([level,edge])=><option key={level} value={level}>{level} · 长边 {edge} 像素</option>)}
   </select></label>
  </div>
  {(mode==='exact'||mode==='custom')&&<label>{mode==='exact'?'像素尺寸（宽 × 高）':'自定义宽高比'}<input
   aria-label={mode==='exact'?'像素尺寸':'自定义宽高比'} placeholder={mode==='exact'?'例如 720×1280':'例如 2.32:1'}
   maxLength={25} disabled={disabled} value={custom} onChange={event=>setCustom(event.target.value)} onBlur={commit}
   onKeyDown={event=>{if(event.key==='Enter'){event.preventDefault();commit()}}}/></label>}
  {error&&<p role="alert">{error} 当前仍保留上次有效设置。</p>}
  <p className="image-parameter-note">成品 {plan.delivery?plan.delivery.w+' × '+plan.delivery.h+' 像素':plan.aspect?'比例 '+plan.aspect:'按模型默认画幅'}。{(plan.aspect||options.requested_resolution)&&'服务返回尺寸不符时，将保留画面内容并适配到成品画布。'}</p>
  {plan.notice&&!options.requested_size&&<p className="parameter-adjustment" role="status">{plan.notice}</p>}
 </div>;
}
