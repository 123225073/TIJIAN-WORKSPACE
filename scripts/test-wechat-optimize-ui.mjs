import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import {chromium} from 'playwright-core';
import {measureContrast,settleUI} from './test-studio-color-states.mjs';

const directory=fs.mkdtempSync(path.resolve('.runtime/wechat-optimize-ui-'));
const socket=net.createServer();
await new Promise(resolve=>socket.listen(0,'127.0.0.1',resolve));
const port=socket.address().port;
await new Promise(resolve=>socket.close(resolve));
const base='http://127.0.0.1:'+port;
const service=spawn(path.resolve('.runtime/venv/Scripts/python.exe'),['scripts/studio-ui-fixture.py'],{
 windowsHide:true,stdio:['ignore','ignore','pipe'],
 env:{...process.env,TIJIAN_DATA:directory,TIJIAN_PORT:String(port),TIJIAN_ALLOW_SELF_REGISTRATION:'1'},
});
let browser,errors='';
service.stderr.on('data',chunk=>errors+=chunk);
try{
 let ready=false;
 for(let attempt=0;attempt<120;attempt++){
  try{ready=(await(await fetch(base+'/api/health')).json()).ok;if(ready)break}catch{}
  await new Promise(resolve=>setTimeout(resolve,150));
 }
 assert(ready,errors);
 const login=await fetch(base+'/api/auth/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:'optimize@example.test',password:'isolated-optimize-test',name:'文章优化验收'})});
 assert.equal(login.status,200);
 const {token}=await login.json();
 const api=async(url,body)=>{
  const response=await fetch(base+'/api'+url,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},body:JSON.stringify(body)});
  assert(response.ok,url+' '+response.status);
  return response.json();
 };
 await api('/workspace',{});
 const title='电梯维保档案怎么核对';
 const topic=await api('/studio/topics',{title});
 const originalBody='上门前核对设备编号、维保周期和上次发现的问题。\n\n'+
  '保留现场记录中的原始编号，便于回查。'+('ReferenceNumber'.repeat(18));
 const saved=await api('/studio/deliveries',{topic_id:topic.id,platform:'wechat',title,body:originalBody});
 browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',args:['--disable-gpu']});
 const page=await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
 const reminder=page.getByRole('button',{name:'稍后再做'});
 await page.addLocatorHandler(reminder,async()=>await reminder.click());
 const pageErrors=[];
 page.on('pageerror',error=>pageErrors.push(error.message));
 await page.goto(base);
 await page.evaluate(token=>sessionStorage.setItem('tijian-session',token),token);
 await page.goto(base+'/?ui=1#studio/topics?topic='+topic.id);
 const trigger=page.getByRole('button',{name:'AI 优化正文',exact:true});
 const dialog=page.getByRole('dialog',{name:'公众号文章 AI 优化'});
 const field=dialog.getByRole('textbox',{name:/优化方向/});
 const start=dialog.getByRole('button',{name:'开始优化'});
 const checkContrast=async()=>{
  await settleUI(page);
  const {checked,violations}=await page.evaluate(measureContrast,{scope:'.wo-page'});
  assert(checked>0);
  assert.deepEqual(violations,[]);
 };
 await trigger.click();
 await dialog.waitFor();
 assert.equal(await dialog.getByRole('button',{name:'文章正文',exact:true}).getAttribute('aria-pressed'),'true');
 assert(await dialog.getByRole('button',{name:'关闭 AI 优化页面'}).evaluate(button=>document.activeElement===button));
 await page.keyboard.press('Escape');
 await dialog.waitFor({state:'hidden'});
 assert(await trigger.evaluate(button=>document.activeElement===button),'closing the dialog restores focus to its entry');
 await trigger.click();
 const layouts=[{width:1440,height:900},{width:1000,height:700},{width:375,height:667}];
 for(const viewport of layouts){
  await page.setViewportSize(viewport);
  await checkContrast();
  const metrics=await dialog.evaluate(node=>{
   const background=getComputedStyle(node);
   const header=node.querySelector('.wo-topbar').getBoundingClientRect();
   const action=node.querySelector('.wo-primary').getBoundingClientRect();
   const buttons=[...node.querySelectorAll('button')].map(button=>button.getBoundingClientRect());
   return {background:background.backgroundColor,image:background.backgroundImage,horizontalOverflow:node.scrollWidth>node.clientWidth+1,
    barSpansWindow:Math.abs(header.width-node.clientWidth)<1,actionOnScreen:action.bottom<=innerHeight,
    minimumTarget:Math.min(...buttons.map(rect=>Math.min(rect.width,rect.height)))};
  });
  assert.equal(metrics.background,'rgb(11, 13, 18)');
  assert.equal(metrics.image,'none');
  assert(metrics.barSpansWindow&&!metrics.horizontalOverflow&&metrics.minimumTarget>=44,JSON.stringify(metrics));
  if(viewport.width>=1000)assert(metrics.actionOnScreen,'desktop setup fits above the fold');
  await page.screenshot({path:path.join(directory,'setup-'+viewport.width+'.png')});
 }
 await page.setViewportSize({width:1000,height:700});
 await dialog.getByRole('button',{name:'封面画面建议'}).click();
 assert.equal(await dialog.getByRole('button',{name:'封面画面建议'}).getAttribute('aria-pressed'),'true');
 await dialog.getByRole('button',{name:'文章正文',exact:true}).focus();
 await page.keyboard.press('Space');
 assert.equal(await dialog.getByRole('button',{name:'文章正文',exact:true}).getAttribute('aria-pressed'),'true');
 const instruction='把正文压缩到约 900 字，保留案例和图片位置。';
 await field.fill(instruction);
 const optimizeRoute='**/api/studio/deliveries/*/optimize';
 await page.route(optimizeRoute,route=>route.fulfill({status:400,contentType:'application/json',body:JSON.stringify({detail:'尚未绑定可用模型，请先配置'})}));
 await start.click();
 await dialog.getByRole('alert').getByText('尚未绑定可用模型，请先配置').waitFor();
 assert.equal(await field.inputValue(),instruction);
 await checkContrast();
 await page.unroute(optimizeRoute);
 const request=page.waitForRequest(event=>event.url().endsWith('/optimize'));
 await start.click();
 assert.equal((await request).postDataJSON().instruction,instruction);
 await dialog.getByText('实时输出',{exact:true}).waitFor();
 const motion=await dialog.locator('.wo-spin').first().evaluate(node=>getComputedStyle(node).animationName);
 assert.equal(motion,'none');
 await page.screenshot({path:path.join(directory,'progress.png')});
 await dialog.getByRole('heading',{name:'优化完成，等待你审核'}).waitFor({timeout:15000});
 const initial=(await api('/studio/deliveries')).items.find(item=>item.topic_id===topic.id);
 const proposal='隔离优化后的完整正文。';
 assert.equal(initial.id,saved.id);
 assert.equal(initial.body,originalBody);
 await dialog.getByText(proposal,{exact:false}).waitFor();
 await checkContrast();
 await page.screenshot({path:path.join(directory,'review-1000.png')});
 await page.setViewportSize({width:375,height:667});
 assert(await dialog.evaluate(node=>node.scrollWidth<=node.clientWidth+1),'long draft content wraps without horizontal scrolling');
 assert(await dialog.locator('.wo-compare-pair').evaluate(node=>{
  const [original,candidate]=Array.from(node.children,child=>child.getBoundingClientRect());
  return candidate.top>=original.bottom&&Math.abs(candidate.left-original.left)<1;
 }));
 await dialog.getByRole('button',{name:'保留原稿，稍后再说'}).click();
 await dialog.waitFor({state:'hidden'});
 assert.equal((await api('/studio/deliveries')).items.find(item=>item.id===initial.id).body,initial.body);
 await page.getByRole('button',{name:'查看 AI 优化结果'}).click();
 const apply=dialog.getByRole('button',{name:'应用到发布稿'});
 await apply.focus();
 assert(await apply.evaluate(node=>{
  const rect=node.getBoundingClientRect();
  const header=node.closest('.wo-page').querySelector('.wo-topbar').getBoundingClientRect();
  return rect.top>=header.bottom&&node.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2));
 }));
 await page.keyboard.press('Enter');
 await dialog.waitFor({state:'hidden'});
 const applied=(await api('/studio/deliveries')).items.find(item=>item.id===initial.id);
 assert.equal(applied.title,initial.title);
 assert(applied.body.includes(proposal));
 assert.deepEqual(pageErrors,[]);
 console.log(JSON.stringify({passed:true,directory,checked:['three viewport widths, dark palette, contrast and control size','keyboard selection, closing, focus return and applying','inline error retains input','reduced-motion progress','review keeps original until explicit apply']}));
}finally{
 if(browser)await browser.close();
 service.kill();
}
