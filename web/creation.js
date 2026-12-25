import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { meshes, model } from '/model.js';

// What the robot creates is made in code (see model.js). Creations from before that are shapes in centimetres (see holotank/parts.py),
// which melt into one surface here: a grid of points is measured against the shapes, and a skin is drawn where the distance passes
// through zero.
const CELLS = 104;      // grid cells along the longest side
const BLOCK = 8;        // the grid is measured in blocks of this many points, skipping those far from any shape

const clamp01 = v => Math.min(1, Math.max(0, v));
const smooth = t => t * t * (3 - 2 * t);

/** A shape as a function giving the distance to its surface (negative inside), and one that is quick and never too large. */
function measure(s) {
  if (s.shape === 'ball') {
    const [cx, cy, cz] = s.c, [hx, hy, hz] = s.h;
    return { size: Math.min(hx, hy, hz), rough: boxy(s.c, s.h), exact(x, y, z) {
      const px = (x - cx) / hx, py = (y - cy) / hy, pz = (z - cz) / hz, k0 = Math.hypot(px, py, pz), k1 = Math.hypot(px / hx, py / hy, pz / hz);
      return k1 < 1e-9 ? -Math.min(hx, hy, hz) : k0 * (k0 - 1) / k1;
    } };
  }
  if (s.shape === 'block') {
    const [cx, cy, cz] = s.c, r = Math.min(...s.h) * 0.35, [hx, hy, hz] = s.h.map(h => h - r);
    return { size: Math.min(...s.h), rough: boxy(s.c, s.h), exact(x, y, z) {
      const qx = Math.abs(x - cx) - hx, qy = Math.abs(y - cy) - hy, qz = Math.abs(z - cz) - hz;
      return Math.hypot(Math.max(qx, 0), Math.max(qy, 0), Math.max(qz, 0)) + Math.min(Math.max(qx, qy, qz), 0) - r;
    } };
  }
  const [ax, ay, az] = s.a, [bx, by, bz] = s.b, dx = bx - ax, dy = by - ay, dz = bz - az, dd = dx * dx + dy * dy + dz * dz || 1e-9;
  const along = (x, y, z) => clamp01(((x - ax) * dx + (y - ay) * dy + (z - az) * dz) / dd);
  const off = (x, y, z, t) => Math.hypot(x - ax - t * dx, y - ay - t * dy, z - az - t * dz);
  if (s.shape === 'limb') {
    const [r1, r2] = s.r, most = Math.max(r1, r2);
    return { size: (r1 + r2) / 2, rough: (x, y, z) => off(x, y, z, along(x, y, z)) - most, exact(x, y, z) {
      const t = along(x, y, z);
      return off(x, y, z, t) - r1 - (r2 - r1) * t;
    } };
  }
  const long = Math.sqrt(dd), ux = dx / long, uy = dy / long, uz = dz / long, [wx, wy, wz] = s.wide;     // flat: a squashed ball lying along a-b
  const nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx, hl = long / 2, hw = s.w, ht = s.r[0], most = Math.max(hw, ht);
  return { size: ht, rough: (x, y, z) => off(x, y, z, along(x, y, z)) - most, exact(x, y, z) {
    const px = x - ax - dx / 2, py = y - ay - dy / 2, pz = z - az - dz / 2;
    const l = (px * ux + py * uy + pz * uz) / hl, w = (px * wx + py * wy + pz * wz) / hw, t = (px * nx + py * ny + pz * nz) / ht;
    const k0 = Math.hypot(l, w, t), k1 = Math.hypot(l / hl, w / hw, t / ht);
    return k1 < 1e-9 ? -ht : k0 * (k0 - 1) / k1;
  } };
}

const boxy = ([cx, cy, cz], [hx, hy, hz]) => (x, y, z) =>
  Math.hypot(Math.max(Math.abs(x - cx) - hx, 0), Math.max(Math.abs(y - cy) - hy, 0), Math.max(Math.abs(z - cz) - hz, 0));

/** Distance to all shapes together, rounding the inner corners where they meet. */
function together(near, x, y, z) {
  let d = near[0].exact(x, y, z);
  for (let i = 1; i < near.length; i++) {
    const e = near[i].exact(x, y, z), k = near[i].blend, h = clamp01(0.5 + 0.5 * (d - e) / k);
    d += (e - d) * h - k * h * (1 - h);
  }
  return d;
}

/** The surface of a form. Each point also remembers the two shapes it mostly belongs to, so it can be grown shape by shape. */
export function melt(form) {
  const [x0, y0, z0, x1, y1, z1] = form.box, longest = Math.max(x1 - x0, y1 - y0, z1 - z0), cell = longest / CELLS;
  const shapes = form.shapes.map((s, i) => ({ ...measure(s), i, color: new THREE.Color(s.color) }));
  for (const s of shapes) s.blend = Math.max(cell * 0.5, Math.min(longest * 0.045, s.size * 0.9));
  const pad = 3 * cell, ox = x0 - pad, oy = y0 - pad, oz = z0 - pad;
  const nx = Math.ceil((x1 - x0 + 2 * pad) / cell) + 1, ny = Math.ceil((y1 - y0 + 2 * pad) / cell) + 1, nz = Math.ceil((z1 - z0 + 2 * pad) / cell) + 1;
  const field = new Float32Array(nx * ny * nz).fill(cell * 4), at = (i, j, k) => i + nx * (j + ny * k);
  const mx = Math.ceil(nx / BLOCK), my = Math.ceil(ny / BLOCK), nearBy = new Map(), half = cell * (BLOCK - 1) / 2, around = half * Math.sqrt(3) + 2 * cell;
  for (let k = 0; k < nz; k += BLOCK) for (let j = 0; j < ny; j += BLOCK) for (let i = 0; i < nx; i += BLOCK) {
    const cx = ox + i * cell + half, cy = oy + j * cell + half, cz = oz + k * cell + half;
    const near = shapes.filter(s => s.rough(cx, cy, cz) < around + s.blend);
    if (!near.length) continue;
    nearBy.set(i / BLOCK + mx * (j / BLOCK + my * k / BLOCK), near);
    for (let c = k; c < Math.min(nz, k + BLOCK); c++) for (let b = j; b < Math.min(ny, j + BLOCK); b++) for (let a = i; a < Math.min(nx, i + BLOCK); a++) {
      field[at(a, b, c)] = together(near, ox + a * cell, oy + b * cell, oz + c * cell);
    }
  }

  // One point in every cell the surface passes through, and a square across every grid edge it crosses.
  const points = [], normals = [], colors = [], faces = [], number = new Int32Array(nx * ny * nz).fill(-1);
  const corners = [0, 1, nx, nx + 1, nx * ny, nx * ny + 1, nx * ny + nx, nx * ny + nx + 1], v = new Float32Array(8), color = new THREE.Color();
  for (let k = 0; k < nz - 1; k++) for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
    const here = at(i, j, k);
    let inside = 0;
    for (let c = 0; c < 8; c++) if ((v[c] = field[here + corners[c]]) < 0) inside++;
    if (!inside || inside === 8) continue;
    let sx = 0, sy = 0, sz = 0, n = 0;
    for (let c = 0; c < 8; c++) for (const bit of [1, 2, 4]) {
      if (c & bit || v[c] < 0 === v[c | bit] < 0) continue;
      const t = v[c] / (v[c] - v[c | bit]);
      sx += (c & 1 ? 1 : 0) + (bit === 1 ? t : 0);
      sy += (c & 2 ? 1 : 0) + (bit === 2 ? t : 0);
      sz += (c & 4 ? 1 : 0) + (bit === 4 ? t : 0);
      n++;
    }
    let x = ox + (i + sx / n) * cell, y = oy + (j + sy / n) * cell, z = oz + (k + sz / n) * cell;
    const near = nearBy.get((i / BLOCK | 0) + mx * ((j / BLOCK | 0) + my * (k / BLOCK | 0))) ?? shapes, e = cell * 0.4;
    // The way the surface faces, from four samples around the point, and a small step onto the true surface.
    const p = together(near, x + e, y - e, z - e), q = together(near, x - e, y - e, z + e), r = together(near, x - e, y + e, z - e), s = together(near, x + e, y + e, z + e);
    let gx = p - q - r + s, gy = -p - q + r + s, gz = -p + q - r + s;
    const long = Math.hypot(gx, gy, gz) || 1, step = Math.max(-cell, Math.min(cell, (p + q + r + s) / 4)) * 0.8;
    gx /= long, gy /= long, gz /= long;
    x -= gx * step, y -= gy * step, z -= gz * step;
    color.copy(near[0].color);
    let d = near[0].exact(x, y, z);
    for (let m = 1; m < near.length; m++) {
      const f = near[m].exact(x, y, z), b = near[m].blend, h = clamp01(0.5 + 0.5 * (d - f) / b);
      color.lerp(near[m].color, clamp01(0.5 + (d - f) / b));      // colours meet more sharply than shapes
      d += (f - d) * h - b * h * (1 - h);
    }
    number[here] = points.length / 3;
    points.push(x, y, z);
    normals.push(gx, gy, gz);
    colors.push(color.r, color.g, color.b);
  }
  const X = 1, Y = nx, Z = nx * ny;
  const square = (a, b, c, d, turned) => {
    const [p, q, r, s] = [number[a], number[b], number[c], number[d]];
    if (p < 0 || q < 0 || r < 0 || s < 0) return;
    if (turned) faces.push(p, r, q, p, s, r);
    else faces.push(p, q, r, p, r, s);
  };
  for (let k = 1; k < nz - 1; k++) for (let j = 1; j < ny - 1; j++) for (let i = 1; i < nx - 1; i++) {
    const h = at(i, j, k), within = field[h] < 0;
    if (within !== field[h + X] < 0) square(h, h - Y, h - Y - Z, h - Z, !within);
    if (within !== field[h + Y] < 0) square(h, h - Z, h - Z - X, h - X, !within);
    if (within !== field[h + Z] < 0) square(h, h - X, h - X - Y, h - Y, !within);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
  g.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  g.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  g.setIndex(faces);
  return g;
}

// ---- pictures for the log ----

let studio = null;

const FROM_THE_LEFT = [-0.52, 0.28, 0.81], FROM_THE_FRONT = [0, 0.12, 1];

/** Pictures of a creation by itself, side by side, each from another direction. Returns the canvas they are on. */
async function pictures(form, ways) {
  const parts = form.code ? meshes(await model(form.code), (color, roughness, more) => new THREE.MeshStandardMaterial({ color, roughness, ...more }))
    : [new THREE.Mesh(melt(form), new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.7 }))];
  if (!studio) {
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true }), scene = new THREE.Scene();
    renderer.toneMapping = THREE.NeutralToneMapping;
    const key = new THREE.DirectionalLight(0xfff6ea, 2.6), rim = new THREE.DirectionalLight(0xffffff, 1);
    key.position.set(-2, 4, 4);
    rim.position.set(3, 2, -3);
    scene.add(key, rim, new THREE.HemisphereLight(0xffffff, 0x55504a, 1.5));
    scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environmentIntensity = 0.3;       // something for metal to reflect
    renderer.setScissorTest(true);
    studio = { renderer, scene, camera: new THREE.PerspectiveCamera(28, 4 / 3, 0.1, 100) };
  }
  const { renderer, scene, camera } = studio;
  scene.add(...parts);
  const { center, radius } = parts.reduce((box, part) => box.expandByObject(part), new THREE.Box3()).getBoundingSphere(new THREE.Sphere());
  const far = radius / Math.sin(THREE.MathUtils.degToRad(14)) * 1.02;
  camera.near = far / 20;
  camera.far = far * 3;
  camera.updateProjectionMatrix();
  renderer.setSize(640 * ways.length, 480, false);
  ways.forEach((way, n) => {
    renderer.setViewport(640 * n, 0, 640, 480);
    renderer.setScissor(640 * n, 0, 640, 480);
    camera.position.set(...way).normalize().multiplyScalar(far).add(center);
    camera.lookAt(center);
    renderer.render(scene, camera);
  });
  for (const part of parts) {
    part.removeFromParent();
    part.geometry.dispose();
    part.material.dispose();
  }
  return renderer.domElement;
}

/** A picture of a creation, as the address of an image. */
export async function portrait(form) {
  return (await pictures(form, [FROM_THE_LEFT])).toDataURL('image/png');
}

/** Two sides of a creation made in code, for the robot to judge its work by. */
export async function twoSides(code) {
  const drawn = await pictures({ code }, [FROM_THE_LEFT, FROM_THE_FRONT]), page = Object.assign(document.createElement('canvas'), { width: drawn.width, height: drawn.height });
  const g = page.getContext('2d');
  g.fillStyle = '#dfe4ea';
  g.fillRect(0, 0, page.width, page.height);
  g.drawImage(drawn, 0, 0);
  return page.toDataURL('image/jpeg', 0.88);
}
