import * as THREE from 'three';
import { portrait } from '/creation.js';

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

const SHOWN_FOR = 10000;  // milliseconds

/** The bubble beside the robot's head: moving dots while it takes stock, plans, reads or thinks what to make, then its thought or plan for a while. */
export class Bubble {
  constructor(robot, view) {
    Object.assign(this, { robot, view, latest: undefined, until: 0, busy: false });
    this.element = make('div', 'bubble');
    this.element.hidden = true;
    this.label = make('span', 'thought');
    this.dots = make('span', 'dots');
    this.dots.append(make('i'), make('i'), make('i'));
    this.element.append(this.label, this.dots);
    view.append(this.element);
    this.head = new THREE.Vector3();
  }

  show({ state, reading, looking, painting, writing, creating, bubble }) {
    this.busy = state === 'reflecting' || state === 'planning' || reading || looking || [painting, writing, creating].includes('composing');
    const id = bubble?.id ?? null;
    if (id === this.latest) return;
    // Something that was already there when the page opened is not news.
    if (id !== null && this.latest !== undefined) {
      this.label.textContent = bubble.text;
      this.until = performance.now() + SHOWN_FOR;
    } else this.until = 0;
    this.latest = id;
  }

  update(camera) {
    const readable = performance.now() < this.until;
    const dots = this.busy && !readable;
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

const shown = new Map();    // id: {entry, element}, oldest first

function time(entry) {
  return new Date(entry.time * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function call(action) {
  const options = Object.entries(action.args ?? {}).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ');
  return `${action.tool}(${options})`;
}

/** The actions of a plan. */
function listSteps(steps) {
  const box = make('ol', 'steps');
  box.append(...steps.map(step => make('li', '', step)));
  return box;
}

function tick(box, done) {
  [...box?.children ?? []].forEach((step, i) => step.classList.toggle('done', i < done));
}

/** Tick off what has been done in every plan, from the turns that follow it. */
function tickAll() {
  let box = null, done = 0;
  for (const { entry, element } of shown.values()) {
    if (entry.kind === 'plan') {
      tick(box, done);
      box = element.querySelector('.steps');
      done = 0;
    } else if (entry.kind === 'turn' && !entry.by_hand) {
      // The server keeps count. Older logs don't have it: there, every action counted.
      for (const action of entry.actions) done = action.done ?? done + (action.ok && action.tool !== 'finish_plan' ? 1 : 0);
    }
  }
  tick(box, done);
}

/** Text that opens to show more, or plain text when there is nothing more to show. */
function opening(className, text, more, hint) {
  const parts = more.filter(([, body]) => body);
  if (!parts.length) return make('p', className, text);
  const box = make('details'), title = make('summary', className, text), inside = make('div', 'reasoning');
  title.title = hint;
  for (const [name, body] of parts) inside.append(make('h3', '', name), body instanceof Node ? body : make('p', '', body));
  box.append(title, inside);
  box.addEventListener('toggle', () => { if (box.open) inside.querySelectorAll('figure').forEach(figure => figure.fill?.()); });
  return box;
}

/** One of the robot's paintings. As an image, SVG can't run or load anything. */
function painted({ picture, title, about }) {
  const box = make('figure'), image = make('img');
  image.src = `data:image/svg+xml,${encodeURIComponent(picture)}`;
  image.alt = about || title || '';
  box.append(image);
  if (about) box.append(make('figcaption', '', about));
  return box;
}

/** What the robot saw when it looked at something. */
function seen(name, of) {
  const box = make('figure', 'seen'), image = make('img');
  image.src = `/views/${name}`;
  image.alt = of;
  image.addEventListener('error', () => box.remove());      // only the latest pictures are kept
  box.append(image);
  return box;
}

/** One of the robot's own designs. The picture is only made once someone wants to see it. */
function created(creation) {
  const box = make('figure', 'created'), image = make('img');
  image.alt = creation.about || creation.title || '';
  box.append(image);
  if (creation.about) box.append(make('figcaption', '', creation.about));
  box.fill = async () => {
    if (image.src) return;
    try {
      image.src = await (creation.portrait ??= portrait(creation.form ?? { code: creation.code }));
    } catch {
      image.remove();       // the 3D library can't be reached
    }
  };
  return box;
}

function draw(entry) {
  if (entry.kind === 'note') return make('p', 'note', entry.text);
  if (entry.kind === 'thought') {
    const box = make('article', 'stock');
    box.append(make('span', 'when', `Taking stock, ${time(entry)}`),
      opening('thought', entry.text, [['Reasoning', entry.reasoning]], 'Show how it got there'));
    return box;
  }
  if (entry.kind === 'plan') {
    const box = make('article', 'plan');
    box.append(make('span', 'when', `Plan, ${time(entry)}`),
      opening('thought', entry.plan, [['Taking stock', entry.assessment], ['Reasoning', entry.reasoning]], 'Show how it got there'));     // older plans have an assessment
    if (entry.steps?.length) box.append(listSteps(entry.steps));
    return box;
  }
  const box = make('article', 'turn');
  const actions = entry.actions.length ? entry.actions : [{ result: entry.said || entry.thought || 'Did nothing', ok: true }];
  actions.forEach((action, i) => {
    const { poem, thought, painting, sign, creation, view } = action;
    if (thought && !poem && !view) box.append(make('p', 'thought', thought));       // from before the robot made plans
    const finished = action.tool === 'finish_plan' && action.ok;
    const kind = finished ? 'finished' : action.ok === false ? 'failed' : action.ok ? 'done' : 'busy';
    const text = finished ? `Plan ended. ${action.result}` : action.result ?? action.tool.replaceAll('_', ' ');
    const more = i ? [] : [['Reasoning', entry.reasoning]];
    if (painting) more.unshift([painting.title ?? 'Painting', painted(painting)], ['Reasoning while painting', action.reasoning]);
    if (sign) more.unshift(['Reasoning while writing', action.reasoning]);
    if (creation) {
      more.unshift([creation.title ?? 'Creation', created(creation)], ['Parts', creation.parts?.join(', ')],      // older ones are made of parts
        ['What it put right when it stepped back', action.problems?.join('\n')], ['Reasoning while designing', action.reasoning], ['Code', creation.code && make('pre', '', creation.code)]);
    }
    if (poem) more.unshift([`${poem.title}, by ${poem.author}`, poem.text]);
    box.append(opening(`action ${kind}`, text, more, action.tool ? call(action) : ''));
    if (view) box.append(seen(view, action.result));
    if (thought && (poem || view)) box.append(opening('thought on-text', thought, [['Reasoning', action.reasoning]], 'Show how it got there'));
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
    const element = draw(entry), old = shown.get(entry.id)?.element;
    if (old) {
      const fresh = element.querySelectorAll('details');
      old.querySelectorAll('details').forEach((details, i) => { if (details.open && fresh[i]) fresh[i].open = true; });
      old.replaceWith(element);
    } else list.append(element);
    shown.set(entry.id, { entry, element });
  }
  tickAll();
  while (list.children.length > 600) list.firstChild.remove();
  $('quiet').hidden = shown.size > 0;
  if (following || whole) toEnd();
}

// ---- start and pause ----

const STATES = { paused: 'Paused', reflecting: 'Taking stock', planning: 'Planning', thinking: 'Thinking', acting: 'Acting', loading: 'Getting ready', trouble: 'Trouble' };
let running = false;

/** How much of the context the last message to the model filled, with a mark where older memories are cut down. */
function showContext(context) {
  $('memory').hidden = !context;
  if (!context) return;
  const { used, size, fades } = context, part = Math.min(100, Math.round(used / size * 100)), bar = $('memory-bar');
  $('memory-used').textContent = `Context ${part}%`;
  bar.setAttribute('aria-valuenow', part);
  bar.querySelector('i').style.width = `${part}%`;
  bar.querySelector('b').style.left = `${fades / size * 100}%`;
  $('memory').title = `${used.toLocaleString()} of ${size.toLocaleString()} tokens. From the mark on, older memories are shortened.`;
}

export function showMind(mind) {
  running = mind.running;
  const doing = mind.reading ? 'Reading' : mind.looking ? 'Looking' : mind.painting ? 'Painting' : mind.writing ? 'Writing' : mind.creating ? 'Creating' : '';
  const winding = !running && !doing && mind.state !== 'paused' && mind.state !== 'loading';
  $('run').textContent = running ? 'Pause' : 'Start';
  $('run').classList.toggle('quiet-button', running);
  $('state').textContent = winding ? 'Finishing, then pausing' : mind.detail || doing || STATES[mind.state];
  $('state').dataset.state = mind.state;
  $('model-name').textContent = mind.model || 'No model chosen';
  showContext(mind.context);
  $('cycles').textContent = `Cycles ${mind.cycles.toLocaleString()}`;
  $('plan').hidden = !mind.plan;
  $('plan-text').textContent = mind.plan?.text ?? '';
  $('plan').querySelector('.steps')?.remove();
  if (mind.plan?.steps?.length) {
    const box = listSteps(mind.plan.steps);
    tick(box, mind.plan.done);
    $('plan').append(box);
  }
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

/** The text can only be changed while the box above it is ticked. */
function character() {
  const text = field('personality'), on = field('personality-on').checked;
  text.disabled = !on;
  $('personality-length').textContent = on ? `${text.value.length.toLocaleString()} / ${text.maxLength.toLocaleString()}` : '';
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
  const options = models.map(m => new Option([m.name, m.quant, size(m.size), m.loaded && 'loaded', m.sees && 'can see', m.tools === false && 'no tool use']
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
  $('sees-row').hidden = kind !== 'openai';
  field('sees').checked = Boolean(server.sees);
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
  field('personality').maxLength = saved.max_personality ?? 2000;
  field('personality').value = saved.personality?.text ?? '';
  field('personality-on').checked = Boolean(saved.personality?.enabled);
  character();
  calm();
  openSessions();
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
field('personality').addEventListener('input', character);
field('personality-on').addEventListener('change', () => {
  character();
  if (field('personality-on').checked) field('personality').focus();
});
$('close-settings').addEventListener('click', () => dialog.close());

form.addEventListener('submit', async event => {
  event.preventDefault();
  const kind = field('kind').value;
  const server = { address: field('address').value, model: field('model').value, context: field('context').valueAsNumber, gpu: field('gpu').value / 100 };
  if (field('key').value) server.key = field('key').value;
  if (kind === 'openai') server.sees = field('sees').checked;
  if (!server.model) return say('Choose a model first.', true);
  const personality = { enabled: field('personality-on').checked, text: field('personality').value };
  try {
    const reply = await ask('/api/settings', { kind, temperature: Number(field('temperature').value), personality, servers: { [kind]: server } });
    if (reply.ok) dialog.close();
    else say(reply.message, true);
  } catch {
    say('No reply from Holotank. Is its window still open?', true);
  }
});

// ---- saved sessions ----

const nameBox = $('session-name'), saveButton = $('save-session');
let kept = [], asking = null;       // the button that was clicked once and now asks to be clicked again: {name, what}

function tell(text, bad = false) {
  $('sessions-message').textContent = text;
  $('sessions-message').classList.toggle('bad', bad);
}

function count(number, thing) {
  return number === null ? null : `${number} ${thing}${number === 1 ? '' : 's'}`;
}

function listSessions() {
  $('session-list').replaceChildren(...kept.map(({ name, saved, objects, plans }) => {
    const row = make('li'), about = make('div', '', name), sure = asking?.name === name ? asking.what : null;
    const when = new Date(saved * 1000).toLocaleString([], { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
    about.append(make('small', '', sure === 'load' ? 'The room and log you have now are replaced.' : sure === 'delete' ? 'This can\'t be undone.'
      : [when, count(objects, 'object'), count(plans, 'plan')].filter(Boolean).join(', ')));
    const button = (what, text, again) => {
      const element = make('button', sure === what ? '' : 'quiet-button', sure === what ? again : text);
      element.type = 'button';
      element.setAttribute('aria-label', `${element.textContent}: ${name}`);
      element.addEventListener('click', () => {
        if (sure === what) return changeSession(what, name);
        asking = { name, what };
        listSessions();
        $('session-list').querySelector('button:not(.quiet-button)')?.focus();
      });
      return element;
    };
    row.append(about);
    if (sure !== 'delete') row.append(button('load', 'Load', 'Yes, load it'));
    if (sure !== 'load') row.append(button('delete', 'Delete', 'Yes, delete it'));
    if (sure) {
      const back = make('button', 'quiet-button', 'No');
      back.type = 'button';
      back.addEventListener('click', () => { asking = null; listSessions(); });
      row.append(back);
    }
    return row;
  }));
  saveButton.textContent = asking?.what === 'save' ? 'Replace it' : 'Save';
}

async function changeSession(what, name, replace = false) {
  asking = null;
  saveButton.disabled = true;
  tell({ save: 'Saving', load: 'Loading', delete: 'Deleting' }[what]);
  let reply;
  try {
    reply = await ask('/api/sessions', { do: what, name, replace });
  } catch {
    reply = { ok: false, message: 'No reply from Holotank. Is its window still open?' };
  }
  saveButton.disabled = false;
  kept = reply.sessions ?? kept;
  if (reply.taken) {
    asking = { name: null, what: 'save' };
    tell(`${reply.message} Replace it?`, true);
  } else if (!reply.ok) tell(reply.message, true);
  else tell({ save: `Saved "${name}".`, load: `Loaded "${name}".`, delete: `Deleted "${name}".` }[what]);
  listSessions();
}

function openSessions() {
  const now = new Date(), two = number => String(number).padStart(2, '0');
  nameBox.value = `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())} ${two(now.getHours())}.${two(now.getMinutes())}`;
  asking = null;
  kept = [];
  tell('');
  listSessions();
  ask('/api/sessions').then(reply => { kept = reply.sessions; listSessions(); }).catch(() => {});
}

const saveSession = () => changeSession('save', nameBox.value.trim(), asking?.what === 'save');
saveButton.addEventListener('click', saveSession);
nameBox.addEventListener('input', () => {
  if (asking?.what !== 'save') return;
  asking = null;        // another name, so nothing to replace
  tell('');
  listSessions();
});
nameBox.addEventListener('keydown', event => {
  if (event.key !== 'Enter') return;
  event.preventDefault();       // it would apply the settings
  if (!saveButton.disabled) saveSession();
});

// Resetting takes a second click, because it can't be undone.
let sure = false;
function calm() {
  sure = false;
  $('reset').textContent = 'Reset environment';
  $('reset-hint').textContent = 'Clears the room, the log and everything the robot remembers. The settings and saved sessions stay.';
}
$('reset').addEventListener('click', () => {
  if (!sure) {
    sure = true;
    $('reset').textContent = 'Yes, reset everything';
    $('reset-hint').textContent = 'This can\'t be undone.';
    return;
  }
  ask('/api/command', { text: 'reset()' }).catch(() => {});
  dialog.close();
});
