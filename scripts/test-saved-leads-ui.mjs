import assert from 'node:assert/strict';
import path from 'node:path';
import {spawnSync} from 'node:child_process';
import {chromium} from 'playwright-core';
import {startIsolatedUI} from './test-studio-color-states.mjs';

const fixture=await startIsolatedUI('saved-leads-ui');
let browser;
try {
 const {base,call,auth,directory,env}=fixture;
 await call('/workspace',{});
 await call('/objects/profile',{title:'隔离验收定位',position:'测试 UI',status:'accepted'});
 const seed=spawnSync(path.resolve('.runtime/venv/Scripts/python.exe'),['-c',String.raw`
import json,sys
from pathlib import Path
from PIL import Image
from backend import store as s,topics
d=json.load(sys.stdin)
owner=d['owner']
s.put(owner,'source',{'title':'历史收藏的旧改线索','url':'https://example.test/legacy','source_type':'微博热榜线索','status':'summary'})
s.put(owner,'hotlist',{'title':'微博','platform':'weibo','fetched_at':s.now(),'items':[
    {'title':'测试榜单的电梯新线索','url':'https://example.test/new','rank':1,'heat':'42','body':''},
    {'title':'测试榜单的另一则资讯','url':'https://example.test/other','rank':2,'heat':'7','body':''}]})
topics.backfill_saved_leads()
Image.new('RGB',(256,256),'#29445a').save(Path(d['directory'])/'隔离上传素材.png')
`],{env:{...env,PYTHONUTF8:'1'},input:JSON.stringify({owner:auth.user.id,directory}),encoding:'utf8',windowsHide:true});
 assert.equal(seed.status,0,seed.stderr);
 browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe',args:['--disable-gpu']});
 const page=await browser.newPage({viewport:{width:1530,height:1000}});
 const errors=[];page.on('pageerror',error=>errors.push(error.message));
 await fixture.attach(page);
 const reminder=page.getByRole('button',{name:'稍后再做'});
 await page.addLocatorHandler(reminder,()=>reminder.click());
 await page.goto(base+'/?ui=1#benchmark');
 await page.getByRole('button',{name:/行业资讯与平台热点/}).click();
 await page.getByRole('button',{name:'平台热点',exact:true}).click();
 const search=page.getByRole('searchbox',{name:'搜索行业内容'});
 await search.fill('  电梯新  ');
 const row=page.getByRole('button',{name:/测试榜单的电梯新线索/});
 await row.waitFor();
 await page.getByRole('button',{name:/测试榜单的另一则资讯/}).waitFor({state:'hidden'});
 const tools=page.locator('.bv-industry-tools');
 const measure=()=>tools.evaluate(node=>{
  const input=node.querySelector('input').getBoundingClientRect(),tabs=node.querySelector('.work-tabs').getBoundingClientRect();
  return {centers:Math.abs((input.top+input.bottom-tabs.top-tabs.bottom)/2),searchLeft:input.left,tabsRight:tabs.right};
 });
 const layout=await measure();
 assert(layout.centers<4&&layout.searchLeft>layout.tabsRight);
 await page.screenshot({path:path.join(directory,'industry-search.png')});

 const reader=page.getByRole('dialog',{name:'行业内容',exact:true});
 await row.click();await reader.waitFor();
 await reader.getByText('仅取得标题线索，正文请到原始来源核实。').click();assert(await reader.isVisible());
 const area=await reader.boundingBox();
 assert(area.width<=521&&area.x>400);
 assert.match(await reader.evaluate(node=>getComputedStyle(node,'::backdrop').backgroundColor),/^rgba\(/);
 await page.mouse.click(area.x-25,area.y+80);
 await reader.waitFor({state:'hidden'});
 assert(await row.evaluate(node=>node===document.activeElement));
 await row.click();await reader.waitFor();await page.keyboard.press('Escape');await reader.waitFor({state:'hidden'});
 await row.click();await reader.getByRole('button',{name:'保存到选题库',exact:true}).click();
 await reader.getByRole('status').filter({hasText:'已保存到选题库'}).waitFor();
 await page.screenshot({path:path.join(directory,'saved-reader.png')});
 await reader.getByRole('link',{name:'在选题库查看'}).click();
 await page.waitForURL(/#studio\/topics\?leads=1&focus=/);
 await page.locator('.tlc tr[data-focused=true]').getByText('测试榜单的电梯新线索',{exact:true}).waitFor();
 await page.getByText('历史收藏的旧改线索',{exact:true}).waitFor();
 const topicSearch=page.getByRole('searchbox',{name:'搜索选题'});
 await topicSearch.fill('旧改');
 await page.getByText('测试榜单的电梯新线索',{exact:true}).waitFor({state:'hidden'});
 assert(await page.getByText('历史收藏的旧改线索',{exact:true}).isVisible());
 const items=(await call('/studio/topics')).items;
 assert.equal(items.length,2);
 const hits=await call('/search?q='+encodeURIComponent('历史收藏'));
 assert(hits.some(x=>x.kind==='studio_topic'&&x.route.includes('focus=')));

 await page.getByRole('button',{name:'当前任务',exact:true}).click();
 const tasks=page.getByRole('dialog',{name:/当前任务/});
 await tasks.waitFor();
 const tasksBox=await tasks.boundingBox();
 await page.mouse.click(Math.max(10,tasksBox.x-35),tasksBox.y+30);
 await tasks.waitFor({state:'hidden'});
 await page.goto(base+'/?ui=1#studio/assets');
 const upload=page.getByLabel('上传素材',{exact:true});
 await upload.waitFor();
 const chrome=await upload.evaluate(node=>({opacity:getComputedStyle(node).opacity,width:node.closest('label').getBoundingClientRect().width}));
 assert.equal(chrome.opacity,'0');assert(chrome.width<210);
 await upload.setInputFiles(path.join(directory,'隔离上传素材.png'));
 await page.locator('.st-asset-card').getByText(/隔离上传素材/).waitFor();
 await page.screenshot({path:path.join(directory,'asset-toolbar.png')});
 await page.setViewportSize({width:1000,height:720});
 assert(await page.locator('.st-assets-toolbar').evaluate(node=>node.scrollWidth<=node.clientWidth+2));
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({passed:true,leadCount:items.length,downloadOrigin:true,drawerDismissal:true,taskDismissal:true,upload:true,directory}));
}finally{await browser?.close();fixture.close()}
