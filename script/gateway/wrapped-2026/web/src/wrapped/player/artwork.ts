import type { Review, ReviewClient } from '../review';
import { clamp, css, mix, WHITE, type Context, type Point, type Rgb } from './draw';

export interface Placed {
  x: number;
  y: number;
  radius: number;
}

export interface Bounds {
  left: number;
  right: number;
  bottom: number;
  top: number;
}

export interface TreemapRect {
  index: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export const boundsOf = (items: ReadonlyArray<{ x: number; y: number }>, half: (index: number) => number): Bounds => ({
  left: Math.min(...items.map(({ x }, index) => x - half(index))),
  right: Math.max(...items.map(({ x }, index) => x + half(index))),
  bottom: Math.min(...items.map(({ y }, index) => y - half(index))),
  top: Math.max(...items.map(({ y }, index) => y + half(index))),
});

/** 对 8 个业务组的真实权重做温和视觉压缩，保持大组领跑比例的同时让 <3% 的小业务组在桌面与手机端均有清晰卡片密度与标签空间。 */
export function visualTeamWeights(items: ReadonlyArray<{ tokens: number }>): number[] {
  const total = items.reduce((sum, item) => sum + Math.max(0, item.tokens), 0) || 1;
  return items.map((item) => {
    const share = Math.max(0, item.tokens) / total;
    if (share <= 0) return 0;
    return Math.max(0.072, Math.pow(share, 0.65));
  });
}

/** 方形化树图（Squarified Treemap）：把 8 个业务组按面积铺成紧凑且接近正方形的色块阵。 */
export function layoutTreemap(weights: readonly number[], width: number, height: number): TreemapRect[] {
  const total = weights.reduce((s, w) => s + Math.max(0, w), 0) || 1;
  const totalArea = width * height;
  const items = weights
    .map((w, index) => ({ index, area: Math.max(0, w) / total * totalArea }))
    .filter((it) => it.area > 0)
    .sort((a, b) => b.area - a.area);

  const rects: TreemapRect[] = [];
  let [rx, ry, rw, rh] = [0, 0, width, height];

  const worst = (row: Array<{ area: number }>, shortSide: number) => {
    if (!row.length || shortSide <= 0) return Infinity;
    const s = row.reduce((acc, it) => acc + it.area, 0);
    const maxA = Math.max(...row.map((it) => it.area));
    const minA = Math.min(...row.map((it) => it.area));
    const s2 = s * s;
    const side2 = shortSide * shortSide;
    return Math.max((side2 * maxA) / s2, s2 / (side2 * Math.max(1e-9, minA)));
  };

  let cursor = 0;
  while (cursor < items.length) {
    const horizontal = rw >= rh;
    const shortSide = horizontal ? rh : rw;
    const row: typeof items = [items[cursor++]];
    while (cursor < items.length) {
      const next = items[cursor];
      if (worst([...row, next], shortSide) <= worst(row, shortSide)) {
        row.push(next);
        cursor++;
      } else {
        break;
      }
    }
    const rowArea = row.reduce((acc, it) => acc + it.area, 0);
    const thick = shortSide > 0 ? rowArea / shortSide : 0;
    let offset = 0;
    for (const it of row) {
      const span = thick > 0 ? it.area / thick : 0;
      if (horizontal) {
        rects.push({ index: it.index, x: rx, y: ry + offset, width: thick, height: span });
      } else {
        rects.push({ index: it.index, x: rx + offset, y: ry, width: span, height: thick });
      }
      offset += span;
    }
    if (horizontal) {
      rx += thick;
      rw = Math.max(0, rw - thick);
    } else {
      ry += thick;
      rh = Math.max(0, rh - thick);
    }
  }
  return rects.sort((a, b) => a.index - b.index);
}

export interface Sticker {
  client: ReviewClient;
  color: string;
  x: number;
  y: number;
  size: number;
  tilt: number;
}

const STICKER_COLORS = ['#14172a', '#2563eb', '#db2777', '#0ea5a4', '#8b5cf6', '#fb5a5a'];
const STICKER_TILTS = [-0.105, 0.16, -0.12, 0.2, -0.22, 0.13];
const STICKER_DIRECTIONS = [0, 0.62, -0.42, 1.62, -1.32, 2.5];

export function placeStickers(clients: readonly ReviewClient[]): { stickers: Sticker[]; bounds: Bounds } {
  const total = clients.reduce((sum, { requests }) => sum + requests, 0);
  const stickers: Sticker[] = [];
  clients.forEach((client, index) => {
    const size = Math.max(0.2, Math.sqrt(client.requests / total));
    const sticker = { client, size, tilt: STICKER_TILTS[index], color: STICKER_COLORS[index], x: 0, y: 0 };
    let best = Infinity;
    for (let turn = 0; index > 0 && turn < 40; turn++) {
      const angle = STICKER_DIRECTIONS[index] + (turn % 2 ? 1 : -1) * Math.ceil(turn / 2) * 0.16;
      for (let distance = 0.2; distance < 1.6; distance += 0.02) {
        const [x, y] = [Math.cos(angle) * distance, Math.sin(angle) * distance];
        const clear = stickers.every(
          (other, order) => Math.max(Math.abs(x - other.x), Math.abs(y - other.y)) > ((other.size + size) / 2) * (order ? 1.04 : 0.93),
        );
        if (!clear) continue;
        const cost = distance + Math.abs(y) * 0.5 + turn * 0.012 + (x < 0 ? 0.6 : 0);
        if (cost < best) {
          best = cost;
          Object.assign(sticker, { x, y });
        }
        break;
      }
    }
    stickers.push(sticker);
  });
  return { stickers, bounds: boundsOf(stickers, (index) => stickers[index].size * 0.56) };
}

export function packCircles(radii: readonly number[], flatness: number): Placed[] {
  const placed: Placed[] = [];
  radii.forEach((radius, index) => {
    if (index < 2) {
      placed.push({ x: index ? placed[0].radius + radius : 0, y: 0, radius });
      return;
    }
    const weight = placed.reduce((sum, item) => sum + item.radius ** 2, 0);
    const centerX = placed.reduce((sum, item) => sum + item.x * item.radius ** 2, 0) / weight;
    const centerY = placed.reduce((sum, item) => sum + item.y * item.radius ** 2, 0) / weight;
    let best = { cost: Infinity, x: 0, y: 0 };
    placed.forEach((first, order) =>
      placed.slice(order + 1).forEach((second) => {
        const distance = Math.hypot(second.x - first.x, second.y - first.y);
        const [reachFirst, reachSecond] = [first.radius + radius, second.radius + radius];
        if (!distance || distance > reachFirst + reachSecond) return;
        const along = (reachFirst ** 2 - reachSecond ** 2 + distance ** 2) / (2 * distance);
        const across = Math.sqrt(Math.max(0, reachFirst ** 2 - along ** 2));
        const [unitX, unitY] = [(second.x - first.x) / distance, (second.y - first.y) / distance];
        for (const side of [1, -1]) {
          const x = first.x + unitX * along - unitY * across * side;
          const y = first.y + unitY * along + unitX * across * side;
          if (!placed.every((item) => Math.hypot(item.x - x, item.y - y) >= item.radius + radius - 1e-6)) continue;
          const cost = Math.hypot(x - centerX, (y - centerY) * flatness) + radius * 0.3;
          if (cost < best.cost) best = { cost, x, y };
        }
      }),
    );
    placed.push({ x: best.x, y: best.y, radius });
  });
  return placed;
}

export const mirrorCount = ({ cacheHit }: Review) => clamp(Math.round(1 / (1 - Math.min(0.99, cacheHit))), 3, 30);

const HOUR_STOPS: ReadonlyArray<[hour: number, color: Rgb]> = [
  [0, [104, 118, 245]],
  [4, [86, 98, 220]],
  [7, [255, 143, 163]],
  [11, [255, 212, 74]],
  [15, [255, 212, 74]],
  [18, [251, 90, 90]],
  [21, [190, 110, 230]],
  [24, [104, 118, 245]],
];
export function hourColor(hour: number): Rgb {
  const next = Math.max(1, HOUR_STOPS.findIndex(([stop]) => hour <= stop));
  const [[start, from], [end, to]] = [HOUR_STOPS[next - 1], HOUR_STOPS[next]];
  return mix(from, to, (hour - start) / (end - start));
}

type IcePoint = readonly [x: number, y: number, rise: number];
export const ICE_PEAK = 0.47;
const ICE_POINTS: readonly IcePoint[] = [
  [-0.66, 0, 0.02], [-0.55, 0.1, 0.03], [-0.4, 0.14, 0.07], [-0.27, 0.31, 0.05], [-0.12, ICE_PEAK, 0.06], [0.02, 0.33, 0.07], [0.12, 0.19, 0.12], [0.27, 0.29, 0.04], [0.41, 0.12, 0.07], [0.63, 0, 0.02],
  [-0.31, 0.12, 0.24], [-0.06, 0.18, 0.3], [0.25, 0.11, 0.22], [-0.36, 0, 0.3], [0, 0, 0.4], [0.35, 0, 0.28],
  [-0.86, -0.12, 0.03], [-0.98, -0.3, 0], [-0.84, -0.49, 0.03], [-0.66, -0.6, 0], [-0.44, -0.86, 0.02], [-0.16, -1, 0], [0.1, -0.84, 0.03], [0.34, -0.9, 0], [0.62, -0.62, 0.03], [0.93, -0.41, 0], [0.88, -0.15, 0.03],
  [-0.55, -0.17, 0.38], [-0.05, -0.19, 0.52], [0.46, -0.2, 0.4], [-0.6, -0.39, 0.34], [-0.18, -0.42, 0.56], [0.26, -0.44, 0.48], [-0.32, -0.66, 0.36], [0.1, -0.63, 0.4],
];
const ICE_FACES: ReadonlyArray<readonly [number, number, number]> = [
  [0, 1, 13], [1, 10, 13], [1, 2, 10], [2, 3, 10], [3, 11, 10], [3, 4, 11], [10, 11, 14], [10, 14, 13], [4, 5, 11], [5, 6, 11], [6, 12, 11], [11, 12, 14], [12, 15, 14], [6, 7, 12], [7, 8, 12], [8, 15, 12], [8, 9, 15],
  [0, 16, 27], [0, 27, 13], [13, 27, 28], [13, 28, 14], [14, 28, 15], [15, 28, 29], [15, 29, 9], [9, 29, 26], [16, 17, 30], [16, 30, 27], [27, 30, 31], [27, 31, 28], [28, 31, 32], [28, 32, 29], [29, 32, 24], [29, 25, 26], [29, 24, 25],
  [17, 18, 30], [18, 19, 30], [30, 19, 33], [30, 33, 31], [31, 33, 34], [31, 34, 32], [32, 34, 24], [19, 20, 33], [20, 21, 33], [33, 21, 22], [33, 22, 34], [34, 22, 23], [34, 23, 24],
];

function iceColor(a: IcePoint, b: IcePoint, c: IcePoint): Rgb {
  const [ux, uy, uz, vx, vy, vz] = [b[0] - a[0], b[1] - a[1], b[2] - a[2], c[0] - a[0], c[1] - a[1], c[2] - a[2]];
  const [x, y, z] = [uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx];
  const light = Math.max(0, ((-0.55 * x + 0.62 * y + 0.56 * z) * Math.sign(z)) / Math.hypot(x, y, z));
  const height = (a[1] + b[1] + c[1]) / 3;
  if (height > 0) return mix([128, 178, 216], WHITE, Math.min(1, 0.08 + light * 0.96));
  return mix(mix([76, 150, 212], [214, 240, 252], Math.min(1, 0.04 + light * 1.02)), [30, 96, 172], -height * 0.34);
}

export function drawIceberg(g: Context, place: (x: number, y: number) => Point) {
  g.lineWidth = 1;
  g.lineJoin = 'round';
  ICE_FACES.forEach((face) => {
    const [a, b, c] = face.map((index) => ICE_POINTS[index]);
    g.fillStyle = g.strokeStyle = css(iceColor(a, b, c));
    g.beginPath();
    [a, b, c].forEach(([x, y]) => g.lineTo(...place(x, y)));
    g.closePath();
    g.fill();
    g.stroke();
  });
}

export const LANE_COLORS = ['#ffffff', '#ffffff', '#aebcff', '#ffd84d', '#ff8fa8', '#6ff0e0'];
