import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  buildConfig,
  conversationContext,
  conversationGate,
  isDirectMention,
  currentizeMemorySearch,
  exposedMemoryTools,
  openRouterPayload,
  parseEnvText,
  runModelLoop,
  sanitizeMemoryToolCall,
  shouldHandleTrigger,
  trimContext,
  validateConfig,
} from "../integrations/model-pilots/lib.mjs";

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const env = { HY4_MODEL: "z-ai/glm-5.3",
  OPENROUTER_API_KEY: "sk-or-" + "synthetic-fixture-only",
  HY4_PILOT_ROOM_ID: "!pilot:example",
  HY4_ALLOWED_SENDERS: "@rad:example",
  HY4_HUMAN_SENDERS: "@rad:example",
};

test("parses BOM-prefixed env text without exposing comments", () => {
  assert.deepEqual(parseEnvText("\uFEFF# note\nFOO=bar\nQUOTED=\"value\"\n"), { FOO: "bar", QUOTED: "value" });
});

test("pilot config validates an explicitly approved OpenRouter model", () => {
  const config = buildConfig(env);
  assert.equal(config.baseUrl, "https://openrouter.ai/api/v1");
  assert.equal(config.model, "z-ai/glm-5.3");
  assert.deepEqual(validateConfig(config), []);
});

test("trigger gate enforces room, sender, event shape, and deduplication", () => {
  const config = buildConfig(env);
  assert.deepEqual(shouldHandleTrigger({ roomId: "!pilot:example", eventId: "$one", sender: "@rad:example" }, config, []), { ok: true });
  assert.equal(shouldHandleTrigger({ roomId: "!other:example", eventId: "$one", sender: "@rad:example" }, config, []).reason, "room-not-allowed");
  assert.equal(shouldHandleTrigger({ roomId: "!pilot:example", eventId: "$one", sender: "@mallory:example" }, config, []).reason, "sender-not-allowed");
  assert.equal(shouldHandleTrigger({ roomId: "!pilot:example", eventId: "$one", sender: "@rad:example" }, config, ["$one"]).reason, "duplicate-event");
});

test("only read-only Memory tools are exposed", () => {
  const tools = exposedMemoryTools([
    { name: "memory_search", description: "search", inputSchema: { type: "object" } },
    { name: "memory_get", description: "get", inputSchema: { type: "object" } },
    { name: "memory_add", description: "write", inputSchema: { type: "object" } },
    { name: "relay_request", description: "relay", inputSchema: { type: "object" } },
  ]);
  assert.deepEqual(tools.map((tool) => tool.function.name), ["memory_search", "memory_get"]);
});

test("Memory tool arguments are clamped and forbidden tools fail closed", () => {
  assert.deepEqual(sanitizeMemoryToolCall("memory_search", { query: " hearth ", limit: 99, include_archives: true }), {
    query: "hearth",
    limit: 3,
    include_archives: false,
    include_diaries: false,
  });
  assert.throws(() => sanitizeMemoryToolCall("memory_add", { content: "bad" }), /not allowed/);
  assert.throws(() => sanitizeMemoryToolCall("memory_get", { drawer_id: "../secret" }), /valid drawer_id/);
});

test("OpenRouter payload enforces privacy, parameter support, and no fallback", () => {
  const payload = openRouterPayload(buildConfig(env), [{ role: "user", content: "hello" }], []);
  assert.deepEqual(payload.provider, {
    allow_fallbacks: false,
    require_parameters: true,
    data_collection: "deny",
    zdr: true,
    max_price: { prompt: 1.5, completion: 5, request: 0 },
  });
  assert.equal(payload.model, "z-ai/glm-5.3");
  assert.equal(payload.max_tokens, 256);
  assert.deepEqual(payload.reasoning, { effort: "low", exclude: true });
});

test("tool loop executes sanitized Memory search and returns final content", async () => {
  const calls = [];
  const responses = [
    {
      choices: [{ message: { role: "assistant", content: "", tool_calls: [{ id: "call_1", type: "function", function: { name: "memory_search", arguments: '{"query":"pilot","limit":50}' } }] } }],
      usage: { prompt_tokens: 10, completion_tokens: 2, cost: 0.001 },
    },
    {
      choices: [{ message: { role: "assistant", content: "Done." } }],
      usage: { prompt_tokens: 12, completion_tokens: 3, cost: 0.002 },
    },
  ];
  const result = await runModelLoop({
    config: buildConfig(env),
    messages: [{ role: "user", content: "test" }],
    tools: [],
    complete: async () => responses.shift(),
    callMemoryTool: async (name, args) => {
      calls.push({ name, args });
      return '{"results":[]}';
    },
  });
  assert.equal(result.content, "Done.");
  assert.equal(result.usage.cost, 0.003);
  assert.equal(calls[0].args.limit, 3);
});

test("tool loop rejects malformed or forbidden calls before MCP execution", async () => {
  let called = false;
  await assert.rejects(() => runModelLoop({
    config: buildConfig(env),
    messages: [],
    tools: [],
    complete: async () => ({ choices: [{ message: { role: "assistant", tool_calls: [{ id: "x", function: { name: "memory_add", arguments: "{}" } }] } }] }),
    callMemoryTool: async () => { called = true; },
  }), /not allowed/);
  assert.equal(called, false);
});

test("recent context is bounded", () => {
  const context = trimContext([
    { event_id: "$1", sender: "@a:x", body: "a".repeat(3_000) },
    { event_id: "$2", sender: "@b:x", body: "short" },
  ], 2_500);
  assert.ok(JSON.stringify(context).length <= 2_600);
  assert.equal(context.at(-1).event_id, "$2");
});

test("Memory search follows supersession chains and returns only current drawers", async () => {
  const raw = JSON.stringify({
    query: "hy4 plan",
    results: [{ drawer_id: "drawer_old", content: "old plan", wing: "hearth", room: "plans" }],
  });
  const drawers = {
    drawer_old: JSON.stringify({
      drawer_id: "drawer_old",
      content: "old plan",
      supersession: { current: "drawer_current", is_current: false },
    }),
    drawer_current: JSON.stringify({
      drawer_id: "drawer_current",
      content: "hosted only",
      wing: "hearth",
      room: "plans",
      supersession: { current: "drawer_current", is_current: true },
    }),
  };
  const result = JSON.parse(await currentizeMemorySearch(raw, async (id) => drawers[id]));
  assert.equal(result.mode, "currentized");
  assert.deepEqual(result.results.map((item) => item.drawer_id), ["drawer_current"]);
  assert.equal(result.results[0].content, "hosted only");
  assert.equal(result.results[0].resolved_from, "drawer_old");
});

test("Commons accepts named teammates but rejects unlisted senders and the old room", () => {
  const config=buildConfig({...env, HY4_PILOT_ROOM_ID:"!commons:example", HY4_ALLOWED_SENDERS:"@rad:example,@codex:example,@claude:example,@mavis:example"});
  for (const sender of config.allowedSenders) assert.equal(shouldHandleTrigger({roomId:"!commons:example",eventId:"$new",sender},config).ok,true);
  assert.equal(shouldHandleTrigger({roomId:"!pilot:example",eventId:"$new",sender:"@rad:example"},config).reason,"room-not-allowed");
  assert.equal(shouldHandleTrigger({roomId:"!commons:example",eventId:"$new",sender:"@stranger:example"},config).reason,"sender-not-allowed");
  assert.ok(validateConfig({...config,humanSenders:["@stranger:example"]}).length);
});

test("only a direct mention in the verified event triggers a reply", () => {
  const uid="@hy4:example";
  assert.equal(isDirectMention({content:{body:"Hello", "m.mentions":{user_ids:[uid]}}},uid),true);
  assert.equal(isDirectMention({content:{body:"@hy4 hello", "m.mentions":{user_ids:[]}}},uid),false);
  assert.equal(isDirectMention({content:{body:"> @hy4 old question\n\nI agree"}},uid),false);
  assert.equal(isDirectMention({content:{body:"Hy4 is interesting"}},uid),false);
  assert.equal(isDirectMention({content:{body:"@hy4:example hello"}},uid),true);
});

test("agent cooldown and three-turn budget survive serialized state and need new human input", () => {
  const config=buildConfig({...env,HY4_ALLOWED_SENDERS:"@rad:example,@codex:example"});
  const trigger={roomId:"!pilot:example",sender:"@codex:example"};
  let state={rooms:{}};
  for(let n=0;n<3;n++){
    const result=conversationGate(trigger,config,state,[],100000+n*61000);
    assert.equal(result.ok,true);
    state=JSON.parse(JSON.stringify({rooms:{[trigger.roomId]:result.roomState}}));
  }
  assert.equal(conversationGate(trigger,config,state,[],223000).reason,"agent-cooldown");
  assert.equal(conversationGate(trigger,config,state,[],400000).reason,"human-turn-required");
  const humanMessage={event_id:"$human",sender:"@rad:example",timestamp:new Date(350000).toISOString()};
  const reset=conversationGate(trigger,config,state,[humanMessage],400000);
  assert.equal(reset.ok,true);assert.equal(reset.roomState.agentReplies,1);
  state={rooms:{[trigger.roomId]:{...reset.roomState,agentReplies:3}}};
  assert.equal(conversationGate(trigger,config,state,[humanMessage],500000).reason,"human-turn-required");
  assert.equal(conversationGate({...trigger,sender:"@rad:example"},config,state,[],500000).roomState.agentReplies,0);
});

test("room context retains newest messages and explicitly fetched reply targets", () => {
  const history=Array.from({length:12},(_,n)=>({event_id:`$${12-n}`,sender:"@rad:example",body:"x".repeat(1200)}));
  const context=conversationContext(history,null,3000);
  assert.equal(context.at(-1).event_id,"$12");
  assert.ok(!context.some(m=>m.event_id==="$1"));
  const withReply=conversationContext(history,{event_id:"$old",sender:"@rad:example",content:{body:"Specific question"}},3000);
  assert.equal(withReply.at(-1).event_id,"$old");
  assert.ok(withReply.some(m=>m.event_id==="$12"));
});

test("Commons output override preserves provider privacy and tool limits", () => {
  const config=buildConfig({...env,HY4_MAX_OUTPUT_TOKENS:"512"});
  assert.equal(openRouterPayload(config,[],[]).max_tokens,512);
  assert.equal(config.maxToolRounds,2);
});

test("runner uses the dedicated worktree Matrix server instead of a generated absolute wrapper", () => {
  const source = fs.readFileSync(path.join(REPO, "integrations", "model-pilots", "runner.mjs"), "utf8");
  assert.match(source, /path\.join\(ROOT, "mcp", "matrix", "index\.mjs"\)/);
  assert.doesNotMatch(source, /path\.join\(ROOT, "secrets", "agents", "hy4\.mjs"\)/);
});


import { commonsTools, commonsHandler, readNovel } from '../integrations/model-pilots/commons.mjs';
test('Kimi and GLM Commons remain opt-in with room-specific senders and approved models', () => {
 const commonsRoomId='!example82052e8614';
 const config=buildConfig({...env,HY4_MODEL:'moonshotai/kimi-k3',HY4_COMMONS_ROOM_ID:commonsRoomId,HY4_COMMONS_SENDERS:'@rad:example,@codex:example'});
 assert.deepEqual(validateConfig(config),[]);
 const trigger={roomId:commonsRoomId,eventId:'$commons',sender:'@codex:example'};
 assert.equal(shouldHandleTrigger(trigger,config).ok,true);
 assert.equal(shouldHandleTrigger({...trigger,roomId:config.pilotRoomId},config).reason,'sender-not-allowed');
 assert.equal(shouldHandleTrigger({...trigger,sender:'@other:example'},config).reason,'sender-not-allowed');
 assert.equal(shouldHandleTrigger(trigger,buildConfig(env)).reason,'room-not-allowed');
 assert.deepEqual(validateConfig({...config,model:'z-ai/glm-5.3'}),[]);
 assert.ok(validateConfig({...config,model:'unapproved-model'}).length);
 assert.ok(validateConfig({...config,commonsRoomId:'!wrong'}).length);
});
test('Commons adapter exposes history reads and rejects workspace writes',async()=>{
 assert.deepEqual(commonsTools().map(t=>t.function.name),['commons_history','commons_search','commons_event','novel_list','novel_read']);
 const handler=commonsHandler({events:[{event_id:'$one',body:'hello',sender:'@rad:example'}]});
 assert.equal(JSON.parse(await handler('commons_search',{query:'hello'})).total,1);
 assert.equal(JSON.parse(await handler('commons_event',{event_id:'$one'})).text,'hello');
 assert.throws(()=>handler('workspace_write',{name:'notes.md',content:'bad'}),/Only Commons/);
});

test('novel reader is limited to named files and never writes', async()=>{
 const os=await import('node:os');
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'novel-read-'));
 try {
 fs.writeFileSync(path.join(root,'chapter-001.md'),'chapter text');
 fs.writeFileSync(path.join(root,'private.txt'),'excluded');
 assert.deepEqual(JSON.parse(readNovel(undefined,root)).files,['chapter-001.md']);
 assert.equal(JSON.parse(readNovel('chapter-001.md',root)).text,'chapter text');
 for(const name of ['../private.txt','C:/private.txt','private.txt',null]) assert.throws(()=>readNovel(name,root),/Invalid novel/);
 assert.equal(fs.readFileSync(path.join(root,'chapter-001.md'),'utf8'),'chapter text');
 } finally {fs.rmSync(root,{recursive:true,force:true});}
});
