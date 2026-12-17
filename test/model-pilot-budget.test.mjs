import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {reserveBudget,acquireLock} from '../integrations/model-pilots/budget.mjs';
import {buildConfig,validateConfig,openRouterPayload,isDirectMention} from '../integrations/model-pilots/lib.mjs';
test('approved models get distinct price ceilings, unknown models fail closed',()=>{
 for(const model of ['z-ai/glm-5.3','moonshotai/kimi-k3']){
 const config=buildConfig({HY4_MODEL:model});assert.ok(!validateConfig(config).some(e=>e.includes('model')));
 assert.equal(openRouterPayload(config,[],[]).provider.max_price.completion,model.startsWith('z-ai')?5:15);
 }
 assert.ok(validateConfig(buildConfig({HY4_MODEL:'other/model'})).some(e=>e.includes('model')));
});
test('Hy4 mention cannot wake either new pilot',()=>{
 for(const uid of ['@glm53:example','@kimi3:example'])assert.equal(isDirectMention({content:{body:'@hy4 hello'}},uid),false);
});
test('shared budget reserves failures, settles actuals, blocks overages and corrupt ledgers',()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hearth-pilot-test-')),file=path.join(dir,'budget.json');
 try {
 const payload=openRouterPayload(buildConfig({HY4_MODEL:'moonshotai/kimi-k3'}),[],[]);
 const settle=reserveBudget(file,payload);let ledger=JSON.parse(fs.readFileSync(file));const day=Object.keys(ledger.days)[0]; assert.ok(ledger.days[day]>0);
 settle(0.001);assert.ok(Math.abs(JSON.parse(fs.readFileSync(file)).days[day]-0.001)<1e-8);
 ledger.days[day]=100;fs.writeFileSync(file,JSON.stringify(ledger));reserveBudget(file,payload);assert.ok(JSON.parse(fs.readFileSync(file)).days[day]>100);
 ledger.days[day]=0;fs.writeFileSync(file,JSON.stringify(ledger));reserveBudget(file,payload)(1);assert.throws(()=>reserveBudget(file,payload),/paused/);
 fs.writeFileSync(file,'bad');assert.throws(()=>reserveBudget(file,payload));
 }finally{fs.rmSync(dir,{recursive:true,force:true});}
});
test('live lock refuses a concurrent owner and releases cleanly',()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hearth-pilot-lock-')),file=path.join(dir,'lock');
 try{const release=acquireLock(file);assert.equal(acquireLock(file),null);release();const next=acquireLock(file);assert.equal(typeof next,'function');next();}finally{fs.rmSync(dir,{recursive:true,force:true});}
});
