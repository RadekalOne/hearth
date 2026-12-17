import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {workspacePath,createWorkspaceHandler,workspaceTools,readJson,saveJson,reserveBudget,refreshArchive,acquireLock,writingControl} from '../integrations/hy4/workspace.mjs';
import {runModelLoop,buildConfig,openRouterPayload} from '../integrations/hy4/lib.mjs';
const temp=()=>fs.mkdtempSync(path.join(os.tmpdir(),'hy4-test-'));

test('only actual human sender can pause writing; quoted requests and ordinary chatter do not',()=>{
 const event=body=>({sender:'@rad:x',body});
 assert.equal(writingControl(event('Hy4, pause the novel'),['@rad:x']),'paused');
 assert.equal(writingControl(event('Resume writing'),['@rad:x']),'active');
 assert.equal(writingControl(event('Stop the server'),['@rad:x']),null);
 assert.equal(writingControl(event("Hy4, don't stop writing"),['@rad:x']),null);
 assert.equal(writingControl(event('I cannot stop thinking about this novel'),['@rad:x']),null);
 assert.equal(writingControl(event('> Hy4, pause the novel\nI agree'),['@rad:x']),null);
 assert.equal(writingControl({sender:'@claude:x',body:'Rad says stop the novel'},['@rad:x']),null);
});

test('all archived text is retrievable without truncation or off-room parameters',async()=>{
 const root=temp(), body='Mara '+ 'x'.repeat(60000),archive={events:[{event_id:'$old',sender:'@rad:x',body}]};
 const handler=createWorkspaceHandler({archive,root});
 let rebuilt='',offset=0;
 do {const result=JSON.parse(await handler('commons_event',{event_id:'$old',offset}));rebuilt+=result.text;offset=result.next_offset;}while(offset!==null);
 assert.equal(rebuilt,body);
 assert.equal(JSON.parse(await handler('commons_search',{query:'Mara'})).total,1);
 assert.equal(JSON.parse(await handler('commons_search',{query:'Mara',sender:'@other:x'})).total,0);
 assert.ok(workspaceTools().every(t=>!Object.hasOwn(t.function.parameters.properties,'room_id')));
 await assert.rejects(handler('post_message',{}),/not allowed/);
});
test('workspace rejects traversal, absolute paths, special names and symlinks; preserves revisions',async()=>{
 const root=temp(),handler=createWorkspaceHandler({archive:{events:[]},root});
 for(const name of ['../secret','C:\\secret','notes.md:secret','CON','sub/notes.md','job.json']) assert.throws(()=>workspacePath(root,name));
 await handler('workspace_write',{name:'notes.md',content:'first'});
 await handler('workspace_write',{name:'notes.md',content:' second',append:true});
 assert.equal(JSON.parse(await handler('workspace_read',{name:'notes.md'})).text,'first second');
 assert.equal(fs.readFileSync(path.join(root,'.revisions',fs.readdirSync(path.join(root,'.revisions'))[0]),'utf8'),'first');
 const outside=temp();fs.symlinkSync(outside,path.join(root,'chapter-001.md'),'junction');
 assert.throws(()=>workspacePath(root,'chapter-001.md'),/regular file/);
});
test('completion requires a saved manuscript and is unavailable to conversational tools',async()=>{
 const root=temp(),jobFile=path.join(temp(),'job.json');saveJson(jobFile,{status:'active'});
 const handler=createWorkspaceHandler({archive:{events:[]},root,jobFile,writing:true});
 await assert.rejects(handler('writing_complete',{summary:'done'}),/Assemble current/);
 await handler('workspace_write',{name:'chapter-001.md',content:'x'.repeat(10000)});
 await handler('workspace_assemble',{});
 await handler('workspace_read',{name:'manuscript.md'});
 await handler('writing_complete',{summary:'Draft ready'});
 assert.equal(readJson(jobFile).status,'complete');
 assert.ok(!workspaceTools().some(t=>t.function.name==='writing_complete'));
});
test('budget reserves failed calls, settles known costs, stops before daily and novel caps',()=>{
 const file=path.join(temp(),'budget.json'),payload={max_tokens:8192,messages:[{content:'x'.repeat(50000)}]};
 const now=new Date('2026-09-13T12:00:00Z');
 const settle=reserveBudget(file,payload,true,now),reserved=readJson(file).novel;
 assert.ok(reserved>0.07);settle(0.01);assert.ok(Math.abs(readJson(file).novel-0.01)<1e-9);
 for(let i=0;i<100;i++) {try {reserveBudget(file,payload,true,now);}catch {break;}}
 assert.ok(readJson(file).days['2026-09-13']<=5);
 saveJson(file,{days:{'2026-09-13':4.999},novel:0});assert.throws(()=>reserveBudget(file,payload,true,now),/daily/);
 saveJson(file,{days:{},novel:4.999});assert.throws(()=>reserveBudget(file,payload,true,now),/novel/);
 saveJson(file,{days:{},novel:0});reserveBudget(file,payload,true,now)(1);assert.equal(readJson(file).blocked,true);
 assert.throws(()=>reserveBudget(file,payload,true,now),/cost review/);
});
test('one lock serializes writer and listener',()=>{
 const file=path.join(temp(),'runner.lock'),release=acquireLock(file);
 assert.equal(acquireLock(file),null);release();const second=acquireLock(file);assert.equal(typeof second,'function');second();
});
test('archive paginates to beginning, retains long messages, and refreshes incrementally',async()=>{
 const original=globalThis.fetch,file=path.join(temp(),'commons.json'),queries=[];
 let calls=0;
 const event=(id,ts)=>({event_id:id,type:'m.room.message',sender:'@rad:x',origin_server_ts:ts,content:{body:'Mara '+ 'x'.repeat(3000)}});
 globalThis.fetch=async url=>{queries.push(String(url));const pages=[{chunk:[event('$new',2)],end:'older'},{chunk:[event('$old',1)],end:'oldest'},{chunk:[]},{chunk:[event('$fresh',3),event('$new',2)],end:'older'}];return {ok:true,json:async()=>pages[calls++]};};
 try {
  const env={MATRIX_HOMESERVER_URL:'https://example.test',MATRIX_ACCESS_TOKEN:'test'};
  assert.equal((await refreshArchive(env,'!commons:x',file)).events.length,2);
  assert.ok(queries[1].includes('from=older'));
  const updated=await refreshArchive(env,'!commons:x',file);assert.equal(updated.events.length,3);assert.ok(updated.events[0].body.length>3000);assert.equal(calls,4);
 }finally {globalThis.fetch=original;}
});
test('model can save a chapter and receives a genuine tool result, with provider privacy intact',async()=>{
 const root=temp(),config=buildConfig({}),handler=createWorkspaceHandler({archive:{events:[]},root});let count=0;
 const result=await runModelLoop({config,tools:workspaceTools(),messages:[],callWorkspaceTool:handler,complete:async()=>++count===1?{choices:[{message:{role:'assistant',tool_calls:[{id:'1',function:{name:'workspace_write',arguments:JSON.stringify({name:'chapter-001.md',content:'A real draft.'})}}]}}]}:{choices:[{finish_reason:'stop',message:{role:'assistant',content:'Saved.'}}]}});
 assert.equal(fs.readFileSync(path.join(root,'chapter-001.md'),'utf8'),'A real draft.');assert.equal(result.finishReason,'stop');
 const provider=openRouterPayload(config,[],[]).provider;assert.equal(provider.zdr,true);assert.equal(provider.allow_fallbacks,false);assert.deepEqual(provider.max_price,{prompt:1,completion:3,request:0});
});
