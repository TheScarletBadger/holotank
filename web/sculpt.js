import * as THREE from 'three';

// Sculptures arrive as shapes in centimetres (see holotank/sculpt.py). Here they melt into one surface: a grid of points is
// measured against the shapes, and a skin is drawn where the distance passes through zero.
const CELLS = 104;      // grid cells along the longest side
const BLOCK = 8;        // the grid is measured in blocks of this many points, skipping those far from any shape
const CLAY = new THREE.Color('#c08a68');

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
  const points = [], normals = [], colors = [], faces = [], owners = [], shares = [], number = new Int32Array(nx * ny * nz).fill(-1);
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
    // How much each shape has to do with this point.
    const share = near.map(() => 0);
    share[0] = 1;
    color.copy(near[0].color);
    let d = near[0].exact(x, y, z);
    for (let m = 1; m < near.length; m++) {
      const f = near[m].exact(x, y, z), b = near[m].blend, h = clamp01(0.5 + 0.5 * (d - f) / b);
      for (let l = 0; l < m; l++) share[l] *= 1 - h;
      share[m] = h;
      color.lerp(near[m].color, clamp01(0.5 + (d - f) / b));      // colours meet more sharply than shapes
      d += (f - d) * h - b * h * (1 - h);
    }
    let first = 0, second = -1;
    for (let m = 1; m < share.length; m++) if (share[m] > share[first]) first = m;
    for (let m = 0; m < share.length; m++) if (m !== first && (second < 0 || share[m] > share[second])) second = m;
    if (second < 0) second = first;
    number[here] = points.length / 3;
    points.push(x, y, z);
    normals.push(gx, gy, gz);
    colors.push(color.r, color.g, color.b);
    owners.push(near[first].i, near[second].i);
    shares.push(second === first ? 1 : share[first] / (share[first] + share[second]));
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
  return Object.assign(g, { owners: new Uint16Array(owners), shares: new Float32Array(shares), form });
}

/** An unshaped lump, one wide and one high, standing on y = 0. */
export function lump() {
  const g = new THREE.IcosahedronGeometry(1, 12), p = g.attributes.position, color = new Float32Array(p.count * 3);
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), y = p.getY(i), z = p.getZ(i);
    const r = 0.94 + 0.045 * Math.sin(x * 3.1 + 1) * Math.cos(y * 2.7) + 0.035 * Math.sin(z * 4.3 + x * 2) + 0.012 * Math.sin(y * 9 + z * 7);
    p.setXYZ(i, x * r * 0.5, Math.max(0, 0.42 + y * r * 0.56), z * r * 0.5);
    CLAY.toArray(color, i * 3);
  }
  g.setAttribute('color', new THREE.BufferAttribute(color, 3));
  g.computeVertexNormals();
  return g;
}

/**
 * Grows a melted form out of a lump of clay or an earlier version of itself, one part after another. Returns a function that
 * takes how far along it is, from 0 to 1. `clay` is where the lump is: {x, y, z, w, h, d}, with y at its foot.
 */
export function grower(geometry, clay, before) {
  const { form, owners, shares } = geometry, final = geometry.attributes.position.array.slice(), dyed = geometry.attributes.color.array.slice();
  const known = new Set(before?.shapes.map(s => JSON.stringify(s))), parts = new Map();
  const shapes = form.shapes.map(s => {
    const fresh = !known.has(JSON.stringify(s));
    if (fresh && !parts.has(s.part)) parts.set(s.part, parts.size);      // a pair grows together
    return { at: s.at, turn: fresh ? parts.get(s.part) : -1, now: 0, spot: [0, 0, 0] };
  });
  form.shapes.forEach((s, i) => {
    const side = Math.sign(s.at[0]), over = form.shapes.map((o, n) => [o, n]).filter(([o]) => o.part === s.on);
    // Things on the left of a pair grow from the left one.
    shapes[i].parent = (over.find(([o]) => Math.sign(o.at[0]) === side) ?? over[0])?.[1] ?? -1;
  });
  const each = 1 / (parts.size + 0.8), position = geometry.attributes.position, color = geometry.attributes.color;
  const ontoClay = (x, y, z, out) => {
    const dx = (x - clay.x) / clay.w, dy = (y - clay.y - clay.h / 2) / clay.h, dz = (z - clay.z) / clay.d, long = Math.hypot(dx, dy, dz) * 2.1 || 1;
    out[0] = clay.x + dx / long * clay.w;
    out[1] = clay.y + clay.h / 2 + dy / long * clay.h;
    out[2] = clay.z + dz / long * clay.d;
  };
  const from = new Float32Array(final.length), temp = [0, 0, 0];
  for (let i = 0; i < final.length; i += 3) {
    ontoClay(final[i], final[i + 1], final[i + 2], temp);
    from.set(temp, i);
  }
  return part => {
    for (const s of shapes) {
      s.now = s.turn < 0 ? 1 : smooth(clamp01((part - s.turn * each) / (each * 1.8)));
      // Until its turn comes a shape is a single point, carried along by the one it sits on.
      if (s.parent < 0) continue;
      const p = shapes[s.parent];
      if (p.parent < 0) ontoClay(...s.at, temp);
      else temp.splice(0, 3, ...p.spot);
      for (let a = 0; a < 3; a++) s.spot[a] = temp[a] + (s.at[a] - temp[a]) * p.now;
    }
    for (let v = 0; v < shares.length; v++) {
      const one = shapes[owners[v * 2]], two = shapes[owners[v * 2 + 1]], w = shares[v], i = v * 3, grown = one.now * w + two.now * (1 - w);
      for (let a = 0; a < 3; a++) {
        const end = final[i + a], p = one.parent < 0 ? from[i + a] : one.spot[a], q = two.parent < 0 ? from[i + a] : two.spot[a];
        position.array[i + a] = (p + (end - p) * one.now) * w + (q + (end - q) * two.now) * (1 - w);
        const base = a === 0 ? CLAY.r : a === 1 ? CLAY.g : CLAY.b;
        color.array[i + a] = base + (dyed[i + a] - base) * grown;
      }
    }
    position.needsUpdate = color.needsUpdate = true;
  };
}

// ---- pictures for the log ----

let studio = null;

/** A picture of a sculpture by itself, as the address of an image. */
export function portrait(form) {
  if (!studio) {
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true }), scene = new THREE.Scene();
    renderer.setSize(640, 480, false);
    renderer.toneMapping = THREE.NeutralToneMapping;
    const key = new THREE.DirectionalLight(0xfff6ea, 2.6), rim = new THREE.DirectionalLight(0xffffff, 1);
    key.position.set(-2, 4, 4);
    rim.position.set(3, 2, -3);
    scene.add(key, rim, new THREE.HemisphereLight(0xffffff, 0x55504a, 1.5));
    studio = { renderer, scene, camera: new THREE.PerspectiveCamera(28, 4 / 3, 0.1, 100) };
  }
  const { renderer, scene, camera } = studio, geometry = melt(form), mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.7 }));
  geometry.computeBoundingSphere();
  const { center, radius } = geometry.boundingSphere, far = radius / Math.sin(THREE.MathUtils.degToRad(14)) * 1.02;
  camera.near = far / 20;
  camera.far = far * 3;
  camera.updateProjectionMatrix();
  camera.position.set(-0.52, 0.28, 0.81).normalize().multiplyScalar(far).add(center);
  camera.lookAt(center);
  scene.add(mesh);
  renderer.render(scene, camera);
  scene.remove(mesh);
  geometry.dispose();
  mesh.material.dispose();
  return renderer.domElement.toDataURL('image/png');
}
