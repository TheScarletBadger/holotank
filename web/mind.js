import * as THREE from 'three';

const $ = id => document.getElementById(id);

async function ask(path, body) {
  const reply = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  return reply.json();
}

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

// ---- thought bubble ----

const PLAN_SHOWN = 10000;  // milliseconds

/** The bubble beside the robot's head: moving dots while it takes stock, then its plan for a while. */
export class Bubble {
  constructor(robot, view) {
    Object.assign(this, { robot, view, plan: undefined, until: 0, planning: false });
    this.element = make('div', 'bubble');
    this.element.hidden = true;
    this.label = make('span', 'thought');
    this.dots = make('span', 'dots');
    this.dots.append(make('i'), make('i'), make('i'));
    this.element.append(this.label, this.dots);
    view.append(this.element);
    this.head = new THREE.Vector3();
  }

  show({ state, plan }) {
    this.planning = state === 'planning';
    const id = plan?.id ?? null;
    if (id === this.plan) return;
    // A plan that was already there when the page opened is not news.
    if (id !== null && this.plan !== undefined) {
      this.label.textContent = plan.text;
      this.until = performance.now() + PLAN_SHOWN;
    } else this.until = 0;
    this.plan = id;
  }

  update(camera) {
    const readable = performance.now() < this.until;
    const dots = this.planning && !readable;
    this.element.hidden = !(readable || dots);
    if (this.element.hidden) return;
    this.label.hidden = !readable;
    this.dots.hidden = !dots;
    this.robot.head.getWorldPosition(this.head);
    this.head.y += 0.42;
    const distance = camera.position.distanceTo(this.head);
    this.head.project(camera);
    if (this.head.z > 1) { this.element.hidden = true; return; }
    const { clientWidth: w, clientHeight: h } = this.view, { offsetWidth: bw, offsetHeight: bh } = this.element;
    // Clear of the head at any zoom: it reaches about 0.35 m to each side.
    const aside = 0.35 * h / (2 * Math.tan(camera.fov * Math.PI / 360) * distance) + 8, x = (this.head.x + 1) / 2 * w, y = (1 - this.head.y) / 2 * h;
    const left = x + aside + bw > w - 8 && x > w / 2;
    this.element.classList.toggle('left', left);
    const bx = Math.max(8, Math.min(w - bw - 8, left ? x - aside - bw : x + aside));
    const by = Math.max(8, Math.min(h - bh - 8, y - bh));
    this.element.style.transform = `translate(${bx.toFixed(1)}px, ${by.toFixed(1)}px)`;
  }
}

// ---- log ----

const shown = new Map();

function time(entry) {
  return new Date(entry.time * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function call(action) {
  const options = Object.entries(action.args ?? {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ');
  return `${action.tool}(${options})`;
}

/** Text that opens to show more, or plain text when there is nothing more to show. */
function opening(className, text, more, hint) {
  const parts = more.filter(([, body]) => body);
  if (!parts.length) return make('p', className, text);
  const box = make('details'), title = make('summary', className, text), inside = make('div', 'reasoning');
  title.title = hint;
  for (const [name, body] of parts) inside.append(make('h3', '', name), make('p', '', body));
  box.append(title, inside);
  return box;
}

function draw(entry) {
  if (entry.kind === 'reset') return make('p', 'marker', `Room reset, ${time(entry)}`);
  if (entry.kind === 'note') return make('p', 'note', entry.text);
  if (entry.kind === 'plan') {
    const box = make('article', 'plan');
    box.append(make('span', 'when', time(entry)),
      opening('thought', entry.plan, [['Taking stock', entry.assessment], ['Reasoning', entry.reasoning]], 'Show how it got there'));
    return box;
  }
  const box = make('article', 'turn');
  const actions = entry.actions.length ? entry.actions : [{ result: entry.said || entry.thought || 'Did nothing', ok: true }];
  actions.forEach((action, i) => {
    if (action.thought) box.append(make('p', 'thought', action.thought));       // from before the robot made plans
    const finished = action.tool === 'finish_plan' && action.ok;
    const kind = finished ? 'finished' : action.ok === false ? 'failed' : action.ok ? 'done' : 'busy';
    const text = finished ? `Plan finished. ${action.result}` : action.result ?? action.tool.replaceAll('_', ' ');
    const line = opening(`action ${kind}`, text, i ? [] : [['Reasoning', entry.reasoning]], action.tool ? call(action) : '');
    box.append(line);
  });
  return box;
}

// The log follows new entries until someone scrolls up or opens something to read.
const list = $('journal');
let following = true, place = 0;
const atEnd = () => list.scrollHeight - list.scrollTop - list.clientHeight < 60;
function toEnd() {
  list.scrollTop = list.scrollHeight;
  place = list.scrollTop;
  following = true;
}
list.addEventListener('scroll', () => {
  if (atEnd()) following = true;
  else if (list.scrollTop < place - 1) following = false;
  place = list.scrollTop;
});
list.addEventListener('toggle', () => { following = atEnd(); }, true);
// The pinned plan above the log comes, goes and changes height. That is not scrolling up.
new ResizeObserver(() => { if (following) toEnd(); }).observe(list);

export function showLog({ entries, whole }) {
  if (whole) {
    shown.clear();
    list.replaceChildren();
  }
  for (const entry of entries) {
    const element = draw(entry), old = shown.get(entry.id);
    if (old) {
      if (old.querySelector('details')?.open) element.querySelector('details').open = true;
      old.replaceWith(element);
    } else list.append(element);
    shown.set(entry.id, element);
  }
  while (list.children.length > 600) list.firstChild.remove();
  $('quiet').hidden = shown.size > 0;
  if (following || whole) toEnd();
}

// ---- start and pause ----

const STATES = { paused: 'Paused', planning: 'Taking stock', thinking: 'Thinking', acting: 'Acting', loading: 'Getting ready', trouble: 'Trouble' };
let running = false;

export function showMind(mind) {
  running = mind.running;
  const winding = !running && mind.state !== 'paused' && mind.state !== 'loading';
  $('run').textContent = running ? 'Pause' : 'Start';
  $('run').classList.toggle('quiet-button', running);
  $('state').textContent = winding ? 'Finishing, then pausing' : mind.detail || STATES[mind.state];
  $('state').dataset.state = mind.state;
  $('model-name').textContent = mind.model || 'No model chosen';
  $('plan').hidden = !mind.plan;
  $('plan-text').textContent = mind.plan?.text ?? '';
}

$('run').addEventListener('click', () => ask('/api/mind', { run: !running }).catch(() => {}));

// ---- settings ----

const dialog = $('settings'), form = $('settings-form');
let saved = null, models = [], asked = 0;

const field = name => form.elements[name];
const size = bytes => (bytes ? `${(bytes / 1e9).toFixed(1)} GB` : '');

function say(text, bad = false) {
  $('settings-message').textContent = text;
  $('settings-message').classList.toggle('bad', bad);
}

function numbers() {
  $('temperature-value').textContent = Number(field('temperature').value).toFixed(2);
  $('gpu-value').textContent = `${field('gpu').value}%`;
}

function chosen() {
  const model = models.find(m => m.id === field('model').value);
  $('context-limit').textContent = model?.max_context ? `This model allows up to ${model.max_context.toLocaleString()}.` : '';
  field('context').max = model?.max_context ?? 2000000;
  if (model?.tools === false) say('This model is not made for using tools, so the robot may not manage to act.', true);
  else if (!$('settings-message').classList.contains('bad') || model) say('');
}

async function findModels() {
  const turn = ++asked, kind = field('kind').value, wanted = field('model').value || saved.servers[kind].model;
  const select = field('model');
  if (!field('address').value.trim()) {
    models = [];
    select.replaceChildren(new Option('Enter an address first', ''));
    return;
  }
  select.replaceChildren(new Option('Looking for models', wanted));
  say('');
  let reply;
  try {
    reply = await ask('/api/models', { kind, address: field('address').value, key: field('key').value });
  } catch {
    reply = { ok: false, message: 'No reply from Holotank. Is its window still open?' };
  }
  if (turn !== asked) return;       // the choice changed while this was on its way
  models = reply.ok ? reply.models : [];
  if (!reply.ok) say(reply.message, true);
  else if (!models.length) say('That server has no chat models yet.', true);
  const options = models.map(m => new Option([m.name, m.quant, size(m.size), m.loaded && 'loaded', m.tools === false && 'no tool use']
    .filter(Boolean).join(', '), m.id));
  if (wanted && !models.some(m => m.id === wanted)) options.unshift(new Option(`${wanted}${reply.ok ? ' (not on this server)' : ''}`, wanted));
  if (!wanted) options.unshift(new Option('Choose a model', ''));
  select.replaceChildren(...options);
  select.value = wanted;
  if (reply.ok) chosen();
}

function fill(kind) {
  const server = saved.servers[kind];
  field('kind').value = kind;
  field('address').value = server.address.replace(/^http:\/\//, '');
  field('key').value = '';
  field('key').placeholder = server.has_key ? 'Saved. Leave empty to keep it' : 'Only if the server needs one';
  field('context').value = server.context;
  field('gpu').value = Math.round(server.gpu * 100);
  $('key-row').hidden = kind !== 'openai';
  $('gpu-row').hidden = kind === 'openai';
  $('context-hint').textContent = kind === 'openai'
    ? 'Enter what the server uses. It can\'t be set from here, but it decides how much the robot remembers.'
    : 'More lets the robot remember further back, but uses more memory. Changing it reloads the model.';
  $('gpu-hint').textContent = kind === 'ollama' ? 'At 100% Ollama fits as much as it can by itself.' : 'Lower it if the model doesn\'t fit on the graphics card.';
  field('model').replaceChildren(new Option(server.model || 'Choose a model', server.model));
  numbers();
  findModels();
}

$('open-settings').addEventListener('click', async () => {
  try {
    saved = await ask('/api/settings');
  } catch {
    return;
  }
  field('kind').replaceChildren(...Object.entries(saved.kinds).map(([id, name]) => new Option(name, id)));
  field('temperature').value = saved.temperature;
  field('context').min = saved.min_context;
  calm();
  dialog.showModal();
  fill(saved.kind);
});

field('kind').addEventListener('change', () => fill(field('kind').value));
field('address').addEventListener('change', findModels);
field('key').addEventListener('change', findModels);
$('refresh').addEventListener('click', findModels);
field('model').addEventListener('change', chosen);
field('temperature').addEventListener('input', numbers);
field('gpu').addEventListener('input', numbers);
$('close-settings').addEventListener('click', () => dialog.close());

form.addEventListener('submit', async event => {
  event.preventDefault();
  const kind = field('kind').value;
  const server = { address: field('address').value, model: field('model').value, context: field('context').valueAsNumber, gpu: field('gpu').value / 100 };
  if (field('key').value) server.key = field('key').value;
  if (!server.model) return say('Choose a model first.', true);
  try {
    const reply = await ask('/api/settings', { kind, temperature: Number(field('temperature').value), servers: { [kind]: server } });
    if (reply.ok) dialog.close();
    else say(reply.message, true);
  } catch {
    say('No reply from Holotank. Is its window still open?', true);
  }
});

// Emptying the room takes a second click, because it can't be undone.
let sure = false;
function calm() {
  sure = false;
  $('reset').textContent = 'Reset room';
  $('reset-hint').textContent = 'Removes every object and all paint, and the robot forgets what it did.';
}
$('reset').addEventListener('click', () => {
  if (!sure) {
    sure = true;
    $('reset').textContent = 'Yes, empty the room';
    $('reset-hint').textContent = 'This can\'t be undone.';
    return;
  }
  ask('/api/command', { text: 'reset()' }).catch(() => {});
  dialog.close();
});
