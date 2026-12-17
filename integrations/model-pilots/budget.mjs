import fs from 'node:fs';
import path from 'node:path';
export function acquireLock(file) {
 fs.mkdirSync(path.dirname(file),{recursive:true});
 try { const fd=fs.openSync(file,'wx'); fs.writeFileSync(fd,String(process.pid)); fs.closeSync(fd); }
 catch(e) { if(e.code!=='EEXIST') throw e; const pid=Number(fs.readFileSync(file,'utf8')); if(!Number.isInteger(pid)||pid<=0) throw Error('Invalid lock'); try { process.kill(pid,0); return null; } catch(e) { if(e.code!=='ESRCH') return null; } fs.unlinkSync(file); return acquireLock(file); }
 return ()=>fs.unlinkSync(file);
}
function save(file,value) { fs.mkdirSync(path.dirname(file),{recursive:true}); const tmp=file+'.'+process.pid+'.tmp'; fs.writeFileSync(tmp,JSON.stringify(value,null,2)); fs.renameSync(tmp,file); }
function read(file) { return fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):{days:{}}; }
// null means unlimited cumulative spend; reservations and actual-cost settlement stay enabled.
export const DAILY_BUDGET_USD = null;
export function reserveBudget(file,payload,now=new Date()) {
 const ledger=read(file),day=now.toISOString().slice(0,10),price=payload.provider.max_price;
 if(ledger.blocked) throw Error('Pilot spending paused for review');
 if(!ledger.days || Object.values(ledger.days).some(n=>!Number.isFinite(n)||n<0)) throw Error('Invalid budget ledger');
 const bound=Buffer.byteLength(JSON.stringify(payload),'utf8')+8192;
 if(bound>250000) throw Error('Context limit');
 const reservation=(bound*price.prompt+payload.max_tokens*price.completion)/1e6;
 if(!Number.isFinite(reservation)||reservation<=0) throw Error('Invalid reservation');
 if(DAILY_BUDGET_USD !== null && (ledger.days[day]??0)+reservation>DAILY_BUDGET_USD) throw Error('Combined pilot daily budget reached');
 ledger.days[day]=(ledger.days[day]??0)+reservation; save(file,ledger);
 return actual=>{ if(typeof actual!=='number'||!Number.isFinite(actual)||actual<0)return; const latest=read(file); latest.days[day]+=actual-reservation; if(actual>reservation+1e-6)latest.blocked=true; save(file,latest); };
}
