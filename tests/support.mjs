// Shared by the scenario tests: a stand-in for the task container (this machine)
// and for Pi. No model, no network.
import {execFileSync, execSync} from 'node:child_process';
import {mkdirSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import path from 'node:path';
import {installScripts} from '../extension/bridge.ts';
import {Task} from '../extension/task.ts';

export const NOTES = '/tmp/ple_notes';
export const ROOT = path.join(import.meta.dirname, '..');

/** Answers like taskbridge's relay, on this machine. */
export async function relay(route, body) {
  if (route === 'exec') {
    const options = {encoding: 'utf8', maxBuffer: 1e8, stdio: ['ignore', 'pipe', 'pipe'], timeout: (body.timeout_sec ?? 120) * 1000};
    try {
      return {output: execFileSync('/bin/bash', ['-c', body.command], options), exit_code: 0};
    } catch (e) {
      return {output: (e.stdout ?? '') + (e.stderr ?? ''), exit_code: e.status ?? 1};
    }
  }
  if (route === 'read_file') return {content_b64: readFileSync(body.path).toString('base64')};
  if (route === 'write_file') {
    mkdirSync(path.dirname(body.path), {recursive: true});
    writeFileSync(body.path, Buffer.from(body.content_b64, 'base64'));
    return {};
  }
  throw new Error(`route ${route}`);
}

/** Starts from an empty notes folder with the current scripts in place. */
export async function cleanContainer() {
  rmSync(NOTES, {recursive: true, force: true});
  rmSync('/tmp/ple_harness', {recursive: true, force: true});
  mkdirSync(`${NOTES}/text`, {recursive: true});
  await installScripts(relay);
}

/** A task as the extension makes it. `known` sets what the inventory would have found. */
export function makeTask(workdir, env = {}, known = {}) {
  return Object.assign(new Task(known.relay ?? relay, workdir, {PLE_IMPROVE: 'on', PLE_OPENED: 'on', ...env}), known);
}

/** Collects the handlers that a part registers, and fires events at them. */
export function makeAgent(...parts) {
  const handlers = {};
  const pi = {on: (event, handler) => (handlers[event] ??= []).push(handler), registerTool: () => {}};
  for (const register of parts) register(pi);
  const fire = async (event, data = {}) => {
    let last;
    for (const handler of handlers[event] ?? []) last = (await handler(data)) ?? last;
    return last;
  };
  return {
    handlers,
    fire,
    /** Starts the run and returns what was added to the system prompt. */
    start: async (prompt) => {
      const event = {prompt, systemPromptOptions: {}};
      await fire('before_agent_start', event);
      return event.systemPromptOptions.appendSystemPrompt ?? '';
    },
    tool: async (toolName, input, text = '') => textOf(await fire('tool_result', {toolName, input, content: text ? [{type: 'text', text}] : []})),
    reply: async (message = {}) => (await fire('turn_end', {message: {role: 'assistant', content: [{type: 'toolCall'}], ...message}}))?.entries?.[0]?.content ?? '',
    /** The message that sends the model back, or "". */
    stop: async () => (await fire('agent_before_settle', {outcome: 'completed'}))?.entries?.[0]?.content ?? '',
  };
}

export const textOf = (result) => (result?.content ?? []).map((c) => c.text ?? '').join(' ');

export function writeChecklist(items) {
  mkdirSync(NOTES, {recursive: true});
  writeFileSync(`${NOTES}/checklist.json`, typeof items === 'string' ? items : JSON.stringify({items}));
}

/** Runs Python on this machine, for files that need a library. */
export const python = (code, ...args) => execFileSync('python3', ['-c', code, ...args], {encoding: 'utf8'});
export const shell = (command) => execSync(command, {shell: '/bin/bash', encoding: 'utf8'});

let passed = 0;
let failed = 0;
export function ok(name, condition, info = '') {
  if (condition) passed += 1;
  else failed += 1;
  const detail = typeof info === 'string' ? info : JSON.stringify(info);
  console.log(condition ? `PASS ${name}` : `FAIL ${name}\n     -> ${(detail ?? '').slice(0, 900)}`);
}

export function finish() {
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}
