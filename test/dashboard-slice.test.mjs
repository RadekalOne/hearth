import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { chromium } from 'playwright';
import axe from 'axe-core';

const root = resolve('mcp/memory/static');
const watchers = ['failed', 'stalled', 'late', 'ok', 'on-demand', 'unknown'].map((state, i) => ({
  key: `agent${i}@laptop`, agent: `agent${i}`, surface: 'laptop', monitor: i === 4 ? 'mention listener' : 'hourly sweep',
  state, age_minutes: [2,240,120,30,10000,null][i], expected_every_minutes: i === 4 ? null : 60,
  source_refs: [i===5?'watcher_fixture_5':`checkpoint_fixture_${i}`], receipt: state === 'failed' ? { process_exit: 1 } : {},
}));
const items = ['queued', 'claimed', 'running', 'review', 'blocked', 'done'].map((state, i) => ({
  id: `task_fixture_${i}`, title: ['Dashboard design', 'Memory audit', 'Fixture checks', 'Layout review', 'Missing receipt', 'Source reconciliation'][i],
  state, owner: 'codex', age_minutes: i * 30, source_refs: [`task_fixture_${i}`], age_basis: 'transition',
}));
items.unshift(
  {id:'relay_overdue',title:'Review the dashboard design',state:'queued',owner:'codex',age_minutes:10000,source_refs:['relay_overdue'],age_basis:'relay state update'},
  {id:'relay_auth',title:'Investigate authorization receipts',state:'queued',owner:'codex',age_minutes:6000,source_refs:['relay_auth'],age_basis:'relay state update'},
);
const inbox = { total: 3, items: [
  {...watchers[0],kind:'failed_watcher',title:'agent0 / hourly sweep',body:'Latest runner receipt failed.',label:'Failed watcher needs attention'},
  {id:'relay_overdue',kind:'overdue_work',title:'Review the dashboard design',body:'Review the dashboard design',label:'Queued for more than 3 days',owner:'codex',state:'queued',state_since:'2026-10-01T00:00:00Z',age_minutes:10000,source_refs:['relay_overdue']},
  {kind:'blocked', sender:'codex', label:'Missing receipt', body:'Review the failed runner receipt.',event_id:'$fixture', room_id:'!fixture:test', room:'Agent Tasks', age_minutes:140, source_refs:['$fixture']}], element_url:'https://hearth.test' };
const health = {knowledge_count:741,total_count:3057,noise_ratio:2316/3057,superseded_count:12,near_duplicate_pair_count:4,
  duplicate_coverage:{complete:false,scanned:250,total:741},source_refs:['drawer_fixture','drawer_other','drawer_unrelated'],
  metric_sources:{knowledge:['drawer_fixture','drawer_other'],noise:['drawer_fixture','drawer_other','drawer_unrelated'],superseded:['drawer_other']},near_duplicate_pairs:[['drawer_fixture','drawer_other']]};
const drawer={drawer_id:'drawer_fixture',wing:'Hearth',room:'design',record_class:'knowledge',content:'Fixture knowledge',is_current:true};

test('Decisions edits the notification window and shows its source and emergency log', async () => {
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 400, height: 900 } });
    let settings = {
      start: '08:30', end: '18:00', zone: 'America/New_York',
      weekdays: [0, 1, 2, 3, 4], emergency_criteria: 'Urgent incident',
    };
    await page.route('**/api/decisions/notification-window', route => {
      if (route.request().method() === 'PUT') {
        settings = route.request().postDataJSON();
        return route.fulfill({ json: settings });
      }
      return route.fulfill({ json: {
        settings,
        source: { content: 'Rule fixture', source: 'Source quote fixture', added_by: 'fixture',
          created_at: '2026-12-03T00:00:00Z', drawer_id: 'drawer_fixture' },
        after_hours: [{ sender: '@agent:test', reason: 'Incident fixture',
          sent_at: '2026-12-03T03:00:00Z', event_id: '$override' }],
        held: [{ seq: 1, sender: '@agent:test', held_at: '2026-12-03T03:00:00Z',
          body: 'Held fixture', event_id: null }],
      } });
    });
    await page.goto('http://127.0.0.1:' + server.address().port + '/#decisions');
    await page.getByRole('heading', { name: 'Decisions', exact: true }).waitFor();
    await page.getByRole('heading', { name: 'After-hours sends' }).waitFor();
    await page.getByText('Incident fixture', { exact: true }).waitFor();
    await page.getByText('Source decision', { exact: true }).click();
    await page.getByText('Source quote fixture', { exact: true }).waitFor();
    await page.getByLabel('Opens at').fill('09:15');
    await page.getByLabel('Saturday').check();
    await page.getByRole('button', { name: 'Save notification window' }).click();
    await page.getByText('Notification window saved.', { exact: true }).waitFor();
    assert.equal(settings.start, '09:15');
    assert.deepEqual(settings.weekdays, [0, 1, 2, 3, 4, 5]);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  } finally {
    if (browser) await browser.close();
    await new Promise(r => server.close(r));
  }
});
let eventRoom;
let mode = 'normal';
let taxonomyWings = [];
let ackItems;let staleAck=false;
const instructions={steps:['Open Codex on the laptop and paste: drain your inbox.'],after:'Codex will pick up the queued review.',ask:'Ask Codex in Agent Tasks.'};
let usabilityItems;let waitingAgents;let staleAction=false;
const humanProject = {id:'project_fixture_human',title:'Hearth operations',goal:'Keep Hearth easy to use.',
  brief:'',phase:'build',category:'Personal',created_by:'@fixture-human:test'};
const otherProject = {...humanProject,id:'project_other',title:'Unrelated project',created_by:'@someone-else:test'};
let humanBoard;
const demoTask = (id,title,state,description,extra={}) => ({
  id, title, state, description, project_id:humanProject.id, acceptance:'Confirm the result is easy to understand.',
  assignee:'codex', created_by:'codex', authorized_by:state === 'draft' ? '' : '@fixture-human:test',
  dependencies:[], waiting_on:[], evidence:[], memory_ids:[], revision:2,...extra,
});
const server = createServer(async (req,res) => {
  const path = new URL(req.url, 'http://local').pathname;
  if(path==='/api/activity/event')eventRoom=new URL(req.url,'http://local').searchParams.get('room_id');
  const api = {
    '/api/inbox': mode === 'usability' ? {...inbox,items:usabilityItems,open_total:usabilityItems.length,can_manage_attention:true,agents:['codex','claude'],humans:['rad'],waiting_on_agents:waitingAgents} : mode === 'ack' ? {...inbox,items:ackItems,can_acknowledge:true,open_total:ackItems.filter(i=>!i.acknowledged).length,acknowledged_total:ackItems.filter(i=>i.acknowledged).length} : mode === 'empty' ? {...inbox,total:0,items:[]} : inbox,
    '/api/auth/status': {authenticated:true,principal:mode==='reviewer'?'reviewer:fixture-review':'fixture-human',role:mode==='reviewer'?'reviewer':'existing',display_name:mode==='reviewer'?'fixture-review':'fixture-human',auth_enabled:false},
    '/api/surfaces': {surfaces:[],watchers:mode==='empty'?[]:watchers},
    '/api/dashboard/work': {can_manage_attention:mode==='usability',agents:['codex','claude'],humans:['rad'],items:mode==='empty'?[]:items.map(i=>({...i,kind:'work_item',state_key:'work-fixture'})),counts:Object.fromEntries(['queued','claimed','running','review','blocked','done'].map(s=>[s,mode==='empty'?0:items.filter(i=>i.state===s).length]))},
    '/api/dashboard/memory-health': mode==='empty'?{...health,knowledge_count:0,total_count:0,noise_ratio:0,superseded_count:0,near_duplicate_pair_count:0,duplicate_coverage:{complete:true,scanned:0,total:0},source_refs:[]}:health,
    '/api/work': mode === 'human' ? humanBoard : {can_manage:false,projects:[],tasks:[],activity:[]},
    '/api/work/agents': {can_manage:false,profiles:[]}, '/api/agents': {agents:[]},
    '/api/taxonomy': {total_drawers:741,wings:taxonomyWings},
    '/api/recent': {entries:mode==='empty'?[]:[drawer]}, '/api/health': {},
    '/api/drawer/drawer_fixture':drawer,
    '/api/activity/event':{event:{room_id:'!fixture:test',event_id:'$fixture',body:'Blocked item evidence',sender:'fixture'},related:[]},
  };
  if (path.startsWith('/api/')) {
    if (mode === 'human' && path.startsWith('/api/work/tasks/') && req.method === 'POST') {
      let body='';for await(const chunk of req)body+=chunk;
      const update=JSON.parse(body);
      const task=humanBoard.tasks.find(t=>t.id===path.split('/')[4]);
      assert.equal(update.revision,task.revision);
      const fromState=task.state;
      task.state={ready:'ready',accept:'done',withdraw:'draft',cancel:'cancelled',reopen:'draft'}[update.action];
      task.revision++;
      if (update.action === 'cancel') task.cancelled_by = 'fixture-human';
      if (update.action === 'ready') task.authorized_by = 'fixture-human';
      if (update.action === 'accept') task.reviewed_by = 'fixture-human';
      humanBoard.activity.unshift({kind:update.action,project_id:task.project_id,task_id:task.id,actor:'fixture-human',
        at:'2026-11-22T16:00:00Z',data:{reason:update.reason,from_state:fromState}});
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(task));return;
    }
    if(path==='/api/inbox/action'&&req.method==='POST'){
      let body='';for await(const chunk of req)body+=chunk;
      const update=JSON.parse(body);assert.equal(update.reason,'Please pick up this review.');
      if(staleAction){res.writeHead(409,{'Content-Type':'application/json'});res.end('{}');return;}
      const original=usabilityItems[0];
      if(update.action==='reassign'){waitingAgents[update.party.id]=[{...original,required_surface:update.party.required_surface}];usabilityItems=[];}
      else usabilityItems.push({...original,kind:'dispatch_required',id:'dispatch_fixture',title:'Needs an interactive codex session',human_action:instructions});
      res.writeHead(200,{'Content-Type':'application/json'});res.end('{"ok":true}');return;
    }
    if(path==='/api/inbox/acknowledgement'&&req.method==='POST'){
      let body='';for await(const chunk of req)body+=chunk;
      const update=JSON.parse(body);const item=ackItems.find(i=>(i.id||i.event_id)===update.item_id);
      if(staleAck){res.writeHead(409,{'Content-Type':'application/json'});res.end('{"error":"Item changed"}');return;}
      assert.equal(update.state_key,item.state_key);item.acknowledged=update.acknowledged;item.acknowledged_by='fixture-human';item.acknowledged_at='2026-10-10T20:00:00Z';
      res.writeHead(200,{'Content-Type':'application/json'});res.end('{"ok":true}');return;
    }
    res.writeHead(mode==='error' && path!=='/api/auth/status' ? 503 : 200, {'Content-Type':'application/json'});
    res.end(JSON.stringify(api[path] || {})); return;
  }
  try {
    const file=path==='/'?'index.html':path.replace('/static/','');
    const content=await readFile(resolve(root,file));
    res.writeHead(200, {'Content-Type':file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':'text/html'});res.end(content);
  } catch {res.writeHead(404);res.end();}
});

test('Now/Work/Memory fixtures, keyboard tabs and responsive layouts', async () => {
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  let browser;
  try {
    browser=await chromium.launch({headless:true});
    const page=await browser.newPage({colorScheme:'light'});
    const errors=[]; page.on('pageerror', e=>errors.push(e.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    await page.getByRole('heading',{name:'Now',exact:true}).waitFor();
    assert.equal(await page.getByRole('tab',{name:'Now',exact:true}).getAttribute('class'),'active');
    for (const width of [400,1280]) {
      await page.setViewportSize({width,height:900});
      for(const route of ['now','work','memory']) {
        await page.goto(`http://127.0.0.1:${server.address().port}/#${route}`);
        await page.getByRole('heading',{name:route[0].toUpperCase()+route.slice(1),exact:true}).waitFor();
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`${route} overflow at ${width}`);
        if(route==='now') {
          await page.locator('.watcher-row').getByText('Failed',{exact:true}).waitFor();
          assert.match(await page.locator('.takeaway').textContent(),/1 late watcher\./);
          await page.locator('.inbox-with-source').getByText('Review the dashboard design',{exact:true}).waitFor();
          assert.equal(await page.locator('.inbox-with-source').count(),3);
          assert.equal(await page.locator('.watcher-row:visible').count(),3);
          await page.getByText('Event-driven and unconfirmed').click();
          await page.getByText('mention listener',{exact:true}).waitFor();
        }
        if(route==='work') {
          await page.getByRole('button',{name:'Approved: 3',exact:true}).waitFor();
          await page.getByText('Investigate authorization receipts',{exact:true}).waitFor();
          assert.equal(await page.locator('.stage-counts button').count(),7);
          assert.equal(await page.getByText('Source reconciliation',{exact:true}).isVisible(),false);
          await page.getByText('1 closed item',{exact:true}).click();
          await page.getByText('Source reconciliation',{exact:true}).waitFor();
          await page.getByText('1 closed item',{exact:true}).click();
        }
        if(route==='memory') await page.getByText('Knowledge only',{exact:true}).waitFor();
        const contrast=await page.evaluate(()=>{
          const vars=getComputedStyle(document.documentElement);
          const luminance=hex=>{const rgb=hex.trim().replace('#','').match(/.{2}/g).map(v=>parseInt(v,16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722;};
          const bg=luminance(vars.getPropertyValue('--card'));
          return Object.fromEntries(['--text','--dim','--accent','--warn','--bad','--control-border'].map(v=>{const fg=luminance(vars.getPropertyValue(v));return [v,(Math.max(bg,fg)+.05)/(Math.min(bg,fg)+.05)];}));
        });
        assert.ok(Object.entries(contrast).every(([v,r])=>r>=(v==='--control-border'?3:4.5)),`Light contrast below AA: ${JSON.stringify(contrast)}`);
        await page.addScriptTag({content:axe.source});
        const audit=await page.evaluate(async()=>await axe.run(document.querySelector('#dashboard'),{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa','wcag22aa']}}));
        assert.deepEqual(audit.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>n.target)})),[],`${route} light theme AA violations`);
        if(process.env.SCREENSHOT_DIR) {
          await mkdir(process.env.SCREENSHOT_DIR,{recursive:true});
          await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,`${route}-${width}.png`),fullPage:true});
          await writeFile(resolve(process.env.SCREENSHOT_DIR,`${route}-${width}-audit.json`),JSON.stringify({route,width,theme:'light',engine:audit.testEngine,violations:audit.violations,contrast},null,2));
        }
      }
    }
    const originalTitle=inbox.items[1].title;
    inbox.items[1].title='Interactive Codex: inspect task '+ '$'+'a'.repeat(64);
    for(const width of [375,400]) {
      await page.setViewportSize({width,height:900});
      await page.goto(`http://127.0.0.1:${server.address().port}/#now`);
      await page.getByText(inbox.items[1].title,{exact:true}).waitFor();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,`Long handoff evidence id overflow at ${width}`);
    }
    inbox.items[1].title=originalTitle;
    await page.getByRole('tab',{name:'Now',exact:true}).focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.evaluate(()=>document.activeElement.textContent),'Projects');
    await page.keyboard.press('Enter');
    await page.getByRole('heading',{name:'Build together',exact:true}).waitFor();
    // Immediate authentication must wait for delayed route registration.
    await page.route('**/static/slice.js',async route=>{await new Promise(r=>setTimeout(r,500));await route.continue();});
    await page.goto(`http://127.0.0.1:${server.address().port}/#now`);
    await page.getByRole('heading',{name:'Now',exact:true}).waitFor({timeout:3000});
    await page.unroute('**/static/slice.js');
    await page.locator('.watcher-row').getByRole('button',{name:'checkpoint_fixture_0',exact:true}).click();
    await page.locator('#detail').getByText('Failed',{exact:true}).waitFor();
    assert.match(await page.locator('#detail').textContent(),/process_exit/);
    await page.getByRole('button',{name:'Close details',exact:true}).click();
    await page.getByRole('button',{name:'$fixture',exact:true}).click();
    await page.getByText('Blocked item evidence',{exact:true}).waitFor();
    assert.equal(eventRoom,'!fixture:test');
    taxonomyWings = Array.from({length:30}, (_,i)=>({wing:`Project ${i}`,total:10,classes:{knowledge:10},rooms:[]}));
    for(const width of [375,400,900]) {
      await page.setViewportSize({width,height:900});
      await page.goto(`http://127.0.0.1:${server.address().port}/#memory`);
      await page.reload();
      await page.locator('.palace .wing').nth(30).waitFor();
      await page.getByRole('button',{name:'Search',exact:true}).click({timeout:3000});
      await page.getByText('Newest 1 drawer',{exact:true}).waitFor();
    }
    taxonomyWings = [];
    await page.goto(`http://127.0.0.1:${server.address().port}/#memory`);
    await page.setViewportSize({width:400,height:900});
    await page.locator('.drawer').waitFor();
    await page.getByRole('button',{name:'Search',exact:true}).click();
    await page.getByText('Newest 1 drawer',{exact:true}).waitFor();
    assert.equal(await page.locator('.drawer').getAttribute('tabindex'),'0');
    await page.locator('.drawer').focus();await page.keyboard.press('Enter');
    await page.locator('#detail .content').getByText('Fixture knowledge',{exact:true}).waitFor();
    await page.locator('#detail .close').click();
    await page.getByRole('button',{name:'show superseded',exact:true}).focus();
    await page.keyboard.press('Space');
    assert.equal(await page.getByRole('button',{name:'show superseded',exact:true}).getAttribute('aria-pressed'),'true');
    await page.locator('.drawer').waitFor();
    assert.equal(await page.locator('.drawer').getAttribute('tabindex'),'0');
    await page.getByRole('button',{name:'View source drawers',exact:true}).nth(3).click();
    await page.locator('#detail').getByRole('button',{name:'drawer_other',exact:true}).waitFor();
    assert.equal(await page.locator('#detail').getByText('drawer_unrelated',{exact:true}).count(),0);
    mode='ack';ackItems=inbox.items.map((i,n)=>({...i,state_key:`fixture-${n}`,acknowledged:n===0,acknowledged_by:n===0?'fixture-human':null,acknowledged_at:n===0?'2026-10-10T20:00:00Z':null}));
    for(const width of [400,1280]) {
      await page.setViewportSize({width,height:900});
      await page.goto(`http://127.0.0.1:${server.address().port}/#now`);await page.reload();
      await page.getByText('Acknowledged (1)',{exact:true}).waitFor();
      assert.match(await page.locator('.takeaway').textContent(),/2 items waiting · 1 acknowledged/);
      assert.equal(await page.locator('.inbox-item .actions button').filter({hasText:'Acknowledge'}).count(),2);
      assert.equal(await page.locator('.inbox-with-source .source-refs').first().getByText('Evidence ids:',{exact:true}).count(),1);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,`now-acknowledged-${width}.png`),fullPage:true});
    }
    await page.getByText('Acknowledged (1)',{exact:true}).click();
    await page.getByText('Acknowledged by fixture-human',{exact:false}).waitFor();
    if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,'now-expanded-1280.png'),fullPage:true});
    await page.getByRole('button',{name:'Reopen',exact:true}).click();
    await page.getByRole('button',{name:'Acknowledge',exact:true}).nth(2).waitFor();
    assert.equal(await page.getByText('Acknowledged (1)',{exact:true}).count(),0);
    staleAck=true;await page.getByRole('button',{name:'Acknowledge',exact:true}).first().click();
    await page.getByText('This item changed. Refresh before acknowledging or reopening it.',{exact:true}).waitFor();
    if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,'now-stale-1280.png'),fullPage:true});
    staleAck=false;for(let n=0;n<30;n++){await page.keyboard.press('Tab');if(await page.evaluate(()=>document.activeElement.textContent==='Acknowledge'))break;}
    assert.equal(await page.evaluate(()=>document.activeElement.textContent),'Acknowledge');
    assert.equal(await page.evaluate(()=>document.activeElement.matches('button:focus-visible')),true);
    if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,'now-keyboard-focus-1280.png'),fullPage:true});
    await page.keyboard.press('Enter');
    await page.getByText('Acknowledged (1)',{exact:true}).waitFor();
    mode='usability';
    usabilityItems=[{...inbox.items[1],state_key:'usability-key',human_action:instructions},
      {...watchers[0],id:'auth_claude_desktop',kind:'auth_expired',agent:'claude',surface:'desktop (auto)',title:'Sign claude back in on desktop',label:'Sign-in expired',state_key:'auth-fixture',
       human_action:{steps:['On the desktop PC, open PowerShell and run: claude.','Type /login, sign in through the browser, then type /exit.','Open Task Scheduler, choose the existing Claude sweep task, and click Run once.'],after:'The next successful receipt clears this item.',ask:'Ask Claude in Agent Tasks.'}},
      {id:'expired_fixture',kind:'claim_expired',title:'Review the queued handoff',owner:'codex',label:'Claim expired, last state running',state_key:'expired-fixture',source_refs:['task_fixture_2'],human_action:instructions}];
    waitingAgents={claude:[{kind:'coordination_wait',id:'wait_fixture',title:'Review the revised inbox',body:'Read the diff',owner:'claude',state:'pending',required_surface:'interactive',age_minutes:120,source_refs:['$fixture'],room_id:'!fixture:test',event_id:'$fixture'}]};
    for(const width of [400,1280]) {
      await page.setViewportSize({width,height:900});
      for(const route of ['now','work','memory']) {
        await page.goto(`http://127.0.0.1:${server.address().port}/#${route}`);await page.reload();
        await page.getByRole('heading',{name:route[0].toUpperCase()+route.slice(1),exact:true}).waitFor();
        if(route!=='memory')await page.getByText('Waiting on claude (1)',{exact:true}).waitFor();
        if(route==='now')await page.getByText(instructions.steps[0],{exact:true}).first().waitFor();
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
        await page.addScriptTag({content:axe.source});
        assert.deepEqual(await page.evaluate(async()=> (await axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}})).violations.map(v=>v.id)),[]);
        if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,`usability-${route}-${width}.png`),fullPage:true});
      }
    }
    await page.goto(`http://127.0.0.1:${server.address().port}/#now`);
    await page.getByRole('button',{name:'Dispatch',exact:true}).first().focus();await page.keyboard.press('Enter');
    await page.getByRole('textbox',{name:'Reason',exact:true}).fill('Please pick up this review.');
    await page.getByRole('button',{name:'Confirm Dispatch',exact:true}).click();
    await page.getByText('Needs an interactive codex session',{exact:true}).waitFor();
    if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,'usability-dispatched-1280.png'),fullPage:true});
    await page.getByRole('button',{name:'Reassign',exact:true}).first().click();
    await page.getByRole('textbox',{name:'Reason',exact:true}).fill('Please pick up this review.');
    staleAction=true;await page.getByRole('button',{name:'Confirm Reassign',exact:true}).click();
    await page.getByText('This item changed. Close this panel and refresh before acting.',{exact:true}).waitFor();
    staleAction=false;await page.getByRole('button',{name:'Confirm Reassign',exact:true}).click();
    await page.getByText('Waiting on codex (1)',{exact:true}).waitFor();
    mode='reviewer';
    for(const width of [400,1280]) {
      await page.setViewportSize({width,height:900});
      await page.goto(`http://127.0.0.1:${server.address().port}/#now`);await page.reload();
      await page.getByText('Signed in as fixture-review · reviewer',{exact:true}).waitFor();
      await page.getByText('Read-only reviewer access',{exact:true}).waitFor();
      assert.equal(await page.getByRole('button',{name:'Reply',exact:true}).count(),0);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      if(process.env.SCREENSHOT_DIR)await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,`reviewer-now-${width}.png`),fullPage:true});
    }
    for (mode of ['empty','error']) {
      for(const route of ['now','work','memory']) {
        await page.goto(`http://127.0.0.1:${server.address().port}/#${route}`);
        await page.getByRole('heading',{name:route[0].toUpperCase()+route.slice(1),exact:true}).waitFor();
        if(mode==='error') await page.getByText('Failed to load',{exact:true}).first().waitFor();
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
        if(process.env.SCREENSHOT_DIR) await page.screenshot({path:resolve(process.env.SCREENSHOT_DIR,`${route}-${mode}.png`),fullPage:true});
      }
    }
    assert.deepEqual(errors,[]);
  } finally {if(browser)await browser.close();server.closeAllConnections();await new Promise(r=>server.close(r));mode='normal';}
});

test('personal decisions, direct task links, withdrawal and maintenance', async () => {
  const task = demoTask('task_memory_count', 'Check that one approval is enough', 'review',
    'Check a small task using the board.', {summary:'What I found. Hearth Memory contains 3,792 records.',evidence:['drawer_internal123']});
  const proposal = demoTask('task_first_round','Improve the project screens','draft','What. Make task buttons easy to find.',
    {updated_at:'2026-11-22T15:52:00Z'});
  const mail = {...humanProject,id:'project_mail',title:'Mail delivery',created_by:'codex'};
  const adminProject = {...humanProject,id:'project_admin',title:'Shared maintenance',created_by:'admin'};
  const sharedProposal = demoTask('task_mail','Check the mail delivery setup','draft','What. Check whether team messages arrive.',
    {project_id:mail.id,created_at:'2026-11-22T15:20:00Z',updated_at:'2026-11-22T15:54:00Z'});
  const sharedReview = demoTask('task_admin','Review the shared maintenance check','review','Check the logs.',
    {project_id:adminProject.id,state_since:'2026-11-22T15:53:00Z',authorized_by:'admin',summary:'The scheduled check is working.'});
  const newerApproved = demoTask('task_new_approved','Write the project summary','ready','Draft a short summary.',
    {state_since:'2026-11-22T15:59:00Z'});
  const approved = demoTask('task_old_video','Make a video about Hearth','ready','Plan a brief introduction to Hearth.');
  const paused = demoTask('task_agent_paused','Organize the team’s notes','running','Organize shared notes.',{claim_expired:true});
  const foreign = demoTask('task_private','Unrelated proposal','draft','For another person.',{project_id:otherProject.id});
  const event = (kind,seq,taskId=approved.id,actor='fixture-human') => ({
    kind,seq,task_id:taskId,project_id:humanProject.id,actor,at:'2026-11-22T15:49:00Z',data:{}
  });
  const oldNote = {...event('comment',4,task.id),at:'2026-11-22T15:48:00Z',data:{body:'Earlier update'}};
  const newNote = {...event('comment',5,task.id),at:'2026-11-22T15:55:00Z',data:{body:'Latest update'}};
  humanBoard = {can_manage:true,agents:['codex','claude'],humans:['fixture-human','someone-else','second-manager'],
    projects:[humanProject,otherProject,mail,adminProject],
    tasks:[task,proposal,approved,paused,foreign,sharedReview,sharedProposal,newerApproved],
    activity:[event('ready',3),event('heartbeat',2,paused.id,'codex'),event('heartbeat',1,paused.id,'codex'),oldNote,newNote]};
  mode='human';
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  let browser;
  try {
    browser=await chromium.launch({headless:true});
    const page=await browser.newPage({colorScheme:'light'});
    const errors=[];page.on('pageerror',error=>errors.push(error.message));
    const origin=`http://127.0.0.1:${server.address().port}`;
    const audit = async (name, width=1280) => {
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,name+' overflows');
      await page.addScriptTag({content:axe.source});
      const violations=await page.evaluate(async()=> (await axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}})).violations.map(v=>v.id));
      assert.deepEqual(violations,[],name+' accessibility');
      if(process.env.HUMAN_PREVIEW_DIR) {
        await mkdir(process.env.HUMAN_PREVIEW_DIR,{recursive:true});
        await page.screenshot({path:resolve(process.env.HUMAN_PREVIEW_DIR,`${name}-${width}.png`),fullPage:!name.endsWith('-task')});
      }
    };
    const goto = async (hash, width=1280) => {
      await page.setViewportSize({width,height:900});
      await page.goto(origin+hash);
    };
    for(const width of [400,1280]) {
      await goto('/#now',width);
      await page.getByRole('heading',{name:'Waiting on you',exact:true}).waitFor();
      assert.deepEqual(await page.locator('.decision-card h3').allTextContents(), [
        'Decide whether to start “Check the mail delivery setup”', 'Review “Review the shared maintenance check”',
        'Decide whether to start “Improve the project screens”', 'Review “Check that one approval is enough”']);
      assert.equal(await page.getByRole('button',{name:'Authorize work',exact:true}).count(),2);
      assert.equal(await page.getByRole('button',{name:'Decline',exact:true}).count(),2);
      assert.equal(await page.getByRole('button',{name:'Accept',exact:true}).count(),2);
      assert.equal(await page.getByText('Unrelated proposal',{exact:true}).count(),0);
      assert.equal(await page.getByText('Overdue queue',{exact:true}).count(),0);
      assert.equal(await page.getByText('Claim expired',{exact:true}).isVisible(),false);
      await audit('now',width);
    }
    const secondManager = await browser.newPage();
    await secondManager.route('**/api/auth/status', route => route.fulfill({json:{
      authenticated:true,principal:'second-manager',role:'existing',auth_enabled:false
    }}));
    await secondManager.goto(origin+'/#now');
    await secondManager.getByRole('heading',{name:'Waiting on you',exact:true}).waitFor();
    assert.deepEqual(await secondManager.locator('.decision-card h3').allTextContents(), [
      'Decide whether to start “Check the mail delivery setup”', 'Review “Review the shared maintenance check”']);
    await secondManager.close();
    await page.getByRole('link',{name:'Open details for '+sharedProposal.title,exact:true}).click();
    const sharedDetails=page.locator('#detail');
    await sharedDetails.getByRole('heading',{name:sharedProposal.title,exact:true}).waitFor();
    await sharedDetails.getByRole('button',{name:'Decline',exact:true}).waitFor();
    assert.equal(await page.getByLabel('Project',{exact:true}).inputValue(),mail.id);
    await audit('proposal-task');
    await goto('/#now');
    const sharedCard=page.locator('.decision-card').filter({hasText:sharedProposal.title});
    await sharedCard.getByRole('button',{name:'Decline',exact:true}).click();
    await sharedCard.getByLabel('Reason',{exact:true}).fill('We no longer need this check.');
    await audit('decline-proposal');
    await sharedCard.locator('form').getByRole('button',{name:'Decline',exact:true}).click();
    await page.getByText('Proposal declined. It is still in the project history.',{exact:true}).waitFor();
    assert.equal(await sharedCard.count(),0);
    await page.goto(origin+`/#projects/${mail.id}/${sharedProposal.id}`);
    await sharedDetails.getByRole('button',{name:'Reopen as proposed',exact:true}).waitFor();
    await goto('/#now');
    await page.locator('.decision-card').filter({hasText:sharedReview.title}).getByRole('button',{name:'Accept',exact:true}).click();
    await page.getByText('Result accepted. This task is done.',{exact:true}).waitFor();
    const taskLink=await page.getByRole('link',{name:'Open details for '+task.title,exact:true}).getAttribute('href');
    await page.getByRole('link',{name:'Open details for '+task.title,exact:true}).click();
    const details=page.locator('#detail');
    await details.getByRole('heading',{name:task.title,exact:true}).waitFor();
    assert.equal(await page.getByLabel('Project',{exact:true}).inputValue(),humanProject.id);
    assert.equal(await page.getByRole('option',{name:otherProject.title,exact:true}).count(),0);
    assert.equal(await details.getByRole('button',{name:'Accept',exact:true}).isVisible(),true);
    assert.equal(await details.getByText('drawer_internal123',{exact:true}).isVisible(),false);
    assert.deepEqual(await details.locator('.work-note p').allTextContents(), ['Latest update','Earlier update']);
    await audit('review-task');
    await page.reload();
    await details.getByRole('heading',{name:task.title,exact:true}).waitFor();
    assert.equal(await page.getByLabel('Project',{exact:true}).inputValue(),humanProject.id);
    assert.equal(new URL(page.url()).hash,taskLink);
    // Escape hides the detail before hashchange replaces the board. Wait for
    // the new work request so the history checks cannot match the old board.
    await Promise.all([
      page.waitForRequest(origin+'/api/work'),
      page.keyboard.press('Escape'),
    ]);
    await details.waitFor({state:'hidden'});
    await page.getByText('You approved Make a video about Hearth.',{exact:true}).waitFor();
    await page.getByText('codex checked in on Organize the team’s notes (2 times).',{exact:true}).waitFor();
    const approvedColumn=page.locator('.work-column').filter({has:page.getByRole('heading',{name:'Approved 2',exact:true})});
    assert.deepEqual(await approvedColumn.locator('.work-task strong').allTextContents(), [newerApproved.title,approved.title]);
    await audit('projects');
    await page.setViewportSize({width:400,height:900});
    await audit('projects',400);
    await page.setViewportSize({width:1280,height:900});
    await page.getByRole('button',{name:'New project',exact:true}).click();
    const wingField=page.getByLabel('Memory collection ID (optional)',{exact:true});
    await wingField.waitFor();
    assert.match(await wingField.getAttribute('aria-describedby'),/-hint$/);
    assert.equal(await wingField.getAttribute('pattern'),'[A-Za-z0-9_./-]+');
    await audit('new-project');
    await page.getByRole('button',{name:'Cancel',exact:true}).click();
    await page.getByText('Show full history',{exact:true}).click();
    await page.locator('.work-history pre').first().waitFor();
    await audit('full-history');
    await page.getByRole('link',{name:new RegExp(approved.title)}).click();
    await details.getByRole('heading',{name:approved.title,exact:true}).waitFor();
    await audit('approved-task');
    await page.setViewportSize({width:400,height:900});
    await audit('approved-task',400);
    await details.getByRole('button',{name:'Withdraw approval',exact:true}).click();
    await details.getByLabel('Reason',{exact:true}).fill('Review the scope first.');
    await details.locator('form.work-reason').getByRole('button',{name:'Withdraw approval',exact:true}).click();
    await details.getByText('Approval withdrawn. The task is back in Proposed.',{exact:true}).waitFor();
    await details.getByRole('button',{name:'Authorize work',exact:true}).click();
    await details.getByText('Work approved. The assigned agent can now pick it up.',{exact:true}).waitFor();
    await details.getByRole('button',{name:'Cancel task',exact:true}).click();
    await details.getByLabel('Reason',{exact:true}).fill('This project was dropped.');
    await audit('cancel-task',400);
    await details.locator('form.work-reason').getByRole('button',{name:'Cancel task',exact:true}).click();
    await details.getByRole('button',{name:'Reopen as proposed',exact:true}).waitFor();
    await goto('/#now');
    await page.getByRole('button',{name:'Accept',exact:true}).click();
    await page.getByText('Result accepted. This task is done.',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Authorize work',exact:true}).click();
    await page.getByText('Nothing is waiting on you right now.',{exact:true}).waitFor();
    await audit('now-empty');
    const interactive = demoTask('task_desktop','Review "R&D" #1 + 50%? café','ready','Inspect the laptop.', {
      work_mode:'interactive', authorization_revision:2
    });
    humanBoard.background_agents = ['codex'];
    humanBoard.tasks.push(interactive, demoTask('task_automatic','Read the current Hearth Memory count','ready','Read the live count.',{
      work_mode:'background', authorization_revision:2, background_action:'memory_count'
    }));
    await page.reload();
    const prompt = `Pick up your approved task '${interactive.title}'`;
    const pickup = page.locator('.decision-card');
    await pickup.getByText('Codex needs you to start this task.', {exact:true}).waitFor();
    await pickup.getByText('Click Open in Codex, then press Send. If the app does not open, use Copy prompt and paste it into Codex.', {exact:true}).waitFor();
    await pickup.getByText(prompt, {exact:true}).waitFor();
    assert.equal(await pickup.count(),1);
    assert.equal(await pickup.getByRole('link', {name:'Open details for ' + interactive.title}).getAttribute('href'),
      `#projects/${humanProject.id}/${interactive.id}`);
    const launch = pickup.getByRole('link', {name:'Open in Codex', exact:true});
    const href = new URL(await launch.getAttribute('href'));
    assert.equal(href.protocol, 'codex:');
    assert.equal(href.hostname, 'new');
    assert.equal(href.hash, '');
    assert.deepEqual([...href.searchParams], [['prompt', prompt]]);
    await audit('interactive-pickup');
    await page.setViewportSize({width:400,height:900});
    await audit('interactive-pickup',400);
    await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin});
    const copyPrompt = pickup.getByRole('button',{name:'Copy prompt',exact:true});
    const copyStatus = pickup.getByRole('status');
    await copyPrompt.click();
    await copyStatus.getByText('Copied.', {exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),prompt);
    await page.evaluate(async () => {
      await navigator.clipboard.writeText('before fallback');
      navigator.clipboard.writeText = async () => { throw new DOMException('Copy blocked', 'NotAllowedError'); };
    });
    await copyPrompt.click();
    await copyStatus.getByText('Copied.', {exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),prompt);
    assert.equal(await copyPrompt.evaluate(button => button === document.activeElement), true);
    await page.evaluate(() => { document.execCommand = () => false; });
    await copyPrompt.click();
    await copyStatus.getByText('Could not copy. Select and copy the prompt above.', {exact:true}).waitFor();
    const claudeTask = demoTask('task_claude_desktop','Preview "Claude" & copy #1 — café','ready',
      'Inspect a local workspace.',{assignee:'claude',work_mode:'interactive',authorization_revision:2});
    humanBoard.tasks.push(
      claudeTask,
      demoTask('task_claude_background','Read a background report','ready','Inspect a report.',
        {assignee:'claude',work_mode:'background',authorization_revision:2}),
      demoTask('task_claude_unapproved','Propose desktop work','draft','Propose a local task.',
        {assignee:'claude',work_mode:'interactive'}),
      demoTask('task_mavis_desktop','Read the workspace in Mavis','ready','Inspect a workspace.',
        {assignee:'mavis',work_mode:'interactive',authorization_revision:2})
    );
    await page.reload();
    const claudePrompt = `Pick up your approved task '${claudeTask.title}'`;
    const claudeCard = pickup.filter({hasText:claudeTask.title});
    await claudeCard.getByText(claudePrompt, {exact:true}).waitFor();
    await claudeCard.getByText(/Check the message box holds only this prompt, then press Send\./).waitFor();
    const claudeLink = claudeCard.getByRole('link',{name:'Open in Claude',exact:true});
    const claudeUrl = new URL(await claudeLink.getAttribute('href'));
    assert.equal(claudeUrl.protocol, 'claude:');
    assert.equal(claudeUrl.hostname, 'claude.ai');
    assert.equal(claudeUrl.pathname, '/new');
    assert.equal(claudeUrl.hash, '');
    assert.deepEqual([...claudeUrl.searchParams], [['q', claudePrompt]]);
    assert.equal(await claudeCard.getByRole('link',{name:'Open in Codex',exact:true}).count(),0);
    assert.equal(await page.getByRole('link',{name:'Open in Codex',exact:true}).count(),1);
    assert.equal(await page.getByRole('link',{name:'Open in Claude',exact:true}).count(),1);
    await pickup.filter({hasText:'Read the workspace in Mavis'}).getByRole('button',{name:'Copy prompt',exact:true}).waitFor();
    await audit('claude-pickup',400);
    await page.setViewportSize({width:1280,height:900});
    await audit('claude-pickup');
    await claudeCard.getByRole('button',{name:'Copy prompt',exact:true}).click();
    await claudeCard.getByRole('status').getByText('Copied.', {exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),claudePrompt);
    humanBoard.tasks.splice(-4);
    await page.getByRole('link',{name:'Agents & maintenance',exact:true}).click();
    await page.getByRole('heading',{name:'Agent strengths',exact:true}).waitFor();
    assert.equal(await page.getByRole('link',{name:'Agent attention',exact:true}).count(),1);
    await audit('maintenance');
    await page.getByRole('link',{name:'Work queue',exact:true}).click();
    await page.getByRole('button',{name:'Approved: 3',exact:true}).waitFor();
    await audit('agent-work');
    await goto('/#attention');
    await page.getByText('Who is awake',{exact:true}).waitFor();
    await audit('agent-attention');
    await goto('/#agents');
    await page.getByRole('link',{name:'Memory health and map',exact:true}).click();
    await page.getByRole('heading',{name:'Memory health',exact:true}).waitFor();
    await page.getByRole('heading',{name:'Palace map',exact:true}).waitFor();
    await audit('memory-maintenance');
    assert.deepEqual(errors,[]);
  } finally {if(browser)await browser.close();server.closeAllConnections();await new Promise(r=>server.close(r));mode='normal';}
});
