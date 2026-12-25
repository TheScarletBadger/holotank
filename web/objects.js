import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { brushAt, drawLayer, PAINTING, rasterise, STROKES } from '/paint.js';
import { HALF, HEIGHT, MAX_LAMPS, MAX_SPOTS } from '/room.js';
import { melt } from '/creation.js';
import { growing, meshes, model } from '/model.js';
import { write, WRITING } from '/sign.js';

// Every object is modelled facing +z, standing on y = 0, to the width, depth and height the server gives.
const WOOD = '#6d4426', DARK = '#39271a', BRASS = '#c99b45', IRON = '#2b333d', CREAM = '#f3e6c8';
const UP = new THREE.Vector3(0, 1, 0);
const V = (x, y, z) => new THREE.Vector3(x, y, z);
const clamp01 = v => Math.min(1, Math.max(0, v));
const damp = (a, b, rate, dt) => a + (b - a) * (1 - Math.exp(-rate * dt));
const turnFor = heading => Math.PI - THREE.MathUtils.degToRad(heading);

/** Repeatable random numbers, so each object keeps its books and leaves between visits. */
function randomFor(id) {
  let s = 7;
  for (const c of id) s = (s * 31 + c.charCodeAt(0)) >>> 0;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
}

/** A flat board with rounded corners, from y = 0 up to its thickness. */
function slab(w, d, t, r) {
  const bevel = Math.min(0.012, t * 0.4), x = w / 2 - bevel, z = d / 2 - bevel;
  r = Math.min(r, x * 0.999, z * 0.999);
  const s = new THREE.Shape();
  s.moveTo(-x + r, -z).lineTo(x - r, -z).absarc(x - r, -z + r, r, -Math.PI / 2, 0);
  s.lineTo(x, z - r).absarc(x - r, z - r, r, 0, Math.PI / 2);
  s.lineTo(-x + r, z).absarc(-x + r, z - r, r, Math.PI / 2, Math.PI);
  s.lineTo(-x, -z + r).absarc(-x + r, -z + r, r, Math.PI, Math.PI * 1.5);
  return new THREE.ExtrudeGeometry(s, { depth: t - 2 * bevel, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 3, curveSegments: 10 })
    .rotateX(-Math.PI / 2).translate(0, bevel, 0);
}

/** How light a colour looks, from 0 to 1. */
function luminance(rgb) {
  const { r, g, b } = new THREE.Color(rgb).convertLinearToSRGB();
  return r * 0.3 + g * 0.6 + b * 0.1;
}

const lathe = (points, n = 40) => new THREE.LatheGeometry(
  new THREE.SplineCurve(points.map(p => new THREE.Vector2(...p))).getPoints(28), n);

/** Collects the parts of one object. Materials belong to it alone, so it can be faded in by itself. */
class Kit {
  constructor(group, plane) {
    Object.assign(this, { group, plane, glows: [], bulb: null, tick: null });
  }

  mat(color, roughness = 0.6, extra = {}) {
    return new THREE.MeshStandardMaterial({ color, roughness, clippingPlanes: [this.plane], ...extra });
  }

  /** A material that shines when the light is on. */
  glow(color, strength, extra = {}) {
    const m = this.mat(color, 0.8, { emissive: color, emissiveIntensity: 0, ...extra });
    this.glows.push([m, strength]);
    return m;
  }

  /** Pure light, which vanishes when switched off. */
  flame(color) {
    const m = this.mat('#000000', 1, { emissive: color, emissiveIntensity: 0, toneMapped: false });
    this.glows.push([m, 1.7, true]);
    return m;
  }

  add(geometry, material, x = 0, y = 0, z = 0) {
    const m = new THREE.Mesh(geometry, material);
    m.position.set(x, y, z);
    this.group.add(m);
    return m;
  }

  box(w, h, d, r, material, x, y, z) {
    return this.add(new RoundedBoxGeometry(w, h, d, 4, Math.min(r, w * 0.49, h * 0.49, d * 0.49)), material, x, y, z);
  }

  /** A tapered rod between two points. */
  rod(a, b, ra, rb, material) {
    const m = this.add(new THREE.CylinderGeometry(rb, ra, a.distanceTo(b), 18), material);
    m.position.addVectors(a, b).multiplyScalar(0.5);
    m.quaternion.setFromUnitVectors(UP, b.clone().sub(a).normalize());
    return m;
  }

  /** Four splayed legs with brass feet. */
  legs(x, z, top, splay, r, material) {
    const brass = this.mat(BRASS, 0.35, { metalness: 0.7 });
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
      const a = V(sx * x, top, sz * z), b = V(sx * (x + splay), 0, sz * (z + splay));
      const tip = a.clone().lerp(b, 0.86);
      this.rod(a, tip, r, r * 0.62, material);
      this.rod(tip, b, r * 0.64, r * 0.5, brass);
    }
  }
}

function sofa(k, o) {
  const seats = o.kind === 'sofa' ? Math.max(2, Math.round(o.w / 0.63)) : 1;
  const cloth = k.mat(o.rgb, 0.85), deep = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.72), 0.9);
  const arm = 0.15, back = 0.2, foot = 0.1, inner = o.w - 2 * arm, each = inner / seats;
  k.legs(o.w / 2 - 0.12, o.d / 2 - 0.12, foot + 0.02, 0.03, 0.024, k.mat(WOOD, 0.45));
  k.box(o.w - 0.04, o.seat - foot - 0.1, o.d - 0.04, 0.03, deep, 0, foot + (o.seat - foot - 0.1) / 2, 0);
  k.box(o.w - 0.02, o.h - foot, back, 0.08, cloth, 0, foot + (o.h - foot) / 2, -o.d / 2 + back / 2);
  for (const s of [-1, 1]) k.box(arm, o.seat + 0.2 - foot, o.d, 0.065, cloth, s * (o.w / 2 - arm / 2), foot + (o.seat + 0.2 - foot) / 2, 0);
  for (let i = 0; i < seats; i++) {
    const x = -inner / 2 + each * (i + 0.5);
    k.box(each - 0.008, 0.14, o.d - back - 0.01, 0.045, cloth, x, o.seat - 0.07, back / 2);
    k.box(each - 0.012, o.h - o.seat - 0.05, 0.11, 0.05, cloth, x, o.seat + (o.h - o.seat - 0.05) / 2, -o.d / 2 + back + 0.03);
    k.add(new THREE.SphereGeometry(0.014, 14, 10), deep, x, o.seat + (o.h - o.seat) * 0.5, -o.d / 2 + back + 0.085);
  }
}

/** The front of a book: a gold border with the poem's title and author. */
function titlePage(o) {
  const canvas = document.createElement('canvas'), g = canvas.getContext('2d'), w = canvas.width = 256, h = canvas.height = Math.round(256 * o.d / o.w);
  g.fillStyle = o.rgb;
  g.fillRect(0, 0, w, h);
  const ink = luminance(o.rgb) > 0.6 ? '#4a3414' : '#e8c877';
  g.strokeStyle = g.fillStyle = ink;
  g.lineWidth = 4;
  g.strokeRect(16, 16, w - 32, h - 32);
  g.textAlign = 'center';
  const cut = (o.poem ?? '').lastIndexOf(' by '), parts = [[o.poem?.slice(0, cut) ?? '', 30, 0.3], [o.poem?.slice(cut + 4) ?? '', 20, 0.82]];
  for (const [text, size, at] of parts) {
    g.font = `${size}px Georgia, serif`;
    const lines = [''];
    for (const word of text.split(' ')) {
      const longer = `${lines.at(-1)} ${word}`.trim();
      if (g.measureText(longer).width > w - 56 && lines.at(-1)) lines.push(word);
      else lines[lines.length - 1] = longer;
    }
    if (lines.length > 4) lines.splice(4, Infinity, '...');
    lines.forEach((line, i) => g.fillText(line, w / 2, h * at + i * size * 1.2, w - 48));
  }
  return canvas;
}

/** Put a drawing or pattern on a frame's picture. It takes a moment, as the browser has to read the SVG. */
async function fillFrame(map, o) {
  const canvas = map.image, g = canvas.getContext('2d'), { width: w, height: h } = canvas;
  try {
    if (o.picture.kind === 'pattern') await drawLayer(g, { ...o.picture, x: 0, y: 0, w: o.w, h: o.h }, w / o.w);
    else g.drawImage(await rasterise(o.picture.art, w, h, 'xMidYMid meet'), 0, 0, w, h);
    map.needsUpdate = true;
  } catch (error) {
    console.warn(`Could not draw the picture in ${o.id}`, error);
  }
}

const BUILD = {
  block(k, o) { k.add(new THREE.BoxGeometry(o.w, o.h, o.d), k.mat('#5b6b82', 0.7), 0, o.h / 2); },
  sofa, armchair: sofa,

  chair(k, o) {
    const cloth = k.mat(o.rgb, 0.7), wood = k.mat(WOOD, 0.45), rise = o.h - o.seat;
    k.box(o.w, 0.07, o.d * 0.94, 0.032, cloth, 0, o.seat - 0.035, o.d * 0.03);
    k.box(o.w * 0.84, 0.03, o.d * 0.76, 0.01, wood, 0, o.seat - 0.08, 0);
    k.legs(o.w * 0.34, o.d * 0.32, o.seat - 0.07, o.w * 0.08, 0.02, wood);
    for (const s of [-1, 1]) k.rod(V(s * o.w * 0.34, o.seat - 0.08, -o.d * 0.4), V(s * o.w * 0.34, o.h - 0.08, -o.d * 0.45), 0.015, 0.012, wood);
    k.box(o.w * 0.98, rise * 0.52, 0.055, 0.027, cloth, 0, o.h - rise * 0.26, -o.d / 2 + 0.034);
  },

  stool(k, o) {
    const r = Math.min(o.w, o.d) / 2, metal = k.mat('#aeb7c2', 0.28, { metalness: 0.75 });
    k.add(lathe([[0, 0], [r * 0.9, 0.004], [r * 0.99, 0.03], [r * 0.96, 0.055], [r * 0.7, 0.074], [0, 0.075]]), k.mat(o.rgb, 0.45), 0, o.h - 0.075);
    k.add(new THREE.TorusGeometry(r * 0.93, 0.011, 12, 44), metal, 0, o.h - 0.072).rotation.x = Math.PI / 2;
    k.legs(r * 0.5, r * 0.5, o.h - 0.07, r * 0.18, 0.014, metal);
    k.add(new THREE.TorusGeometry(r * 0.86, 0.009, 10, 44), metal, 0, o.h * 0.34).rotation.x = Math.PI / 2;
  },

  table(k, o) {
    const wood = k.mat(o.rgb, 0.75), dark = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.62), 0.8);
    k.add(slab(o.w, o.d, 0.042, 0.13), wood, 0, o.h - 0.042);
    k.box(o.w * 0.8, 0.07, o.d * 0.7, 0.012, dark, 0, o.h - 0.075, 0);
    k.legs(o.w / 2 - 0.15, o.d / 2 - 0.14, o.h - 0.05, 0.06, 0.03, wood);
  },

  coffee_table(k, o) {
    const wood = k.mat(o.rgb, 0.75), dark = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.62), 0.8);
    k.add(slab(o.w, o.d, 0.036, o.d / 2), wood, 0, o.h - 0.036);
    k.add(slab(o.w * 0.66, o.d * 0.5, 0.018, o.d / 4), dark, 0, o.h * 0.4);
    k.legs(o.w * 0.31, o.d * 0.24, o.h - 0.036, 0.055, 0.021, wood);
  },

  desk(k, o) {
    const wood = k.mat(o.rgb, 0.75), dark = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.62), 0.8);
    const brass = k.mat(BRASS, 0.3, { metalness: 0.7 }), pw = o.w * 0.28, ph = o.h - 0.16, x = o.w / 2 - pw / 2 - 0.05;
    k.add(slab(o.w, o.d, 0.038, 0.05), wood, 0, o.h - 0.038);
    k.box(pw, ph, o.d * 0.84, 0.015, dark, x, 0.12 + ph / 2, -0.01);
    for (let i = 0; i < 3; i++) {
      const y = 0.12 + ph * (i + 0.5) / 3;
      k.box(pw * 0.9, ph / 3 - 0.018, 0.02, 0.008, wood, x, y, o.d * 0.42 - 0.005);
      k.add(new THREE.SphereGeometry(0.013, 16, 12), brass, x, y, o.d * 0.42 + 0.014);
    }
    k.box(o.w * 0.62, o.h * 0.34, 0.018, 0.006, dark, -o.w * 0.12, o.h * 0.78, -o.d * 0.38);
    k.legs(o.w / 2 - 0.1, o.d / 2 - 0.1, o.h - 0.036, 0.04, 0.025, wood);
  },

  /** An easel with a canvas, which the robot fills stroke by stroke. holotank/tools.py knows where the canvas is. */
  canvas(k, o) {
    const wood = k.mat(o.rgb, 0.6), dark = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.6), 0.6);
    const w = Math.min(o.w * 0.92, o.h * 2 / 3), h = w * 0.75, low = o.h * 0.37;
    const zTop = -o.d * 0.07, zFoot = o.d * 0.36, slope = (zFoot - zTop) / o.h, front = y => zFoot - slope * y;
    for (const s of [-1, 1]) k.rod(V(s * o.w * 0.45, 0, zFoot), V(s * 0.05, o.h, zTop), 0.02, 0.016, wood);
    k.rod(V(0, 0, -o.d * 0.47), V(0, o.h * 0.94, zTop - 0.02), 0.02, 0.016, wood);
    k.rod(V(0, low - 0.1, front(low - 0.1)), V(0, o.h, zTop), 0.016, 0.016, wood);
    const cross = o.w * 0.45 - (o.w * 0.45 - 0.05) * (low - 0.06) / o.h;
    k.box(cross * 2, 0.03, 0.025, 0.008, dark, 0, low - 0.06, front(low - 0.06));
    const board = new THREE.Group();        // leans back with the legs
    board.position.set(0, low, front(low) + 0.03);
    board.rotation.x = -Math.atan(slope);
    k.group.add(board);
    board.add(k.box(w * 0.8, 0.03, 0.09, 0.008, dark, 0, -0.016, 0.012), k.box(w, h, 0.028, 0.004, k.mat('#efe8d8', 0.95), 0, h / 2, 0));
    board.add(k.box(0.07, 0.05, 0.05, 0.01, dark, 0, h + 0.022, 0));

    const W = 1024, H = 768, page = Object.assign(document.createElement('canvas'), { width: W, height: H }), g = page.getContext('2d');
    const blank = '#fbf8f0';
    g.fillStyle = blank;
    g.fillRect(0, 0, W, H);
    const map = new THREE.CanvasTexture(page);
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 8;
    board.add(k.add(new THREE.PlaneGeometry(w - 0.006, h - 0.006), k.mat('#ffffff', 0.9, { map }), 0, h / 2, 0.0146));

    let shown = null, fresh = null, began = 0;
    k.show = async o => {
      const key = o.picture?.key ?? '', first = shown === null;
      if (key === shown) return;
      shown = key;
      began = performance.now();      // by the clock, to keep up with the robot however slowly the page draws
      const next = Object.assign(document.createElement('canvas'), { width: W, height: H }), n = next.getContext('2d');
      n.fillStyle = blank;
      n.fillRect(0, 0, W, H);
      try {
        if (key) n.drawImage(await rasterise(o.picture.art, W, H, 'xMidYMid meet'), 0, 0, W, H);
      } catch (error) {
        console.warn(`Could not draw the picture on ${o.id}`, error);
      }
      if (shown !== key) return;      // it has changed again in the meantime
      fresh = next;
      if (first) finish();
    };
    const finish = () => {
      g.drawImage(fresh, 0, 0);
      fresh = null;
      map.needsUpdate = true;
    };
    k.tick = () => {
      if (!fresh) return;
      const part = (performance.now() - began) / 1000 / PAINTING;
      if (part >= 1) return finish();
      const { row, along } = brushAt(part), band = H / STROKES;
      g.save();
      g.beginPath();
      for (let i = 0; i <= row; i++) {
        const long = i < row ? W + band * 2 : W * along + band;
        g.roundRect(i % 2 ? W + band - long : -band, i * band - 4, long, band + 8, band / 2);
      }
      g.clip();
      g.drawImage(fresh, 0, 0);
      g.restore();
      map.needsUpdate = true;
    };
  },

  /** Something the robot designs. It starts as an empty grid, in which it is built piece by piece, and later one version out of the next. */
  creation(k, o) {
    const grid = k.add(new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0), gridMaterial(k.plane), 0, 0.015), { power, sides, cell } = grid.material.uniforms;
    const figure = new THREE.Group();
    grid.renderOrder = 3;
    k.group.add(figure);
    let last = null, form = null, melted = null, grow = null, began = 0, seconds = 1, failed = false, light = 0, then = performance.now();
    const clear = () => {
      for (const part of [...figure.children]) {
        part.removeFromParent();
        part.geometry.dispose();
        part.material.dispose();
      }
    };
    const fit = () => {
      figure.scale.setScalar(form ? last.h / form.size[1] : 1);
    };
    /** Show what the code builds, which takes a moment to find out. */
    const build = async (o, first) => {
      const before = form;
      try {
        const next = await model(o.shape.code);
        if (last.form !== o.form) return;       // it has changed again
        [form, failed] = [next, false];
      } catch (error) {
        failed = !form && !melted;
        return console.warn(`An object could not be shown. ${error.message}`);
      }
      grow?.(1);
      const parts = meshes(form, (...look) => k.mat(...look)), old = melted, size = old?.scale.x;
      if (old) k.group.add(old);      // it makes way while the new one grows
      clear();
      for (const part of parts) part.frustumCulled = false;       // the outline changes while it grows
      if (parts.length) figure.add(...parts);
      fit();
      if (first) return;
      const rise = growing(form, parts, before);
      melted = null;
      grow = part => {
        rise(part);
        old?.scale.setScalar(size * Math.max(1e-4, 1 - part * 1.6));
        if (old?.parent && part > 0.6) {
          old.removeFromParent();
          old.geometry.dispose();
          old.material.dispose();
        }
      };
      [began, seconds] = [performance.now(), o.seconds ?? 4];
      grow(0);
    };
    k.show = o => {
      const first = !last, fresh = o.form && o.form !== last?.form;
      last = o;
      if (fresh && o.shape.code) build(o, first);
      else if (fresh) {       // from before it could write code
        clear();
        melted = new THREE.Mesh(melt(o.shape), k.mat('#ffffff', 0.72, { vertexColors: true }));
        figure.add(melted);
        form = null;
      }
      fit();
      if (melted && o.shape.box) {
        const [x0, y0, z0, x1, y1, z1] = o.shape.box, s = o.h / (y1 - y0);
        melted.scale.setScalar(s);
        melted.position.set(-(x0 + x1) / 2 * s, -y0 * s, -(z0 + z1) / 2 * s);
      }
    };
    k.tick = () => {
      const now = performance.now(), dt = Math.min(0.1, (now - then) / 1000), on = !last.form || failed || k.creating || Boolean(grow);
      then = now;
      const [w, h, d] = last.form ? [last.w * 1.06, last.h * 1.03, last.d * 1.06] : [last.w, last.h, last.d];
      if (light < 0.01) {       // it opens around the object as it is now
        sides.value.set(w, h, d);
        const long = Math.max(w, h, d);
        cell.value = Math.min(long / 6, Math.max(long / 14, Math.min(w, h, d) / 3));      // closer together for something tall or flat
      } else sides.value.lerp(V(w, h, d), 1 - Math.exp(-3 * dt));
      light = damp(light, on ? 1 : 0, on ? 4 : 2.5, dt);
      grid.visible = light > 0.01;
      grid.scale.copy(sides.value);
      power.value = light * (0.88 + 0.12 * Math.sin(now / 400));
      if (!grow) return;
      const part = (now - began) / 1000 / seconds;
      grow(Math.min(1, part));
      if (part >= 1) grow = null;
    };
  },

  bookcase(k, o) {
    const wood = k.mat(o.rgb, 0.75), dark = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.5), 0.7), t = 0.028, random = randomFor(o.id);
    const foot = 0.09, levels = Math.max(2, Math.round((o.h - foot) / 0.37)), step = (o.h - foot - t) / levels, inner = o.w - 2 * t;
    for (const s of [-1, 1]) k.box(t, o.h - foot, o.d, 0.008, wood, s * (o.w / 2 - t / 2), foot + (o.h - foot) / 2, 0);
    k.box(inner, o.h - foot - 0.01, 0.012, 0.003, dark, 0, foot + (o.h - foot) / 2, -o.d / 2 + 0.01);
    k.legs(o.w / 2 - 0.09, o.d / 2 - 0.07, foot + 0.01, 0.02, 0.019, wood);
    const covers = ['#d9412f', '#1f938c', '#d9a21b', '#f3e6c8', '#22386b', '#c4623e', '#3f9d54'].map(c => k.mat(c, 0.75));
    for (let i = 0; i <= levels; i++) {
      const y = foot + step * i;
      k.box(inner + 0.004, t, o.d - 0.004, 0.006, wood, 0, y + t / 2, 0);
      if (i === levels) break;
      const end = inner * (0.35 + random() * 0.35), side = random() < 0.5 ? 1 : -1;
      let x = 0.012;
      while (x < end) {
        const w = 0.024 + random() * 0.03, h = (step - t) * (0.6 + random() * 0.28), d = o.d * (0.55 + random() * 0.15);
        k.box(w - 0.002, h, d, 0.004, covers[Math.floor(random() * covers.length)], side * (x + w / 2 - inner / 2), y + t + h / 2, -0.03);
        x += w;
      }
      const r = Math.min(0.07, (inner - end) / 3, (step - t) * 0.3), px = side * (inner / 2 - r * 1.6);
      k.add(i % 2 ? new THREE.SphereGeometry(r, 28, 20) : new THREE.ConeGeometry(r, r * 2.1, 28), covers[Math.floor(random() * covers.length)], px, y + t + r * (i % 2 ? 1 : 1.05), 0);
    }
  },

  floor_lamp(k, o) {
    const r = Math.min(o.w, o.d) / 2, brass = k.mat(BRASS, 0.3, { metalness: 0.7 }), sh = o.h * 0.2;
    k.add(new THREE.CylinderGeometry(r * 0.66, r * 0.72, 0.024, 40), k.mat(IRON, 0.5), 0, 0.012);
    k.rod(V(0, 0.02, 0), V(0, o.h - sh * 0.5, 0), 0.012, 0.01, brass);
    k.add(new THREE.CylinderGeometry(r * 0.72, r * 0.98, sh, 48, 1, true), k.glow(o.rgb, 0.85, { side: THREE.DoubleSide }), 0, o.h - sh / 2 - 0.01);
    for (const [y, q] of [[o.h - 0.01, 0.72], [o.h - sh - 0.01, 0.98]]) k.add(new THREE.TorusGeometry(r * q, 0.005, 8, 48), brass, 0, y).rotation.x = Math.PI / 2;
    k.add(new THREE.SphereGeometry(0.036, 20, 14), k.glow('#fff4de', 2), 0, o.h - sh * 0.55);
    k.bulb = o.h - sh * 0.6;
  },

  table_lamp(k, o) {
    const r = Math.min(o.w, o.d) / 2, brass = k.mat(BRASS, 0.3, { metalness: 0.7 }), b = o.h * 0.5, sh = o.h * 0.42;
    k.add(lathe([[0, 0], [r * 0.5, 0], [r * 0.52, b * 0.05], [r * 0.4, b * 0.12], [r * 0.62, b * 0.42], [r * 0.4, b * 0.74], [r * 0.13, b * 0.92], [0, b]]), k.mat('#4a5a6e', 0.3));
    k.rod(V(0, b * 0.9, 0), V(0, o.h - sh * 0.3, 0), 0.008, 0.008, brass);
    k.add(new THREE.CylinderGeometry(r * 0.56, r * 0.98, sh, 44, 1, true), k.glow(o.rgb, 0.85, { side: THREE.DoubleSide }), 0, o.h - sh / 2);
    k.add(new THREE.SphereGeometry(0.026, 18, 12), k.glow('#fff4de', 2), 0, o.h - sh * 0.6);
    k.bulb = o.h - sh * 0.6;
  },

  lantern(k, o) {
    const r = Math.min(o.w, o.d) / 2, iron = k.mat(IRON, 0.45, { metalness: 0.4 }), body = o.h * 0.62;
    k.add(new THREE.CylinderGeometry(r * 0.88, r * 0.96, o.h * 0.09, 32), iron, 0, o.h * 0.045);
    k.add(new THREE.CylinderGeometry(r * 0.66, r * 0.66, body - o.h * 0.08, 32, 1, true),
      k.mat('#bfe0ff', 0.1, { transparent: true, opacity: 0.2, side: THREE.DoubleSide, depthWrite: false }), 0, o.h * 0.05 + body / 2);
    for (let i = 0; i < 4; i++) {
      const a = Math.PI / 4 + i * Math.PI / 2, x = Math.cos(a) * r * 0.76, z = Math.sin(a) * r * 0.76;
      k.rod(V(x, o.h * 0.08, z), V(x, body + o.h * 0.03, z), 0.006, 0.006, iron);
    }
    k.add(new THREE.CylinderGeometry(r * 0.3, r * 0.95, o.h * 0.13, 32), iron, 0, body + o.h * 0.09);
    k.add(new THREE.CylinderGeometry(r * 0.22, r * 0.26, o.h * 0.05, 24), iron, 0, body + o.h * 0.175);
    k.add(new THREE.TorusGeometry(o.h * 0.085, 0.005, 10, 32), iron, 0, o.h - o.h * 0.095);
    k.add(new THREE.CylinderGeometry(r * 0.2, r * 0.22, o.h * 0.14, 20), k.mat(CREAM, 0.6), 0, o.h * 0.15);
    k.add(lathe([[0, 0], [r * 0.25, o.h * 0.055], [r * 0.14, o.h * 0.15], [0, o.h * 0.25]], 24), k.flame(o.rgb), 0, o.h * 0.225);
    k.bulb = o.h * 0.34;
  },

  rug(k, o) {
    const main = k.mat(o.rgb, 0.95), cream = k.mat(CREAM, 0.95), deep = k.mat(new THREE.Color(o.rgb).multiplyScalar(0.6), 0.95), m = Math.min(o.w, o.d);
    [[1, main, 0.6], [0.88, cream, 0.72], [0.82, deep, 0.84], [0.62, main, 0.93]].forEach(([, mat, t], i) => {
      const inset = m * [0, 0.055, 0.085, 0.2][i];
      k.add(slab(o.w - inset * 2, o.d - inset * 2, o.h * t, 0.07), mat);
    });
    k.add(slab(m * 0.3, m * 0.3, o.h, m * 0.15), cream);
  },

  potted_plant(k, o) {
    const r = Math.min(o.w, o.d) / 2, ph = o.h * 0.3, random = randomFor(o.id);
    k.add(lathe([[0, 0], [r * 0.42, 0], [r * 0.46, ph * 0.06], [r * 0.6, ph * 0.86], [r * 0.64, ph * 0.9], [r * 0.64, ph], [r * 0.55, ph], [r * 0.52, ph * 0.86], [0, ph * 0.86]]), k.mat(o.rgb, 0.75));
    const greens = ['#2f7d46', '#3f9d54', '#58b368'].map(c => k.mat(c, 0.55, { side: THREE.DoubleSide })), stem = k.mat('#4a7a3a', 0.7);
    const leaf = new THREE.SphereGeometry(1, 16, 10).translate(0, 0, 0.9);
    for (let i = 0; i < 17; i++) {
      const a = i * 2.4, high = (i + 0.5) / 17, y = ph + (o.h - ph) * (0.22 + 0.68 * high), out = r * (0.5 - 0.36 * high) * (0.85 + random() * 0.3);
      const tip = V(Math.sin(a) * out, y, Math.cos(a) * out), size = r * (0.42 - 0.13 * high);
      k.rod(V(0, ph * 0.84, 0), tip, 0.006, 0.003, stem);
      const m = k.add(leaf, greens[i % 3], tip.x, tip.y, tip.z);
      m.scale.set(size * 0.56, size * 0.06, size);
      m.rotation.set(0.35 - high * 1.15, a, 0, 'YXZ');
    }
  },

  book(k, o) {
    const cover = k.mat(o.rgb, 0.6), t = o.h * 0.13;
    k.box(o.w - 0.012, o.h - 2 * t, o.d - 0.016, 0.003, k.mat('#efe4cb', 0.95), 0.002, o.h / 2, 0);
    for (const y of [t / 2, o.h - t / 2]) k.box(o.w, t, o.d, 0.003, cover, 0, y, 0);
    k.box(t, o.h, o.d, 0.003, cover, -o.w / 2 + t / 2, o.h / 2, 0);
    const map = new THREE.CanvasTexture(titlePage(o));
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 8;
    k.add(new THREE.PlaneGeometry(o.w * 0.96, o.d * 0.96).rotateX(-Math.PI / 2), k.mat('#ffffff', 0.6, { map }), 0, o.h + 0.0008, 0);
  },

  vase(k, o) {
    const r = Math.min(o.w, o.d) / 2, h = o.h * 0.58, random = randomFor(o.id);
    k.add(lathe([[0, 0], [r * 0.55, 0], [r * 0.96, h * 0.34], [r * 0.8, h * 0.62], [r * 0.34, h * 0.86], [r * 0.46, h], [r * 0.36, h * 0.98], [r * 0.26, h * 0.86], [0, h * 0.8]]), k.mat(o.rgb, 0.22));
    const stem = k.mat('#4a7a3a', 0.7);
    ['#f7cf3d', '#ff6b57', '#f4f1ea'].forEach((c, i) => {
      const a = i * 2.1 + random(), size = r * 0.24, top = V(Math.sin(a) * r * 0.62, o.h * (0.98 - i * 0.07) - size, Math.cos(a) * r * 0.62);
      k.rod(V(0, h * 0.82, 0), top, 0.004, 0.003, stem);
      k.add(new THREE.IcosahedronGeometry(size, 2), k.mat(c, 0.8), top.x, top.y, top.z);
    });
  },

  picture_frame(k, o) {
    const frame = k.mat(o.rgb, 0.45), t = Math.min(o.w, o.h) * 0.07;
    for (const s of [-1, 1]) {
      k.box(o.w, t, o.d, 0.008, frame, 0, o.h / 2 + s * (o.h / 2 - t / 2), 0);
      k.box(t, o.h - t, o.d, 0.008, frame, s * (o.w / 2 - t / 2), o.h / 2, 0);
    }
    const map = new THREE.CanvasTexture(artwork(o));
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 8;
    if (o.picture?.kind === 'art' || o.picture?.kind === 'pattern') fillFrame(map, o);
    k.add(new THREE.BoxGeometry(o.w - t, o.h - t, o.d * 0.5), k.mat('#ffffff', 0.85, { map }), 0, o.h / 2, -o.d * 0.2);
  },

  /** A painted board. The letters appear as the robot writes them. */
  sign(k, o) {
    const board = k.mat(o.rgb, 0.55), brass = k.mat(BRASS, 0.3, { metalness: 0.7 }), bright = luminance(o.rgb) > 0.45;
    const ink = bright ? '#1d2733' : '#fbf4e2', edge = Math.min(o.w, o.h) * 0.05;
    k.box(o.w, o.h, o.d * 0.8, 0.03, board, 0, o.h / 2, -o.d * 0.1);
    const page = document.createElement('canvas');
    page.width = 1024;
    page.height = Math.round(1024 * o.h / o.w);
    const g = page.getContext('2d'), map = new THREE.CanvasTexture(page);
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 16;
    k.add(new THREE.PlaneGeometry(o.w, o.h), k.mat('#ffffff', 0.6, { map, transparent: true }), 0, o.h / 2, o.d * 0.3 + 0.002);
    const line = k.mat(ink, 0.6), z = o.d * 0.3;
    for (const s of [-1, 1]) {
      k.box(o.w - edge * 2, 0.006, 0.004, 0.001, line, 0, o.h / 2 + s * (o.h / 2 - edge), z);
      k.box(0.006, o.h - edge * 2, 0.004, 0.001, line, s * (o.w / 2 - edge), o.h / 2, z);
      k.add(new THREE.SphereGeometry(0.011, 16, 10), brass, s * (o.w / 2 - edge * 2), o.h - edge * 2, z).scale.z = 0.5;
    }
    let shown = null, began = null;
    const draw = part => {
      write(g, shown, ink, part);
      map.needsUpdate = true;
    };
    k.show = o => {
      const text = o.text ?? '', first = shown === null;
      if (text === shown) return;
      shown = text;
      began = first ? null : performance.now();     // by the clock, to keep up with the robot however slowly the page draws
      if (first) draw(1);
    };
    k.tick = () => {
      if (began === null) return;
      const part = (performance.now() - began) / 1000 / WRITING;
      draw(part);
      if (part >= 1) began = null;
    };
  },

  /** Silvery glass. It shows no reflection here: only the robot sees that, when it uses the mirror. */
  mirror(k, o) {
    const frame = k.mat(o.rgb, 0.35, { metalness: 0.45 }), t = Math.min(o.w, o.h) * 0.07;
    for (const s of [-1, 1]) {
      k.box(o.w, t, o.d, 0.01, frame, 0, o.h / 2 + s * (o.h / 2 - t / 2), 0);
      k.box(t, o.h - t, o.d, 0.01, frame, s * (o.w / 2 - t / 2), o.h / 2, 0);
    }
    const page = document.createElement('canvas'), high = page.height = 512, wide = page.width = Math.max(64, Math.min(2048, Math.round(high * o.w / o.h)));
    const g = page.getContext('2d'), silver = g.createLinearGradient(0, 0, 0, high);
    [[0, '#dfe9f0'], [0.55, '#a9bccb'], [1, '#7f95a8']].forEach(([at, color]) => silver.addColorStop(at, color));
    g.fillStyle = silver;
    g.fillRect(0, 0, wide, high);
    g.fillStyle = 'rgba(255, 255, 255, 0.28)';
    for (const [from, broad] of [[0.5, 0.16], [0.74, 0.05]]) {       // two streaks of light across the glass
      const x = from * (wide + high * 0.5);
      g.beginPath();
      [[x, 0], [x + broad * high, 0], [x + (broad - 0.5) * high, high], [x - 0.5 * high, high]].forEach(p => g.lineTo(...p));
      g.fill();
    }
    const map = new THREE.CanvasTexture(page);
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 8;
    k.add(new THREE.BoxGeometry(o.w - t, o.h - t, o.d * 0.5), k.mat('#ffffff', 0.12, { map, metalness: 0.25, emissive: '#ffffff', emissiveMap: map, emissiveIntensity: 0.16 }), 0, o.h / 2, -o.d * 0.2);
  },

  clock(k, o) {
    const r = Math.min(o.w, o.h) / 2, y = o.h / 2, dark = k.mat(IRON, 0.5), rim = k.mat(o.rgb, 0.35), hand = k.mat('#d9412f', 0.5);
    k.add(new THREE.CylinderGeometry(r * 0.94, r * 0.94, o.d * 0.7, 56), k.mat(CREAM, 0.7), 0, y, -o.d * 0.12).rotation.x = Math.PI / 2;
    k.add(new THREE.TorusGeometry(r * 0.93, r * 0.07, 16, 64), rim, 0, y, 0);
    for (let i = 0; i < 12; i++) {
      const a = i * Math.PI / 6, long = i % 3 ? 0.07 : 0.13;
      k.box(r * 0.03, r * long, 0.004, 0.001, dark, Math.sin(a) * r * 0.74, y + Math.cos(a) * r * 0.74, o.d * 0.24).rotation.z = -a;
    }
    const hands = [[0.46, 0.055, dark], [0.68, 0.036, dark], [0.72, 0.014, hand]].map(([long, wide, m], i) => {
      const g = new THREE.Group();
      g.position.set(0, y, o.d * (0.28 + i * 0.05));
      const part = k.box(r * wide, r * long, 0.004, 0.001, m, 0, r * long * 0.42, 0);
      g.add(part);
      k.group.add(g);
      return g;
    });
    k.add(new THREE.SphereGeometry(r * 0.05, 16, 12), rim, 0, y, o.d * 0.4);
    k.tick = () => {
      const now = new Date(), s = now.getSeconds(), m = now.getMinutes() + s / 60;
      [((now.getHours() % 12) + m / 60) / 12, m / 60, s / 60].forEach((turn, i) => { hands[i].rotation.z = -turn * Math.PI * 2; });
    };
  },
};

/** A small mid-century print for picture frames. */
function artwork(o) {
  const random = randomFor(o.id), c = document.createElement('canvas');
  c.width = o.picture?.kind === 'art' ? 1024 : 512;
  c.height = Math.max(64, Math.round(c.width * o.h / o.w));
  const g = c.getContext('2d'), W = c.width, H = c.height, pick = list => list[Math.floor(random() * list.length)];
  const colours = ['#d9412f', '#1f938c', '#d9a21b', '#22386b', '#ff6b57', '#79bdf0'];
  g.fillStyle = CREAM;
  g.fillRect(0, 0, W, H);
  const sunny = random() < 0.5, kind = o.picture?.kind ?? (sunny ? 'sunburst' : 'shapes');
  if (kind === 'art' || kind === 'pattern') return c;      // drawn by fillFrame
  if (kind === 'sunburst') {
    const x = W * (0.35 + random() * 0.3), y = H * 0.45;
    g.fillStyle = '#d9a21b';
    for (let i = 0; i < 28; i++) {
      const a = i * Math.PI / 14;
      g.beginPath();
      g.moveTo(x, y);
      g.lineTo(x + Math.cos(a) * W, y + Math.sin(a) * W);
      g.lineTo(x + Math.cos(a + 0.09) * W, y + Math.sin(a + 0.09) * W);
      g.fill();
    }
    g.fillStyle = '#d9412f';
    g.beginPath();
    g.arc(x, y, H * 0.2, 0, 7);
    g.fill();
    ['#1f938c', '#22386b'].forEach((colour, i) => {
      g.fillStyle = colour;
      g.beginPath();
      g.moveTo(0, H);
      for (let q = 0; q <= W; q += 8) g.lineTo(q, H * (0.68 + i * 0.14) + Math.sin(q / W * 5 + i * 2 + random() * 0.01) * H * 0.08);
      g.lineTo(W, H);
      g.fill();
    });
  } else {
    g.globalCompositeOperation = 'multiply';
    for (let i = 0; i < 9; i++) {
      const x = W * (0.12 + random() * 0.76), y = H * (0.12 + random() * 0.76), r = H * (0.08 + random() * 0.17);
      g.fillStyle = g.strokeStyle = pick(colours);
      g.lineWidth = r * 0.3;
      g.beginPath();
      if (i % 3 === 0) { g.arc(x, y, r, 0, 7); g.stroke(); } else { g.arc(x, y, r, random() * 6, i % 3 === 1 ? 7 + random() * 6 : 3.6); g.fill(); }
    }
  }
  return c;
}

/** A soft dark patch, invisible on the black floor, that grounds furniture on paint and rugs. */
const shade = (() => {
  const c = Object.assign(document.createElement('canvas'), { width: 128, height: 128 }), g = c.getContext('2d');
  g.filter = 'blur(9px)';
  g.fillStyle = '#000';
  g.fillRect(24, 24, 80, 80);
  return new THREE.CanvasTexture(c);
})();
const patch = new THREE.PlaneGeometry(1.6, 1.6).rotateX(-Math.PI / 2);  // the dark part is 80/128 of it, one unit wide

/** The empty grid that the robot's own designs come out of: a box of light, with lines like those of the room. */
const gridMaterial = plane => new THREE.ShaderMaterial({
  transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, clipping: true, clippingPlanes: [plane],
  uniforms: { power: { value: 0 }, sides: { value: V(1, 1, 1) }, cell: { value: 1 } },
  vertexShader: `
    #include <clipping_planes_pars_vertex>
    uniform vec3 sides;
    varying vec2 vMetres, vInside;      // where on this side of the box, and how far from its edges
    void main() {
      #include <begin_vertex>
      #include <project_vertex>
      #include <clipping_planes_vertex>
      vec3 at = position * sides, inside = sides * 0.5;
      vec3 side = abs(normal);
      vMetres = side.x > 0.5 ? at.zy : side.y > 0.5 ? at.xz : at.xy;
      vInside = side.x > 0.5 ? inside.zy : side.y > 0.5 ? inside.xz : inside.xy;
      if (side.y < 0.5) vMetres.y -= inside.y;
    }`,
  fragmentShader: `
    #include <clipping_planes_pars_fragment>
    uniform float power, cell;
    varying vec2 vMetres, vInside;
    void main() {
      #include <clipping_planes_fragment>
      vec2 at = vMetres / cell, px = fwidth(at), toLine = abs(fract(at + 0.5) - 0.5);
      vec2 core = (1.0 - smoothstep(vec2(0.02), vec2(0.02) + px * 1.3, toLine)) * clamp(0.08 / px, 0.25, 1.0);
      vec2 toEdge = (vInside - abs(vMetres)) / cell;
      vec3 colour = vec3(0.05, 0.42, 1.0) * max(core.x, core.y) * 0.75 + vec3(0.0, 0.16, 0.55) * max(exp(-toLine.x * 9.0), exp(-toLine.y * 9.0)) * 0.4;
      colour += vec3(0.15, 0.55, 1.0) * exp(-min(toEdge.x, toEdge.y) * 7.5) + vec3(0.0, 0.03, 0.1);
      gl_FragColor = vec4(colour * power, 1.0);
    }`,
});

/** One object on show, including how it appears, glides when moved, and dissolves. */
class Thing extends THREE.Group {
  constructor(o, appear) {
    super();
    this.plane = new THREE.Plane(V(0, -1, 0), 1e3);
    this.scan = new THREE.Plane(V(0, -1, 0), 1e3);
    this.kit = new Kit(this, this.plane);
    BUILD[o.kind](this.kit, o);
    this.shown = appear ? 0 : 1;
    this.leaving = false;
    this.level = appear || !o.lit ? 0 : 1;
    this.set(o);
    this.settle();
    if (!o.on && !o.wall && o.h > 0.05) {
      this.shadow = new THREE.Mesh(patch, new THREE.MeshBasicMaterial({ map: shade, transparent: true, depthWrite: false }));
      this.shadow.scale.set(o.w, 1, o.d);
      this.shadow.position.y = 0.014;
      this.shadow.renderOrder = 1;
      this.add(this.shadow);
    }
    if (appear) this.addWires();
  }

  set(o) {
    this.o = o;
    this.goal = V(o.x, o.z, -o.y);
    this.turn = turnFor(o.heading);
    this.kit.show?.(o);
    this.shadow?.scale.set(o.w, 1, o.d);
  }

  /** Everything it is made of, apart from what is only there for show. */
  get parts() {
    const found = [];
    this.traverse(m => { if (m.isMesh && m !== this.shadow && m.material !== this.wire) found.push(m); });
    return found;
  }

  settle() {
    this.position.copy(this.goal);
    this.rotation.y = this.turn;
  }

  addWires() {
    if (this.wires) return;
    this.wire = new THREE.MeshBasicMaterial({ color: 0x1f8fff, wireframe: true, transparent: true, depthWrite: false,
      blending: THREE.AdditiveBlending, clippingPlanes: [this.scan] });
    this.wires = this.parts.filter(part => !part.material.isShaderMaterial).map(part => {     // an empty grid is lines already
      const m = new THREE.Mesh(part.geometry, this.wire);
      part.add(m);
      return m;
    });
  }

  dropWires() {
    this.wires?.forEach(m => m.removeFromParent());
    this.wire?.dispose();
    this.wires = this.wire = null;
  }

  leave() {
    this.leaving = true;
    this.addWires();
  }

  update(dt) {
    this.position.lerp(this.goal, 1 - Math.exp(-6 * dt));
    const turn = Math.atan2(Math.sin(this.turn - this.rotation.y), Math.cos(this.turn - this.rotation.y));
    this.rotation.y += turn * (1 - Math.exp(-6 * dt));
    this.shown = clamp01(this.shown + (this.leaving ? -dt / 1.1 : dt / 1.5));
    if (this.wires) {
      const k = this.shown, base = this.position.y, h = this.o.h + 0.01;
      this.scan.constant = base + h * clamp01(k / 0.3);
      this.plane.constant = k >= 1 ? 1e3 : base - 0.001 + h * clamp01((k - 0.3) / 0.6);
      this.wire.opacity = 0.32 * clamp01((1 - k) / 0.12);
      if (k >= 1) this.dropWires();
    }
    this.level = damp(this.level, this.o.lit && !this.leaving && this.shown > 0.85 ? 1 : 0, 12, dt);
    for (const [material, strength, vanishes] of this.kit.glows) {
      material.emissiveIntensity = strength * this.level;
      if (vanishes) material.visible = this.level > 0.05;
    }
    this.kit.tick?.();
    if (this.shadow) this.shadow.material.opacity = 0.42 * this.shown;
  }

  get gone() { return this.leaving && this.shown <= 0; }

  dispose() {
    this.dropWires();
    this.shadow?.material.dispose();
    for (const m of this.parts) {
      m.geometry.dispose();
      m.material.map?.dispose();
      m.material.dispose();
    }
    this.removeFromParent();
  }
}

const coneMaterial = {
  transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending,
  vertexShader: `
    varying vec3 vWorld; varying vec3 vN; varying float vDown;
    void main() {
      vec4 w = modelMatrix * vec4(position, 1.0);
      vWorld = w.xyz;
      vN = normalize(mat3(transpose(inverse(modelMatrix))) * normal);
      vDown = 0.5 - position.y;
      gl_Position = projectionMatrix * viewMatrix * w;
    }`,
  fragmentShader: `
    uniform vec3 colour; uniform float level;
    varying vec3 vWorld; varying vec3 vN; varying float vDown;
    void main() {
      if (vWorld.y < 0.004 || abs(vWorld.x) > ${HALF.toFixed(1)} || abs(vWorld.z) > ${HALF.toFixed(1)}) discard;
      float facing = abs(dot(normalize(vN), normalize(cameraPosition - vWorld)));
      float a = pow(facing, 1.6) * mix(0.42, 0.1, smoothstep(0.0, 0.66, vDown));
      gl_FragColor = vec4(colour, a * level);
    }`,
};

/** A cone of light from a point on the ceiling to a point on the floor. */
class Beam extends THREE.Group {
  constructor(o) {
    super();
    this.uniforms = { colour: { value: new THREE.Color() }, level: { value: 0 } };
    this.cone = new THREE.Mesh(new THREE.CylinderGeometry(0, 1, 1, 72, 1, true), new THREE.ShaderMaterial({ ...coneMaterial, uniforms: this.uniforms }));
    this.cone.renderOrder = 5;
    this.add(this.cone);
    this.level = 0;
    this.leaving = false;
    this.set(o);
    this.settle();
  }

  set(o) {
    this.o = o;
    this.goal = [V(o.x, HEIGHT, -o.y), V(o.tx, 0, -o.ty), o.w / 2];
  }

  settle() { [this.from, this.to, this.wide] = [this.goal[0].clone(), this.goal[1].clone(), this.goal[2]]; }

  update(dt) {
    const k = 1 - Math.exp(-5 * dt);
    this.from.lerp(this.goal[0], k);
    this.to.lerp(this.goal[1], k);
    this.wide += (this.goal[2] - this.wide) * k;
    this.level = damp(this.level, this.o.lit && !this.leaving ? 1 : 0, 5, dt);
    this.dir = this.to.clone().sub(this.from);
    const long = this.dir.length(), past = 1.5;  // runs on below the floor, so slanted beams end cleanly
    this.dir.normalize();
    this.angle = Math.atan(this.wide / long);
    this.cone.position.copy(this.from).addScaledVector(this.dir, long * past / 2);
    this.cone.quaternion.setFromUnitVectors(UP, this.dir.clone().negate());
    this.cone.scale.set(this.wide * past, long * past, this.wide * past);
    this.uniforms.colour.value.set(this.o.rgb).convertLinearToSRGB();
    this.uniforms.level.value = this.level;
    this.visible = this.level > 0.002;
  }

  get gone() { return this.leaving && this.level < 0.01; }

  dispose() {
    this.cone.geometry.dispose();
    this.cone.material.dispose();
    this.removeFromParent();
  }
}

export class Objects extends THREE.Group {
  constructor(room) {
    super();
    this.room = room;
    this.things = new Map();
    this.pictures = {};       // drawings by key, for picture frames and canvases
    this.forms = {};          // the shapes of the robot's own designs by key
    this.creating = null;     // id of the one it is working on
    this.seconds = 4;         // how long building that takes
    this.going = [];
    // A fixed set of lights that are moved to where they're needed: adding real ones would stall the picture.
    this.lamps = Array.from({ length: MAX_LAMPS }, () => new THREE.PointLight(0xffffff, 0, 7, 2));
    this.spots = Array.from({ length: MAX_SPOTS }, () => new THREE.SpotLight(0xffffff, 0, 0, 0.3, 0.5, 2));
    this.add(...this.lamps, ...this.spots, ...this.spots.map(s => s.target));
  }

  sync(list, animate) {
    const key = JSON.stringify(list);
    if (key === this.key) return;
    this.key = key;
    const ids = new Set(list.map(o => o.id));
    for (const [id, thing] of this.things) {
      if (ids.has(id)) continue;
      this.things.delete(id);
      if (animate) {
        thing.leaving = true;
        thing.leave?.();
        this.going.push(thing);
      } else thing.dispose();
    }
    for (const o of list) {
      const old = this.things.get(o.id), look = JSON.stringify(o.kind === 'creation' ? [o.kind] : [o.kind, o.w, o.d, o.h, o.rgb, o.kind !== 'canvas' && o.picture]);
      if (o.form) [o.shape, o.seconds] = [this.forms[o.form], this.seconds];
      if (o.picture?.kind === 'art') o.picture.art = this.pictures[o.picture.key];
      if (old && (o.kind === 'spotlight' || old.look === look)) {
        old.set(o);
        continue;
      }
      const thing = o.kind === 'spotlight' ? new Beam(o) : new Thing(o, animate);
      thing.look = look;
      if (old) {
        thing.position.copy(old.position);
        thing.rotation.copy(old.rotation);
        thing.shown = 0.9;  // already solid: just a brief shimmer, so nothing on top is left floating
        thing.level = old.level;
        old.dispose();
      }
      this.things.set(o.id, thing);
      this.add(thing);
    }
  }

  update(dt) {
    for (const [id, thing] of this.things) {
      if (thing.kit) thing.kit.creating = id === this.creating;
      thing.update(dt);
      thing.visible = id !== this.held;       // the robot is holding it
    }
    for (const thing of this.going) thing.update(dt);
    this.going = this.going.filter(thing => !thing.gone || thing.dispose());
    const all = [...this.things.values(), ...this.going], u = this.room.lights;
    const lamps = all.filter(t => t.kit?.bulb), beams = all.filter(t => t instanceof Beam);
    this.lamps.forEach((light, i) => {
      const t = lamps[i], level = t?.level ?? 0;
      light.intensity = 5 * level;
      if (t) {
        light.position.copy(t.position).y += t.kit.bulb;
        light.color.set(t.o.rgb);
      }
      const table = t && this.things.get(t.o.on);
      u.standHalf.value[i].set(table ? table.o.w / 2 : 0, table ? table.o.d / 2 : 0);
      if (table) u.standAt.value[i].set(table.position.x, table.position.y + table.o.h, table.position.z, table.rotation.y);
      u.lampAt.value[i].copy(light.position);
      u.lampColour.value[i].copy(light.color).convertLinearToSRGB().multiplyScalar(level);
    });
    this.spots.forEach((light, i) => {
      const t = beams[i], level = t?.level ?? 0;
      light.intensity = 55 * level;
      if (t) {
        light.position.copy(t.from);
        light.target.position.copy(t.to);
        light.angle = t.angle;
        light.color.set(t.o.rgb);
        u.spotAim.value[i].copy(t.dir);
        u.spotEdge.value[i].set(Math.cos(t.angle), Math.cos(t.angle * 0.72));
      }
      u.spotAt.value[i].copy(light.position);
      u.spotColour.value[i].copy(light.color).convertLinearToSRGB().multiplyScalar(level);
    });
  }
}
