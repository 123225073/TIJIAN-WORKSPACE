import {useEffect, useRef, useState, type CSSProperties} from 'react';
import {api, type Item} from './api';
import './benchmark-studio.css';
import {BenchmarkTechnicalSettings, type BenchmarkPreferences} from './BenchmarkSettings';
import {IndustryDiscovery} from './RadarSources';
import BenchmarkLink from './BenchmarkLink';

// Mount user view in discovery; mount the two named exports ONLY in admin.html.
const root:CSSProperties={maxWidth:1400,margin:'0 auto',padding:'24px 24px 80px',color:'var(--ts-text, #23302e)'};
const panel:CSSProperties={background:'var(--ts-panel, #fff)',border:'1px solid var(--ts-line, #d7dfdb)',borderRadius:12,padding:22,marginBottom:18};
const row:CSSProperties={display:'flex',gap:12,alignItems:'center',flexWrap:'wrap'};
const field:CSSProperties={display:'grid',gap:6,flex:'1 1 180px',fontSize:13};
const input:CSSProperties={width:'100%',padding:'10px 12px',border:'1px solid var(--ts-line, #bdcbc5)',borderRadius:9,background:'var(--ts-bg, #fff)',color:'var(--ts-text, #23302e)',boxSizing:'border-box'};
const button:CSSProperties={padding:'10px 16px',border:'1px solid var(--ts-accent, #20574b)',borderRadius:9,background:'var(--ts-accent, #20574b)',color:'#081522',cursor:'pointer'};
const subtle:CSSProperties={fontSize:13,color:'var(--ts-muted, #576b63)',lineHeight:1.7};
const platforms:Record<string,string>={douyin:'抖音',channels:'视频号',wechat:'公众号'};
const kinds:Record<string,string>={article_text:'已取得正文文字',published_caption:'发布文案（非口播）',catalogue_only:'仅目录'};
const missingNames:Record<string,string>={published:'发布日期',text:'文字',article_body:'文章正文',transcript:'口播转写',visual_analysis:'画面分析'};
type Provider={id:string;configured:boolean;status:string;docs_url:string;signup_url:string;pricing_url:string};
type Tools={state?:{user?:{id?:string}};refresh?:()=>Promise<unknown>;[key:string]:any};
const requestId=()=>crypto.randomUUID();
const message=(e:unknown)=>e instanceof Error?e.message:'操作失败，请检查输入';

export default function BenchmarkStudio({t}:{t:Tools}){
 const [section,setSection]=useState<'peers'|'industry'>('peers'),[settingsOpen,setSettingsOpen]=useState(false),[bindConfirmed,setBindConfirmed]=useState(false);
 const returnTo=new URLSearchParams(location.hash.split('?')[1]||'').get('return')||'';
 const [accounts,setAccounts]=useState<Item[]>([]),[items,setItems]=useState<Item[]>([]),[providers,setProviders]=useState<Provider[]>([]);
 const [accountId,setAccountId]=useState(''),[platform,setPlatform]=useState('douyin'),[provider,setProvider]=useState('tikhub');
 const [title,setTitle]=useState(''),[url,setUrl]=useState(''),[accountKey,setAccountKey]=useState(''),[ghid,setGhid]=useState('');
 const [limit,setLimit]=useState(20),[maxCalls,setMaxCalls]=useState(3),[from,setFrom]=useState(''),[to,setTo]=useState(''),[confirmed,setConfirmed]=useState(false);
 const [selected,setSelected]=useState<string[]>([]),[analysis,setAnalysis]=useState<Item|null>(null),[analysisJob,setAnalysisJob]=useState<Item|null>(null),[filter,setFilter]=useState('');
 const [busy,setBusy]=useState(false),[notice,setNotice]=useState(''),[failure,setFailure]=useState('');
 const [draftOwner,setDraftOwner]=useState('');
 const owner=t.state?.user?.id||'';
 const active=useRef(false),epoch=useRef(0),analysisAttempt=useRef<{id:string;items:string}|null>(null);
 const analysisRunning=!!analysisJob&&['queued','running'].includes(analysisJob.status);
 const load=async()=>{const n=++epoch.current;const [a,i,p,j]=await Promise.all([api('/benchmark-api/accounts'),api('/benchmark-api/items'),api('/benchmark-api/status'),api('/benchmark-api/analyze/job')]);if(n!==epoch.current)return;setAccounts(a.items);setItems(i.items);setProviders(p.providers);setAnalysis(i.analyses[0]||null);setAnalysisJob(j.job||null);setAccountId(old=>old||a.items[0]?.id||'');};
 useEffect(()=>{void load().catch(e=>setFailure(message(e)));return()=>{epoch.current++};},[t.state?.user?.id]);
 useEffect(()=>{analysisAttempt.current=null;setAnalysisJob(null);setAnalysis(null);if(!owner)return;try{const pending=JSON.parse(localStorage.getItem('benchmark-v2-analysis-request:'+owner)||'null');if(typeof pending?.id==='string'&&typeof pending?.items==='string')analysisAttempt.current=pending;const d=JSON.parse(localStorage.getItem('benchmark-v2-draft:'+owner)||'{}');setPlatform(d.platform||'douyin');setProvider(d.provider||'tikhub');setTitle(d.title||'');setUrl(d.url||'');setAccountKey(d.accountKey||'');setGhid(d.ghid||'');setLimit(d.limit||20);setMaxCalls(d.maxCalls||3);setFrom(d.from||'');setTo(d.to||'');setAccountId(d.accountId||'');}catch{/* A corrupt local draft does not prevent loading saved server records. */}setConfirmed(false);setDraftOwner(owner);},[owner]);
 useEffect(()=>{if(!owner||draftOwner!==owner)return;try{localStorage.setItem('benchmark-v2-draft:'+owner,JSON.stringify({platform,provider,title,url,accountKey,ghid,limit,maxCalls,from,to,accountId}));}catch{/* Storage can be disabled; fetched records remain server-persisted. */}},[owner,draftOwner,platform,provider,title,url,accountKey,ghid,limit,maxCalls,from,to,accountId]);
 useEffect(()=>{if(!owner||!analysisJob||['queued','running'].includes(analysisJob.status)||analysisAttempt.current?.id!==analysisJob.input?.request_id)return;analysisAttempt.current=null;try{localStorage.removeItem('benchmark-v2-analysis-request:'+owner)}catch{/* Server job remains authoritative. */}},[owner,analysisJob]);
 useEffect(()=>{if(!analysisRunning||!analysisJob)return;let stopped=false,timer:number;const tick=async()=>{try{const next=await api<Item>('/jobs/'+analysisJob.id);if(stopped)return;setAnalysisJob(next);setFailure(old=>old==='暂时无法读取分析进度，页面会继续重试。'?'':old);if(next.status==='done'&&next.result?.kind==='benchmark_api_analysis'){setAnalysis(next.result);setNotice(`已分析 ${next.result.sample_count} 份有文字的样本，仅代表所选样本范围。`);setFailure('')}else if(!['queued','running'].includes(next.status)){setFailure(next.error||'样本分析已停止，请核对任务状态。')}}catch{if(!stopped)setFailure('暂时无法读取分析进度，页面会继续重试。')}finally{if(!stopped)timer=window.setTimeout(tick,1200)}};timer=window.setTimeout(tick,800);return()=>{stopped=true;clearTimeout(timer)}},[owner,analysisJob?.id,analysisJob?.status]);
 const run=async(fn:()=>Promise<void>)=>{if(active.current)return;active.current=true;setBusy(true);setFailure('');setNotice('');try{await fn();}catch(e){setFailure(message(e));}finally{active.current=false;setBusy(false);}};
 const account=accounts.find(a=>a.id===accountId);
 const ready=(id:string)=>providers.some(p=>p.id===id&&p.configured);
 const shown=items.filter(x=>(!accountId||x.account_id===accountId)&&(!filter||`${x.title} ${x.body}`.includes(filter))&&(!from||(x.published&&x.published>=from))&&(!to||(x.published&&x.published<=to)));
 const chosen=shown.filter(x=>selected.includes(x.id));
 const analyzeSelected=()=>run(async()=>{if(!owner)throw Error('请登录后再分析样本');const ids=chosen.map(x=>x.id),key=[...ids].sort().join(',');const attempt=analysisAttempt.current?.items===key?analysisAttempt.current:{id:requestId(),items:key};analysisAttempt.current=attempt;try{localStorage.setItem('benchmark-v2-analysis-request:'+owner,JSON.stringify(attempt))}catch{/* The server still blocks concurrent analysis. */}let job:Item;try{job=await api<Item>('/benchmark-api/analyze',{item_ids:ids,request_id:attempt.id})}catch(e){const latest=await api<{job:Item|null}>('/benchmark-api/analyze/job').catch(()=>({job:null}));if(latest.job?.input?.request_id!==attempt.id)throw e;job=latest.job}setAnalysisJob(job);if(job.input?.request_id!==attempt.id){analysisAttempt.current=null;try{localStorage.removeItem('benchmark-v2-analysis-request:'+owner)}catch{}}if(job.status==='done'&&job.result?.kind==='benchmark_api_analysis')setAnalysis(job.result);setNotice('分析任务已提交；进度会自动更新，离开本页后也可恢复。')});
 const bind=()=>run(async()=>{if(url&&(!bindConfirmed||!ready(provider)))throw Error('请先确认本次链接识别费用并配置服务');setBindConfirmed(false);const a=await api('/benchmark-api/accounts',{platform,provider,title,url,account_key:accountKey,ghid,confirmed:bindConfirmed,max_calls:maxCalls,request_id:requestId()});await load();setAccountId(a.id);setSelected([]);setConfirmed(false);setNotice('账号已保存，可以获取最近作品。');});
 const fetchItems=()=>run(async()=>{if(!confirmed||!account||!ready(account.provider))throw Error('请先确认本次获取费用并选择已配置的账号');setConfirmed(false);const result=await api('/benchmark-api/fetch',{account_id:accountId,limit,date_from:from,date_to:to,max_calls:maxCalls,confirmed,request_id:requestId()});setConfirmed(false);await load();setNotice(`本次取得 ${result.count} 条，新增 ${result.added} 条，发出 ${result.calls} 次请求。${result.reason}。覆盖：部分。`);});
 const useItem=(x:Item)=>run(async()=>{
  if(!owner)throw new Error('请登录后再将参考资料带入创作。');
  const result=await api('/benchmark-api/items',{item_id:x.id});
  if(typeof result.source_id!=='string'||!result.source_id)throw new Error('保存结果缺少资料编号，请刷新后重试。');
  await t.refresh?.();
  // Shared with Studio.tsx: consume only for this owner on studio/text after draft recovery.
  try{sessionStorage.setItem('studio-transfer:'+owner,JSON.stringify({brief:'参考「'+x.title+'」创作自己的内容；请保留来源与覆盖限制。',source_ids:[result.source_id]}));}
  catch{throw new Error('参考资料已保存，但浏览器无法暂存创作交接，请检查存储权限后重试。');}
  window.location.hash='studio/text';
 });
 const addTopic=(x:Item)=>run(async()=>{
  const reference=await api('/benchmark-api/items',{item_id:x.id});
  if(!reference.source_id)throw new Error('对标样本未保存为可引用资料');
  const topic=await api('/studio/topics',{title:x.title,angle:'请结合已取得样本提炼自己的切入角度',source_ids:[reference.source_id],origin:'对标账号样本',origin_ref:'benchmark:'+x.id,status:'idea'});
  window.location.hash='studio/topics?topic='+encodeURIComponent(topic.id);
 });
 return <main className="benchmark-studio-v2" style={root}>
  {returnTo.startsWith('studio/flow?')&&<div className="bv-flow-return"><span>一站式创作 · 找方向</span><a href={'#'+returnTo}>← 返回一站式创作，继续当前作品</a></div>}
  <header className="bv-header"><div><span>DISCOVER / BENCHMARK</span><h1>灵感与对标</h1><p>看同行、看行业，找到值得讲给客户的内容。</p></div><div className="bv-head-count"><strong>{accounts.length}</strong><span>已添加账号</span><i/><strong>{items.length}</strong><span>已保存样本</span></div></header>
  <nav className="bv-paths" aria-label="发现内容"><button type="button" className={section==='peers'?'active':''} aria-pressed={section==='peers'} onClick={()=>setSection('peers')}><span>01 · 看同行</span><strong>同行账号与最近作品</strong><small>粘贴账号链接，获取作品，找到自己的创作角度。</small></button><button type="button" className={section==='industry'?'active':''} aria-pressed={section==='industry'} onClick={()=>setSection('industry')}><span>02 · 看行业</span><strong>行业资讯与平台热点</strong><small>关注信源、阅读资讯，都在本页完成。</small></button></nav>
  <div hidden={section!=='peers'}>
  {owner&&<BenchmarkLink key={owner} tikhubReady={ready('tikhub')}/>}
  <div role="status" aria-live="polite" style={{...subtle,marginBottom:14}}>{busy?'正在处理，请勿重复提交付费请求。':notice}</div>
  {failure&&<p role="alert" style={{...panel,color:'#982f2f'}}>{failure}</p>}
  <div className="bv-section-head"><div><h2>对标账号</h2><p>选择已保存账号继续研究，或添加一个新账号。</p></div><span>{accounts.length} 个账号</span></div>
  {!!accounts.length&&<div className="bv-accounts">{accounts.map(a=><button key={a.id} className={accountId===a.id?'selected':''} onClick={()=>{setAccountId(a.id);setSelected([]);setConfirmed(false)}}><span className="bv-platform">{platforms[a.platform]?.slice(0,1)||'号'}</span><span><strong>{a.title||'未命名账号'}</strong><small>{platforms[a.platform]||a.platform} · {a.last_fetch?`上次取得 ${a.last_fetch.count} 条`:'尚未获取作品'}</small></span><b>{accountId===a.id?'当前选择':'选择 →'}</b></button>)}</div>}
  <div className="bv-operations"><details className="benchmark-v2-bind" style={panel} open={!accounts.length}><summary style={{fontWeight:650,cursor:'pointer'}}>＋ 添加同行账号</summary><fieldset disabled={busy} className="bv-simple-fields"><div style={{...row,marginTop:18}}>
   <label style={field}>平台<select aria-label="平台" style={input} value={platform} onChange={e=>{setPlatform(e.target.value);setProvider('tikhub');setBindConfirmed(false);setAccountKey('');setGhid('')}}>{Object.entries(platforms).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
   <label style={field}>备注名称（可选）<input style={input} value={title} onChange={e=>setTitle(e.target.value)} maxLength={200}/></label>
  </div><label style={{...field,marginTop:12}}>账号 / 作品分享链接<input style={input} value={url} onChange={e=>{setUrl(e.target.value);setBindConfirmed(false)}} placeholder="粘贴完整 HTTPS 链接"/></label>
  <p style={subtle}>抖音可用主页或作品链接；公众号请用文章链接；视频号请用作品分享链接。</p>
  {!url&&accountKey&&<p style={subtle}>将使用设置中保存的账号标识绑定。</p>}
  {!!url&&<label className="bv-fee-consent"><input type="checkbox" checked={bindConfirmed} onChange={e=>setBindConfirmed(e.target.checked)}/>同意本次链接识别最多 {maxCalls} 次付费请求；失败或超时可能计费，不自动重试。</label>}
  <div className="button-row"><button style={button} disabled={(!url&&!accountKey)||(!!url&&(!bindConfirmed||!ready(provider)))} onClick={bind}>添加账号</button><button type="button" className="bv-settings-trigger" onClick={()=>setSettingsOpen(true)}>获取设置</button></div>
  {!!url&&!ready(provider)&&<p style={subtle}>获取服务尚未配置，请联系管理员；链接会保留。</p>}
  </fieldset></details>
  <section className="benchmark-v2-fetch" style={panel}><div className="bv-section-head"><div><h2>获取最近作品</h2><p>{account?`当前账号：${account.title} · ${platforms[account.platform]||account.platform}`:'选择或添加同行账号后，获取最近作品'}</p></div></div>
   <p style={subtle}>本次最多 {limit} 条{from||to?` · 日期范围：${from||'不限'} 至 ${to||'不限'}`:''}。仅保存实际取得的目录与文字。</p>
   <label className="bv-fee-consent"><input type="checkbox" disabled={busy} checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>同意本次获取最多 {maxCalls} 次付费请求；失败或超时可能计费，不自动重试。</label>
   <div className="button-row"><button style={button} disabled={busy||!account||!confirmed||!ready(account?.provider||'')} onClick={fetchItems}>获取最近作品</button><button type="button" disabled={busy} className="bv-settings-trigger" onClick={()=>setSettingsOpen(true)}>获取设置</button></div>{account&&!ready(account.provider)&&<p style={subtle}>尚未配置该账号的获取服务，请联系管理员。</p>}
   {account?.last_fetch&&<p style={subtle}>上次：{account.last_fetch.count} 条 / {account.last_fetch.calls} 次请求 · 部分覆盖 · {account.last_fetch.reason}</p>}
  </section>
  </div><section className="benchmark-v2-items" style={panel}><div style={{...row,justifyContent:'space-between'}}><h2 style={{fontSize:19}}>账号作品 · {shown.length}</h2><label style={field}>搜索已保存样本<input style={input} placeholder="标题或关键词" value={filter} onChange={e=>setFilter(e.target.value)}/></label><button style={button} disabled={busy||analysisRunning||!chosen.length||chosen.length>50} onClick={analyzeSelected}>{analysisRunning?'分析进行中…':`分析已选 ${chosen.length} 条`}</button></div><p style={subtle}>选择有文字的样本进行分析；模型服务可能计费。仅有作品目录时无法分析内容。</p>
   {analysisJob&&<div role="status" aria-live="polite" style={{background:'#eef4ef',border:'1px solid #b9cdc1',borderLeft:'4px solid #20574b',borderRadius:6,padding:'12px 16px',margin:'14px 0'}}><strong>{analysisRunning?'样本分析进行中':analysisJob.status==='done'?'样本分析已完成':'样本分析已停止'}</strong><p style={{...subtle,margin:'5px 0'}}>{analysisJob.progress||'正在读取任务状态'}{analysisRunning?' · 可离开本页，返回后自动恢复':''}</p>{analysisRunning&&<progress aria-label="样本分析正在进行" style={{width:'100%',height:10,accentColor:'#20574b'}}/>}{!analysisRunning&&analysisJob.status!=='done'&&<p style={{...subtle,margin:'5px 0',color:'#982f2f'}}>{analysisJob.error||'请核对任务结果后再提交。'}</p>}</div>}
   {!shown.length&&<p style={{...subtle,padding:'24px 0'}}>当前范围没有已保存内容。请先绑定账号并获取，或调整本地筛选。</p>}
   {shown.map(x=><article key={x.id} style={{borderTop:'1px solid #e2e8e4',padding:'18px 0'}}><div style={row}><input aria-label={'选择 '+x.title} type="checkbox" disabled={!x.body||busy} checked={selected.includes(x.id)} onChange={e=>setSelected(prev=>e.target.checked?[...prev,x.id]:prev.filter(id=>id!==x.id))}/><strong style={{flex:1}}>{x.title}</strong><span style={subtle}>{x.published||'日期缺失'}</span><button style={{...button,background:'#fff',color:'#20574b'}} disabled={busy||!x.body} onClick={()=>useItem(x)}>保存参考并进入创作</button><button style={{...button,background:'#fff',color:'#20574b'}} disabled={busy||!x.body} onClick={()=>addTopic(x)}>加入选题库</button></div><p style={subtle}>{kinds[x.text_kind]||'部分文字'} · 部分覆盖 · 缺失：{x.missing?.map((v:string)=>missingNames[v]||v).join('、')||'未报告'}</p>{x.body&&<details><summary style={{cursor:'pointer',fontSize:13}}>查看已取得文字</summary><p style={{whiteSpace:'pre-wrap',lineHeight:1.8,overflowWrap:'anywhere'}}>{x.body}</p></details>}{x.url&&<a style={subtle} href={x.url} target="_blank" rel="noreferrer">查看原始来源 ↗</a>}</article>)}
  </section>
  {analysis&&<section className="benchmark-v2-analysis" style={{...panel,borderTop:'3px solid #20574b'}}><h2 style={{fontSize:19}}>样本分析</h2><p style={subtle}>{analysis.sample_count} 份有文字的样本 · 日期 {analysis.dates?.join('、')||'缺失'} · 部分覆盖</p><div style={{whiteSpace:'pre-wrap',lineHeight:1.85,overflowWrap:'anywhere'}}>{analysis.body}</div></section>}
  <details className="bv-service-detail"><summary>数据来源与服务状态</summary><div>{providers.map(p=><span key={p.id}>{p.id==='tikhub'?'TikHub':'次幂'}：{p.configured?'已配置，实际覆盖以查询结果为准':'未配置，请联系管理员'}</span>)}</div><p>仅保存服务返回的真实目录与文字；未取得的口播、画面与视频内容会明确标记，不自动补造。</p></details>
  </div>
  <div hidden={section!=='industry'}><IndustryDiscovery t={t}/></div>
  {settingsOpen&&<div className="bv-settings-overlay" onClick={e=>{if(e.target===e.currentTarget&&!busy)setSettingsOpen(false)}} onKeyDown={e=>{if(e.key==='Escape'&&!busy)setSettingsOpen(false)}}><section className="bv-settings-dialog" role="dialog" aria-modal="true" aria-label="对标获取设置"><div className="bv-section-head"><h2>获取设置</h2><button autoFocus type="button" disabled={busy} onClick={()=>setSettingsOpen(false)}>完成</button></div><BenchmarkTechnicalSettings platform={platform} disabled={busy} value={{provider,accountKey,ghid,limit,maxCalls,from,to}} onChange={(v:BenchmarkPreferences)=>{setProvider(v.provider);setAccountKey(v.accountKey);setGhid(v.ghid);setLimit(v.limit);setMaxCalls(v.maxCalls);setFrom(v.from);setTo(v.to);setConfirmed(false);setBindConfirmed(false)}}/><p style={subtle}>服务密钥仍由管理员在后台管理。以上设置暂存本机，关闭后继续使用。</p></section></div>}
 </main>;
}

export function BenchmarkAdminSettings(){
 const [providers,setProviders]=useState<Provider[]>([]),[provider,setProvider]=useState('tikhub'),[key,setKey]=useState(''),[appId,setAppId]=useState(''),[secret,setSecret]=useState('');
 const [busy,setBusy]=useState(false),[status,setStatus]=useState(''),[error,setError]=useState('');const pending=useRef(false);
 useEffect(()=>{void api('/benchmark-api/settings').then(d=>setProviders(d.providers)).catch(e=>setError(message(e)));},[]);
 const save=async()=>{if(pending.current)return;pending.current=true;setBusy(true);setError('');setStatus('');try{const d=await api('/benchmark-api/settings',{provider,api_key:key,app_id:appId,app_secret:secret});setProviders(d.providers);setKey('');setSecret('');setStatus('已加密保存；未调用付费接口，套餐及实际覆盖尚待验证。');}catch(e){setError(message(e));}finally{pending.current=false;setBusy(false);}};
 return <section className="benchmark-admin-settings-v2" style={panel}><h2>对标 API 服务</h2><p style={subtle}>仅管理员配置。密钥加密存储于服务端，保存后不回显；用户页面只显示是否配置。</p>{providers.map(p=><p key={p.id} style={subtle}><strong>{p.id}</strong> · {p.configured?'已配置，未实测':'未配置'} · <a href={p.signup_url} target="_blank" rel="noreferrer">注册/控制台</a> · <a href={p.docs_url} target="_blank" rel="noreferrer">接口文档</a> · <a href={p.pricing_url} target="_blank" rel="noreferrer">费用说明</a></p>)}<div style={row}><label style={field}>服务<select style={input} value={provider} onChange={e=>{setProvider(e.target.value);setKey('');setSecret('');setStatus('');}}><option value="tikhub">TikHub</option><option value="cimidata">次幂（公众号）</option></select></label>{provider==='tikhub'?<label style={field}>API Key<input style={input} type="password" autoComplete="new-password" value={key} onChange={e=>setKey(e.target.value)}/></label>:<><label style={field}>App ID<input style={input} value={appId} onChange={e=>setAppId(e.target.value)}/></label><label style={field}>App Secret<input style={input} type="password" autoComplete="new-password" value={secret} onChange={e=>setSecret(e.target.value)}/></label></>}</div><button style={{...button,marginTop:16}} disabled={busy||(provider==='tikhub'?!key:!appId||!secret)} onClick={()=>void save()}>{busy?'保存中…':'加密保存'}</button><p role="status" style={subtle}>{status}</p>{error&&<p role="alert" style={{color:'#982f2f'}}>{error}</p>}</section>;
}

export function SkillImport({onImported}:{onImported?:(item:Item)=>void}={}){
 const [file,setFile]=useState<File|null>(null),[title,setTitle]=useState(''),[purpose,setPurpose]=useState('writing'),[preview,setPreview]=useState(''),[busy,setBusy]=useState(false),[status,setStatus]=useState(''),[error,setError]=useState('');
 const pending=useRef(false),readVersion=useRef(0),fileInput=useRef<HTMLInputElement>(null);
 const choose=async(f:File|null)=>{const v=++readVersion.current;setFile(null);setPreview('');setStatus('');setError('');if(!f)return;if(!f.name.toLowerCase().endsWith('.md')||f.size>240000){setError('仅接受最多240KB的 UTF-8 .md 文件。');return;}try{const body=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer());if(v!==readVersion.current)return;if(!body.trim()||body.includes('\0')||body.length>60000)throw new Error('正文需为非空文本，最多60000字。');setFile(f);setPreview(body);setTitle(f.name.slice(0,-3).slice(0,120));}catch(e){setError(message(e));}};
 const upload=async()=>{if(!file||pending.current)return;pending.current=true;setBusy(true);setError('');setStatus('');try{const form=new FormData();form.append('file',file);form.append('title',title);form.append('purpose',purpose);const item=await api<Item>('/benchmark-api/skills/upload',form);setStatus('已导入为草稿。请在能力管理中审阅后发布；文件中的脚本不会执行。');setFile(null);setPreview('');if(fileInput.current)fileInput.current.value='';onImported?.(item);}catch(e){setError(message(e));}finally{pending.current=false;setBusy(false);}};
 return <section className="benchmark-skill-import-v2" style={panel}><h2>导入 Skills 方法</h2><p style={subtle}>上传 Markdown 文本，预览确认后保存为草稿。不会安装依赖、执行脚本或自动发布。</p><label style={field}>Markdown 文件<input ref={fileInput} type="file" accept=".md,text/markdown" disabled={busy} onChange={e=>void choose(e.target.files?.[0]||null)}/></label><div style={{...row,marginTop:16}}><label style={field}>方法名称<input style={input} value={title} maxLength={120} onChange={e=>setTitle(e.target.value)}/></label><label style={field}>适用功能<select style={input} value={purpose} onChange={e=>setPurpose(e.target.value)}>{Object.entries({prompt_optimize:'提示词优化',writing:'内容创作',benchmark:'对标分析',profile:'身份访谈',brand:'品牌访谈',all:'全部功能'}).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>{preview&&<pre style={{padding:16,maxHeight:280,overflow:'auto',whiteSpace:'pre-wrap',background:'#f3f6f3',fontSize:13}}>{preview}</pre>}<button style={{...button,marginTop:16}} disabled={busy||!file||!title.trim()} onClick={()=>void upload()}>{busy?'导入中…':'确认导入为草稿'}</button><p role="status" style={subtle}>{status}</p>{error&&<p role="alert" style={{color:'#982f2f'}}>{error}</p>}</section>;
}
