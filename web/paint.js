import * as THREE from 'three';
import { PATTERNS } from '/patterns.js';

const PIXELS_PER_METRE = 409;   // 4096 across a 10 m surface
const BLANK = new THREE.DataTexture(new Uint8Array(4), 1, 1);
BLANK.needsUpdate = true;
const REVEAL = 1.7;             // seconds from first outline to finished paint

export const PAINTING = 5;      // seconds to paint a canvas
export const STROKES = 12;      // one above the other, back and forth

/** Where the brush is after a part (0 to 1) of the time: which stroke, and how far from left to right. */
export function brushAt(part) {
  const at = Math.min(part * STROKES, STROKES - 1e-6), row = Math.floor(at), along = at - row;
  return { row, along, across: row % 2 ? 1 - along : along };
}

/** Draw SVG text at an exact pixel size. Browsers run no scripts and load nothing from SVG used as an image. */
export async function rasterise(svg, w, h, fit) {
  const sized = svg.replace('<svg ', `<svg width="${w}" height="${h}" preserveAspectRatio="${fit}" `);
  const url = URL.createObjectURL(new Blob([sized], { type: 'image/svg+xml' }));
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return image;
  } finally {
    URL.revokeObjectURL(url);
  }
}

const aspectOf = svg => {
  const [, , w, h] = svg.match(/viewBox="([^"]+)"/)[1].split(/[\s,]+/).map(Number);
  return h / w;
};

export async function drawLayer(ctx, layer, scale) {
  const x = Math.round(layer.x * scale), y = Math.round(layer.y * scale);
  const w = Math.max(1, Math.round(layer.w * scale)), h = Math.max(1, Math.round(layer.h * scale));
  if (layer.kind === 'color') {
    ctx.fillStyle = layer.colors[0];
    ctx.fillRect(x, y, w, h);
    return;
  }
  let svg = layer.art;
  if (layer.kind === 'pattern') {
    const [pw, ph, shapes] = PATTERNS[layer.pattern](layer.colors);
    svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${pw} ${ph}">${shapes}</svg>`;
  }
  if (!layer.repeat) {
    const off = aspectOf(svg) * w / h;      // from before drawings were fitted to the wall, some are far from its shape
    ctx.drawImage(await rasterise(svg, w, h, layer.whole && (off < 0.79 || off > 1.26) ? 'xMidYMid slice' : 'none'), x, y, w, h);
    return;
  }
  const tw = Math.max(2, Math.round(layer.repeat * scale)), th = Math.max(2, Math.round(layer.repeat * scale * aspectOf(svg)));
  const tile = Object.assign(document.createElement('canvas'), { width: tw, height: th });
  tile.getContext('2d').drawImage(await rasterise(svg, tw, th, 'none'), 0, 0, tw, th);
  ctx.save();
  ctx.translate(x, y);
  ctx.fillStyle = ctx.createPattern(tile, 'repeat');
  ctx.fillRect(0, 0, w, h);
  ctx.restore();
}

/** The paint on one wall, floor or ceiling, and the change from one picture to the next. */
export class PaintedSurface {
  constructor(width, height) {
    Object.assign(this, { width, height, key: '[]', layers: [], busy: false, waiting: null, progress: 1 });
    this.uniforms = {
      paintOld: { value: BLANK }, paintNew: { value: BLANK },
      paintSize: { value: new THREE.Vector2(width, height) },
      paintArea: { value: new THREE.Vector4(0, 0, width, height) },  // centre from the middle, half size
      paintStep: { value: 1 },
    };
  }

  show(layers, animate) {
    const key = JSON.stringify(layers);
    if (key === this.key) return;
    this.key = key;
    this.waiting = { layers, animate };
    if (!this.busy) this.work();
  }

  async work() {
    this.busy = true;
    while (this.waiting) {
      const { layers, animate } = this.waiting;
      this.waiting = null;
      const texture = await this.paint(layers);
      const before = new Set(this.layers.map(l => l.id)), after = new Set(layers.map(l => l.id));
      const changed = [...layers.filter(l => !before.has(l.id)), ...this.layers.filter(l => !after.has(l.id))];
      this.layers = layers;
      this.finish();
      this.uniforms.paintNew.value = texture;
      if (animate && changed.length) {
        const left = Math.min(...changed.map(l => l.x)), top = Math.min(...changed.map(l => l.y));
        const right = Math.max(...changed.map(l => l.x + l.w)), bottom = Math.max(...changed.map(l => l.y + l.h));
        this.uniforms.paintArea.value.set((left + right - this.width) / 2, (this.height - top - bottom) / 2, (right - left) / 2, (bottom - top) / 2);
        this.progress = 0;
      } else this.finish();
    }
    this.busy = false;
  }

  /** Settle on the new picture and free the old one. */
  finish() {
    const u = this.uniforms;
    if (u.paintOld.value !== u.paintNew.value && u.paintOld.value !== BLANK) {
      u.paintOld.value.image = null;
      u.paintOld.value.dispose();
    }
    u.paintOld.value = u.paintNew.value;
    this.progress = u.paintStep.value = 1;
  }

  async paint(layers) {
    if (!layers.length) return BLANK;
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(this.width * PIXELS_PER_METRE);
    canvas.height = Math.round(this.height * PIXELS_PER_METRE);
    const ctx = canvas.getContext('2d');
    for (const layer of layers) {
      try {
        await drawLayer(ctx, layer, PIXELS_PER_METRE);
      } catch (error) {
        console.warn(`Could not draw ${layer.id}`, error);
      }
    }
    const texture = new THREE.CanvasTexture(canvas);
    texture.premultiplyAlpha = true;   // keeps edges clean where paint meets bare grid
    texture.anisotropy = 16;
    // The picture lives on the graphics card from here on; let go of the big canvas.
    texture.onUpdate = () => { canvas.width = canvas.height = 1; texture.onUpdate = null; };
    return texture;
  }

  update(dt) {
    if (this.progress >= 1) return;
    this.progress = Math.min(1, this.progress + dt / REVEAL);
    this.uniforms.paintStep.value = this.progress;
    if (this.progress >= 1) this.finish();
  }
}
