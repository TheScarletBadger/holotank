// Signs: laying out the letters, and where the brush is while they are written.

export const WRITING = 3;       // seconds to write a sign
const FONT = '"Trebuchet MS", "Segoe UI", sans-serif', LEADING = 1.12, MARGIN = 0.1;
const ruler = document.createElement('canvas').getContext('2d');

/** The largest lettering that fits on a sign w by h: its lines, each with its width, and the size of the letters. */
export function lettering(text, w, h) {
  const words = text.split(' '), room = [w - h * MARGIN * 2.4, h * (1 - MARGIN * 2)];
  ruler.font = `700 100px ${FONT}`;
  const long = line => ruler.measureText(line).width / 100;
  let best = null;
  for (let count = 1; count <= Math.min(4, words.length); count++) {
    // Share the words out as evenly as they go: the smallest line length that needs no more than this many lines.
    let low = Math.max(...words.map(long)), high = long(text), lines = null;
    const wrap = most => words.reduce((all, word) => {
      const longer = all.length ? `${all.at(-1)} ${word}` : word;
      return all.length && long(longer) <= most ? [...all.slice(0, -1), longer] : [...all, word];
    }, []);
    for (let i = 0; i < 24; i++) {
      const most = (low + high) / 2;
      if (wrap(most).length <= count) high = most;
      else low = most;
    }
    lines = wrap(high + 1e-6);
    const size = Math.min(room[0] / Math.max(...lines.map(long)), room[1] / (lines.length * LEADING), h * 0.52);
    if (!best || size > best.size * 1.02) best = { size, lines: lines.map(line => ({ text: line, width: long(line) * size })) };
  }
  return best;
}

/** Which line the brush is on after a part (0 to 1) of the time, and how far along it. Longer lines take longer. */
export function penAt({ lines }, part) {
  let left = Math.min(1, Math.max(0, part)) * lines.reduce((sum, line) => sum + line.width, 0);
  for (let row = 0; row < lines.length; row++) {
    if (left <= lines[row].width || row === lines.length - 1) return { row, along: Math.min(1, left / lines[row].width) };
    left -= lines[row].width;
  }
}

/** Write a sign on a canvas, or only the first part of it. */
export function write(g, text, ink, part = 1) {
  const { width: w, height: h } = g.canvas;
  g.clearRect(0, 0, w, h);
  if (!text) return;
  const laid = lettering(text, w, h), { size, lines } = laid, at = penAt(laid, part), top = (h - lines.length * size * LEADING) / 2;
  g.font = `700 ${size}px ${FONT}`;
  g.textAlign = 'center';
  g.textBaseline = 'middle';
  g.fillStyle = ink;
  lines.forEach((line, row) => {
    if (row > at.row) return;
    const y = top + (row + 0.5) * size * LEADING, left = (w - line.width) / 2;
    g.save();
    g.beginPath();
    g.rect(0, y - size, part >= 1 || row < at.row ? w : left + line.width * at.along, size * 2);
    g.clip();
    g.fillText(line.text, w / 2, y + size * 0.04);
    g.restore();
  });
}
