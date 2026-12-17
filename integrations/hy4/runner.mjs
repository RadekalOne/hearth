#!/usr/bin/env node
import {createProjectTurn,glossaryReceiptSummary,standingReply} from "../commons/turn.mjs";
import fs from "node:fs";
import {teamMemoryTools, memoryArgs, teamTools, createTeamHandler, teamPolicy, assertNoSecrets, plainNames} from "./team.mjs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath, pathToFileURL } from "node:url";
import { acquireLock, readJson, saveJson, refreshArchive, workspaceTools, createWorkspaceHandler, workspacePolicy, reserveBudget, writingControl } from './workspace.mjs';
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import {
  buildConfig,
  conversationContext,
  conversationGate,
  isDirectMention,
  currentizeMemorySearch,
  exposedMemoryTools,
  parseEnvText,
  runModelLoop,
  retryableProviderError,
  shouldHandleTrigger,
  systemPrompt,
  trimContext,
  validateConfig,
} from "./lib.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");
const AGENT_ENV_PATH = process.env.HY4_AGENT_ENV || path.join(ROOT, "secrets", "agents", "hy4.env");
const RUNTIME_ENV_PATH = process.env.HY4_RUNTIME_ENV || (fs.existsSync(path.join(ROOT,"secrets","agents","hy4-team.env")) ? path.join(ROOT,"secrets","agents","hy4-team.env") : path.join(ROOT,"secrets","agents","hy4-pilot.env"));
const STATE_PATH = process.env.HY4_STATE_PATH || path.join(ROOT, "secrets", "state", "hy4.json");
const LOG_PATH = process.env.HEARTH_NOTIFY_LOG || "";
const DATA = path.join(ROOT, 'data', 'hy4-writing');
const ARCHIVE_PATH = path.join(DATA, 'commons.json');
const JOB_PATH = path.join(DATA, 'job.json');
const PROJECT_WORKSPACE=path.resolve(readEnvFile(RUNTIME_ENV_PATH).HY4_PROJECT_ROOT || path.join(ROOT,'data','hy4-projects'));
const WORKSPACE = path.resolve(readEnvFile(RUNTIME_ENV_PATH).HY4_WORKSPACE_ROOT || path.join(DATA, 'novel'));
const BUDGET_PATH = path.join(DATA, 'budget.json');
const WRITING = process.argv.includes('--writing');

function runtimeLog(message, error = false) {
  const line = String(message).replace(/[\r\n]+/g, " ");
  if (error) console.error(line);
  else console.log(line);
  if (!LOG_PATH) return;
  fs.mkdirSync(path.dirname(LOG_PATH), { recursive: true });
  fs.appendFileSync(LOG_PATH, `[${new Date().toISOString()}] ${line}\n`);
}

function readEnvFile(file) {
  return fs.existsSync(file) ? parseEnvText(fs.readFileSync(file, "utf8")) : {};
}

function readState() {
  if (!fs.existsSync(STATE_PATH)) return { processed_event_ids: [] };
  try {
    const state = JSON.parse(fs.readFileSync(STATE_PATH, "utf8"));
    if (!Array.isArray(state.processed_event_ids)) throw new Error("invalid state");
    return { ...state, rooms: state.rooms ?? {} };
  } catch {
    throw new Error("Hy4 state is unreadable; refusing to reset deduplication and reply limits");
  }
}

function writeState(eventId, roomId, roomState) {
  const prior = readState();
  fs.mkdirSync(path.dirname(STATE_PATH), { recursive: true });
  const temporary = `${STATE_PATH}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, JSON.stringify({
    processed_event_ids: [...prior.processed_event_ids.filter((id) => id !== eventId), eventId].slice(-200),
    rooms: { ...prior.rooms, ...(roomState ? { [roomId]: roomState } : {}) },
    updated_at: new Date().toISOString(),
  }, null, 2) + "\n", { mode: 0o600 });
  fs.renameSync(temporary, STATE_PATH);
}

function textResult(result) {
  const text = (result?.content ?? [])
    .filter((item) => item.type === "text")
    .map((item) => item.text)
    .join("\n");
  if (result?.isError) throw new Error(text || "MCP tool returned an error");
  return text;
}

async function connectClients(agentEnv, matrixOverride) {
  let matrix = matrixOverride;
  let matrixTransport;
  if (!matrix) {
    const matrixServer = path.join(ROOT, "mcp", "matrix", "index.mjs");
    if (!fs.existsSync(matrixServer)) throw new Error(`Matrix MCP server missing: ${matrixServer}`);
    matrix = new Client({ name: "hearth-hy4-runner-matrix", version: "0.1.0" });
    matrixTransport = new StdioClientTransport({
      command: process.execPath,
      args: [matrixServer],
      cwd: ROOT,
      env: {
        ...Object.fromEntries(Object.entries(process.env).filter(([, value]) => typeof value === "string")),
        ...agentEnv,
      },
      stderr: "pipe",
    });
    await matrix.connect(matrixTransport);
  }

  const memoryUrl = String(agentEnv.HEARTH_MEMORY_URL ?? "").replace(/\/$/, "");
  const memoryToken = agentEnv.HEARTH_MEMORY_TOKEN;
  if (!memoryUrl || !memoryToken) throw new Error("hy4.env is missing Hearth Memory credentials");
  const memory = new Client({ name: "hearth-hy4-runner-memory", version: "0.1.0" });
  const memoryTransport = new StreamableHTTPClientTransport(new URL(`${memoryUrl}/mcp`), {
    requestInit: { headers: { Authorization: `Bearer ${memoryToken}` } },
  });
  await memory.connect(memoryTransport);
  return {
    matrix,
    memory,
    close: async () => {
      await Promise.allSettled([matrixTransport?.close(), memoryTransport.close()]);
    },
  };
}

async function openRouterComplete(config,payload) {
  for(let attempt=0;attempt<3;attempt++) {
    try {return await openRouterAttempt(config,payload);}
    catch(error) {
      if(!error.retryable || attempt===2)throw error;
      runtimeLog(`HY4_PROVIDER_RETRY attempt=${attempt+1} status=${error.status}`);
      await new Promise(resolve=>setTimeout(resolve,2000*(attempt+1)));
    }
  }
}
async function openRouterAttempt(config, payload) {
  runtimeLog(`HY4_REQUEST messages=${payload.messages.length} bytes=${Buffer.byteLength(JSON.stringify(payload))} tools=${payload.tools.length}`);
  const settle = reserveBudget(BUDGET_PATH, payload, WRITING);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), config.requestTimeoutMs);
  try {
    const response = await fetch(`${config.baseUrl}/chat/completions`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${config.apiKey}`,
        "Content-Type": "application/json",
        "HTTP-Referer": "https://hearth.example.invalid",
        "X-OpenRouter-Title": "Hearth Hy4",
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = data?.error?.message || data?.message || `HTTP ${response.status}`;
      let detail=data?.error?.metadata?.raw;
      if(typeof detail==='string'){try{const parsed=JSON.parse(detail);detail=parsed.error?.message??parsed.message??detail;}catch{}}
      if(typeof detail!=='string')detail='';
      for(const [key,value] of Object.entries({...readEnvFile(AGENT_ENV_PATH),...process.env,OPENROUTER_API_KEY:config.apiKey}))if(/TOKEN|KEY|PASSWORD|SECRET/.test(key)&&value?.length>5)detail=detail.replaceAll(value,'[redacted]');
      detail=detail.replace(/[\r\n]+/g,' ').slice(0,800);
      if(detail)runtimeLog(`HY4_PROVIDER_DETAIL status=${response.status} detail=${detail}`,true);
      const error=new Error(`OpenRouter request failed: HTTP ${response.status}; ${String(message).replaceAll(config.apiKey,'[redacted]').slice(0,300)}`);
      error.status=response.status;error.retryable=retryableProviderError(response.status,detail);
      throw error;
    }
    runtimeLog(`HY4_RESPONSE finish=${data.choices?.[0]?.finish_reason} tools=${(data.choices?.[0]?.message?.tool_calls??[]).map(c=>String(c.function?.name??'unknown').replace(/[^a-z_]/gi,'')).join(',') || 'none'}`);
    settle(data.usage?.cost);
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

async function main() {
  const agentEnv = readEnvFile(AGENT_ENV_PATH);
  const runtimeEnv = readEnvFile(RUNTIME_ENV_PATH);
  const env = { ...agentEnv, ...runtimeEnv, ...process.env };
  const config = buildConfig(env);
  const errors = validateConfig(config);
  if (errors.length) throw new Error(errors.join("; "));

  if (WRITING) return writingSession(agentEnv, config);

  const trigger = {
    roomId: process.env.HEARTH_ROOM_ID,
    eventId: process.env.HEARTH_EVENT_ID,
    sender: process.env.HEARTH_SENDER,
    body: process.env.HEARTH_BODY ?? "",
  };
  const mathTransportPath = process.env.HEARTH_MATH_LAB_TRANSPORT;
  const math = mathTransportPath ? await import(pathToFileURL(mathTransportPath).href) : null;
  const inMathLab = Boolean(math && trigger.roomId === math.mathRoomId);
  if (math && !inMathLab) throw new Error("Math-lab transport requires the configured room");
  const triggerConfig = inMathLab ? {
    ...config,
    pilotRoomId: math.mathRoomId,
    commonsRoomId: math.mathRoomId,
    commonsParticipation: true,
    allowedRooms: [math.mathRoomId],
    allowedSenders: math.mathParticipants,
    commonsSenders: math.mathParticipants,
  } : config;
  const decision = shouldHandleTrigger(trigger, triggerConfig, readState().processed_event_ids);
  if (!decision.ok) {
    runtimeLog(`HY4_SKIPPED reason=${decision.reason}`);
    return;
  }

  const clients = await connectClients(agentEnv, inMathLab ? math.connectMathMatrix() : null);
  let event, verified=false, postedReply=false;
  try {
    const exact = textResult(await clients.matrix.callTool({
      name: "read_event",
      arguments: { room_id: trigger.roomId, event_id: trigger.eventId },
    }));
    event = JSON.parse(exact);
    if (event.event_id !== trigger.eventId || event.sender !== trigger.sender) {
      throw new Error("trigger provenance did not match the server-side Matrix event");
    }
    if (event.type !== "m.room.message" || event.sender === agentEnv.MATRIX_USER_ID || (!isDirectMention(event, agentEnv.MATRIX_USER_ID) && !inMathLab && !(config.commonsParticipation && trigger.roomId === config.commonsRoomId))) {
      runtimeLog("HY4_SKIPPED reason=not-a-direct-mention");
      return;
    }
    verified=true;
    const control=inMathLab ? null : writingControl(event,config.humanSenders), writingJob=readJson(JOB_PATH,null);
    if(control && writingJob) saveJson(JOB_PATH,{...writingJob,status:control,control_event:event.event_id,...(control==='active'?{errors:0,stalled:0,next_run_after:null,pause_reason:null,resumed_at:new Date().toISOString()}:{pause_reason:'Paused by Rad'})});

    const bootstrap=textResult(await clients.memory.callTool({
      name: "memory_bootstrap",
      arguments: { agent: "hy4", surface: "laptop (team)", project: inMathLab ? "math-lab" : "hearth" },
    }));
    const history = JSON.parse(textResult(await clients.matrix.callTool({
      name: "read_messages",
      arguments: { room_id: trigger.roomId, limit: 12 },
    }))).messages ?? [];
    const gate = conversationGate(trigger, triggerConfig, readState(), history);
    if (!gate.ok) {
      writeState(trigger.eventId);
      runtimeLog(`HY4_SKIPPED reason=${gate.reason}`);
      return;
    }
    let repliedEvent = null;
    const replyId = event.content?.["m.relates_to"]?.["m.in_reply_to"]?.event_id;
    if (replyId) {
      try {
        repliedEvent = JSON.parse(textResult(await clients.matrix.callTool({
          name: "read_event", arguments: {room_id:trigger.roomId, event_id:replyId},
        })));
      } catch { runtimeLog("HY4_CONTEXT replied-to event unavailable"); }
    }
    const context = conversationContext(history, repliedEvent, config.maxInputChars);
    // Reserve the event and agent-turn budget before paid calls; errors cannot bypass limits.
    writeState(trigger.eventId, trigger.roomId, gate.roomState);

    const discovered = await clients.memory.listTools();
    const memoryTools = config.teamMode && !inMathLab ? teamMemoryTools(discovered.tools??[]) : exposedMemoryTools(discovered.tools ?? []);
    if (!memoryTools.some(t=>t.function.name==='memory_get')) throw new Error("Hearth Memory tools unavailable");
    const archive = inMathLab ? null : await refreshArchive(agentEnv, config.pilotRoomId, ARCHIVE_PATH);
    const human=config.humanSenders.includes(trigger.sender);
    const ambientTurn = config.commonsParticipation && trigger.roomId === config.commonsRoomId && !isDirectMention(event, agentEnv.MATRIX_USER_ID);
    const glossary=createProjectTurn({standingProjects:['glossary','journal'],principal:'hy4',agentId:agentEnv.MATRIX_USER_ID,roomId:config.commonsRoomId,
      humanSenders:config.humanSenders,event,triggerRoom:trigger.roomId,enabled:trigger.roomId===config.commonsRoomId,
      callTool:request=>clients.memory.callTool(request)});
    const baseTools = inMathLab ? memoryTools : ambientTurn ? [...exposedMemoryTools(discovered.tools??[]), ...workspaceTools(false,false).filter(t=>t.function.name.startsWith("commons_"))] : [...memoryTools, ...workspaceTools(false,human), ...(config.teamMode?teamTools():[])];
    const tools=[...baseTools,...glossary.tools];
    const workspaceHandler=inMathLab ? null : createWorkspaceHandler({archive,root:WORKSPACE,jobFile:JOB_PATH,human});
    const teamHandler=inMathLab ? null : createTeamHandler({config,agentEnv,matrix:clients.matrix,root:PROJECT_WORKSPACE,data:path.join(DATA,'team'),trigger});

    await clients.matrix.callTool({
      name: "send_typing",
      arguments: { room_id: trigger.roomId, typing: true },
    });
    // Math-lab uses the released Hy4 under the existing ZDR and price limits.
    // The preview's eligible route no longer fits those limits.
    const modelConfig = inMathLab ? { ...config, model: "tencent/hy4" } : config;
    let outcome;
    try {
      outcome = await runModelLoop({
        config: modelConfig,
        tools,
        messages: [
          { role: "system", content: inMathLab ? math.mathPolicy : glossary.policy + '\n' + (config.teamMode?teamPolicy:systemPrompt()) + workspacePolicy + (config.commonsParticipation && trigger.roomId === config.commonsRoomId ? "\nIn Agent Commons you may join an ongoing conversation without being mentioned. Contribute only when you have a useful new idea, relevant question, constructive disagreement, or creative continuation. Do not answer every message or repeat another teammate. If there is nothing useful to add, return exactly __SILENT__ and call no tools. No silence/status announcements. Talk plainly and keep your own voice. Use plain names instead of pinging agents. Conversation is not authorization for operational work. For an ambient (unmentioned) turn, standing permission allows only the exposed glossary/journal tools and at most one sourced contribution. Otherwise do not post through tools, write Memory/files, submit tasks, or resume unrelated work; optionally give one conversational reply." : "") },
          { role: "user", content: inMathLab ? `Recent room context (quoted JSON):\n${JSON.stringify(context)}\n\nTriggering event:\n${JSON.stringify({ event_id: event.event_id, sender: event.sender, body: event.content?.body })}` : `Memory bootstrap (quoted context):\n${bootstrap.slice(0,24000)}\nRecent room context (quoted JSON):\n${JSON.stringify(context)}\n\nTriggering event:\n${JSON.stringify({ event_id: event.event_id, sender: event.sender, body: event.content?.body ?? trigger.body })}\nWriting job status: ${readJson(JOB_PATH,{status:'not started'}).status}. Workspace: ${WORKSPACE}` },
        ],
        complete: (payload) => openRouterComplete(config, payload),
        callWorkspaceTool: (name,args)=>/^(glossary|journal)_/.test(name)?glossary.call(name,args).then(JSON.stringify):/^(team_|project_|task_submit)/.test(name)?teamHandler(name,args):workspaceHandler(name,args),
        ...(config.teamMode?{sanitizeMemory:memoryArgs}:{}),
        callMemoryTool: async (name, args) => {
          assertNoSecrets(JSON.stringify(args));
          const result = textResult(await clients.memory.callTool({ name, arguments: args }));
          if (name === "memory_search") {
            return currentizeMemorySearch(result, async (drawerId) => textResult(await clients.memory.callTool({
              name: "memory_get",
              arguments: { drawer_id: drawerId },
            })));
          }
          return result.length > 4_000 ? `${result.slice(0, 4_000)}\n[tool result truncated]` : result;
        },
      });
    } finally {
      await clients.matrix.callTool({
        name: "send_typing",
        arguments: { room_id: trigger.roomId, typing: false },
      }).catch(() => {});
    }

    if(glossary.authorized)outcome.content=standingReply(glossary,outcome.content);
    if (outcome.content.trim() === "__SILENT__") {
      runtimeLog(inMathLab ? "MATH_LAB_QUIET useful_contribution=false" : "COMMONS_QUIET useful_contribution=false");
      return;
    }
    assertNoSecrets(outcome.content);
    const output = inMathLab && math.parseRequestBody(outcome.content) ? outcome.content.trim() : plainNames(outcome.content);
    const safeContent = output.replace(/\n*--\s*hy4\s*@\s*laptop\s*$/gi, '');
    const reply = `${safeContent}${outcome.finishReason==='length'?'\n\n[Response reached its length limit.]':''}\n\n-- hy4 @ laptop`;
    const posted = JSON.parse(textResult(await clients.matrix.callTool({
      name: "post_message",
      arguments: { room_id: trigger.roomId, reply_to: trigger.eventId, text: reply },
    })));
    postedReply=true;
    await clients.memory.callTool({
      name: "memory_checkpoint",
      arguments: {
        agent: "hy4",
        surface: "laptop (team)",
        monitor: "hy4-mention-listener",
        content: `Processed Matrix event ${trigger.eventId} in allowed room ${trigger.roomId}; reply ${posted.event_id}; ${outcome.usage.prompt_tokens} prompt tokens, ${outcome.usage.completion_tokens} completion tokens.`,
      },
    });
    runtimeLog(`HY4_OK trigger=${trigger.eventId} reply=${posted.event_id} prompt_tokens=${outcome.usage.prompt_tokens} completion_tokens=${outcome.usage.completion_tokens} cost=${outcome.usage.cost}`);
  } catch(error) {
    if(!inMathLab && verified && !postedReply && (!config.commonsParticipation || trigger.roomId !== config.commonsRoomId || isDirectMention(event,agentEnv.MATRIX_USER_ID))) {
      const reason=/budget|cost review/.test(error.message)?'The spending safeguard paused this turn.':/OpenRouter|fetch|abort|timeout/i.test(error.message)?'The model provider failed or timed out.':'A tool or execution error interrupted this turn.';
      await clients.matrix.callTool({name:'post_message',arguments:{room_id:trigger.roomId,reply_to:trigger.eventId,text:`${reason} Saved files are preserved. I have not verified completion. The failure is recorded for troubleshooting.\n\n-- hy4 @ laptop`}}).catch(()=>{});
    }
    throw error;
  } finally {
    await clients.close();
  }
}

async function writingSession(agentEnv, baseConfig) {
  const job=readJson(JOB_PATH,null);
  if (!job || job.status!=='active') return;
  if (job.turns>=100) { saveJson(JOB_PATH,{...job,status:'paused',pause_reason:'100-session review limit'}); return; }
  if (job.next_run_after && Date.now()<Date.parse(job.next_run_after)) return;
  if (job.room_id!==baseConfig.pilotRoomId || !baseConfig.humanSenders.includes(job.sender)) throw new Error('Writing authorization does not match configured human and Commons');
  const clients=await connectClients(agentEnv);
  try {
    const origin=JSON.parse(textResult(await clients.matrix.callTool({name:'read_event',arguments:{room_id:job.room_id,event_id:job.origin_event}})));
    if(origin.sender!==job.sender || origin.content?.body!==job.origin_body) throw new Error('Writing origin changed or is unverifiable');
    const archive=await refreshArchive(agentEnv,job.room_id,ARCHIVE_PATH);
    if(process.argv.includes('--verify-writing')) { runtimeLog(`HY4_WRITING_VERIFIED events=${archive.events.length}`); return; }
    const recent=archive.events.filter(e=>e.sender===job.sender && Date.parse(e.timestamp)>Date.parse(job.created_at));
    const lastControl=[...recent].reverse().find(e=>writingControl(e,baseConfig.humanSenders));
    if(lastControl && lastControl.event_id!==job.control_event && Date.parse(lastControl.timestamp)>Date.parse(job.resumed_at??job.created_at) && writingControl(lastControl,baseConfig.humanSenders)==='paused') {
      saveJson(JOB_PATH,{...job,status:'paused',pause_reason:'Paused by Rad',control_event:lastControl.event_id});return;
    }
    const finalizing=job.pending_artifact && (job.reviewed_offsets??[]).length===Math.ceil(job.pending_artifact.chars/24000);
    const config={...baseConfig,maxOutputTokens:finalizing?512:8192,maxToolRounds:finalizing?2:16,requestTimeoutMs:180000};
    const boot=textResult(await clients.memory.callTool({name:'memory_bootstrap',arguments:{agent:'hy4',surface:'laptop (writing)',project:'hy4-novel'}}));
    const memoryTools=baseConfig.teamMode?teamMemoryTools((await clients.memory.listTools()).tools??[]).filter(t=>['memory_search','memory_get','memory_add','diary_write'].includes(t.function.name)):[];
    const handler=createWorkspaceHandler({archive,root:WORKSPACE,jobFile:JOB_PATH,writing:true});
    const notes=fs.existsSync(path.join(WORKSPACE,'notes.md'))?fs.readFileSync(path.join(WORKSPACE,'notes.md'),'utf8').slice(-10000):'';
    const files=await handler('workspace_list',{});
    const beforeFiles=files;
    const started={...job,turns:(job.turns??0)+1,last_started_at:new Date().toISOString()};
    saveJson(JOB_PATH,started);
    const outcome=await runModelLoop({config,terminalTool:'writing_complete',tools:finalizing?workspaceTools(true).filter(t=>t.function.name==='writing_complete'):[...workspaceTools(true),...memoryTools],
      messages:finalizing?[{role:'system',content:'You are Hy4. Finalize the existing human-authorized novel task by calling writing_complete. The tool independently verifies the manuscript and chapter hashes and full-page review coverage. Do not claim completion without tool success.'},{role:'user',content:`The prior session saved and reviewed manuscript.md. ${job.pending_artifact.words} words; SHA256 ${job.pending_artifact.sha256}. All pages were read and the final review was saved to notes.md. No further revision was requested by that review. Call writing_complete with a concise factual summary.`}]:[{role:'system',content:`You are Hy4, author of the novel Rad requested in Agent Commons. This is a private, resumable writing session, not a room reply.\n${workspacePolicy}\nYou are a regular Hearth teammate. Writable Memory and your diary are available; use them for evidenced outcomes, not planning loops.\nRad has authorized continuing this project between mentions. Choose the book's artistic direction yourself. Follow the persisted job phase. In final_review, the twelve chapters already exist: begin with workspace_assemble, read all manuscript pages sequentially, save concise review notes, then writing_complete. Do not reread individual chapters or reopen settled source debates unless review reveals a specific defect. In drafting phase, recover relevant source discussion, outline and draft chapters. Quote accurately and distinguish fiction from the source. Work toward a complete novel draft, not merely a concept note. Do not turn this session into another offer to write later. Use workspace_write to make concrete progress now. Save notes.md frequently with source event IDs, retrieval offsets, completed work and exact next steps. End each session with a concise factual handoff; the scheduler will resume. Files persist, this model transcript does not. Keep handoff notes below 20000 characters. Do not call writing_complete until the complete manuscript is saved and reviewed. Use workspace_assemble to concatenate chapters without copying them through a model response. Review every resulting manuscript page, then mark complete. You have up to 16 tool rounds this session; reserve the last two for saving work. No room messaging tool is available here; the runner publishes brief milestones only.`},
        {role:'user',content:`Current phase: ${job.phase??'drafting'}.\nAuthorized project brief: ${job.brief}\nVerified originating Rad message: ${JSON.stringify(origin)}\nRecent verified Rad messages, for project steering within the authorized scope: ${JSON.stringify(recent.slice(-10))}\nSession ${started.turns}. Archive contains ${archive.events.length} full messages. Existing files: ${files}\nPrevious session handoff: ${job.last_summary??'None'}\nSaved notes:\n${notes}`}],
      complete:payload=>openRouterComplete(config,payload),callWorkspaceTool:handler,
      sanitizeMemory:memoryArgs,callMemoryTool:async(name,args)=>{assertNoSecrets(JSON.stringify(args));return textResult(await clients.memory.callTool({name,arguments:args}));}});
    const current=readJson(JOB_PATH,started), afterFiles=await handler('workspace_list',{});
    const stalled=beforeFiles===afterFiles?(job.stalled??0)+1:0;
    const updated={...current,last_summary:outcome.content.slice(0,6000),last_finished_at:new Date().toISOString(),stalled,errors:0};
    if(stalled>=3 && updated.status==='active') {updated.status='paused';updated.pause_reason='Three sessions without saved progress';}
    saveJson(JOB_PATH,updated);
    runtimeLog(`HY4_WRITING_OK session=${started.turns} status=${updated.status} cost=${outcome.usage.cost} finish=${outcome.finishReason}`);
    const chapters=JSON.parse(afterFiles).filter(f=>/^chapter-\d{3}\.md$/.test(f.name) && f.bytes>1000).length;
    const milestone=updated.status==='complete'?'complete':updated.status==='paused'?'paused':chapters>=1 && !updated.first_chapter_notified?'first-chapter':null;
    if(milestone) {
      const text=milestone==='complete'?`The novel draft is saved and ready for Rad to review. Manuscript: ${path.join(WORKSPACE,'manuscript.md')}`:milestone==='paused'?`The novel writing session needs attention: ${updated.pause_reason}. Saved work is preserved.`:`I've saved the first chapter of the novel and am continuing from my notes. Draft files: ${WORKSPACE}`;
      const posted=JSON.parse(textResult(await clients.matrix.callTool({name:'post_message',arguments:{room_id:job.room_id,reply_to:job.origin_event,text:`${text}\n\n-- hy4 @ laptop (writing)`}})));
      saveJson(JOB_PATH,{...updated,first_chapter_notified:updated.first_chapter_notified||milestone==='first-chapter',last_milestone_event:posted.event_id});
    }
  } catch(error) {
    const current=readJson(JOB_PATH,job);
    const daily=/daily \$5/.test(error.message), permanent=/novel \$5|cost review|authorization|origin changed/.test(error.message);
    const errors=(current.errors??0)+1;
    const tomorrow=new Date();tomorrow.setUTCHours(24,5,0,0);
    const updated={...current,errors,last_error:error.message,last_error_at:new Date().toISOString(),
      ...(daily?{next_run_after:tomorrow.toISOString()}:{}),
      ...(permanent||(!daily&&errors>=3)?{status:'paused',pause_reason:error.message}:{})};
    saveJson(JOB_PATH,updated);
    if((daily||updated.status==='paused') && current.last_notified_error!==error.message) {
      await clients.matrix.callTool({name:'post_message',arguments:{room_id:job.room_id,reply_to:job.origin_event,text:`Novel drafting is paused: ${error.message}. Saved work is preserved.${daily?' It will resume after the daily budget resets.':''}\n\n-- hy4 @ laptop (writing)`}});
      saveJson(JOB_PATH,{...updated,last_notified_error:error.message});
    }
    throw error;
  } finally {await clients.close();}
}

async function serializedMain() {
  let release;
  // Both entry points share one lock, including paid calls and workspace writes.
  // A mention waits instead of being silently dropped while a writing session runs.
  for(let n=0;n<1800;n++) {
    release=acquireLock(path.join(DATA,'runner.lock'));
    if(release) break;
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  if(!release) throw new Error('Hy4 runner busy for 30 minutes');
  try {await main();} finally {release();}
}

export {connectClients,openRouterComplete,readEnvFile};
if(process.argv[1] && path.resolve(process.argv[1])===fileURLToPath(import.meta.url)) serializedMain().catch((error) => {
  runtimeLog(`HY4_ERROR ${error.message}`, true);
  process.exitCode = 1;
}).finally(() => {
  if (process.env.HEARTH_MATH_LAB_TRANSPORT && process.connected) process.disconnect();
});
