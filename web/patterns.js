// The built-in patterns. Each returns one repeat as SVG: [width, height, shapes]. Colours come background first.
// Names, usual colours and usual repeat widths are in holotank/paint.py.
const rect = (x, y, w, h, fill, extra = '') => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" ${extra}/>`;
const dark = (x, y, w, h, o) => rect(x, y, w, h, '#000', `fill-opacity="${o}"`);
const pale = (x, y, w, h, o) => rect(x, y, w, h, '#fff', `fill-opacity="${o}"`);

function randomNumbers(seed) {
  return () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
}

/** Wavy lines along a plank, from (0, 0) to (long, wide). */
function grain(long, wide, random, lines = 5) {
  let d = '';
  for (let i = 0; i < lines; i++) {
    const y = wide * (0.12 + 0.76 * (i + random() * 0.7) / lines), bend = wide * 0.09 * (random() - 0.5) * 2;
    d += `M${long * random() * 0.12},${y} C${long * 0.3},${y + bend} ${long * 0.6},${y - bend} ${long * (0.85 + random() * 0.15)},${y + bend * 0.4} `;
  }
  return `<path d="${d}" fill="none" stroke="#000" stroke-opacity="0.13" stroke-width="${wide * 0.022}" stroke-linecap="round"/>`;
}

export const PATTERNS = {
  stripes: ([a, b]) => [100, 100, rect(0, 0, 100, 100, a) + rect(50, 0, 50, 100, b)],
  checks: ([a, b]) => [100, 100, rect(0, 0, 100, 100, a) + rect(50, 0, 50, 50, b) + rect(0, 50, 50, 50, b)],
  polka_dots: ([a, b]) => [100, 100, rect(0, 0, 100, 100, a) + `<circle cx="25" cy="25" r="12" fill="${b}"/><circle cx="75" cy="75" r="12" fill="${b}"/>`],

  damask([a, b]) {
    const half = `
      <path d="M0,-74 C7,-62 15,-55 12,-44 C10,-37 3,-37 0,-42Z"/>
      <path d="M3,-34 C14,-42 28,-38 29,-26 C30,-16 19,-11 14,-18 C11,-23 17,-28 21,-24 C17,-33 8,-29 4,-22Z"/>
      <path d="M0,-26 C9,-16 16,-6 14,6 C12,16 5,20 0,24Z"/>
      <path d="M17,-8 C29,-12 41,-4 38,9 C36,20 23,21 21,12 C20,6 27,3 30,8 C30,-1 22,-2 18,4Z"/>
      <path d="M3,29 C13,20 25,20 31,31 C23,28 16,31 12,38 C9,43 4,42 3,29Z"/>
      <path d="M0,44 C9,46 12,54 7,62 C5,66 2,70 0,75Z"/>
      <path d="M15,43 C22,38 30,41 30,49 C25,45 20,47 17,52Z"/>`;
    const motif = `<g id="m"><g id="h" fill="${b}">${half}</g><use href="#h" transform="scale(-1,1)"/><ellipse cy="0" rx="4" ry="11" fill="${a}"/></g>`;
    const copies = [[0, 0], [100, 0], [0, 160], [100, 160]].map(([x, y]) => `<use href="#m" x="${x}" y="${y}"/>`).join('');
    return [100, 160, `${rect(0, 0, 100, 160, a)}<g transform="translate(50 80)">${motif}</g>${copies}`];
  },

  floral([a, b, c]) {
    const flower = (x, y, s, turn) => `<g transform="translate(${x} ${y}) rotate(${turn}) scale(${s})">`
      + [0, 72, 144, 216, 288].map(r => `<ellipse cy="-9" rx="6.5" ry="9" transform="rotate(${r})" fill="${b}"/><path d="M0,-4V-12" transform="rotate(${r})" stroke="#000" stroke-opacity=".16" stroke-width="1"/>`).join('')
      + `<circle r="4.4" fill="#f7cf3d"/><circle r="2" fill="#000" fill-opacity=".18"/></g>`;
    const leaf = (x, y, turn, s = 1) => `<path d="M0,0 C6,-6 8,-14 0,-22 C-8,-14 -6,-6 0,0Z" transform="translate(${x} ${y}) rotate(${turn}) scale(${s})" fill="${c}"/>`;
    const sprig = `<path d="M22,64 C30,50 26,38 34,24 M27,48 C38,46 44,50 50,58" fill="none" stroke="${c}" stroke-width="1.8" stroke-linecap="round"/>`
      + leaf(28, 46, -58) + leaf(31, 36, 62, 0.85) + leaf(24, 58, 70, 0.8) + leaf(40, 48, 20, 0.75) + flower(35, 21, 1, 12) + flower(52, 61, 0.72, 40) + flower(20, 68, 0.6, 0);
    return [120, 120, rect(0, 0, 120, 120, a) + sprig + [[60, 60], [-60, 60], [60, -60], [-60, -60]].map(([x, y]) => `<g transform="translate(${x} ${y})">${sprig}</g>`).join('')
      + `<circle cx="78" cy="22" r="2.4" fill="${b}"/><circle cx="18" cy="98" r="2.4" fill="${b}"/><circle cx="104" cy="40" r="1.8" fill="${b}"/>`];
  },

  wood_panelling([a]) {
    const random = randomNumbers(11), n = 8, w = 30, h = 480;
    let out = rect(0, 0, n * w, h, a);
    for (let i = 0; i < n; i++) {
      out += dark(i * w, 0, w, h, random() * 0.13) + `<g transform="translate(${i * w + w} 0) rotate(90)">${grain(h, w, random, 6)}</g>`
        + dark(i * w, 0, 1.6, h, 0.5) + pale(i * w + 1.6, 0, 1, h, 0.16);
    }
    return [n * w, h, out];
  },

  brick([a, b]) {
    const random = randomNumbers(5), w = 56, h = 18, gap = 2.4, rows = 6, across = 4;
    let out = rect(0, 0, w * across, h * rows, b) + dark(0, 0, w * across, h * rows, 0.12);
    for (let r = 0; r < rows; r++) {
      for (let i = 0; i <= across; i++) {
        const x = i * w - (r % 2 ? w / 2 : 0) + gap / 2, y = r * h + gap / 2;
        // The brick cut by the right edge must match the one cut by the left.
        const tone = randomNumbers(r * 31 + (i % across) * 7 + 3), o = (tone(), tone()) * 0.24, light = tone() < 0.3;
        if (!(r % 2) && i === across) continue;
        out += rect(x, y, w - gap, h - gap, a, 'rx="1"') + (light ? pale : dark)(x, y, w - gap, h - gap, o * (light ? 0.6 : 1)) + pale(x + 1, y, w - gap - 2, 0.9, 0.14) + dark(x + 1, y + h - gap - 1, w - gap - 2, 1, 0.2);
      }
    }
    return [w * across, h * rows, out];
  },

  tiles([a, b]) {
    let out = rect(0, 0, 100, 100, b);
    for (const [x, y, o] of [[0, 0, 0.0], [50, 0, 0.035], [0, 50, 0.05], [50, 50, 0.015]]) {
      out += rect(x + 1, y + 1, 48, 48, a, 'rx="1.5"') + dark(x + 1, y + 1, 48, 48, o) + pale(x + 2.5, y + 2, 45, 1.2, 0.5) + dark(x + 2.5, y + 47, 45, 1.2, 0.1);
    }
    return [100, 100, out];
  },

  floorboards([a]) {
    const random = randomNumbers(23), long = 480, wide = 28, rows = 8;
    let out = rect(0, 0, long, wide * rows, a);
    for (let r = 0; r < rows; r++) {
      // One joint per row; the board running over the right edge carries on at the left, so it is a single tone.
      const joint = [90, 330, 200, 430, 40, 280, 150, 380][r], y = r * wide;
      out += dark(0, y, long, wide, random() * 0.22)
        + `<g transform="translate(${joint} ${y})">${grain(long - joint, wide, random)}</g><g transform="translate(0 ${y})">${grain(joint, wide, random)}</g>`
        + dark(joint - 0.6, y, 1.2, wide, 0.55) + dark(0, y, long, 0.9, 0.45) + pale(0, y + 0.9, long, 0.6, 0.14);
    }
    return [long, wide * rows, out];
  },

  herringbone([a]) {
    const u = 30, L = 3, size = 2 * L * u;
    let out = rect(0, 0, size, size, a);
    const block = (x, y, w, h, k, upright) => {
      const random = randomNumbers((((k % 6) + 6) % 6) * 13 + (upright ? 101 : 7));
      random();
      const long = Math.max(w, h), wide = Math.min(w, h), lines = grain(long, wide, random, 4);
      return `<g transform="translate(${x} ${y})">${dark(0, 0, w, h, 0.02 + random() * 0.17 + (upright ? 0.07 : 0))}`
        + `<g${upright ? ` transform="translate(${w} 0) rotate(90)"` : ''}>${lines}</g>`
        + `<rect width="${w}" height="${h}" fill="none" stroke="#000" stroke-opacity=".45" stroke-width="1"/></g>`;
    };
    for (let k = -7; k <= 7; k++) for (let n = -2; n <= 2; n++) {
      const x = (k + n * 2 * L) * u, y = k * u;
      if (x < size && x + L * u > 0 && y < size && y + u > 0) out += block(x, y, L * u, u, k, false);
      if (x < size && x + u > 0 && y + u < size && y + (L + 1) * u > 0) out += block(x, y + u, u, L * u, k, true);
    }
    return [size, size, out];
  },
};
