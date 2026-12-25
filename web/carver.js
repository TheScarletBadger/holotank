// This runs in the sealed place where the robot's own designs are made. model.js puts a line in front of it that gets THREE and then says 'ready'.
// It carries out the code the robot wrote and hands back the finished surface: plain lists of numbers, nothing that can run.
const MOST_TRIANGLES = 120_000, MOST_PIECES = 4000;
const HELD_IN_PLACE = 1500;     // pieces up to which it is worth looking for some that float

self.onmessage = ({ data: code }) => {
  let answer, buffers = [];
  try {
    Math.random = randomFrom(code);
    answer = { form: gather(carry(code)) };
    buffers = answer.form.groups.flatMap(g => [g.position, g.normal, g.color, g.index].map(list => list.buffer));
  } catch (error) {
    const text = explain(error, code);
    answer = { error: text, unreadable: error instanceof SyntaxError && !text.includes('(line ') };
  }
  postMessage(answer, buffers);
};

/** Random numbers that are the same each time for the same code, so an object always looks the same. */
function randomFrom(code) {
  let s = 7;
  for (let i = 0; i < code.length; i++) s = (Math.imul(s, 31) + code.charCodeAt(i)) >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Run the code. Models forget to return what they made, or to call the function they wrapped it in, so that is made up for. */
function carry(code) {
  const groups = [], kit = { ...THREE, Group: class extends THREE.Group { constructor() { super(); groups.push(this); } } };
  const found = value => {
    if (typeof value === 'function' && !value.prototype?.isObject3D) value = value(kit);
    if (value?.isObject3D) return value;
    const loose = (Array.isArray(value) ? value : Object.values(value ?? {})).filter(o => o?.isObject3D);
    if (loose.length) return new THREE.Group().add(...loose);
    const meshes = group => { let n = 0; group.traverse(o => { if (o.isMesh) n++; }); return n; };
    const roots = groups.filter(g => !g.parent && meshes(g));
    return roots.sort((a, b) => meshes(b) - meshes(a))[0];
  };
  const named = [...code.matchAll(/^(?:function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:function\b|\([^)]*\)\s*=>|\w+\s*=>))/gm)].map(m => m[1] ?? m[2]);
  const name = named.findLast(n => /build|create|make|design|main|generate/i.test(n)) ?? named.at(-1);
  let mistake = null;
  // As it is, then calling the function it defines, then as a function without a name.
  for (const way of [code, name && `${code}\nreturn ${name}(THREE);`, `return (${code.replace(/[\s;]+$/, '')}\n);`]) {
    let run = null;
    try {
      run = way && new Function('THREE', way);
    } catch (error) {
      mistake ??= way === code && error;
    }
    const made = run && found(run(kit));
    if (made) return made;
  }
  throw mistake || new Error('The code made nothing. End it with a return of the THREE.Group that holds all the meshes.');
}

/** An error in words, with the line it happened on. */
function explain(error, code) {
  const text = error?.name && error.name !== 'Error' ? `${error.name}: ${error.message}` : String(error?.message ?? error), stack = error?.stack ?? '';
  // Chrome and Firefox each have their own way of saying where. Both count two lines more than there are.
  const place = /<anonymous>:(\d+):\d+\)/.exec(stack)?.[1] ?? / > Function:(\d+):\d+/.exec(stack)?.[1] ?? (error instanceof SyntaxError ? error.lineNumber : 0);
  const line = place - 2, written = code.split('\n')[line - 1]?.trim();
  return written ? `${text} (line ${line}: ${written.slice(0, 120)})` : text;
}

/** Everything that can be seen, joined into as few surfaces as there are kinds of material, standing on y = 0 around the middle. */
function gather(root) {
  root.updateMatrixWorld(true);
  const found = [];
  let triangles = 0;
  root.traverseVisible(mesh => {
    const geometry = mesh.isMesh && mesh.geometry;
    if (!geometry?.attributes?.position?.count) return;
    const copies = mesh.isInstancedMesh ? mesh.count : 1, points = geometry.index?.count ?? geometry.attributes.position.count;
    triangles += points / 3 * copies;
    if (triangles > MOST_TRIANGLES) throw new Error(`That is more than ${MOST_TRIANGLES.toLocaleString('en')} triangles. Use fewer segments, or fewer repeated details.`);
    if (!geometry.attributes.normal) geometry.computeVertexNormals();
    const materials = [mesh.material].flat(), ranges = Array.isArray(mesh.material) && geometry.groups.length ? geometry.groups : [{ start: 0, count: points, materialIndex: 0 }];
    for (let copy = 0; copy < copies; copy++) {
      const matrix = mesh.matrixWorld.clone(), tint = new THREE.Color(1, 1, 1);
      if (mesh.isInstancedMesh) {
        const own = new THREE.Matrix4();
        mesh.getMatrixAt(copy, own);
        matrix.multiply(own);
        if (mesh.instanceColor) mesh.getColorAt(copy, tint);
      }
      found.push({ mesh, geometry, matrix, tint, ranges: ranges.map(r => ({ start: r.start, count: Math.min(r.count, points - r.start), material: materials[r.materialIndex] ?? materials[0] })) });
    }
    if (found.length > MOST_PIECES) throw new Error(`That is more than ${MOST_PIECES} meshes. Use fewer repeated details.`);
  });
  if (!found.length) throw new Error('There are no meshes in what the code returned, so there is nothing to see.');

  const groups = new Map(), pieces = [], whole = new THREE.Box3(), at = new THREE.Vector3(), facing = new THREE.Matrix3(), shade = new THREE.Color();
  found.forEach(({ mesh, geometry, matrix, tint, ranges }, n) => {
    const { position, normal, color } = geometry.attributes, mirrored = matrix.determinant() < 0, box = new THREE.Box3();
    facing.getNormalMatrix(matrix);
    for (const { start, count, material } of ranges) {
      const look = looks(material), key = JSON.stringify(look.surface);
      if (!groups.has(key)) groups.set(key, { ...look.surface, position: [], normal: [], color: [], index: [] });
      const group = groups.get(key), first = group.position.length / 3, numbers = new Map();
      for (let i = start; i + 2 < start + count; i += 3) {
        for (const corner of mirrored ? [0, 2, 1] : [0, 1, 2]) {
          const v = geometry.index ? geometry.index.getX(i + corner) : i + corner;
          if (!numbers.has(v)) {
            numbers.set(v, group.position.length / 3);
            at.fromBufferAttribute(position, v).applyMatrix4(matrix);
            if (!Number.isFinite(at.x + at.y + at.z)) {
              throw new Error(`Mesh ${n + 1}, a ${geometry.type}${mesh.name ? ` called "${mesh.name}"` : ''}, has positions that are not numbers. Look for a sum with something undefined or a wrong argument.`);
            }
            box.expandByPoint(at);
            group.position.push(at.x, at.y, at.z);
            at.fromBufferAttribute(normal, v).applyMatrix3(facing).normalize();
            group.normal.push(at.x || 0, at.y || 0, at.z || 0);
            shade.copy(look.color).multiply(tint);
            if (material?.vertexColors && color) shade.multiply(new THREE.Color().fromBufferAttribute(color, v));
            group.color.push(shade.r, shade.g, shade.b);
          }
          group.index.push(numbers.get(v));
        }
      }
      const end = group.position.length / 3;
      if (end > first) pieces.push({ group: [...groups.keys()].indexOf(key), start: first, count: end - first, key: mark(group, first, end) });
    }
    Object.assign(found[n], { box });
    whole.union(box);
  });

  const size = whole.getSize(new THREE.Vector3()), middle = whole.getCenter(new THREE.Vector3()).setY(whole.min.y);
  if (!(size.y > 0) || !(Math.max(size.x, size.z) > 0)) throw new Error('The whole object is flat or a single point, so there is nothing to see.');
  const lists = [...groups.values()].map(g => ({ ...g, position: new Float32Array(g.position), normal: new Float32Array(g.normal), color: new Float32Array(g.color), index: new Uint32Array(g.index) }));
  for (const { position } of lists) for (let i = 0; i < position.length; i += 3) {
    position[i] -= middle.x;
    position[i + 1] -= middle.y;
    position[i + 2] -= middle.z;
  }
  return { groups: lists, pieces, triangles: Math.round(triangles), size: size.toArray(), loose: floating(found, size) };
}

/** What a material looks like, in the terms the room draws in. The colour goes to the corners, so few surfaces are needed. */
function looks(material) {
  const m = material ?? {}, round = (v, or) => Number.isFinite(v) ? Math.round(v * 10) / 10 : or, color = m.color?.isColor ? m.color.clone() : new THREE.Color(1, 1, 1);
  const glow = new THREE.Color(0, 0, 0);
  if (m.isMeshBasicMaterial) glow.copy(color).multiplyScalar(0.8);        // it shows its own colour, whatever the light
  else if (m.emissive?.isColor) glow.copy(m.emissive).multiplyScalar(Math.min(m.emissiveIntensity ?? 1, 3));
  const clear = Math.max(0, Math.min(1, (m.transparent ? m.opacity ?? 1 : 1) - (m.transmission ?? 0) * 0.6));
  return { color, surface: {
    roughness: m.isMeshPhongMaterial ? 0.4 : round(m.roughness, 0.8), metalness: round(m.metalness, 0),
    glow: glow.toArray().map(v => Math.round(v * 100) / 100), opacity: Math.max(0.1, Math.round(clear * 20) / 20),
    flat: Boolean(m.flatShading), inside: m.side === THREE.BackSide } };
}

/** A name for a piece from where its corners are and its colour, to tell which ones stay the same when an object is redesigned. */
function mark(group, first, end) {
  let s = 7;
  for (const list of [group.position, group.color]) for (let i = first * 3; i < end * 3; i++) s = (Math.imul(s, 31) + Math.round(list[i] * 100)) | 0;
  return `${s}:${end - first}`;
}

/** Pieces that touch neither the ground nor, by way of others, the largest part. Only the boxes around them are compared, so nothing is accused wrongly. */
function floating(found, size) {
  if (found.length > HELD_IN_PLACE) return [];
  const low = Math.min(...found.map(f => f.box.min.y)), near = Math.max(...size) * 0.004, seen = new Set(), together = [];
  for (const start of found) {
    if (seen.has(start)) continue;
    const cluster = [start];
    seen.add(start);
    for (const one of cluster) {
      const around = one.box.clone().expandByScalar(near);
      for (const other of found) if (!seen.has(other) && around.intersectsBox(other.box)) {
        seen.add(other);
        cluster.push(other);
      }
    }
    together.push(cluster);
  }
  const main = together.reduce((a, b) => b.length > a.length ? b : a);
  return together.filter(c => c !== main && Math.min(...c.map(f => f.box.min.y)) > low + near).slice(0, 4).map(c => {
    const { mesh, geometry, box } = c[0], at = box.getCenter(new THREE.Vector3()).toArray().map(v => Math.round(v * 10) / 10);
    return `${mesh.name ? `"${mesh.name}"` : `a ${geometry.type}`} at (${at.join(', ')})${c.length > 1 ? ` and ${c.length - 1} more with it` : ''}`;
  });
}
