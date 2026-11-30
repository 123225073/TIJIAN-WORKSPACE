import {spawn} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import assert from 'node:assert/strict';
import {chromium} from 'playwright-core';
import {measureContrast,settleUI} from './test-studio-color-states.mjs';

const dir=path.resolve('.runtime','topic-library-ui-'+Date.now());
fs.mkdirSync(dir,{recursive:true});
const socket=net.createServer();
await new Promise(resolve=>socket.listen(0,'127.0.0.1',resolve));
const port=socket.address().port;
await new Promise(resolve=>socket.close(resolve));
const base='http://127.0.0.1:'+port;
const packagedService=process.env.TIJIAN_TOPIC_TEST_BACKEND;
const service=spawn(packagedService?path.resolve(packagedService):path.resolve('.runtime/venv/Scripts/python.exe'),packagedService?[]:['scripts/studio-ui-fixture.py'],{
 windowsHide:true,stdio:['ignore','ignore','pipe'],env:{...process.env,TIJIAN_DATA:dir,TIJIAN_PORT:String(port),TIJIAN_ALLOW_SELF_REGISTRATION:'1'},
});
let errors='',browser;
service.stderr.on('data',chunk=>errors+=chunk);
try{
 let health;
 for(let i=0;i<150;i++){try{const response=await(await fetch(base+'/api/health')).json();if(response.ok){health=response;break}}catch{}await new Promise(resolve=>setTimeout(resolve,150))}
 if(!health)throw Error(errors||'Fixture not ready');
 if(packagedService)assert.equal(health.version,JSON.parse(fs.readFileSync('package.json','utf8')).version);
 const login=await fetch(base+'/api/auth/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:'topic@example.test',password:'isolated-test-only',name:'选题测试'})});
 assert.equal(login.status,200);
 const auth=await login.json(),headers={'Content-Type':'application/json',Authorization:'Bearer '+auth.token};
 assert.equal((await fetch(base+'/api/workspace',{method:'POST',headers,body:'{}'})).status,200);
 const longTitle='维保资料整理 · '+('高层住宅电梯维保作业与设备档案现场核对'.repeat(6));
 for(const title of ['电梯选型核对',longTitle]){
  const result=await fetch(base+'/api/studio/topics',{method:'POST',headers,body:JSON.stringify({title,angle:'检查实际现场条件，保留完整参数与客户需求。',rationale:'选题来自客户的实际疑问，可用现场信息和完整资料解释。'+(title===longTitle?'Reference'.repeat(26):''),origin:'隔离来源核对',next_action:'rework'})});
  assert.equal(result.status,200);
 }
 browser=await chromium.launch({headless:true,executablePath:'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',args:['--disable-gpu']});
 const page=await browser.newPage({viewport:{width:1480,height:960}}),pageErrors=[];
 const reminder=page.getByRole('button',{name:'稍后再做'});
 await page.addLocatorHandler(reminder,async()=>await reminder.click());
 page.on('pageerror',error=>pageErrors.push(error.message));
 page.on('dialog',dialog=>dialog.accept());
 await page.goto(base);
 await page.evaluate(token=>sessionStorage.setItem('tijian-session',token),auth.token);
 await page.goto(base+'/?ui=1#studio/topics');
 await page.getByRole('region',{name:'选题库列表管理'}).waitFor();
 await page.getByRole('row').filter({hasText:'电梯选型核对'}).waitFor();
 const layout=[];
 for(const {width,height,zoom=1} of [{width:1750,height:1045},{width:1366,height:768},{width:1000,height:700},{width:1000,height:700,zoom:1.25},{width:1000,height:700,zoom:1.5}]){
  const viewport={width,height};
  await page.evaluate(factor=>{document.body.style.zoom=String(factor)},zoom);
  await page.setViewportSize(viewport);await page.getByRole('searchbox',{name:'搜索选题'}).focus();await settleUI(page);
  const metrics=await page.evaluate(()=>{
   const search=document.querySelector('.tlc-search'),input=search.querySelector('input'),svg=search.querySelector('svg'),rect=search.getBoundingClientRect(),ir=input.getBoundingClientRect(),sr=svg.getBoundingClientRect(),style=getComputedStyle(input);
   const statuses=[...document.querySelectorAll('.tlc-status .tlc-next')].map(n=>{const r=document.createRange();r.selectNodeContents(n);return {lines:r.getClientRects().length,whiteSpace:getComputedStyle(n).whiteSpace}});
   const library=document.querySelector('.tlc');
   const selectAll=library.querySelector('thead .tlc-check label');
   const checkbox=selectAll.querySelector('input').getBoundingClientRect();
   const caption=selectAll.querySelector('span').getBoundingClientRect();
   const selectAllAligned=!caption.width||(Math.abs(checkbox.y+checkbox.height/2-caption.y-caption.height/2)<2&&caption.left>checkbox.right);
   return {height:rect.height,width:rect.width,inline:Math.abs((ir.top+ir.height/2)-(sr.top+sr.height/2))<2,border:style.borderTopWidth,inputShadow:style.boxShadow,statuses,overflow:document.documentElement.scrollWidth>innerWidth+2,libraryOverflow:library.scrollWidth>library.clientWidth+1,tableDisplay:getComputedStyle(library.querySelector('table')).display,selectAllAligned};
  });
  assert.equal(metrics.height,40*zoom,'search is one compact row at every scale');assert(metrics.inline,'search icon and input align horizontally');assert.equal(metrics.border,'0px');assert.equal(metrics.inputShadow,'none','focus ring belongs to the outer control only');assert(metrics.statuses.every(s=>s.lines===1&&s.whiteSpace==='nowrap'),'next-action status must stay on one line');
  const table=page.getByRole('table',{name:'选题列表'});
  await table.getByRole('columnheader',{name:'操作',exact:true}).waitFor({state:'attached'});
  for(const title of ['电梯选型核对',longTitle]){
   const row=table.getByRole('row').filter({hasText:title});
   const buttons=row.getByRole('button');
   assert.deepEqual(await buttons.allTextContents(),['编辑','修改选题','发布稿']);
   await buttons.first().scrollIntoViewIfNeeded();
   const hits=await buttons.evaluateAll(nodes=>nodes.map(button=>{
    const rect=button.getBoundingClientRect();
    const cell=button.closest('td').getBoundingClientRect();
    const panel=button.closest('.tlc').getBoundingClientRect();
    const fits=rect.left>=Math.max(0,cell.left,panel.left)-0.5&&rect.right<=Math.min(innerWidth,cell.right,panel.right)+0.5&&rect.top>=0&&rect.bottom<=innerHeight;
    const y=(rect.top+rect.bottom)/2;
    const hittable=[rect.left+3,(rect.left+rect.right)/2,rect.right-3].every(x=>button.contains(document.elementFromPoint(x,y)));
    return {label:button.textContent,enabled:!button.disabled,fits,hittable,top:rect.top};
   }));
   assert(hits.every(hit=>hit.enabled&&hit.fits&&hit.hittable),JSON.stringify({viewport,zoom,title,hits}));
   if(metrics.tableDisplay==='table')assert.equal(new Set(hits.map(hit=>hit.top)).size,1,'all desktop actions share one line');
  }
  assert(!metrics.overflow&&!metrics.libraryOverflow,JSON.stringify({viewport,zoom,metrics}));
  assert(metrics.selectAllAligned,'checkbox and select-all caption align horizontally');
  const contrast=await page.evaluate(measureContrast,{scope:'.tlc'});assert.equal(contrast.violations.length,0,JSON.stringify(contrast.violations));
  await page.getByRole('searchbox',{name:'搜索选题'}).scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(dir,'topics-'+width+'-'+zoom+'.png')});layout.push({viewport,zoom,...metrics});
 }
 const narrowRow=page.getByRole('row').filter({hasText:longTitle});
 await narrowRow.getByRole('button',{name:'修改选题',exact:true}).click();
 await page.getByRole('textbox',{name:'选题标题'}).waitFor();
 await page.getByRole('button',{name:'取消',exact:true}).click();
 const publishButton=narrowRow.getByRole('button',{name:'发布稿',exact:true});
 await narrowRow.getByRole('button',{name:'编辑',exact:true}).focus();
 await page.keyboard.press('Tab');
 assert(await narrowRow.getByRole('button',{name:'修改选题',exact:true}).evaluate(button=>button===document.activeElement));
 await page.keyboard.press('Tab');
 assert(await publishButton.evaluate(button=>button===document.activeElement));
 await page.keyboard.press('Enter');
 await page.getByRole('heading',{name:longTitle,exact:true}).waitFor();
 await page.getByRole('button',{name:'返回选题列表'}).click();
 await page.evaluate(()=>{document.body.style.zoom=''});
 await page.setViewportSize({width:1480,height:960});
 const search=page.getByRole('searchbox',{name:'搜索选题'});
 await search.click();await page.keyboard.insertText('电梯选型');
 await page.getByRole('button',{name:'清空选题搜索'}).waitFor({timeout:5000});
 await page.getByText(longTitle,{exact:true}).waitFor({state:'hidden'});
 assert.equal(await page.locator('.tlc-title').count(),1);
 await page.getByRole('button',{name:'清空选题搜索'}).click();assert.equal(await search.inputValue(),'');
 await page.getByText(longTitle,{exact:true}).waitFor();assert.equal(await page.locator('.tlc-title').count(),2);
 const topicRow=page.getByRole('row').filter({hasText:'电梯选型核对'});
 await topicRow.getByRole('button',{name:'编辑',exact:true}).click();
 await page.waitForURL(/#studio\/flow\?work=.+&step=2$/);
 const matrixUrl=page.url();
 await page.getByRole('article',{name:'母版正文'}).waitFor();
 await page.getByRole('button',{name:'选题库',exact:true}).click();
 await topicRow.getByRole('button',{name:'编辑',exact:true}).click();
 await page.waitForURL(matrixUrl);
 await page.getByRole('button',{name:'选题库',exact:true}).click();
 await topicRow.getByRole('button',{name:'修改选题',exact:true}).click();
 await page.getByRole('textbox',{name:'切入角度'}).fill('先核对参数与使用场景');
 await page.getByRole('button',{name:'保存选题'}).click();
 await page.getByText('选题已保存').waitFor();
 await topicRow.getByRole('checkbox').check();
 await page.getByRole('button',{name:'批量归档'}).click();
 await page.getByText('已归档 1 条选题').waitFor();
 await page.getByRole('button',{name:'已归档',exact:true}).click();
 await topicRow.waitFor();
 assert.equal(await page.getByRole('columnheader',{name:'操作',exact:true}).count(),0);
 await topicRow.getByRole('checkbox').check();
 await page.getByRole('button',{name:'批量恢复'}).click();
 await page.getByRole('button',{name:'可用选题'}).click();
 await topicRow.waitFor();
 await page.getByRole('checkbox',{name:'选择当前列表全部选题'}).check();
 const selectedContrast=await page.evaluate(measureContrast,{scope:'.tlc'});assert.equal(selectedContrast.violations.length,0,JSON.stringify(selectedContrast.violations));
 await page.getByRole('button',{name:/批量删除/}).click();
 await page.getByText('已移入回收区 2 条选题').waitFor();
 await page.getByRole('button',{name:'回收区'}).click();
 await page.getByText('电梯选型核对').waitFor();
 await page.getByRole('checkbox',{name:'选择当前列表全部选题'}).check();
 await page.getByRole('button',{name:/批量恢复/}).click();
 await page.getByRole('button',{name:'可用选题'}).click();
 await page.getByText('先核对参数与使用场景').waitFor();
 const topics=await(await fetch(base+'/api/studio/topics',{headers})).json();
 assert.equal(topics.items.length,2);
 assert(topics.items.some(x=>x.title==='电梯选型核对'&&x.angle==='先核对参数与使用场景'));
 assert.deepEqual(pageErrors,[]);
 fs.writeFileSync(path.join(dir,'result.json'),JSON.stringify({passed:true,layout,search_filter_and_clear:true,private_data:false,live_providers_called:false},null,2));
 console.log(JSON.stringify({passed:true,checks:['five window and zoom layouts','three visible and hittable row actions','keyboard activation of publishing draft','search and clear','matrix opening','inline topic edit','archive and restore','batch soft delete and restore','persisted edit'],dir}));
}finally{if(browser)await browser.close();service.kill()}
