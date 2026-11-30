import {useEffect,useId,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {ArrowLeft,Check,LoaderCircle,PauseCircle,Sparkles,X} from 'lucide-react';
import './wechat-optimize.css';

export type OptimizeScope='all'|'title'|'body'|'summary'|'cover_brief';
const labels:Record<OptimizeScope,string>={all:'整篇文章',title:'文章标题',body:'文章正文',summary:'摘要',cover_brief:'封面画面建议'};
const reviewFields=[['title','文章标题'],['body','文章正文'],['summary','摘要'],['cover_brief','封面画面建议'],['keywords','关键词'],['publishing_notes','发布前核对']] as const;
type ArticleFields=Partial<Record<(typeof reviewFields)[number][0],string>>;
type OptimizeJob={
 status?:string; created?:string; error?:string; progress?:string;
 stream_text?:string; stream_phase?:string;
 input?:{scope?:OptimizeScope}; result?:{proposal?:ArticleFields};
};
type Props={
 scope:OptimizeScope; original:ArticleFields; job:OptimizeJob|null; busy:boolean; error:string;
 onClose:()=>void; onNew:()=>void; onStart:(scope:OptimizeScope,instruction:string)=>void; onApply:()=>void; onStop:()=>void;
};

export default function WechatOptimizePage({scope,original,job,busy,error,onClose,onNew,onStart,onApply,onStop}:Props){
 const [direction,setDirection]=useState('');
 const [chosen,setChosen]=useState(scope);
 const dialog=useRef<HTMLDialogElement>(null);
 const stageHeading=useRef<HTMLHeadingElement>(null);
 const previousStage=useRef('');
 const id=useId();
 useEffect(()=>{setChosen(scope);setDirection('')},[scope]);
 useEffect(()=>{
  const node=dialog.current;
  const trigger=document.activeElement;
  node?.showModal();
  return ()=>{
   node?.close();
   if(trigger instanceof HTMLElement&&trigger.isConnected)trigger.focus({preventScroll:true});
  };
 },[]);

 const active=job?.status==='queued'||job?.status==='running';
 const done=job?.status==='done';
 const failed=['failed','cancelled','interrupted'].includes(job?.status||'');
 const stage=job?(done?'review':failed?'failed':'progress'):'setup';
 useEffect(()=>{
  if(previousStage.current&&previousStage.current!==stage){
   dialog.current?.scrollTo(0,0);
   stageHeading.current?.focus({preventScroll:true});
  }
  previousStage.current=stage;
 },[stage]);

 const resultScope=job?.input?.scope||chosen;
 const keys=resultScope==='all'?reviewFields:reviewFields.filter(([key])=>key===resultScope);
 const progressHeading=job?.status==='queued'?'等待开始优化':active?'正在优化 '+labels[resultScope]:failed?'本次优化未完成':'正在准备结果';
 const elapsed=job?.created?Math.max(0,Math.floor((Date.now()-Date.parse(job.created))/1000)):0;
 const reportError=error&&<p className="wo-error" role="alert">{error}</p>;

 return createPortal(<dialog className="wo-page" ref={dialog} aria-label="公众号文章 AI 优化" onCancel={event=>{event.preventDefault();onClose()}}>
  <header className="wo-topbar">
   <div className="wo-topbar-inner">
    <span className="wo-mark"><Sparkles size={20} aria-hidden="true"/></span>
    <div className="wo-identity">
     <h1>文章 AI 优化</h1>
     <p title={original.title}>{original.title||'公众号发布稿'}</p>
    </div>
    <button type="button" className="wo-close" onClick={onClose} aria-label="关闭 AI 优化页面"><X size={20} aria-hidden="true"/></button>
   </div>
  </header>
  <main className="wo-content">
   {!job&&<section className="wo-card wo-setup">
    <h2 id={id+'-scope'} ref={stageHeading} tabIndex={-1}>选择优化范围</h2>
    <p className="wo-intro">指定要修改的部分，生成后可对照原稿，再决定是否应用到发布稿。</p>
    <div className="wo-scope-grid" role="group" aria-labelledby={id+'-scope'}>
     {(Object.keys(labels) as OptimizeScope[]).map(key=><button type="button" key={key} className={chosen===key?'selected':''} aria-pressed={chosen===key} onClick={()=>setChosen(key)}>
      <span>{labels[key]}</span>{chosen===key&&<Check size={16} aria-hidden="true"/>}
     </button>)}
    </div>
    <div className="wo-direction">
     <label htmlFor={id+'-direction'}>优化方向 <span>可选</span></label>
     <textarea id={id+'-direction'} aria-describedby={id+'-hint'} value={direction} onChange={event=>setDirection(event.target.value)} rows={5} maxLength={4000} placeholder={chosen==='body'?'例如，保留原有案例和图片位置，把正文压缩到约 900 字。':'例如，面向物业经理，先讲清电梯选型要核对的条件。'}/>
     <p id={id+'-hint'}>可填写目标字数、语气或必须保留的内容。留空时，AI 会参考原稿与选题。</p>
    </div>
    {reportError}
    <footer className="wo-actions">
     <p>应用结果后，仍需手动同步公众号。</p>
     <button type="button" className="wo-primary" disabled={busy} onClick={()=>onStart(chosen,direction.trim())}>
      {busy?<LoaderCircle className="wo-spin" size={18} aria-hidden="true"/>:<Sparkles size={18} aria-hidden="true"/>}开始优化
     </button>
    </footer>
   </section>}

   {job&&!done&&<section className="wo-card wo-progress">
    <div className="wo-status" role="status">
     {active?<LoaderCircle className="wo-spin" size={22} aria-hidden="true"/>:<PauseCircle size={22} aria-hidden="true"/>}
     <div>
      <h2 ref={stageHeading} tabIndex={-1}>{progressHeading}</h2>
      <p>{job.error||job.progress||(failed?'原稿已保留，可以调整要求后重试。':'正在读取任务状态。')}</p>
      {active&&<p>可关闭此页，任务会在后台继续。已用时 {elapsed} 秒。</p>}
     </div>
    </div>
    {active&&<div className="wo-stream">
     <div className="wo-stream-heading"><strong>实时输出</strong><span>{job.stream_phase==='buffered'?'模型正在准备完整结果':job.stream_text?'模型正在返回内容':'等待模型开始输出'}</span></div>
     <pre>{job.stream_text||'正在整理内容…'}</pre>
    </div>}
    {reportError}
    <footer className="wo-actions">
     {active&&<button type="button" className="wo-secondary" onClick={onStop}><PauseCircle size={16} aria-hidden="true"/>停止任务</button>}
     {failed&&<><button type="button" className="wo-secondary" onClick={onClose}><ArrowLeft size={16} aria-hidden="true"/>返回发布稿</button><button type="button" className="wo-primary" onClick={onNew}>调整要求后重试</button></>}
    </footer>
   </section>}

   {done&&<section className="wo-card wo-review">
    <h2 ref={stageHeading} tabIndex={-1}>优化完成，等待你审核</h2>
    <p className="wo-intro">核对事实、措辞和图片位置后，选择是否将建议应用到发布稿。</p>
    {keys.map(([key,label])=><article key={key} className="wo-compare">
     <h3>{label}</h3>
     <div className="wo-compare-pair">
      <section><h4>当前原稿</h4><pre>{String(original[key]||'（空）')}</pre></section>
      <section className="wo-candidate"><h4>AI 建议</h4><pre>{String(job?.result?.proposal?.[key]||'（未返回此字段）')}</pre></section>
     </div>
    </article>)}
    {reportError}
    <footer className="wo-actions">
     <button type="button" className="wo-secondary" onClick={onClose}>保留原稿，稍后再说</button>
     <button type="button" className="wo-secondary" onClick={onNew}>重新优化</button>
     <button type="button" className="wo-primary" disabled={busy} onClick={onApply}>
      {busy?<LoaderCircle className="wo-spin" size={17} aria-hidden="true"/>:<Check size={17} aria-hidden="true"/>}应用到发布稿
     </button>
    </footer>
   </section>}
  </main>
 </dialog>,document.body);
}
