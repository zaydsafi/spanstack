// Spanstack ai-chat example UI. Imports the real @spanstack/ai SDK sources from
// the backend's /sdk mount — zero install, no build step.
import { createAIClient } from '/sdk/ai/src/index.js';

const ai = createAIClient({ baseUrl: '' });

const HINTS = {
  chat: 'POST /api/ai/chat — one message, one reply.',
  stream: 'POST /api/ai/chat/stream — reply streamed over Server-Sent Events.',
  rag: 'POST /api/ai/rag/ask — grounded answer over the bundled sample docs, with [n] citations. Try: “What is the slogan of Spanstack?”',
  agent: 'POST /api/ai/agent — tool-using agent (calculator / datetime / text-stats). Try: “what is 2*(3+4)?” or “what time is it?”',
};

let mode = 'chat';
const log = document.querySelector('#log');
const hint = document.querySelector('#mode-hint');
const form = document.querySelector('#chat-form');
const input = document.querySelector('#chat-input');
const send = document.querySelector('#send');
const errorBox = document.querySelector('#chat-error');

function setMode(next) {
  mode = next;
  hint.textContent = HINTS[mode];
  for (const button of document.querySelectorAll('button.mode')) {
    button.classList.toggle('active', button.dataset.mode === mode);
  }
}
for (const button of document.querySelectorAll('button.mode')) {
  button.addEventListener('click', () => setMode(button.dataset.mode));
}
setMode('chat');

function addMessage(role, meta) {
  const box = document.createElement('div');
  box.className = `msg ${role}`;
  const metaLine = document.createElement('span');
  metaLine.className = 'meta';
  metaLine.textContent = meta;
  const body = document.createElement('span');
  box.append(metaLine, body);
  log.append(box);
  box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  return { box, body };
}

async function refreshUsage() {
  const usageBox = document.querySelector('#usage');
  try {
    const usage = await ai.usage();
    usageBox.textContent = JSON.stringify(usage, null, 2);
  } catch (error) {
    usageBox.textContent = `usage unavailable: ${error.message}`;
  }
}
document.querySelector('#usage-refresh').addEventListener('click', refreshUsage);

async function init() {
  try {
    const response = await fetch('/api/health');
    const { data } = await response.json();
    document.querySelector('#provider-badge').textContent =
      `${data.provider} / ${data.model}${data.demo ? ' (demo)' : ''}`;
    document.querySelector('#demo-banner').hidden = !data.demo;
    if (data.config_error) {
      const banner = document.querySelector('#config-banner');
      banner.hidden = false;
      banner.textContent = `AI is not configured: ${data.config_error}`;
    }
  } catch {
    document.querySelector('#provider-badge').textContent = 'provider unknown';
  }
  await refreshUsage();
}
init();

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  errorBox.textContent = '';
  addMessage('user', `you · ${mode}`).body.textContent = text;
  send.disabled = true;
  try {
    if (mode === 'chat') {
      const reply = await ai.chat(text);
      const { body } = addMessage('assistant', `${reply.provider} / ${reply.model}`);
      body.textContent = reply.text;
    } else if (mode === 'stream') {
      const { body } = addMessage('assistant', 'streaming…');
      for await (const chunk of ai.stream(text)) {
        if (chunk.delta) body.textContent += chunk.delta;
        if (chunk.error) throw new Error(chunk.error);
      }
    } else if (mode === 'rag') {
      const answer = await ai.ragAsk(text);
      const { box, body } = addMessage('assistant', 'rag · cited answer');
      body.textContent = answer.text;
      if (answer.sources?.length) {
        const sources = document.createElement('div');
        sources.className = 'sources';
        sources.textContent = answer.sources
          .map((s) => `[${s.citation}] ${s.source} (score ${s.score})`)
          .join('\n');
        box.append(sources);
      }
    } else if (mode === 'agent') {
      const run = await ai.agentRun(text);
      const { box, body } = addMessage(
        'assistant',
        `agent · stopped: ${run.stopped_reason}${run.seeded_tool ? ` · seeded tool: ${run.seeded_tool}` : ''}`,
      );
      body.textContent = run.text;
      const toolSteps = (run.steps ?? []).filter((s) => s.kind === 'tool');
      if (toolSteps.length) {
        const trace = document.createElement('div');
        trace.className = 'sources';
        trace.textContent = toolSteps
          .map((s) => `${s.tool_name}(${JSON.stringify(s.arguments)}) -> ${JSON.stringify(s.result)}`)
          .join('\n');
        box.append(trace);
      }
    }
  } catch (error) {
    errorBox.textContent = error.message;
  } finally {
    send.disabled = false;
    input.focus();
    refreshUsage();
  }
});
