import {useEffect,useRef,useState} from 'react';
import {ChevronLeft,ChevronRight,Download,Images} from 'lucide-react';
import {api,download} from './api';
import {AssetThumbnail,StudioModal} from './AssetPicker';
import './matrix-pictures.css';

type Picture={id:string;title:string;file_url:string;thumbnail_url?:string;mime_type?:string;matrix_picture?:{index:number;role:string}};
type PictureResult={items:Picture[];content_version:number};
const pictureRoute=(id:string)=>'/studio/matrix-pictures/'+encodeURIComponent(id);
const fail=(error:unknown)=>error instanceof Error?error.message:'图片操作未完成，请重试';

function PictureDownload({picture,fallback,onError}:{picture:Picture;fallback:string;onError:(message:string)=>void}){
 const [busy,setBusy]=useState(false);
 const extension=({'image/jpeg':'jpg','image/webp':'webp','image/gif':'gif','image/bmp':'bmp','image/tiff':'tiff'} as Record<string,string>)[picture.mime_type||'']||'png';
 const suffix=picture.matrix_picture?.role==='xiaohongshu-card'?'-'+String(picture.matrix_picture.index+1).padStart(2,'0'):'';
 const name=(picture.title||fallback).replace(/[\\/:*?"<>|]/g,'_').slice(0,80)+suffix+'.'+extension;
 return <button type="button" className="st-primary matrix-picture-download" disabled={busy}
  onClick={async()=>{setBusy(true);onError('');try{await download(picture.file_url.slice(4),name)}catch(e){onError(fail(e))}finally{setBusy(false)}}}><Download size={16}/>{busy?'正在下载…':fallback}</button>;
}

export function XiaohongshuCards({id,version,dirty,disabled,save}:{id:string;version:number;dirty:boolean;disabled:boolean;save:()=>Promise<any>}){
 const [result,setResult]=useState<PictureResult>(),[index,setIndex]=useState(0),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const working=useRef(false);
 const live=useRef(true);
 useEffect(()=>{live.current=true;return()=>{live.current=false}},[]);
 useEffect(()=>{
  let current=true;
  void api<PictureResult>(pictureRoute(id)).then(value=>{if(current&&!working.current)setResult(value)}).catch(e=>{if(current&&!working.current)setError(fail(e))});
  return()=>{current=false};
 },[id,version]);
 const generate=async()=>{
  if(working.current)return;
  working.current=true;setBusy(true);setError('');
  try{
   const saved=await save();
   const value=await api<PictureResult>(pictureRoute(id)+'/cards',{version:saved.version});
   if(live.current){setResult(value);setIndex(0);window.dispatchEvent(new CustomEvent('matrix-cards-ready',{detail:id}))}
  }catch(e){if(live.current)setError(fail(e))}
  finally{working.current=false;if(live.current)setBusy(false)}
 };
 const pictures=result?.content_version===version?result.items:[];
 const selected=Math.min(index,Math.max(0,pictures.length-1)),picture=pictures[selected];
 return <section className="matrix-card-rail" aria-label="小红书文字卡片">
  <header><h3><Images size={18}/>小红书文字卡片</h3><button type="button" disabled={disabled||busy||(!dirty&&!!pictures.length)} onClick={()=>void generate()}>{busy?'正在生成…':dirty?'保存并生成':'按正文生成'}</button></header>
  {picture?<>
   <div className="matrix-card-actions">
    <PictureDownload picture={picture} fallback="下载当前卡片" onError={setError}/>
    <nav aria-label="切换文字卡片">
     <button type="button" aria-label="上一张卡片" disabled={selected===0} onClick={()=>setIndex(selected-1)}><ChevronLeft size={18}/></button>
     <span aria-live="polite">{selected+1} / {pictures.length}</span>
     <button type="button" aria-label="下一张卡片" disabled={selected+1>=pictures.length} onClick={()=>setIndex(selected+1)}><ChevronRight size={18}/></button>
    </nav>
   </div>
   <figure>
    <div className="matrix-card-frame"><AssetThumbnail key={picture.id} asset={picture} full/></div>
    <figcaption>{picture.title}</figcaption>
   </figure>
  </>:<div className="matrix-card-empty"><Images size={27}/><p>按正文小节生成独立图片，保存并下载后可发到小红书。</p></div>}
  {dirty&&picture&&<p className="matrix-picture-status">正在预览已保存版本的卡片。</p>}
  {error&&<p className="matrix-picture-error" role="alert">{error}</p>}
 </section>;
}

export function WechatPictureDownloads({content}:{content?:{id:string}}){
 const [open,setOpen]=useState(false),[loading,setLoading]=useState(false),[items,setItems]=useState<Picture[]>([]),[error,setError]=useState('');
 const id=content?.id||'';
 useEffect(()=>{
  if(!open)return;
  let current=true;
  setLoading(!!id);setItems([]);setError('');
  if(id)void api<PictureResult>(pictureRoute(id)).then(value=>{if(current)setItems(value.items)}).catch(e=>{if(current)setError(fail(e))}).finally(()=>{if(current)setLoading(false)});
  return()=>{current=false};
 },[open,id]);
 return <div className="matrix-shared-pictures">
  <button type="button" className="st-primary matrix-picture-download" aria-haspopup="dialog" onClick={()=>setOpen(true)}><Download size={16}/>下载公众号图片</button>
  {open&&<StudioModal title="下载公众号图片" onClose={()=>setOpen(false)}>
   {loading?<p role="status">正在读取公众号封面与正文配图…</p>:items.length?<div className="matrix-shared-gallery">
    {items.map((picture,index)=><article key={picture.id}><div><AssetThumbnail asset={picture}/></div><strong>{picture.title||'公众号图片 '+(index+1)}</strong><PictureDownload picture={picture} fallback="下载图片" onError={setError}/></article>)}
   </div>:!error&&<p>{id?'这篇公众号文章还没有可下载的封面或正文配图。':'当前作品还没有公众号文稿。'}</p>}
   {error&&<p role="alert" className="matrix-picture-error">{error}</p>}
  </StudioModal>}
 </div>;
}
