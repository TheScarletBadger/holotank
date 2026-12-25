// What the robot creates in code. The robot writes the code, so it only ever runs in a sealed place: a hidden frame that has no access
// to this page or its address and may load nothing but the 3D library, and in there in a worker, which is stopped if it takes
// too long. What comes out (see carver.js) is only numbers and text, which are checked and drawn here.
import * as THREE from 'three';

const LOADING = 15, RUNNING = 6;        // seconds to get the 3D library, and for the code itself
const AT_ONCE = 3;                      // objects being made at the same time
const KEPT = 60;                        // finished ones that are remembered
const { three } = JSON.parse(document.querySelector('script[type=importmap]').textContent).imports;

const FRAME = `<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob: ${new URL('.', three)}; worker-src blob:">
<script>
onmessage = ({ data: { number, code, carver } }) => {
  const address = URL.createObjectURL(new Blob([carver], { type: 'text/javascript' })), worker = new Worker(address);
  let timer;
  const wait = (seconds, answer) => { clearTimeout(timer); timer = setTimeout(end, seconds * 1000, answer); };
  const end = (answer, buffers = []) => {
    clearTimeout(timer);
    worker.terminate();
    URL.revokeObjectURL(address);
    parent.postMessage({ number, ...answer }, '*', buffers);
  };
  // The line of a mistake in the writing itself is only told to whoever starts a file, so the code is put in one that does nothing with it.
  const locate = error => {
    const file = URL.createObjectURL(new Blob(['(function (THREE) {\\n' + code + '\\n})'])), reader = new Worker(file);
    const done = line => { reader.terminate(); URL.revokeObjectURL(file); end({ error: error + line }); };
    reader.onerror = e => { e.preventDefault(); const written = code.split('\\n')[e.lineno - 2]?.trim(); done(written ? ' (line ' + (e.lineno - 1) + ': ' + written.slice(0, 120) + ')' : '. The code ends too early: look for a bracket that is never closed.'); };
    setTimeout(done, 1500, '');
  };
  worker.onerror = e => { e.preventDefault(); end({ broken: String(e.message) }); };
  worker.onmessage = ({ data }) => {
    if (data === 'none') end({ broken: 'The 3D library could not be loaded' });
    else if (data === 'ready') {
      wait(${RUNNING}, { error: 'The code was stopped, because it was still running after ${RUNNING} seconds. Look for a loop that never ends, or use fewer repeats.' });
      worker.postMessage(code);
    } else if (data.unreadable) {
      clearTimeout(timer);
      worker.terminate();
      locate(data.error);
    } else end(data, data.form ? data.form.groups.flatMap(g => [g.position, g.normal, g.color, g.index].map(l => l.buffer)) : []);
  };
  wait(${LOADING}, { broken: 'The 3D library took too long to load' });
};
parent.postMessage('open', '*');
</script>`;

let sealed = null, carver = null, asked = 0, running = 0;
const answers = new Map(), queue = [], made = new Map();

function open() {
  return sealed ??= new Promise(ready => {
    const frame = document.createElement('iframe');
    frame.sandbox = 'allow-scripts';
    frame.hidden = true;
    frame.title = 'Where creations are made';
    frame.srcdoc = FRAME;
    addEventListener('message', ({ source, data }) => {
      if (source !== frame.contentWindow) return;
      if (data === 'open') return ready(frame.contentWindow);
      answers.get(data?.number)?.(data);
    });
    document.body.append(frame);
  });
}

/** What came out of the sealed place, or an error if it isn't what a form should be. */
function checked(form) {
  const right = (list, type, count) => list instanceof type && list.length === count && (type !== Float32Array || list.every(Number.isFinite));
  const fine = form.size?.length === 3 && form.size.every(v => Number.isFinite(v) && v >= 0) && form.size[1] > 0 && form.groups.length && form.groups.every(g => {
    const n = g.position.length;
    return n % 3 === 0 && right(g.position, Float32Array, n) && right(g.normal, Float32Array, n) && right(g.color, Float32Array, n)
      && g.index instanceof Uint32Array && g.index.every(i => i < n / 3) && [g.roughness, g.metalness, g.opacity, ...g.glow].every(Number.isFinite) && g.glow.length === 3;
  }) && form.pieces.every(p => form.groups[p.group] && p.start >= 0 && p.count > 0 && (p.start + p.count) * 3 <= form.groups[p.group].position.length);
  if (!fine) throw new Error('What the code made could not be read.');
  return form;
}

async function run(code) {
  if (running >= AT_ONCE) await new Promise(turn => queue.push(turn));
  running++;
  const number = ++asked;
  try {
    // Fetched this way, because browsers don't start module workers in a sealed frame.
    carver ??= fetch('/carver.js').then(reply => reply.text()).then(text => `let THREE; import('${three}').then(t => { THREE = t; postMessage('ready'); }, () => postMessage('none'));\n${text}`);
    const place = await open(), source = await carver;
    const answer = await new Promise(done => {
      answers.set(number, done);
      place.postMessage({ number, code, carver: source }, '*');
    });
    if (answer.form) return checked(answer.form);
    throw Object.assign(new Error(String(answer.error ?? answer.broken).slice(0, 600)), { broken: !answer.error });
  } finally {
    answers.delete(number);
    running--;
    queue.shift()?.();
  }
}

/** Only what is in a code block, without imports and exports, which have no use here. The lines keep their numbers. */
function plain(code) {
  const block = /```\w*\n([\s\S]*?)```/.exec(code);
  return (block ? block[1] : code).replace(/^[ \t]*(?:import\b[^;\n]*|(?:const|let|var)\s+THREE\s*=[^;\n]*);?[ \t]*$/gm, '').replace(/^([ \t]*)export\s+(?:default\s+)?/gm, '$1');
}

/** The finished form of an object made in code. Its error says what is wrong with the code, or is `broken` if it isn't about the code. */
export function model(code) {
  if (!made.has(code)) {
    const form = run(plain(code));
    made.set(code, form);
    form.catch(error => { if (error.broken) made.delete(code); });
    if (made.size > KEPT) made.delete(made.keys().next().value);
  }
  return made.get(code);
}

/** The surfaces of a form as meshes, with materials from `mat(color, roughness, more)`. */
export function meshes(form, mat) {
  return form.groups.map(g => {
    const geometry = new THREE.BufferGeometry(), glow = Math.max(1, ...g.glow);
    geometry.setAttribute('position', new THREE.BufferAttribute(g.position.slice(), 3));
    geometry.setAttribute('normal', new THREE.BufferAttribute(g.normal, 3));
    geometry.setAttribute('color', new THREE.BufferAttribute(g.color, 3));
    geometry.setIndex(new THREE.BufferAttribute(g.index, 1));
    const mesh = new THREE.Mesh(geometry, mat('#ffffff', g.roughness, {
      vertexColors: true, metalness: g.metalness, flatShading: Boolean(g.flat), side: g.inside ? THREE.BackSide : THREE.DoubleSide,
      emissive: new THREE.Color(...g.glow.map(v => v / glow)), emissiveIntensity: glow, ...(g.opacity < 1 ? { transparent: true, opacity: g.opacity } : {}) }));
    mesh.renderOrder = g.opacity < 1 ? 2 : 0;
    return mesh;
  });
}

/** Grows the pieces of a form one after another, each out of its own middle. Those that were there `before` stay. Takes how far along it is, from 0 to 1. */
export function growing(form, parts, before) {
  const known = new Set(before?.pieces.map(p => p.key)), fresh = form.pieces.filter(p => !known.has(p.key)), each = 1 / (fresh.length + 5);
  const steps = fresh.map((piece, i) => {
    const whole = form.groups[piece.group].position, middle = [0, 1, 2].map(a => {
      let low = Infinity, high = -Infinity;
      for (let v = piece.start * 3 + a; v < (piece.start + piece.count) * 3; v += 3) [low, high] = [Math.min(low, whole[v]), Math.max(high, whole[v])];
      return (low + high) / 2;
    });
    return { ...piece, whole, middle, from: i * each, done: -1 };
  });
  return part => {
    for (const step of steps) {
      const t = Math.min(1, Math.max(0, (part - step.from) / (each * 6))), k = t * t * (3 - 2 * t);
      if (k === step.done) continue;
      step.done = k;
      const { attributes: { position } } = parts[step.group].geometry;
      for (let v = step.start * 3; v < (step.start + step.count) * 3; v++) position.array[v] = step.middle[v % 3] + (step.whole[v] - step.middle[v % 3]) * k;
      position.needsUpdate = true;
    }
  };
}
