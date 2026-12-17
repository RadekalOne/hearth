import test from 'node:test';
import assert from 'node:assert/strict';
import {eligible,stateDefault,ingest,checkedReply,childEnvironment,modelArguments,handleOne,runConcurrentLoops}
  from '../integrations/windows/codex-mention-watch.mjs';

const config={userId:'@codex:test',senders:['@rad:test','@claude:test'],roomId:'!tasks:test',threadId:'$review',maxRunsPerHour:6,model:'gpt-6.1-sol',contextDirectory:'context'};
const event=(id='$source')=>({type:'m.room.message',event_id:id,sender:'@claude:test',content:{body:'@codex Please inspect the finding.',
  'm.relates_to':{rel_type:'m.thread',event_id:'$review'}}});

test('only explicit mentions from allowed senders in the chosen thread qualify',()=>{
  assert.ok(eligible(event(),config));
  for(const e of [{...event(),sender:'@intruder:test'},{...event(),sender:'@codex:test'},
    {...event(),content:{...event().content,body:'@codexevil'}},
    {...event(),content:{...event().content,'m.relates_to':{rel_type:'m.thread',event_id:'$other'}}},
    {...event(),content:{...event().content,'m.relates_to':{rel_type:'m.replace',event_id:'$source'}}}])assert.equal(eligible(e,config),false);
  assert.ok(eligible({...event(),content:{...event().content,body:'Please review','m.mentions':{user_ids:['@codex:test']}}},config));
});
test('cursor persistence keeps unique pending work and refuses silent timeline gaps',()=>{
  const state=stateDefault(),data={next_batch:'next',rooms:{join:{'!tasks:test':{timeline:{events:[event(),event()]}}}}};
  ingest(state,data,config);ingest(state,data,config);assert.deepEqual(state.pending,['$source']);
  assert.equal(state.since,'next');
  assert.throws(()=>ingest(state,{next_batch:'gap',rooms:{join:{'!tasks:test':{timeline:{limited:true,events:[]}}}}},config),/gap/);
  assert.equal(state.since,'next');
});
test('worker is explicitly read-only, isolated from plugin credentials and user configuration',()=>{
  const args=modelArguments(config,'schema','out');
  assert.ok(args.includes('--ignore-user-config'));assert.equal(args[args.indexOf('--sandbox')+1],'read-only');
  assert.ok(args.includes('plugins'));assert.ok(args.includes('shell_tool'));
  assert.ok(!args.some(v=>v.includes('bypass')||v==='danger-full-access'));
  assert.deepEqual(childEnvironment({PATH:'safe',USERPROFILE:'home',MATRIX_ACCESS_TOKEN:'secret',OPENAI_API_KEY:'key',HEARTH_ROOM_ID:'room',CODEX_THREAD_ID:'parent'}),{PATH:'safe',USERPROFILE:'home'});
});
test('invalid or credential-like model output is never posted',()=>{
  for(const r of [{action:'merge',body:'x',needs_peer_response:false},{action:'reply',body:'sk-abcdefghijklmnopqrstuvwx',needs_peer_response:false},
    {action:'reply',body:'x',needs_peer_response:'yes'}])assert.throws(()=>checkedReply(r));
});
test('relay and quiet output cannot ping another agent',()=>{
  for(const action of ['quiet','relay'])assert.throws(()=>checkedReply({action,body:'Queue this',needs_peer_response:true}));
});
test('intake advances while a model is busy or the consumer is capped',async()=>{
  const controller=new AbortController();let ingested=0,consumerCalls=0,release;
  const blocked=new Promise(r=>{release=r;});
  await runConcurrentLoops({signal:controller.signal,
    intake:async()=>{ingested++;if(ingested===4){controller.abort();release();}},
    consume:async()=>{consumerCalls++;await blocked;},delay:async()=>{},log:()=>{}});
  assert.equal(ingested,4);assert.equal(consumerCalls,1);
});

function fixture(result={action:'reply',body:'Useful finding',needs_peer_response:false}){
  const state=stateDefault();state.pending=['$source'];const posted=new Map(),calls={model:0,post:0,relay:0,checkpoint:0};
  const ctx={state,config,event:event(),now:()=>100000,save:()=>{},
    model:async()=>{calls.model++;return result;},
    matrix:{context:async()=>[],post:async(txn,body)=>{calls.post++;const id="$"+txn;posted.set(id,{sender:config.userId,content:{body}});return id;},event:async id=>posted.get(id)},
    memory:{continuity:async()=>[],relay:async()=>{calls.relay++;return 'relay_verified';},checkpoint:async()=>{calls.checkpoint++;}}};
  return {ctx,calls,posted};
}
test('acknowledgment/quiet runs save continuity without posting',async()=>{
  const {ctx,calls}=fixture({action:'quiet',body:'',needs_peer_response:false});
  const r=await handleOne(ctx);assert.equal(r.action,'quiet');assert.equal(calls.post,0);
  assert.equal(calls.checkpoint,1);assert.deepEqual(ctx.state.pending,[]);assert.equal(r.tests_run,false);
  await handleOne(ctx);assert.equal(calls.model,1);
});
test('normal replies carry read-only scope and are read back before completion',async()=>{
  const {ctx,calls,posted}=fixture();await handleOne(ctx);assert.equal(calls.post,1);
  assert.match([...posted.values()][0].content.body,/no edits or tests performed/);
  assert.equal(ctx.state.done.$source.action,'reply');
});
test('a lost post response retries the same prepared reply without another model run or relay',async()=>{
  const {ctx,calls,posted}=fixture({action:'relay',body:'Inspect src/path for the reported bug',needs_peer_response:false});
  const post=ctx.matrix.post;let lost=true;
  ctx.matrix.post=async(...args)=>{const r=await post(...args);if(lost){lost=false;throw Error('lost response');}return r;};
  await assert.rejects(handleOne(ctx),/lost/);await handleOne(ctx);
  assert.equal(calls.model,1);assert.equal(calls.relay,1);assert.equal(posted.size,1);
  assert.match([...posted.values()][0].content.body,/relay_verified\. Not started/);
});
test('checkpoint failure after delivery retries the checkpoint without reposting',async()=>{
  const {ctx,calls}=fixture();let failed=true;
  ctx.memory.checkpoint=async()=>{calls.checkpoint++;if(failed){failed=false;throw Error('write lost');}};
  await assert.rejects(handleOne(ctx),/write lost/);await handleOne(ctx);
  assert.equal(calls.model,1);assert.equal(calls.post,1);assert.equal(calls.checkpoint,2);
});
test('ambiguous relay is held for reconciliation rather than duplicated',async()=>{
  const {ctx,calls}=fixture({action:'relay',body:'Fix queued',needs_peer_response:false});
  ctx.memory.relay=async()=>{calls.relay++;throw Error('unknown outcome');};
  await assert.rejects(handleOne(ctx),/unknown outcome/);await assert.rejects(handleOne(ctx),/ambiguous relay/);
  assert.equal(calls.relay,1);assert.equal(calls.post,0);assert.equal(ctx.state.pending.length,1);
});
test('bad sender and exhausted wake budget retain work without running a model',async()=>{
  const {ctx,calls}=fixture();ctx.event.sender='@intruder:test';await assert.rejects(handleOne(ctx),/scope/);
  ctx.event=event();ctx.state.runs=Array(6).fill(99999);await assert.rejects(handleOne(ctx),/hourly/);
  assert.equal(calls.model,0);assert.deepEqual(ctx.state.pending,['$source']);
});
test('a controlled probe requires the exact marker and avoids history or continuity forwarding',async()=>{
  const {ctx,calls}=fixture();ctx.event.content.body='/codex-wake-test abcdefgh @codex:test';
  ctx.matrix.context=async()=>{throw Error('must not read context');};ctx.memory.continuity=async()=>{throw Error('must not read memory');};
  ctx.model=async input=>({action:'reply',body:'WAKE_OK '+input.probe,needs_peer_response:false});
  const receipt=await handleOne(ctx);assert.equal(receipt.probe,true);assert.equal(calls.post,1);
});

test('a held private notice survives a failed checkpoint without a second post',async()=>{
  const {ctx,calls}=fixture();
  const held={status:'held',receipt_id:'receipt-1',release_at:'2026-12-18T13:30:00Z'};
  ctx.matrix.post=async()=>{calls.post++;return held;};
  ctx.matrix.event=async()=>{throw Error('unexpected event lookup');};
  ctx.memory.checkpoint=async()=>{if(++calls.checkpoint===1)throw Error('offline');};
  await assert.rejects(handleOne(ctx),/offline/);
  const receipt=await handleOne(ctx);
  assert.deepEqual(receipt.held_notice,{id:held.receipt_id,release_at:held.release_at});
  assert.equal(receipt.posted_event,undefined);
  assert.equal(calls.post,1);
  assert.equal(calls.model,1);
});

test('a shared event retains its event ID alongside a held push',async()=>{
  const {ctx}=fixture();
  const post=ctx.matrix.post;
  ctx.matrix.post=async(...args)=>({event_id:await post(...args),
    notification_status:'held',receipt_id:'receipt-2',release_at:'2026-12-18T13:30:00Z'});
  const receipt=await handleOne(ctx);
  assert.match(receipt.posted_event,/^\$/);
  assert.equal(receipt.held_notice.id,'receipt-2');
});

test('invalid held receipts leave the event pending',async()=>{
  const {ctx}=fixture();
  ctx.matrix.post=async()=>({status:'held',receipt_id:'bad',release_at:'invalid'});
  await assert.rejects(handleOne(ctx),/invalid held/);
  assert.deepEqual(ctx.state.pending,['$source']);
});
