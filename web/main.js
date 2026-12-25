import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { see } from '/eyes.js';
import { Bubble, showLog, showMind } from '/mind.js';
import { model } from '/model.js';
import { Objects } from '/objects.js';
import { Room } from '/room.js';
import { Robot } from '/robot.js';
import { twoSides } from '/creation.js';

const $ = id => document.getElementById(id);

// ---- scene ----
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.toneMapping = THREE.NeutralToneMapping;
renderer.localClippingEnabled = true;
$('view').append(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x03050a);
scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
scene.environmentIntensity = 0.2;  // dim, so conjured lights make a difference
const key = new THREE.DirectionalLight(0xfff1dc, 0.95);
key.position.set(3, 7, 6);
const rim = new THREE.DirectionalLight(0x2f86ff, 0.9);
rim.position.set(-4, 3, -6);
scene.add(key, rim, new THREE.HemisphereLight(0x9cc4ff, 0x0a3a8a, 0.45));

const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 60);
camera.position.set(5.5, 5.2, 10.5);
const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 1, 0);
controls.enableDamping = true;
controls.minDistance = 1.2;
controls.maxDistance = 24;
controls.maxPolarAngle = Math.PI * 0.495;

const room = new Room(), robot = new Robot(), objects = new Objects(room);
scene.add(room, robot, objects);
const bubble = new Bubble(robot, $('view'));

new ResizeObserver(() => {
  const { clientWidth: w, clientHeight: h } = $('view');
  if (!w || !h) return;
  renderer.setSize(w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}).observe($('view'));

let last = performance.now();
renderer.setAnimationLoop(now => {
  const dt = (now - last) / 1000;
  last = now;
  robot.update(dt);
  objects.update(Math.min(dt, 0.1));
  controls.update();
  room.update(camera, robot.position, dt);
  renderer.render(scene, camera);
  bubble.update(camera);
});
window.holotank = { room, robot, objects, camera, controls, scene, renderer };  // for poking at from the browser console

/** Build an object from the robot's code, and tell the server its size and how it looks, or what is wrong with the code. */
async function build(code) {
  try {
    const { size, loose, pieces } = await model(code);
    return { built: { size, loose, pieces: pieces.length }, picture: await twoSides(code) };
  } catch (error) {
    if (!error.broken) return { error: error.message };
    console.warn(`An object could not be built here. ${error.message}`);     // nothing to do with the code, so another page may manage
  }
}

// ---- server ----
let restored = false;  // the first picture shows the room as it is; later changes are animated

function connect() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { $('status').textContent = 'Connected'; };
  ws.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.type === 'log') return showLog(message);
    if (message.type === 'reload') return location.reload();      // a saved session was loaded
    if (message.type === 'mind') {
      showMind(message);
      return bubble.show(message);
    }
    if (message.type === 'look') {
      const picture = see(message, { renderer, scene, camera, room, robot, objects }, (performance.now() - last) / 1000);
      last = Math.max(last, performance.now() - 100);
      return ws.send(JSON.stringify({ number: message.number, picture }));
    }
    if (message.type === 'build') {
      return build(message.code).then(answer => answer && ws.send(JSON.stringify({ number: message.number, ...answer })));
    }
    robot.setPose(message.robot);
    objects.held = message.robot.gesture?.object;
    objects.creating = message.robot.gesture?.creating;
    if (message.type === 'state') {
      if (message.pictures) objects.pictures = message.pictures;
      if (message.forms) objects.forms = message.forms;
      objects.seconds = message.robot.gesture?.seconds ?? 4;
      objects.sync(message.objects, restored);
      if (message.paint) room.setPaint(message.paint, restored);
      restored = true;
      $('map').textContent = message.map;
    }
  };
  ws.onclose = () => {
    $('status').textContent = 'Server stopped. Waiting for it to restart';
    setTimeout(connect, 1500);
  };
}
connect();

// ---- command box ----
const history = [];
let place = 0;

function write(text, kind) {
  const line = document.createElement('p');
  line.className = kind;
  line.textContent = text;
  $('log').append(line);
  $('log').scrollTop = $('log').scrollHeight;
}

$('form').addEventListener('submit', async event => {
  event.preventDefault();
  const text = $('command').value.trim();
  if (!text) return;
  history.push(text);
  place = history.length;
  $('command').value = '';
  write(text, 'sent');
  try {
    const reply = await fetch('/api/command', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    });
    const result = await reply.json();
    write(result.message, result.ok ? 'ok' : 'error');
  } catch {
    write('No reply from the server. Is its window still open?', 'error');
  }
});

$('command').addEventListener('keydown', event => {
  const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
  if (!step) return;
  event.preventDefault();
  place = Math.max(0, Math.min(history.length, place + step));
  $('command').value = history[place] ?? '';
});
