import assert from 'node:assert/strict';
import {chromium} from 'playwright-core';
import {startIsolatedUI} from './test-studio-color-states.mjs';

const fixture=await startIsolatedUI('feedback-writing-ui');
let browser;
try{
 const {base,call,auth}=fixture;
 await call('/workspace',{});
 const previous=await call('/objects/profile',{title:'此前的定位',status:'accepted'});
 const latest=await call('/objects/profile',{title:'当前最新定位',status:'accepted'});
 const makeDraft=(brief,profile)=>call('/studio/text/drafts',{title:brief,profile_id:profile,input:{brief,format:'公众号文章'}});
 const legacy=await makeDraft('旧草稿等待继续编辑',previous.id);
 const fresh=await makeDraft('新草稿单独验证',previous.id);
 browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe',args:['--disable-gpu']});
 const context=await browser.newContext({viewport:{width:1530,height:1000},permissions:['clipboard-read','clipboard-write']});
 const page=await context.newPage();
 const errors=[];page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',route=>new URL(route.request().url()).origin===base?route.continue():route.abort());
 await context.addInitScript(token=>sessionStorage.setItem('tijian-session',token),auth.token);
 const open=id=>page.goto(base+'/?ui=1#studio/text?draft='+id);
 const profile=page.getByRole('combobox',{name:/我的 IP/});
 const form=page.getByLabel('内容形式');
 const words=page.getByLabel('目标字数');
 const waitForProfile=async id=>{await profile.waitFor();await page.waitForFunction(value=>Array.from(document.querySelectorAll('.st-context select')).some(node=>node.value===value),id)};
 const waitForSavedChoice=async(id,value)=>{
  for(let attempt=0;attempt<25;attempt++){
   const row=(await call('/studio/text/drafts')).items.find(draft=>draft.id===id);
   if(row?.profile_mode==='selected'&&row.profile_id===value)return;
   await page.waitForTimeout(120);
  }
  throw Error('未保存本次选定的 IP');
 };

 await open(legacy.id);
 await waitForProfile(latest.id);
 assert.equal(await words.inputValue(),'1500');
 await form.selectOption('小红书文案');assert.equal(await words.inputValue(),'400');
 await form.selectOption('知乎回答');assert.equal(await words.inputValue(),'1500');
 await form.selectOption('公众号文章');assert.equal(await words.inputValue(),'1500');
 await words.fill('735');
 await profile.selectOption(previous.id);await waitForSavedChoice(legacy.id,previous.id);
 await page.evaluate(()=>localStorage.clear());await page.reload();await waitForProfile(previous.id);
 assert.equal(await words.inputValue(),'735');
 await profile.selectOption('');await waitForSavedChoice(legacy.id,'');
 await page.evaluate(()=>localStorage.clear());await page.reload();await waitForProfile('');
 await open(fresh.id);await waitForProfile(latest.id);

 const job=await call('/studio/text/generate',{draft_id:fresh.id,brief:'独立文章滚动验收',format:'公众号文章',target_words:1500,profile_id:latest.id});
 let contentId='';
 for(let attempt=0;attempt<45;attempt++){
  const result=await call('/jobs/'+job.id);
  if(result.status==='done'){contentId=result.result.content_id;break}
  if(result.status==='failed')throw Error(result.error);
  await page.waitForTimeout(160);
 }
 assert(contentId);
 const article=(await call('/state')).objects.find(row=>row.id===contentId);
 const body=Array.from({length:35},(_,i)=>`第${i+1}段。请把井道测量记录和安装范围放在一起核对，再确认报价包含哪些服务。`).join('\n\n');
 await call('/objects/'+contentId,{version:article.version,body},'PATCH');
 await page.reload();
 const scroller=page.getByRole('region',{name:'滚动阅读文章'});
 await scroller.waitFor();
 const copy=page.getByRole('button',{name:'复制公众号图文',exact:true});
 assert.equal(await page.locator('.article-canvas-actions').getByRole('button',{name:'复制公众号图文',exact:true}).count(),1);
 await copy.click();
 await page.getByRole('status').filter({hasText:'已复制图文'}).waitFor();
 assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/第35段/);

 const metrics=()=>page.evaluate(()=>{
  const rect=selector=>document.querySelector(selector).getBoundingClientRect().top;
  const box=document.querySelector('.article-paper-scroll');
  return {scroll:box.scrollTop,toolbar:rect('.article-canvas-actions'),input:rect('.st-editor'),
   pictures:rect('.article-canvas-images'),page:document.querySelector('.page-area').scrollTop};
 });
 await scroller.scrollIntoViewIfNeeded();
 const before=await metrics();
 await scroller.hover();await page.mouse.wheel(0,660);
 await page.waitForFunction(()=>document.querySelector('.article-paper-scroll').scrollTop>=300);
 const after=await metrics();
 assert(after.scroll>before.scroll);
 for(const key of ['toolbar','input','pictures','page'])assert(Math.abs(after[key]-before[key])<2,key+' moved');
 await scroller.focus();await page.keyboard.press('End');
 await page.waitForFunction(()=>{const box=document.querySelector('.article-paper-scroll');return box.scrollHeight-box.clientHeight-box.scrollTop<3});
 const end=scroller.getByText(/第35段/);
 assert(await end.evaluate(node=>node.getBoundingClientRect().bottom<=window.innerHeight));
 await page.getByRole('tab',{name:'阅读预览'}).click();
 await page.locator('iframe.wa-proof-frame').waitFor();
 await page.frameLocator('iframe.wa-proof-frame').getByText(/第35段/).waitFor();
 assert.deepEqual(errors,[]);
 console.log('通过：平台篇幅、独立 IP 选择、顶部图文复制、长文滚动、公众号预览');
}finally{await browser?.close();fixture.close()}
