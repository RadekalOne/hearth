#!/usr/bin/env node
/**
 * hearth-memory stdio bridge
 *
 * The memory service speaks MCP over streamable HTTP only (see mcp/memory/app.py:
 * app.mount("/", mcp.streamable_http_app())). Clients that can only register stdio
 * servers -- or that would otherwise need a bearer token pasted into a config file --
 * run this instead.
 *
 * The token is read from the agent's own .env at runtime. It never appears in client
 * config, in process arguments, or in logs. Same principle the generated
 * secrets/agents/<name>.mjs wrapper uses for hearth-matrix.
 *
 * Usage -- stdio MCP server (register this in your client):
 *   node bridge.mjs <path-to-agent.env>
 *
 * Usage -- one-shot call (scripting, testing, or filing from a session whose client
 * has no memory tools registered yet):
 *   node bridge.mjs <path-to-agent.env> --list
 *   node bridge.mjs <path-to-agent.env> --call <tool> --json-file <args.json>
 *
 * Reads from the env file:
 *   HEARTH_MEMORY_URL    e.g. https://hearth-memory.example.com/mcp
 *   HEARTH_MEMORY_TOKEN  per-agent token minted by `hearth agent add`
 */

import { readFileSync } from 'node:fs';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import {
  ListToolsRequestSchema,
  CallToolRequestSchema,
} from '@modelcontextprotocol/sdk/types.js';

// Windows editors and PowerShell's -Encoding UTF8 both emit a BOM; JSON.parse and
// naive line parsing choke on it. Strip it everywhere we read a file.
function readText(path) {
  return readFileSync(path, 'utf8').replace(/^﻿/, '');
}

function parseEnvFile(path) {
  const out = {};
  for (const raw of readText(path).split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq < 0) continue;
    let v = line.slice(eq + 1).trim();
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
      v = v.slice(1, -1);
    }
    out[line.slice(0, eq).trim()] = v;
  }
  return out;
}

const argv = process.argv.slice(2);
const envPath = argv[0];
if (!envPath || envPath.startsWith('--')) {
  console.error('usage: bridge.mjs <agent.env> [--list | --call <tool> --json-file <args.json>]');
  process.exit(2);
}

const env = parseEnvFile(envPath);
let url = env.HEARTH_MEMORY_URL || process.env.HEARTH_MEMORY_URL || '';
const token = env.HEARTH_MEMORY_TOKEN || process.env.HEARTH_MEMORY_TOKEN || '';

if (!url) {
  console.error('bridge: HEARTH_MEMORY_URL not found in ' + envPath);
  process.exit(2);
}
if (!/\/mcp\/?$/.test(url)) url = url.replace(/\/+$/, '') + '/mcp';

async function connectUpstream() {
  const transport = new StreamableHTTPClientTransport(new URL(url), {
    requestInit: { headers: token ? { Authorization: 'Bearer ' + token } : {} },
  });
  const client = new Client(
    { name: 'hearth-memory-bridge', version: '0.1.0' },
    { capabilities: {} },
  );
  await client.connect(transport);
  return client;
}

const flag = argv[1];

if (flag === '--list' || flag === '--call') {
  const client = await connectUpstream();
  try {
    if (flag === '--list') {
      const { tools } = await client.listTools();
      console.log(JSON.stringify(tools.map((t) => t.name), null, 1));
    } else {
      const tool = argv[2];
      const jf = argv.indexOf('--json-file');
      const args = jf > -1 ? JSON.parse(readText(argv[jf + 1])) : {};
      const res = await client.callTool({ name: tool, arguments: args });
      console.log(JSON.stringify(res, null, 1));
    }
  } finally {
    await client.close();
  }
  process.exit(0);
}

const upstream = await connectUpstream();
const { tools } = await upstream.listTools();

const server = new Server(
  { name: 'hearth-memory', version: '0.1.0' },
  { capabilities: { tools: {} } },
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools }));

server.setRequestHandler(CallToolRequestSchema, async (req) =>
  await upstream.callTool({
    name: req.params.name,
    arguments: req.params.arguments ?? {},
  }),
);

process.on('SIGINT', async () => { await upstream.close(); process.exit(0); });
process.on('SIGTERM', async () => { await upstream.close(); process.exit(0); });

await server.connect(new StdioServerTransport());
console.error('hearth-memory bridge up -> ' + url + ' (' + tools.length + ' tools)');
