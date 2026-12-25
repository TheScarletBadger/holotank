import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { brushAt, PAINTING, STROKES } from '/paint.js';
import { lettering, penAt, WRITING } from '/sign.js';

// The robot is modelled facing +z, with its feet on y = 0. All lengths are metres.
const HIP_X = 0.115, HIP_Y = 0.47, ANKLE_Y = 0.1, THIGH = 0.207, SHIN = 0.207;
const SWING_TIME = 0.34, LIFT = 0.085, MAX_STRIDE = 0.18;
const FRAME = 1 / 60;
const UP = new THREE.Vector3(0, 1, 0), IN_HAND = new THREE.Vector3(0, 0.64, 0.33);      // where a book is held

const paint = (color, roughness = 0.32, metalness = 0.08) => new THREE.MeshPhysicalMaterial(
  { color, roughness, metalness, clearcoat: 0.3, clearcoatRoughness: 0.35 });
const light = (color, strength = 1.6) => new THREE.MeshStandardMaterial(
  { color: 0x000000, emissive: color, emissiveIntensity: strength });

const M = {
  body: paint(0xffc61a), trim: paint(0xd9930f), slate: paint(0x4a5a6e, 0.4, 0.35), dark: paint(0x263140, 0.5, 0.3),
  coral: paint(0xff5f4a), screen: new THREE.MeshPhysicalMaterial({ color: 0x050a12, roughness: 0.12, clearcoat: 1 }),
  eye: new THREE.MeshBasicMaterial({ color: 0x74ffa4, toneMapped: false }), coralLight: light(0xff5a40), cream: paint(0xfff3d6, 0.6),
};

function mesh(parent, geometry, material, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geometry, material);
  m.position.set(x, y, z);
  parent.add(m);
  return m;
}
const box = (w, h, d, r) => new RoundedBoxGeometry(w, h, d, 5, r);
const cylinder = (r1, r2, h, n = 28) => new THREE.CylinderGeometry(r1, r2, h, n);
const damp = (a, b, rate, dt) => a + (b - a) * (1 - Math.exp(-rate * dt));
const wrap = a => Math.atan2(Math.sin(a), Math.cos(a));
const smooth = t => t * t * (3 - 2 * t);

/** Which way a closed book is turned, from the ways its pages and its top point. */
function lying(pages, top) {
  return new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(new THREE.Vector3().crossVectors(pages, top), pages, top));
}

/** Lay a part modelled along y between two points. */
function between(part, a, b) {
  part.position.addVectors(a, b).multiplyScalar(0.5);
  part.quaternion.setFromUnitVectors(UP, b.clone().sub(a).normalize());
}

export class Robot extends THREE.Group {
  constructor() {
    super();
    this.body = new THREE.Group();
    this.add(this.body);
    this.buildTorso();
    this.buildHead();
    this.legs = [1, -1].map(side => this.buildLeg(side));
    this.arms = [1, -1].map(side => this.buildArm(side));
    this.palm = mesh(this.arms[1].hand, new THREE.SphereGeometry(0.075, 24, 16), new THREE.MeshBasicMaterial(
      { color: 0x3aa8ff, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }), 0, -0.07);
    this.buildBook();
    this.buildBrush();
    this.pose = null;           // {x, z, yaw} as drawn
    this.target = null;         // latest pose from the server
    this.velocity = new THREE.Vector2();
    this.spin = 0;
    this.time = 0;
    this.nextBlink = 2;
    this.lastSwing = 1;
    this.sit = this.raise = this.hold = this.read = this.glow = this.brushing = this.shown = 0;
    this.flight = null;         // a book on its way from a shelf to the hands
    this.aim = new THREE.Vector3(0, 1, 1);  // where the raised arm points, in world space
    this.sway = this.bob = this.antennaBend = this.antennaSpeed = this.headYaw = this.headPitch = 0;
  }

  buildTorso() {
    const torso = this.torso = new THREE.Group();
    torso.position.y = 0.69;
    this.body.add(torso);
    mesh(torso, box(0.45, 0.38, 0.33, 0.09), M.body);
    mesh(torso, box(0.462, 0.03, 0.342, 0.014), M.trim, 0, -0.088);
    mesh(torso, box(0.3, 0.09, 0.24, 0.04), M.slate, 0, -0.205);
    mesh(torso, box(0.29, 0.19, 0.03, 0.014), M.slate, 0, 0.035, 0.163);
    const dial = mesh(torso, cylinder(0.044, 0.044, 0.016), M.cream, -0.07, 0.06, 0.182);
    dial.rotation.x = Math.PI / 2;
    mesh(torso, new THREE.TorusGeometry(0.045, 0.006, 10, 36), M.dark, -0.07, 0.06, 0.189);
    this.needle = new THREE.Group();
    this.needle.position.set(-0.07, 0.06, 0.193);
    torso.add(this.needle);
    mesh(this.needle, box(0.006, 0.034, 0.004, 0.002), M.coral, 0, 0.015);
    this.lamps = [0, 1, 2].map(i => {
      const lamp = mesh(torso, new THREE.SphereGeometry(0.014, 18, 12), light(i === 1 ? 0xff5a40 : 0x6dffa0),
        0.025 + i * 0.042, 0.085, 0.178);
      return lamp;
    });
    for (let i = 0; i < 3; i++) mesh(torso, box(0.1, 0.007, 0.008, 0.003), M.dark, 0.067, 0.05 - i * 0.019, 0.179);
    for (let i = 0; i < 3; i++) mesh(torso, box(0.034, 0.018, 0.014, 0.005), i === 1 ? M.coral : M.cream, -0.08 + i * 0.05, -0.026, 0.18);
    for (const x of [-0.17, 0.17]) for (const y of [-0.06, 0.12]) {
      const rivet = mesh(torso, new THREE.SphereGeometry(0.009, 12, 8), M.trim, x, y, 0.162);
      rivet.scale.z = 0.5;
    }
    // Back: a small power pack with vents, since the camera spends plenty of time behind it.
    mesh(torso, box(0.26, 0.24, 0.09, 0.035), M.slate, 0, 0.02, -0.185);
    for (let i = 0; i < 4; i++) mesh(torso, box(0.16, 0.012, 0.012, 0.004), M.dark, 0, 0.09 - i * 0.032, -0.23);
    mesh(torso, box(0.09, 0.02, 0.012, 0.005), M.coralLight, 0, -0.06, -0.229);
    for (const s of [1, -1]) {
      const cap = mesh(torso, cylinder(0.062, 0.062, 0.05), M.slate, s * 0.235, 0.11, 0);
      cap.rotation.z = Math.PI / 2;
    }
  }

  buildHead() {
    for (let i = 0; i < 3; i++) mesh(this.body, new THREE.TorusGeometry(0.062, 0.014, 12, 32), M.dark, 0, 0.885 + i * 0.022).rotation.x = Math.PI / 2;
    const head = this.head = new THREE.Group();
    head.position.y = 0.935;
    this.body.add(head);
    mesh(head, box(0.56, 0.37, 0.4, 0.12), M.body, 0, 0.19);
    mesh(head, box(0.46, 0.28, 0.05, 0.024), M.slate, 0, 0.19, 0.19);
    mesh(head, box(0.415, 0.235, 0.04, 0.019), M.screen, 0, 0.19, 0.203);
    this.eyes = [1, -1].map(s => {
      const eye = mesh(head, new THREE.CapsuleGeometry(0.026, 0.034, 8, 20), M.eye, s * 0.085, 0.215, 0.222);
      eye.scale.z = 0.25;
      return eye;
    });
    const smile = new THREE.QuadraticBezierCurve3(new THREE.Vector3(-0.055, 0.137, 0.226),
      new THREE.Vector3(0, 0.092, 0.226), new THREE.Vector3(0.055, 0.137, 0.226));
    mesh(head, new THREE.TubeGeometry(smile, 24, 0.0065, 10), M.eye);
    for (const s of [1, -1]) {
      const ear = mesh(head, cylinder(0.07, 0.078, 0.045), M.slate, s * 0.292, 0.19, 0);
      ear.rotation.z = Math.PI / 2;
      const cap = mesh(head, cylinder(0.042, 0.042, 0.02), M.coral, s * 0.32, 0.19, 0);
      cap.rotation.z = Math.PI / 2;
    }
    mesh(head, cylinder(0.035, 0.05, 0.03), M.slate, 0, 0.385);
    this.antenna = new THREE.Group();
    this.antenna.position.y = 0.395;
    head.add(this.antenna);
    mesh(this.antenna, cylinder(0.006, 0.008, 0.11, 12), M.slate, 0, 0.055);
    this.ball = mesh(this.antenna, new THREE.SphereGeometry(0.03, 24, 16), M.coral.clone(), 0, 0.125);
    this.ball.material.emissive.set(0x2f9dff);
    this.ball.material.emissiveIntensity = 0;
  }

  buildLeg(side) {
    const leg = { side, swing: 1, planted: null, yaw: 0, from: null, fromYaw: 0 };
    leg.thigh = mesh(this, cylinder(0.042, 0.038, THIGH), M.slate);
    leg.shin = mesh(this, cylinder(0.038, 0.046, SHIN), M.slate);
    leg.knee = mesh(this, new THREE.SphereGeometry(0.053, 24, 16), M.dark);
    leg.cap = mesh(this, new THREE.SphereGeometry(0.028, 20, 14), M.coral);
    leg.foot = new THREE.Group();
    this.add(leg.foot);
    mesh(leg.foot, box(0.165, 0.09, 0.27, 0.042), M.body, 0, -0.04, 0.04);
    mesh(leg.foot, box(0.175, 0.028, 0.28, 0.013), M.slate, 0, -0.086, 0.04);
    mesh(leg.foot, new THREE.SphereGeometry(0.05, 24, 16), M.dark);
    return leg;
  }

  buildArm(side) {
    const arm = { side, swing: 0, links: [] };
    for (let i = 0; i < 9; i++) arm.links.push(mesh(this.body, cylinder(0.036, 0.036, 0.026, 24), i % 2 ? M.dark : M.slate));
    arm.hand = new THREE.Group();
    this.body.add(arm.hand);
    mesh(arm.hand, cylinder(0.047, 0.043, 0.035), M.coral, 0, 0.01);
    mesh(arm.hand, new THREE.SphereGeometry(0.043, 24, 16), M.body, 0, -0.025);
    for (const [x, z] of [[0, 0.03], [0, -0.03], [-side * 0.03, 0]]) {
      const finger = mesh(arm.hand, new THREE.CapsuleGeometry(0.014, 0.038, 6, 14), M.body, x, -0.07, z);
      finger.rotation.set(-z * 5, 0, x * 5);
    }
    return arm;
  }

  /** A book: closed while it floats over or is carried in both hands, open while reading. */
  buildBook() {
    this.book = new THREE.Group();
    this.halves = [];
    this.book.position.copy(IN_HAND);
    this.book.rotation.x = -0.75;
    this.inHand = this.book.quaternion.clone();
    this.body.add(this.book);
    this.cover = new THREE.MeshStandardMaterial({ roughness: 0.6 });
    const paper = new THREE.MeshStandardMaterial({ color: 0xf3ead6, roughness: 0.95 }), ink = new THREE.MeshStandardMaterial({ color: 0x8a7f6c, roughness: 1 });
    const page = (parent, side) => {
      for (let i = 0; i < 7; i++) mesh(parent, new THREE.BoxGeometry(i % 4 === 3 ? 0.05 : 0.085, 0.0006, 0.005), ink, side * (i % 4 === 3 ? 0.052 : 0.07), 0.0105, -0.06 + i * 0.02);
    };
    for (const side of [1, -1]) {
      const half = new THREE.Group();
      half.side = side;
      this.halves.push(half);
      this.book.add(half);
      mesh(half, box(0.142, 0.007, 0.2, 0.003), this.cover, side * 0.071, -0.0085);
      mesh(half, box(0.13, 0.015, 0.186, 0.004), paper, side * 0.066, 0.0025);
      page(half, side);
    }
    this.leaf = new THREE.Group();
    this.leaf.position.y = 0.012;
    this.book.add(this.leaf);
    mesh(this.leaf, new THREE.BoxGeometry(0.126, 0.0012, 0.182), paper, 0.064, 0);
    this.book.visible = false;
  }

  /** A brush for the right hand and a palette for the left. */
  buildBrush() {
    this.brush = new THREE.Group();
    this.arms[1].hand.add(this.brush);
    mesh(this.brush, cylinder(0.009, 0.006, 0.2, 16), new THREE.MeshStandardMaterial({ color: 0xc0905a, roughness: 0.5 }), 0, -0.1);
    mesh(this.brush, cylinder(0.011, 0.01, 0.03, 16), new THREE.MeshStandardMaterial({ color: 0xc9ced6, roughness: 0.3, metalness: 0.8 }), 0, -0.212);
    mesh(this.brush, cylinder(0.012, 0.003, 0.04, 16), M.coral, 0, -0.245);
    this.palette = new THREE.Group();
    this.palette.position.set(0.2, 0.645, 0.27);
    this.palette.rotation.set(0.25, 0, -0.15);
    this.body.add(this.palette);
    mesh(this.palette, cylinder(0.105, 0.105, 0.012, 40), new THREE.MeshStandardMaterial({ color: 0xd6ad78, roughness: 0.6 })).scale.z = 0.8;
    [0xd9412f, 0xf7cf3d, 0x3f9d54, 0x2f6fe0, 0xf4f1ea].forEach((color, i) => {
      const a = 0.5 + i * 0.95;
      mesh(this.palette, new THREE.SphereGeometry(0.018, 16, 10), new THREE.MeshStandardMaterial({ color, roughness: 0.35 }),
        Math.cos(a) * 0.066, 0.007, Math.sin(a) * 0.052).scale.y = 0.4;
    });
    this.brush.visible = this.palette.visible = false;
  }

  setPose(p) {
    this.target = { x: p.x, z: -p.y, yaw: Math.PI - THREE.MathUtils.degToRad(p.heading), sit: p.sit };
    this.seat = p.seat;
    if (p.gesture?.kind !== this.gesture?.kind) this.began = performance.now();
    if (p.gesture?.kind === 'write') this.letters ??= lettering(p.gesture.text, p.gesture.wide, p.gesture.high);
    else this.letters = null;
    if (p.gesture?.kind === 'float' && this.gesture?.kind !== 'float') this.takeOff(p.gesture);
    this.gesture = p.gesture;
    const far = this.pose && Math.hypot(this.pose.x - this.target.x, this.pose.z - this.target.z) > 1;
    if (!this.pose || far) {
      this.pose = { ...this.target };
      this.sit = p.sit;
      this.velocity.set(0, 0);
      for (const leg of this.legs) {
        leg.planted = this.home(leg, this.pose);
        leg.yaw = this.pose.yaw;
        leg.swing = 1;
      }
    }
  }

  /** A book leaves its shelf, or the place where it lies. */
  takeOff({ at, facing, object, seconds }) {
    const way = THREE.MathUtils.degToRad(facing), front = new THREE.Vector3(Math.sin(way), 0, -Math.cos(way));
    this.flight = { part: 0, seconds, from: new THREE.Vector3(at[0], at[2], -at[1]), front, lying: !!object };
    this.shown = object ? 1 : 0;        // one that lies there is seen already
  }

  /** Move the book along its way: around the robot, clear of its head, and from the front into the hands. */
  floatBook(dt) {
    const f = this.flight;
    f.part = Math.min(1, f.part + dt / f.seconds);
    const t = smooth(f.part), turn = this.quaternion.clone().multiply(this.body.quaternion).invert();
    const from = this.body.worldToLocal(f.from.clone()), round = smooth(Math.min(1, t / 0.75)), near = smooth(Math.max(0, t / 0.75 - 1) * 3);
    const angle = Math.atan2(from.x, from.z) * (1 - round), far = THREE.MathUtils.lerp(Math.hypot(from.x, from.z), 0.75, round);
    const away = THREE.MathUtils.lerp(far, IN_HAND.z, near);
    this.book.position.set(Math.sin(angle) * away, THREE.MathUtils.lerp(from.y, IN_HAND.y, t) + Math.sin(Math.PI * t) * 0.4, Math.cos(angle) * away);
    const start = f.lying ? lying(new THREE.Vector3().crossVectors(UP, f.front), f.front.clone().negate()) : lying(f.front.clone().negate(), UP);
    this.book.quaternion.slerpQuaternions(turn.multiply(start), this.inHand, t);
    if (f.part === 1) this.flight = null;
  }

  /** Where a foot rests when the body is at the given pose. */
  home(leg, p) {
    return new THREE.Vector3(p.x + Math.cos(p.yaw) * HIP_X * leg.side, ANKLE_Y, p.z - Math.sin(p.yaw) * HIP_X * leg.side);
  }

  /** Advance in small steps, so the walk looks the same however unevenly the browser draws. */
  update(dt) {
    if (!this.pose) return;
    for (let left = Math.min(dt, 0.5); left > 1e-6; left -= FRAME) this.advance(Math.min(left, FRAME));
  }

  advance(dt) {
    this.time += dt;
    const p = this.pose, before = { ...p };
    p.x = damp(p.x, this.target.x, 14, dt);
    p.z = damp(p.z, this.target.z, 14, dt);
    p.yaw += wrap(this.target.yaw - p.yaw) * (1 - Math.exp(-14 * dt));
    this.velocity.x = damp(this.velocity.x, (p.x - before.x) / dt, 18, dt);
    this.velocity.y = damp(this.velocity.y, (p.z - before.z) / dt, 18, dt);
    this.spin = damp(this.spin, wrap(p.yaw - before.yaw) / dt, 18, dt);
    this.sit = damp(this.sit, this.target.sit, 16, dt);
    this.position.set(p.x, 0, p.z);
    this.rotation.y = p.yaw;
    this.updateMatrixWorld();
    this.stepFeet(dt);
    this.poseBody(dt);
    this.poseLegs();
    this.poseArms(dt);
    this.poseFace(dt);
  }

  /** Feet stay fixed to the floor until it's their turn to step, so they can't slide. */
  stepFeet(dt) {
    const p = this.pose, v = this.velocity, speed = v.length();
    if (this.sit > 0.01) {  // off its feet: keep them underneath, ready for standing up
      for (const leg of this.legs) {
        leg.planted.lerp(this.home(leg, p), 1 - Math.exp(-10 * dt));
        leg.yaw += wrap(p.yaw - leg.yaw) * (1 - Math.exp(-10 * dt));
        leg.swing = 1;
      }
      return;
    }
    if (this.legs.every(l => l.swing >= 1)) {
      const error = leg => leg.planted.distanceTo(this.home(leg, p)) + Math.abs(wrap(p.yaw - leg.yaw)) * 0.12;
      const [a, b] = this.legs;
      // While walking the feet alternate; otherwise whichever is most out of place steps.
      const walking = speed > 0.12;
      const next = walking && Math.max(error(a), error(b)) < 0.3 ? this.legs[1 - this.lastSwing] : error(a) > error(b) ? a : b;
      if (walking || error(next) > (Math.abs(this.spin) > 0.2 ? 0.05 : 0.012)) {
        next.swing = 0;
        next.from = next.planted.clone();
        next.fromYaw = next.yaw;
        this.lastSwing = this.legs.indexOf(next);
      }
    }
    for (const leg of this.legs) {
      if (leg.swing >= 1) continue;
      leg.swing = Math.min(1, leg.swing + dt / SWING_TIME);
      // Aim for where the hip will be halfway through this foot's next stance.
      const ahead = (1 - leg.swing) * SWING_TIME + SWING_TIME * 0.5;
      const goal = this.home(leg, { x: p.x + v.x * ahead, z: p.z + v.y * ahead, yaw: p.yaw + this.spin * ahead });
      const under = this.home(leg, p);
      goal.sub(under).clampLength(0, MAX_STRIDE).add(under);
      const t = smooth(leg.swing);
      leg.planted.lerpVectors(leg.from, goal, t);
      const reach = Math.min(1, leg.from.distanceTo(goal) / 0.2 + Math.abs(this.spin) * 0.2);
      leg.planted.y = ANKLE_Y + Math.sin(Math.PI * leg.swing) * LIFT * Math.max(0.25, reach);
      leg.yaw = leg.fromYaw + wrap(p.yaw + this.spin * ahead - leg.fromYaw) * t;
      if (leg.swing >= 1) leg.planted.y = ANKLE_Y;
    }
  }

  poseBody(dt) {
    const speed = this.velocity.length(), pace = Math.min(1, speed / 0.9);
    const swinging = this.legs.find(l => l.swing < 1);
    const arc = swinging ? Math.sin(Math.PI * swinging.swing) : 0;
    this.bob = damp(this.bob, arc * 0.018 * pace - 0.014 * pace, 20, dt);
    this.sway = damp(this.sway, swinging ? -swinging.side * arc * (0.35 + 0.65 * pace) : 0, 10, dt);
    const breathe = Math.sin(this.time * 1.9) * 0.004 * (1 - pace);
    const settle = (this.seat - 0.41) * this.sit + Math.sin(Math.PI * this.sit) * 0.05;  // onto the seat, with a little hop
    this.body.position.set(this.sway * 0.022, this.bob * (1 - this.sit) + breathe + settle, 0);
    this.body.rotation.set(pace * 0.045 * (1 - this.sit) - this.sit * 0.05, 0, -this.sway * 0.045);
    // Hips twist with the leading foot.
    const lead = this.worldToLocal(this.legs[0].planted.clone()).z - this.worldToLocal(this.legs[1].planted.clone()).z;
    this.lead = lead;
    this.torso.rotation.y = damp(this.torso.rotation.y, -lead * 0.28, 14, dt);
  }

  poseLegs() {
    for (const leg of this.legs) {
      const hip = new THREE.Vector3(HIP_X * leg.side, HIP_Y - 0.01, 0).add(this.body.position);
      const ankle = this.worldToLocal(leg.planted.clone());
      if (this.sit > 0) {
        const dangle = Math.sin(this.time * 2.1 + leg.side * 1.2) * 0.022;
        ankle.lerp(new THREE.Vector3(HIP_X * leg.side * 1.08, Math.max(ANKLE_Y, hip.y - 0.2), 0.225 + dangle), smooth(this.sit));
      }
      const line = ankle.clone().sub(hip), full = THIGH + SHIN - 0.002;
      if (line.length() > full) hip.copy(ankle).addScaledVector(line.normalize(), -full);
      const d = hip.distanceTo(ankle), dir = ankle.clone().sub(hip).normalize();
      const along = (THIGH ** 2 - SHIN ** 2 + d * d) / (2 * d), out = Math.sqrt(Math.max(0, THIGH ** 2 - along ** 2));
      const forward = new THREE.Vector3(0, 0, 1).addScaledVector(dir, -dir.z).normalize();
      const knee = hip.clone().addScaledVector(dir, along).addScaledVector(forward, out);
      between(leg.thigh, hip, knee);
      between(leg.shin, knee, ankle);
      leg.knee.position.copy(knee);
      leg.cap.position.copy(knee).addScaledVector(forward, 0.036);
      leg.foot.position.copy(ankle);
      // Heel lifts first, toe lifts for landing.
      const s = leg.swing, stride = Math.min(1, this.velocity.length() / 0.6);
      const pitch = s < 1 ? Math.sin(Math.PI * 2 * s) * 0.32 * stride : 0;
      leg.foot.rotation.set(pitch, wrap(leg.yaw - this.pose.yaw), 0, 'YXZ');
    }
  }

  poseArms(dt) {
    const pace = Math.min(1, this.velocity.length() / 0.9);
    const reading = this.gesture?.kind === 'read', floating = this.gesture?.kind === 'float';
    if (this.flight) this.floatBook(dt);
    const holding = reading || this.gesture?.kind === 'carry' || (floating && (this.flight?.part ?? 1) > 0.7);
    if (floating && this.flight) this.aim.copy(this.body.localToWorld(this.book.position.clone()));     // follow it with the hand
    else if (this.gesture) this.aim.set(this.gesture.at[0], this.gesture.at[2], -this.gesture.at[1]);
    const looking = this.gesture?.kind === 'look';
    this.raise = THREE.MathUtils.clamp(this.raise + (this.gesture && !holding && !looking ? dt : -dt) / 0.45, 0, 1);
    this.read = THREE.MathUtils.clamp(this.read + (reading ? dt : -dt) / 0.5, 0, 1);
    const working = this.gesture?.kind === 'paint', writing = this.gesture?.kind === 'write', easel = working || writing || this.gesture?.kind === 'brush';
    this.brushing = THREE.MathUtils.clamp(this.brushing + (easel ? dt : -dt) / 0.4, 0, 1);
    this.brush.visible = this.palette.visible = this.brushing > 0.02;
    this.brush.scale.setScalar(Math.max(0.02, smooth(this.brushing)));
    this.palette.scale.setScalar(Math.max(0.02, smooth(this.brushing)));
    this.hold = THREE.MathUtils.clamp(this.hold + (holding ? dt : -dt) / 0.5, 0, 1);
    const hold = smooth(this.hold), open = smooth(this.read);
    if (holding || floating) this.cover.color.set(this.gesture.cover);
    this.shown = THREE.MathUtils.clamp(this.shown + (holding || floating ? dt : -dt) / 0.5, 0, 1);
    this.book.visible = this.shown > 0.08;
    this.book.scale.setScalar(Math.max(0.02, smooth(this.shown)));
    const turning = Math.min(1, (this.time % 3.6) / 0.9);     // a page every few seconds
    this.leaf.visible = turning < 1 && open > 0.99;
    for (const half of this.halves) half.rotation.z = half.side * (0.2 + (1 - open) * 1.28);
    this.leaf.rotation.z = 0.2 + smooth(turning) * (Math.PI - 0.4);
    // Conjuring, or making a book float, lights up the antenna and the raised hand.
    this.glow = damp(this.glow, this.gesture?.kind === 'conjure' || (floating && !holding) ? 0.75 + 0.25 * Math.sin(this.time * 14) : 0, 9, dt);
    this.ball.material.emissiveIntensity = this.glow * 2.2;
    this.palm.material.opacity = this.glow * 0.75;
    this.palm.scale.setScalar(0.6 + this.glow * 0.5);
    for (const arm of this.arms) {
      const idle = Math.sin(this.time * 1.9 + arm.side) * 0.008;
      // Each arm swings with the opposite foot.
      arm.swing = damp(arm.swing, -arm.side * this.lead * 0.75 + idle, 11, dt);
      const s = arm.side, z = arm.swing;
      const shoulder = new THREE.Vector3(s * 0.255, 0.8, 0).applyAxisAngle(UP, this.torso.rotation.y);
      const hand = new THREE.Vector3(s * (0.325 - Math.abs(z) * 0.1), 0.5 + z * z * 1.2, z + 0.03 + pace * 0.02);
      const bend = new THREE.Vector3(s * 0.385, 0.68, z * 0.25 - 0.045);
      if (this.sit > 0) {  // hands on lap
        hand.lerp(new THREE.Vector3(s * 0.15, 0.575, 0.215), this.sit);
        bend.lerp(new THREE.Vector3(s * 0.37, 0.62, 0.03), this.sit);
      }
      if (hold > 0) {
        hand.lerp(new THREE.Vector3(s * (0.07 + 0.085 * open), 0.615, 0.3), hold);
        bend.lerp(new THREE.Vector3(s * 0.4, 0.62, 0.06), hold);
      }
      if (s > 0 && this.brushing > 0) {  // the left holds the palette
        hand.lerp(new THREE.Vector3(0.21, 0.61, 0.2), smooth(this.brushing));
        bend.lerp(new THREE.Vector3(0.4, 0.62, 0.04), smooth(this.brushing));
      }
      if (s < 0 && this.raise > 0.001) {  // the right arm does the pointing
        const way = this.worldToLocal(this.aim.clone()).sub(this.body.position).sub(shoulder);
        if (working) {  // follow the strokes on the canvas, seen from its other side
          const { row, across } = brushAt(Math.min(1, (performance.now() - this.began) / 1000 / PAINTING)), wide = this.gesture.wide;
          way.x -= (across - 0.5) * wide;
          way.y += (0.5 - (row + 0.5) / STROKES) * wide * 0.75;
        } else if (writing) {
          const part = Math.min(1, (performance.now() - this.began) / 1000 / WRITING), { row, along } = penAt(this.letters, part), { lines, size } = this.letters;
          way.x -= (along - 0.5) * lines[row].width;
          way.y += ((lines.length - 1) / 2 - row) * size * 1.12 + Math.sin(part * 90) * size * 0.35;
        } else if (easel) way.y -= 0.35;   // waiting for an idea
        way.normalize();
        way.z = Math.max(way.z, 0.35);
        way.x = Math.min(way.x, 0.3);
        way.normalize();
        const lift = smooth(this.raise);
        hand.lerp(shoulder.clone().addScaledVector(way, 0.36), lift);
        bend.lerp(shoulder.clone().addScaledVector(way, 0.18).add(new THREE.Vector3(s * 0.03, -0.03, 0)), lift);
      }
      const curve = new THREE.QuadraticBezierCurve3(shoulder, bend, hand);
      arm.links.forEach((link, i) => {
        const t = (i + 0.6) / arm.links.length;
        curve.getPoint(t, link.position);
        link.quaternion.setFromUnitVectors(UP, curve.getTangent(t).negate());
        link.scale.set(i % 2 ? 0.8 : 1, 1.15, i % 2 ? 0.8 : 1);
      });
      arm.hand.position.copy(hand);
      arm.hand.quaternion.setFromUnitVectors(UP, curve.getTangent(1).negate());
    }
  }

  poseFace(dt) {
    // Look into turns, and glance around when idle.
    const idle = this.velocity.length() < 0.05 && Math.abs(this.spin) < 0.05;
    const glance = Math.sin(this.time * 0.43) * Math.sin(this.time * 0.17 + 1) * 0.3;
    const looking = this.gesture?.kind === 'look';
    let up = 0, aside = 0;
    if (looking) {      // as far as its neck goes
      const way = this.worldToLocal(this.aim.clone());
      way.y -= 1.15 + this.body.position.y;
      aside = THREE.MathUtils.clamp(Math.atan2(way.x, way.z), -1.35, 1.35);
      up = THREE.MathUtils.clamp(Math.atan2(way.y, Math.hypot(way.x, way.z)), -0.6, 0.6);
    }
    this.headPitch = damp(this.headPitch, up, 6, dt);
    this.headYaw = damp(this.headYaw, looking ? aside : idle ? glance * (1 - this.read * 0.8) : THREE.MathUtils.clamp(this.spin * 0.16, -0.4, 0.4), 5, dt);
    this.head.rotation.set(Math.sin(this.time * 1.9 - 0.6) * 0.012 + smooth(this.read) * 0.3 - this.headPitch, this.headYaw, this.sway * 0.035);

    this.nextBlink -= dt;
    if (this.nextBlink < -0.16) this.nextBlink = 1.8 + Math.random() * 3.5;
    const shut = this.nextBlink < 0 ? Math.sin(Math.PI * -this.nextBlink / 0.16) : 0;
    for (const eye of this.eyes) eye.scale.y = Math.max(0.08, 1 - shut);

    // The antenna is a damped spring that the body's movement kicks around.
    const speed = this.velocity.length(), push = ((this.lastSpeed ?? speed) - speed) / dt * 0.6 - this.sway * 2.5;
    this.lastSpeed = speed;
    const h = dt;
    this.antennaSpeed += (push * 4 - this.antennaBend * 260 - this.antennaSpeed * 7) * h;
    this.antennaBend = THREE.MathUtils.clamp(this.antennaBend + this.antennaSpeed * h, -0.4, 0.4);
    this.antenna.rotation.set(this.antennaBend, 0, this.antennaBend * 0.5);

    this.needle.rotation.z = 1 - Math.min(1, speed / 0.9) * 2 + Math.sin(this.time * 7) * 0.05;
    this.lamps.forEach((lamp, i) => { lamp.material.emissiveIntensity = 0.5 + 1.5 * Math.max(0, Math.sin(this.time * 2.4 - i * 1.1)); });
  }
}
