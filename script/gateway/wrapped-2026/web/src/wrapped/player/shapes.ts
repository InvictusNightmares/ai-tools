import type { CompactNumber, HonorId } from '../copy';
import { PALETTE, STACK_ORDER } from '../models';
import type { Review, ReviewCoin, ReviewTeamItem } from '../review';
import { boundsOf, drawIceberg, hourColor, ICE_PEAK, LANE_COLORS, layoutTreemap, mirrorCount, packCircles, placeStickers, visualTeamWeights, type Sticker } from './artwork';
import type { Cards } from './cards';
import { clamp, createCanvas, hash, mix, NUMBER_FONT, rgb, sampleImage, TAU, WHITE, type Point, type Rgb } from './draw';
import { HONOR_ART } from './honors';
import { blankShape, Motion, type Shape, type TileRect, type Vec3 } from './stage';

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));
const COLORS = PALETTE.map(rgb);

export interface View {
  width: number;
  height: number;
  aspect: number;
  portrait: boolean;
  short: boolean;
  top: number;
}

export interface RidgeRow {
  name: string;
  tokens: number;
  color: number;
  peak: Vec3;
}

export interface TeamBlockPlacement {
  item: ReviewTeamItem;
  at: Vec3;
  width: number;
  height: number;
  active: boolean;
}

export interface CrewColumnPlacement {
  month: string;
  activeUsers: number;
  at: Vec3;
  base: Vec3;
  isPeak: boolean;
}

export interface Shapes {
  cover: () => Shape;
  total: (number: CompactNumber, textFont: string) => Shape;
  days: () => Shape & { baseline: number; x: (day: number) => number; top: (day: number) => number; daily: boolean };
  hours: () => Shape & { tick: (hour: number) => Vec3 };
  teams: () => Shape & { blocks: TeamBlockPlacement[] };
  lead: () => Shape & { band: (day: number, color: number) => Vec3; edge: (day: number, side: 1 | -1) => Vec3 };
  models: () => Shape & { baseline: number; x: (day: number) => number; rows: RidgeRow[] };
  tools: () => Shape & { stickers: Array<Sticker & { at: Vec3; side: number }> };
  reading: () => Shape & { tip: Vec3; slope: Vec3; body: Vec3 };
  cache: () => Shape;
  cost: () => Shape & { coins: Array<ReviewCoin & { at: Vec3; radius: number }> };
  parallel: () => Shape;
  wait: () => Shape;
  crew: () => Shape & { columns: CrewColumnPlacement[] };
  rings: () => Shape & { inner: number; outer: number; tick: (hour: number) => Vec3 };
  title: (honor: HonorId, gap: { top: number; bottom: number }) => Shape;
  summary: (tiles: TileRect[], artwork: ImageData) => Shape;
}

export function createShapes(review: Review, cards: Cards, view: View): Shapes {
  const { count, u } = cards;
  const { portrait, short } = view;
  const aspect = clamp(view.aspect, 0.4, 4);
  const beside = (y = -0.02, x = 0.43): Vec3 => (portrait ? [0, -0.27, 0] : [aspect * x, y, 0]);

  const put = (
    shape: Shape,
    index: number,
    [x, y, z]: Vec3,
    size: number,
    color: Rgb,
    { alpha = 255, angle = 0, tag = 0, raw = false } = {},
  ) => {
    shape.position.set([x, y, z, size], index * 4);
    shape.extra.set([raw ? angle : angle - Math.round(angle / (TAU / 4)) * (TAU / 4), tag], index * 2);
    shape.color.set([color[0], color[1], color[2], alpha], index * 4);
  };

  const fillRegion = (amount: number, left: number, right: number, bottom: number, top: number, inside: (x: number, y: number) => boolean) => {
    const scan = (size: number) => {
      const points: Point[] = [];
      for (let y = bottom + size / 2, row = 0; y < top; y += size, row++)
        for (let x = left + (row % 2 ? size : size / 2); x < right; x += size) if (inside(x, y)) points.push([x, y]);
      return points;
    };
    const probe = Math.sqrt(((right - left) * (top - bottom)) / 2600);
    const area = scan(probe).length * probe * probe;
    if (!(area > 0)) throw new Error('region is too small');
    let size = Math.sqrt(area / amount);
    let points = scan(size);
    for (let tries = 0; tries < 4 && (points.length < amount || points.length > amount * 1.02); tries++) {
      size *= Math.sqrt(points.length / (amount * 1.008));
      points = scan(size);
    }
    for (let tries = 0; tries < 200 && points.length > amount; tries++) {
      size *= 1.004;
      points = scan(size);
    }
    return { size, at: (index: number) => points[Math.min(points.length - 1, Math.floor(((index + 0.5) * points.length) / amount))] };
  };

  const roundedTile = (amount: number, width: number, height: number, radius: number) => {
    const safeAmt = Math.max(1, amount);
    const columns = Math.max(1, Math.round(Math.sqrt((safeAmt * width) / Math.max(1e-4, height))));
    const rows = Math.max(1, Math.floor(safeAmt / columns));
    const full = columns * rows;
    const [stepX, stepY] = [width / columns, height / rows];
    return {
      size: Math.max(stepX, stepY),
      at: (index: number): Point => {
        const cell = index < full ? index : Math.floor(((index - full + 0.5) / Math.max(1, safeAmt - full)) * full);
        let x = ((cell % columns) + 0.5) * stepX;
        let y = (Math.floor(cell / columns) + 0.5) * stepY;
        const overX = Math.max(radius - x, x - (width - radius), 0);
        const overY = Math.max(radius - y, y - (height - radius), 0);
        const distance = Math.hypot(overX, overY);
        if (overX && overY && distance > radius) {
          const pull = 1 - radius / distance;
          x += (x < width / 2 ? 1 : -1) * overX * pull;
          y += (y < height / 2 ? 1 : -1) * overY * pull;
        }
        return [x, y];
      },
    };
  };

  const divide = (weights: readonly number[]) => {
    const total = weights.reduce((sum, value) => sum + value, 0) || 1;
    const last = weights.reduce((found, weight, index) => (weight > 0 ? index : found), -1);
    let left = count;
    return weights.map((weight, index) => {
      const share = index === last ? left : Math.min(left, Math.round((count * weight) / total));
      left -= share;
      return share;
    });
  };

  const stackBases = (columns: ArrayLike<number>[], start: (index: number) => number) =>
    columns.map((column, index) => {
      const bases = new Float32Array(COLORS.length);
      let y = start(index);
      for (const color of STACK_ORDER) {
        bases[color] = y;
        y += column[color];
      }
      return bases;
    });

  return {
    // 封面：六张叠放的彩虹卡片扇标
    cover() {
      const shape = blankShape(count);
      const sheets = [
        [12, 52, 52, 60, -38, 38, 82, 0.94],
        [29, 27, 48, 64, -13, 53, 59, 0.88],
        [61, 8, 50, 68, 24, 86, 42, 0.86],
        [96, 26, 48, 64, 41, 120, 58, 0.9],
        [116, 51, 47, 61, 15, 139.5, 81.5, 0.88],
        [94, 70, 58, 40, 2, 123, 90, 0.9],
      ];
      const unit = portrait ? Math.min((aspect * 1.54) / 160, 0.92 / 130) : Math.min(1.4 / 130, (aspect * 1.02) / 176);
      const shares = divide(sheets.map(([, , width, height]) => width * height));
      let index = 0;
      sheets.forEach(([left, top, width, height, degrees, pivotX, pivotY, alpha], order) => {
        const tile = roundedTile(shares[order], width, height, 10);
        const angle = (degrees / 360) * TAU;
        const [cos, sin] = [Math.cos(angle), Math.sin(angle)];
        for (let k = 0; k < shares[order]; k++, index++) {
          const [tileX, tileY] = tile.at(k);
          const [x, y] = [left + tileX - pivotX, top + tileY - pivotY];
          put(
            shape,
            index,
            [(pivotX + x * cos - y * sin - 88) * unit, -(pivotY + x * sin + y * cos - 62) * unit, order * 0.002],
            tile.size * unit * 1.16,
            COLORS[order],
            { alpha: alpha * 255, angle: -angle },
          );
        }
      });
      shape.center = portrait ? [0, 0.35, 0] : [aspect * 0.45, 0.03, 0];
      return shape;
    },

    // 总量数字
    total({ value, unit }, textFont) {
      const shape = blankShape(count);
      const [width, height] = [1400, 520];
      const g = createCanvas(width, height, true);
      const parts = [
        [value, `800 ${height * 0.98}px ${NUMBER_FONT}`],
        [unit, `900 ${height * 0.4}px ${textFont}`],
      ];
      const widths = parts.map(([text, font]) => {
        g.font = font;
        return g.measureText(text).width;
      });
      const fit = Math.min(1, (width - 20) / (widths[0] + widths[1] + 14));
      g.scale(fit, fit);
      parts.forEach(([text, font], index) => {
        g.font = font;
        g.fillText(text, 6 + index * (widths[0] + 14), height * 0.84);
      });
      const samples = sampleImage(g.getImageData(0, 0, width, height), count, true);
      const [glyphWidth, glyphHeight] = [samples.right - samples.left, samples.bottom - samples.top];
      const scale = Math.min((2 * aspect * (portrait ? 0.9 : 0.86)) / glyphWidth, (portrait ? 0.8 : 1.16) / glyphHeight);
      for (let i = 0; i < count; i++) {
        const [x, y] = samples.at(i, count);
        put(shape, i, [(x - (samples.left + samples.right) / 2) * scale, -(y - (samples.top + samples.bottom) / 2) * scale, 0], samples.step * scale * 0.95, COLORS[cards.color[i]]);
        shape.delay[i] = (0.75 * i) / count + 0.25 * u[i];
      }
      shape.center = [0, portrait ? 0.16 : 0.13, 0];
      return shape;
    },

    // 天际线
    days() {
      const shape = blankShape(count);
      const { days } = review;
      const step = portrait && days > 90 ? 7 : 1;
      const columns = Math.ceil(days / step);
      const width = 2 * aspect * (portrait ? 0.9 : 0.885);
      const pitch = width / columns;
      const used = Array.from({ length: columns }, () => new Uint32Array(COLORS.length));
      for (let i = 0; i < count; i++) used[Math.min(columns - 1, Math.floor(cards.day[i] / step))][cards.color[i]]++;
      const totals = used.map((column) => column.reduce((sum, value) => sum + value, 0));
      const highest = Math.max(1, ...totals);
      const limit = portrait ? 0.92 : (totals.indexOf(highest) + 0.5) / columns < 0.25 ? 0.84 : 1.12;
      const building = Math.min(pitch * 0.84, 0.17);
      let across = 1;
      while (across < 160 && Math.ceil(highest / across) * (building / across) > limit) across++;
      const size = building / across;
      const baseline = portrait ? -0.64 : -0.68;
      const bases = stackBases(used, () => 0);
      const seen = used.map(() => new Uint32Array(COLORS.length));
      for (let i = 0; i < count; i++) {
        const [column, color] = [Math.min(columns - 1, Math.floor(cards.day[i] / step)), cards.color[i]];
        const order = bases[column][color] + seen[column][color]++;
        const row = Math.min(Math.floor(order / across), Math.max(0, Math.floor(totals[column] / across) - 1));
        put(shape, i, [(column + 0.5) * pitch - width / 2 + ((order % across) - (across - 1) / 2) * size, baseline + (row + 0.5) * size, 0], size, COLORS[color]);
        shape.delay[i] = 0.72 * cards.dayRatio[i] + 0.28 * Math.min(1, order / highest);
      }
      const column = (day: number) => Math.min(columns - 1, Math.floor(day / step));
      return Object.assign(shape, {
        baseline,
        daily: step === 1,
        x: (day: number) => (column(day) + 0.5) * pitch - width / 2,
        top: (day: number) => baseline + Math.ceil(totals[column(day)] / across) * size,
      });
    },

    // 二十四小时花瓣
    hours() {
      const shape = blankShape(count);
      const shares = divide(review.hourlyRequests);
      const byHour = Array.from({ length: count }, (_, index) => index).sort((left, right) => (cards.hour[left] % 24) - (cards.hour[right] % 24));
      const outer = portrait ? Math.min(aspect * 0.9, 0.66) : Math.min(0.84, aspect * 0.5);
      const inner = outer * 0.36;
      const [wedge, padding] = [TAU / 24, 0.035];
      const capacity = (radius: number, size: number) => Math.max(1, Math.floor(((wedge - padding) * radius) / size));
      const longest = Math.max(1, ...shares);
      const reach = (size: number) => {
        let radius = inner;
        for (let placed = 0; placed < longest; radius += size) placed += capacity(radius, size);
        return radius;
      };
      let [size, tooBig] = [0.001, 0.05];
      for (let tries = 0; tries < 22; tries++) {
        const middle = (size + tooBig) / 2;
        if (reach(middle) > outer) tooBig = middle;
        else size = middle;
      }
      let next = 0;
      shares.forEach((share, hour) => {
        const color = hourColor(hour + 0.5);
        let [radius, slot, inArc] = [inner, 0, capacity(inner, size)];
        for (let k = 0; k < share; k++) {
          if (slot >= inArc) {
            slot = 0;
            if (share - k >= capacity(radius + size, size)) {
              radius += size;
              inArc = capacity(radius, size);
            }
          }
          const index = byHour[next++];
          const angle = TAU / 4 - (hour * wedge + padding / 2 + ((slot++ + 0.5) / inArc) * (wedge - padding));
          put(shape, index, [Math.cos(angle) * (radius + size / 2), Math.sin(angle) * (radius + size / 2), 0], size * 0.96, color, { angle });
          shape.delay[index] = (0.65 * hour) / 24 + (0.35 * (radius - inner)) / Math.max(1e-4, outer - inner);
        }
      });
      shape.center = beside(-0.03);
      return Object.assign(shape, { tick: (hour: number): Vec3 => [Math.sin(hour * wedge) * inner * 0.74, Math.cos(hour * wedge) * inner * 0.74, 0] });
    },

    // 8 大业务组能量版图：方形化树图色块阵，单组视角时点亮并微浮本组席位
    teams() {
      const shape = blankShape(count);
      const { items, currentId } = review.teams!;
      const activeItems = items.filter((it) => it.tokens > 0);
      const areaW = portrait ? aspect * 1.8 : Math.min(aspect * 1.08, 1.9);
      const areaH = portrait ? 1.02 : short ? 1.26 : 1.4;
      const gap = portrait ? 0.02 : 0.026;
      const visualWeights = visualTeamWeights(activeItems);
      const rects = layoutTreemap(visualWeights, areaW, areaH);
      const shares = divide(visualWeights);
      const mutedTint = rgb('#ffc9be');
      const blocks: TeamBlockPlacement[] = [];
      let index = 0;

      rects.forEach((rect, order) => {
        const item = activeItems[rect.index];
        const share = shares[rect.index];
        const innerW = Math.max(0.04, rect.width - gap);
        const innerH = Math.max(0.04, rect.height - gap);
        const cx = rect.x + rect.width / 2 - areaW / 2;
        const cy = areaH / 2 - (rect.y + rect.height / 2);
        const isCurrent = currentId === null || item.id === currentId;
        const baseColor = rgb(item.color);
        const fillColor: Rgb = currentId === null ? baseColor : isCurrent ? rgb('#14172a') : mix(baseColor, mutedTint, 0.64);
        const radius = Math.min(innerW, innerH) * 0.16;
        const tile = roundedTile(share, innerW, innerH, radius);
        const z = currentId !== null && isCurrent ? 0.035 : 0;
        const alpha = currentId === null || isCurrent ? 255 : 210;

        for (let k = 0; k < share && index < count; k++, index++) {
          const [tx, ty] = tile.at(k);
          put(
            shape,
            index,
            [cx - innerW / 2 + tx, cy + innerH / 2 - ty, z],
            tile.size * 1.05,
            fillColor,
            { alpha },
          );
          shape.delay[index] = (0.55 * order) / Math.max(1, rects.length) + 0.45 * u[index];
        }
        blocks.push({ item, at: [cx, cy, z], width: innerW, height: innerH, active: isCurrent });
      });

      shape.center = portrait ? [0, -0.26, 0] : [aspect * 0.4, short ? -0.04 : -0.02, 0];
      return Object.assign(shape, { blocks });
    },

    // 模型之河
    lead() {
      const shape = blankShape(count);
      const { days } = review;
      const length = portrait ? 1.2 : 2 * aspect * 1.03;
      const size = Math.sqrt((length * (portrait ? aspect * 0.72 : 0.6)) / count);
      const columns = Math.max(1, Math.floor(length / size));
      const spread = (5.5 / Math.max(1, days)) * columns;
      const reach = Math.ceil(spread * 3);
      const bins = Array.from({ length: columns }, () => new Uint32Array(COLORS.length));
      const columnOf = new Uint16Array(count);
      COLORS.forEach((_, color) => {
        const members: number[] = [];
        const raw = new Float32Array(columns);
        for (let i = 0; i < count; i++) {
          if (cards.color[i] !== color) continue;
          raw[Math.min(columns - 1, Math.floor((cards.hour[i] / 24 / Math.max(1, days)) * columns))]++;
          members.push(i);
        }
        if (!members.length) return;
        const smooth = new Float32Array(columns);
        let total = 0;
        raw.forEach((value, column) => {
          for (let offset = -reach; value && offset <= reach; offset++) {
            let target = column + offset;
            if (target < 0) target = -target - 1;
            if (target >= columns) target = 2 * columns - 1 - target;
            if (target < 0 || target >= columns) continue;
            const part = value * Math.exp(-(offset ** 2) / 2 / Math.max(1e-4, spread ** 2));
            smooth[target] += part;
            total += part;
          }
        });
        let [reached, next] = [0, 0];
        for (let column = 0; column < columns; column++) {
          reached += (smooth[column] / Math.max(1e-9, total)) * members.length;
          const end = column === columns - 1 ? members.length : Math.min(members.length, Math.round(reached));
          for (; next < end; next++) {
            columnOf[members[next]] = column;
            bins[column][color]++;
          }
        }
      });
      const totals = bins.map((bin) => bin.reduce((sum, value) => sum + value, 0));
      const squeeze = Math.min(1, (portrait ? aspect * 1.72 : short ? 0.9 : 1.04) / Math.max(1e-4, Math.max(...totals) * size));
      const bases = stackBases(bins, (column) => -totals[column] / 2);
      const seen = bins.map(() => new Uint32Array(COLORS.length));
      const middle = (column: number) => Math.sin((column / columns) * TAU * 1.1 + 0.4) * (portrait ? 0.02 : 0.06);
      const place = (column: number, y: number): Vec3 => {
        const x = (column + 0.5) * size - length / 2;
        return portrait ? [y, -x, 0] : [x, y, 0];
      };
      const columnAt = (day: number) => Math.min(columns - 1, Math.floor((day / Math.max(1, days)) * columns));
      for (let i = 0; i < count; i++) {
        const [column, color] = [columnOf[i], cards.color[i]];
        put(shape, i, place(column, (bases[column][color] + seen[column][color]++ + 0.5) * size * squeeze + middle(column)), size * 0.98, COLORS[color]);
        shape.delay[i] = (0.8 * column) / columns + 0.2 * u[i];
      }
      shape.center = [0, portrait ? -0.17 : -0.24, 0];
      return Object.assign(shape, {
        band: (day: number, color: number) => {
          const column = columnAt(day);
          return place(column, (bases[column][color] + bins[column][color] / 2) * size * squeeze + middle(column));
        },
        edge: (day: number, side: 1 | -1) => {
          const column = columnAt(day);
          const around = Math.round(columns * 0.045);
          let y = -9;
          for (let near = Math.max(0, column - around); near <= Math.min(columns - 1, column + around); near++)
            y = Math.max(y, side * middle(near) + (totals[near] * size * squeeze) / 2);
          return place(column, y * side);
        },
      });
    },

    // 模型脊线
    models() {
      const shape = blankShape(count);
      const { days } = review;
      const steps = 480;
      const rows = review.models.map((model, index) => ({ model, index })).sort((left, right) => left.model.firstDay.localeCompare(right.model.firstDay));
      const width = 2 * aspect * (portrait ? 0.9 : 0.885);
      const [baseline, ceiling] = portrait ? [-0.74, 0.14] : [-0.69, 0.2];
      const gap = Math.min(0.09, (ceiling - baseline) / Math.max(1, rows.length - 1));
      const spread = Math.max(1.1, days / 130);
      const size = portrait ? 0.0058 : 0.007;
      const tail = Math.max(1, Math.round((21 / Math.max(1, days)) * steps));
      const horizon = new Float32Array(steps + 1).fill(-9);
      const daily = review.models.map(() => new Float32Array(days));
      review.activity.forEach(([hour, model, tokens]) => {
        const d = Math.floor(hour / 24);
        if (d >= 0 && d < days && daily[model]) daily[model][d] += tokens;
      });
      const members: number[][] = review.models.map(() => []);
      for (let i = 0; i < count; i++) members[cards.model[i]]?.push(i);

      const ridges = rows.map(({ model, index }, order) => {
        const smooth = new Float32Array(steps + 1);
        for (let step = 0; step <= steps; step++) {
          const day = (step / steps) * (days - 1);
          for (let near = Math.max(0, Math.floor(day - spread * 3)); near <= Math.min(days - 1, Math.ceil(day + spread * 3)); near++)
            smooth[step] += daily[index][near] * Math.exp(-((near - day) ** 2) / 2 / spread ** 2);
        }
        const highest = Math.max(...smooth) || 1;
        const y = baseline + order * gap;
        const amplitude = (portrait ? 0.3 : 0.44) * (0.07 + 0.93 * Math.pow(model.tokens / Math.max(1, review.models[0].tokens), 0.42));
        const heights = Float32Array.from(smooth, (value, step) => {
          const height = amplitude * Math.pow(value / highest, 0.82);
          const lid = (portrait || step >= steps * 0.6 ? 9 : 0.27 + Math.max(0, step / steps - 0.5) * 4) - y;
          return height > lid * 0.7 ? lid * (0.7 + 0.3 * (1 - Math.exp(-(height - lid * 0.7) / (lid * 0.3)))) : height;
        });
        const active = (value: number) => value > highest * 0.002;
        const first = Math.max(0, smooth.findIndex(active) - 6);
        const last = smooth.reduce((latest, value, step) => (active(value) ? step : latest), 0);
        const visible: Array<{ step: number; length: number }> = [];
        for (let step = first; step < Math.min(steps, last + tail); step++) {
          const [here, next] = [y + heights[step], y + heights[step + 1]];
          if ((here + next) / 2 <= (horizon[step] + horizon[step + 1]) / 2 + size * 0.9) continue;
          visible.push({ step, length: Math.hypot(width / steps, next - here) * (1 + 1.6 * Math.min(1, (heights[step] + heights[step + 1]) / 2 / 0.1)) });
        }
        heights.forEach((height, step) => {
          horizon[step] = Math.max(horizon[step], y + height);
        });
        const peak = smooth.indexOf(highest);
        return { model, index, y, heights, last, visible, length: visible.reduce((sum, part) => sum + part.length, 0), peak: Math.max(0, peak) };
      });

      const order = ridges.flatMap(({ index }) => members[index]);
      const shares = divide(ridges.map(({ length }) => length));
      let next = 0;
      ridges.forEach(({ model, y, heights, last, visible, length }, row) => {
        if (!visible.length || !shares[row]) return;
        const color = mix(COLORS[model.color], WHITE, model.color === 0 || model.color === 6 ? 0.28 : 0.1);
        let [passed, part] = [0, 0];
        for (let k = 0; k < shares[row] && next < order.length; k++) {
          const wanted = ((k + 0.5) / shares[row]) * length;
          while (part < visible.length - 1 && passed + visible[part].length < wanted) passed += visible[part++].length;
          const { step, length: partLength } = visible[part];
          const ratio = clamp((wanted - passed) / Math.max(1e-6, partLength), 0, 1);
          const height = heights[step] + (heights[step + 1] - heights[step]) * ratio;
          const across = (step + ratio) / steps;
          const lit = Math.min(1, height / 0.05);
          const veil = lit > 0.5 && k % 3 === 2;
          const index = order[next++];
          const drop = veil ? Math.min(height, 0.1) * Math.pow(u[index], 1.4) : (k % 2) * size * 0.55 * lit;
          const alpha = veil ? 110 * (1 - u[index]) + 24 : step > last ? 150 * Math.max(0, 1 - (step - last) / tail) : 150 + 105 * lit;
          put(shape, index, [(across - 0.5) * width, y + height - drop, row * -0.0004], size * (veil ? 0.85 : 0.86 + 0.42 * lit), color, { alpha, angle: height, tag: across, raw: true });
          shape.delay[index] = (0.55 * row) / ridges.length + 0.45 * across;
        }
      });
      shape.motion = [Motion.breathing, 0, 0, 0];
      return Object.assign(shape, {
        baseline,
        x: (day: number) => (day / Math.max(1, days - 1) - 0.5) * width,
        rows: ridges.map(({ model: { name, tokens, color }, y, heights, peak }): RidgeRow => ({ name, tokens, color, peak: [(peak / steps - 0.5) * width, y + heights[peak], 0] })),
      });
    },

    // 工具贴纸
    tools() {
      const shape = blankShape(count);
      const { stickers, bounds } = placeStickers(review.clients!.items);
      const unit = Math.min((portrait ? aspect * 1.8 : aspect * 1.02) / (bounds.right - bounds.left), (portrait ? 1.1 : 1.42) / (bounds.top - bounds.bottom));
      const shares = divide(stickers.map(({ size }) => size * size));
      let index = 0;
      const placed = stickers.map((sticker, order) => {
        const { size, tilt } = sticker;
        const card = size / Math.sqrt(Math.max(1, shares[order]));
        const [border, radius] = [size * 0.03 + 0.008, size * 0.235];
        const [cos, sin] = [Math.cos(tilt), Math.sin(tilt)];
        const [centerX, centerY] = [(sticker.x - (bounds.left + bounds.right) / 2) * unit, (sticker.y - (bounds.bottom + bounds.top) / 2) * unit];
        const place = (x: number, y: number, z: number): Vec3 => [centerX + (x * cos - y * sin) * unit, centerY + (x * sin + y * cos) * unit, z];
        const color = rgb(sticker.color);
        const half = size / 2 - border + card / 2;
        const corner = Math.max(card, radius - border + card / 2);
        const straight = half - corner;
        const side = 2 * straight + (TAU / 4) * corner;
        const edgeCount = Math.min(shares[order] >> 1, Math.ceil(((side * 4) / card) * 1.15));
        const tile = roundedTile(shares[order] - edgeCount, size, size, radius);
        for (let k = 0; k < shares[order]; k++, index++) {
          shape.delay[index] = (0.45 * order) / stickers.length + 0.55 * u[index];
          if (k >= edgeCount) {
            const [tileX, tileY] = tile.at(k - edgeCount);
            const [x, y] = [tileX - size / 2, size / 2 - tileY];
            const [overX, overY] = [Math.abs(x) - (size / 2 - radius), Math.abs(y) - (size / 2 - radius)];
            const outside = Math.hypot(Math.max(overX, 0), Math.max(overY, 0)) + Math.min(Math.max(overX, overY), 0) - radius;
            put(shape, index, place(x, y, order * 0.003), tile.size * unit * 1.1, outside > -border ? WHITE : color, { angle: tilt });
            continue;
          }
          const along = ((k + 0.5) / edgeCount) * side * 4;
          const quarter = Math.min(3, Math.floor(along / side));
          const rest = along - quarter * side;
          const turn = rest < 2 * straight ? 0 : (rest - 2 * straight) / corner;
          const [x, y] = turn ? [straight + Math.sin(turn) * corner, straight + Math.cos(turn) * corner] : [rest - straight, half];
          const angle = (-quarter * TAU) / 4;
          put(shape, index, place(x * Math.cos(angle) - y * Math.sin(angle), x * Math.sin(angle) + y * Math.cos(angle), order * 0.003 + 0.001), card * unit * 1.15, WHITE, { angle: tilt - turn + angle });
        }
        return { ...sticker, at: [centerX, centerY, 0] as Vec3, side: size * unit };
      });
      shape.center = beside(-0.01, 0.42);
      return Object.assign(shape, { stickers: placed });
    },

    // 读与写冰山
    reading() {
      const shape = blankShape(count);
      const [level, half, depth] = portrait ? [0.02, aspect * 0.92, 0.8] : [0.16, 0.82, 0.92];
      const peak = depth * ICE_PEAK;
      const scale = 440;
      const g = createCanvas(half * 2 * scale, (depth + peak) * scale, true);
      drawIceberg(g, (x, y) => [(x + 1) * half * scale, (peak - y * depth) * scale]);
      const samples = sampleImage(g.getImageData(0, 0, g.canvas.width, g.canvas.height), count);
      for (let i = 0; i < count; i++) {
        const point = samples.at(i, count);
        put(shape, i, [point[0] / scale - half, level + peak - point[1] / scale, 0], (samples.step / scale) * 1.05, samples.color(point));
        shape.delay[i] = (0.8 * point[1]) / g.canvas.height + 0.2 * u[i];
      }
      shape.sea = level;
      shape.center = portrait ? [0, 0, 0] : [aspect * 0.34, 0, 0];
      return Object.assign(shape, {
        tip: [half * -0.12, level + peak + 0.02, 0] as Vec3,
        slope: [half * 0.36, level + depth * 0.37, 0] as Vec3,
        body: [half * -0.04, level - depth * 0.4, 0] as Vec3,
      });
    },

    // 缓存万花筒
    cache() {
      const shape = blankShape(count);
      const mirrors = mirrorCount(review);
      const radius = portrait ? Math.min(aspect * 0.92, 0.68) : Math.min(0.86, aspect * 0.51);
      const size = Math.sqrt((Math.PI * radius * radius * 0.93) / count);
      const points: Point[] = [];
      for (let r = size / 2; r < radius; r += size) {
        const across = Math.max(1, Math.round((r * TAU) / mirrors / size));
        for (let k = 0; k < across; k++) {
          const [ratio, turn] = [r / radius, (k + 0.5) / across];
          if (ratio <= 0.9 + 0.1 * Math.cos((turn - 0.5) * Math.PI) ** 2) points.push([ratio, turn]);
        }
      }
      const each = count / mirrors;
      for (let i = 0; i < count; i++) {
        const mirror = Math.min(mirrors - 1, Math.floor(i / each));
        const [ratio, turn] = points[Math.min(points.length - 1, Math.floor((i / each - mirror) * points.length))];
        put(shape, i, [ratio, turn, 0], size * 1.1, WHITE, { tag: mirror, raw: true });
        shape.delay[i] = (0.55 * mirror) / mirrors + 0.45 * ratio;
      }
      shape.motion = [Motion.kaleidoscope, 0.06, mirrors, radius];
      shape.center = beside();
      return shape;
    },

    // 折算价值金币堆
    cost() {
      const shape = blankShape(count);
      const { coins } = review;
      const total = coins.reduce((sum, { cost }) => sum + cost, 0) || 1;
      const box = portrait
        ? { width: aspect * 1.86, height: 1.08, x: 0, y: -0.28 }
        : { width: aspect * 1.46, height: short ? 1.06 : 1.16, x: aspect * (short ? 0.28 : 0.25), y: short ? -0.32 : -0.31 };
      const placed = packCircles(coins.map(({ cost }) => Math.sqrt(cost / total) + 0.012), portrait ? 0.8 : 1.9);
      const bounds = boundsOf(placed, (index) => placed[index].radius);
      const scale = Math.min(box.width / (bounds.right - bounds.left), box.height / (bounds.top - bounds.bottom), 0.62 / placed[0].radius);
      const shares = divide(coins.map(({ cost }) => cost));
      let index = 0;
      const shown = coins.map((coin, order) => {
        const radius = placed[order].radius * scale - (portrait ? 0.008 : 0.012);
        const [centerX, centerY] = [
          (placed[order].x - (bounds.left + bounds.right) / 2) * scale,
          -(placed[order].y - (bounds.bottom + bounds.top) / 2) * scale,
        ];
        const color = COLORS[coin.color];
        const [rim, groove] = [mix(color, WHITE, 0.42), mix(color, [20, 16, 50], 0.3)];
        const card = radius * Math.sqrt(Math.PI / Math.max(1, shares[order]));
        const end = index + shares[order];
        const add = (r: number, angle: number, size: number, fill: Rgb, z: number) => {
          put(shape, index, [centerX + Math.cos(angle) * r, centerY + Math.sin(angle) * r, z], size, fill, { angle });
          shape.delay[index++] = (0.55 * order) / coins.length + (0.45 * r) / Math.max(1e-4, radius);
        };
        let edge = radius;
        for (let ring = 0; edge > radius * 0.855 + card / 2 && end - index > shares[order] / 2; ring++, edge -= card) {
          const r = edge - card / 2;
          const around = Math.max(6, Math.round((TAU * r) / card));
          for (let k = 0; k < around && index < end; k++)
            add(r, ((k + 0.5 * (ring % 2)) / around) * TAU, card * 1.14, r > radius * 0.9 ? rim : groove, 0.001);
        }
        const inside = end - index;
        const size = edge * Math.sqrt(Math.PI / Math.max(1, inside)) * 1.14;
        for (let k = 0; k < inside; k++) add(Math.sqrt((k + 0.5) / inside) * edge, k * GOLDEN_ANGLE, size, color, 0);
        return { ...coin, at: [centerX, centerY, 0] as Vec3, radius };
      });
      shape.center = [box.x, box.y, 0];
      return Object.assign(shape, { coins: shown });
    },

    // 峰值并发跑道
    parallel() {
      const shape = blankShape(count);
      const lanes = review.concurrency!.peak;
      const gap = (portrait ? 3.4 : 6.6) / lanes;
      const each = count / lanes;
      const size = Math.min(0.0165, gap * 0.6);
      const across = clamp(Math.round((gap * 0.2) / size), 1, 7);
      const [far, near] = [-10, 2.35];
      const colors = LANE_COLORS.map(rgb);
      for (let i = 0; i < count; i++) {
        const lane = Math.min(lanes - 1, Math.floor(i / each));
        const inLane = i - Math.floor(lane * each);
        const row = Math.floor(inLane / across);
        const beam = 40 + Math.floor(hash(lane + 5) * 32);
        const [segment, step] = [Math.floor(row / beam), row % beam];
        const segments = Math.max(1, Math.round(each / across / beam));
        const along = (hash(lane + 41) + (segment + 0.5 * hash(lane * 7 + segment)) / segments + (step * size * 0.92) / (near - far)) % 1;
        const x = (lane - (lanes - 1) / 2) * gap + ((inLane % across) - (across - 1) / 2) * size;
        put(shape, i, [x, along, -(portrait ? 0.74 : 0.62) + 0.02 * hash(lane + 3)], size, colors[Math.floor(hash(lane + 17) * 6)], {
          alpha: 14 + 241 * Math.pow(step / beam, 1.5),
          tag: 0.55 + 0.9 * hash(lane + 91),
          raw: true,
        });
        shape.delay[i] = u[i];
      }
      shape.motion = [Motion.runway, 0.125, far, near];
      shape.center = [0, portrait ? 0.02 : -0.02, 0];
      return shape;
    },

    // 最久等待沙漏
    wait() {
      const shape = blankShape(count);
      const [half, wide] = portrait ? [0.48, aspect * 0.66] : [0.72, 0.5];
      const wall = (y: number) => 0.02 + (wide - 0.02) * Math.pow(Math.sin((Math.min(1, Math.abs(y) / half) * Math.PI) / 2), 1.5);
      const sands = (['#ffcd60', '#ffb248', '#ffe096'] as const).map(rgb);
      const [frame, stream] = [Math.round(count * 0.1), Math.round(count * 0.012)];
      const sand = count - frame - stream;
      const caps = Math.round(frame * 0.42);
      const slant = (x: number) => (Math.hypot(x / wide, 0.11) - 0.11) * half;
      const top = fillRegion(sand, -wide, wide, 0, half * 0.74, (x, y) => Math.abs(x) < wall(y) - 0.022);
      const bottom = fillRegion(sand, -wide, wide, 0.012 - half, -half * 0.46, (x, y) => Math.abs(x) < wall(y) - 0.022 && y < -half * 0.463 - slant(x) * 0.46);
      const inOrder = ({ at }: typeof top, early: (point: Point) => number) =>
        Array.from({ length: sand }, (_, index) => at(index))
          .map((point) => ({ point, early: early(point) }))
          .sort((left, right) => left.early - right.early)
          .map(({ point }) => point);
      const leaving = inOrder(top, ([x, y]) => slant(x) * 0.28 - y);
      const landing = inOrder(bottom, ([x, y]) => y + slant(x) * 0.46);
      const capWidth = 2 * (wide + 0.07);
      const capSize = Math.sqrt((capWidth * 0.036) / (caps / 2));
      const capColumns = Math.round(capWidth / capSize);
      const capCells = Math.max(1, Math.floor(caps / 2 / capColumns)) * capColumns;
      for (let i = 0; i < count; i++) {
        if (i < caps) {
          const cell = Math.floor(i / 2) % capCells;
          put(shape, i, [((cell % capColumns) + 0.5) * capSize - capWidth / 2, (i % 2 ? 1 : -1) * (half + 0.006 + Math.floor(cell / capColumns) * capSize), 0.002], capSize * 1.04, WHITE);
          shape.delay[i] = 0.3 * u[i];
        } else if (i < frame) {
          const y = (((i - caps) / (frame - caps)) * 2 - 1) * half;
          put(shape, i, [(i % 2 ? 1 : -1) * (wall(y) + ((i >> 1) % 4) * 0.0042), y, 0.002], 0.0074, WHITE);
          shape.delay[i] = 0.3 * u[i];
        } else if (i < frame + stream) {
          put(shape, i, [(u[i] - 0.5) * 0.012, 0, 0], 0.0085, sands[2], { angle: cards.v[i], tag: 1, raw: true });
          shape.delay[i] = 0.8;
        } else {
          const order = i - frame - stream;
          const [[x, y], [landingX, landingY]] = [leaving[order], landing[order]];
          put(shape, i, [x, y, landingX], top.size * 1.03, sands[Math.floor((order / sand) * 9) % 3], { angle: landingY, tag: 2 + order / sand, raw: true });
          shape.delay[i] = 0.2 + (0.6 * y) / half + 0.2 * u[i];
        }
      }
      shape.motion = [Motion.sand, 3.8, 0.012 - half, 0];
      shape.center = portrait ? [0, -0.24, 0] : beside();
      return shape;
    },

    // 同行人数规模：月度活跃人数逐阶攀升的渐变能量阶梯（少于 2 个月时展示旋转星环）
    crew() {
      const shape = blankShape(count);
      const { monthly, activeUsers } = review.crew!;
      const ramp = ['#064e3b', '#0a7d58', '#10b981', '#34d399', '#fbbf24'].map(rgb);
      const columns: CrewColumnPlacement[] = [];

      if (monthly.length >= 2) {
        const areaW = portrait ? aspect * 1.72 : Math.min(aspect * 1.02, 1.8);
        const areaH = portrait ? 0.92 : short ? 1.15 : 1.3;
        const baseline = -areaH / 2;
        const peakUsers = Math.max(1, ...monthly.map((m) => m.active_users));
        const pitch = areaW / monthly.length;
        const colW = Math.min(pitch * 0.72, 0.26);
        const weights = monthly.map((m) => Math.max(1, m.active_users));
        const shares = divide(weights);
        let index = 0;

        monthly.forEach((m, order) => {
          const share = shares[order];
          const isPeak = m.active_users === peakUsers;
          const colH = Math.max(0.14, (m.active_users / peakUsers) * areaH);
          const cx = (order + 0.5) * pitch - areaW / 2;
          const tile = roundedTile(share, colW, colH, Math.min(colW * 0.32, 0.06));
          const tone = (order / Math.max(1, monthly.length - 1)) * 3;
          const baseCol = isPeak ? ramp[4] : mix(ramp[Math.floor(tone)], ramp[Math.min(3, Math.floor(tone) + 1)], tone % 1);
          const capCol = mix(baseCol, WHITE, isPeak ? 0.12 : 0.22);

          for (let k = 0; k < share && index < count; k++, index++) {
            const [tx, ty] = tile.at(k);
            const yRatio = 1 - ty / colH;
            const col = mix(baseCol, capCol, yRatio * 0.65);
            put(shape, index, [cx - colW / 2 + tx, baseline + colH - ty, isPeak ? 0.015 : 0], tile.size * 1.06, col);
            shape.delay[index] = (0.65 * order) / monthly.length + 0.35 * yRatio;
          }
          columns.push({
            month: m.month,
            activeUsers: m.active_users,
            at: [cx, baseline + colH + 0.055, 0],
            base: [cx, baseline - 0.06, 0],
            isPeak,
          });
        });
        shape.center = portrait ? [0, -0.27, 0] : [aspect * 0.41, short ? -0.04 : -0.02, 0];
        return Object.assign(shape, { columns });
      }

      // 单月兜底：按活跃人数排布金色与翠绿相间的螺旋人潮星阵
      const clusters = Math.max(3, Math.min(activeUsers, 48));
      const maxR = portrait ? Math.min(aspect * 0.72, 0.54) : Math.min(0.68, aspect * 0.42);
      const each = Math.floor(count / clusters);
      let index = 0;
      for (let c = 0; c < clusters; c++) {
        const cr = Math.sqrt((c + 0.5) / clusters) * maxR;
        const ca = c * GOLDEN_ANGLE;
        const [cx, cy] = [Math.cos(ca) * cr, Math.sin(ca) * cr];
        const dotR = maxR * 0.11 * (1 - 0.35 * (cr / maxR));
        const col = ramp[c % ramp.length];
        const take = c === clusters - 1 ? count - index : each;
        for (let k = 0; k < take && index < count; k++, index++) {
          const r = Math.sqrt((k + 0.5) / take) * dotR;
          const a = k * GOLDEN_ANGLE;
          put(shape, index, [cx + Math.cos(a) * r, cy + Math.sin(a) * r, 0], dotR * Math.sqrt(Math.PI / take) * 1.25, col);
          shape.delay[index] = (0.7 * c) / clusters + 0.3 * u[index];
        }
      }
      shape.motion = [Motion.sway, 0.04, 1.0, 0];
      shape.center = portrait ? [0, -0.27, 0] : [aspect * 0.42, -0.02, 0];
      return Object.assign(shape, { columns });
    },

    // 2026 年轮
    rings() {
      const shape = blankShape(count);
      const { days } = review;
      const outer = portrait ? Math.min(aspect * 0.82, 0.58) : Math.min(0.84, aspect * 0.52);
      const inner = outer * 0.15;
      const thickness = (outer - inner) / Math.max(1, days);
      const wedge = TAU / 24;
      const inHour = new Uint32Array(Math.max(24, days * 24));
      for (let i = 0; i < count; i++) inHour[Math.min(inHour.length - 1, cards.hour[i])]++;
      const seen = new Uint32Array(inHour.length);
      for (let i = 0; i < count; i++) {
        const hour = Math.min(inHour.length - 1, cards.hour[i]);
        const radius = inner + (cards.day[i] + 0.5 + (cards.v[i] - 0.5) * (days > 60 ? 1.5 : 0.8)) * thickness;
        const sweep = review.dailyOnly.has(cards.day[i]) ? TAU : wedge;
        const angle = TAU / 4 - ((hour % 24) + (seen[hour]++ + u[i]) / Math.max(1, inHour[hour])) * sweep;
        put(shape, i, [Math.cos(angle) * radius, Math.sin(angle) * radius, 0], outer * 0.012, COLORS[cards.color[i]], { alpha: 235, angle });
        shape.delay[i] = 0.85 * cards.dayRatio[i] + 0.15 * u[i];
      }
      shape.center = portrait ? [0, -0.24, 0] : beside();
      return Object.assign(shape, { inner, outer, tick: (hour: number): Vec3 => [Math.sin(hour * wedge) * (outer + 0.05), Math.cos(hour * wedge) * (outer + 0.05), 0] });
    },

    // 称号图案
    title(honor, gap) {
      const shape = blankShape(count);
      const art = HONOR_ART[honor];
      const room = clamp((2 * (gap.bottom - gap.top)) / view.height - 0.06, 0.24, 0.9);
      const center: Vec3 = portrait ? [0, 1 - (gap.top + gap.bottom) / view.height, 0] : [aspect * (art ? 0.44 : 0.43), 0, 0];
      shape.center = center;
      if (!art) {
        const scale = portrait ? Math.min(aspect * 0.71, room * 0.8) : Math.min(aspect * 0.4, 0.76);
        const inks = ['#15172b', '#15172b', '#2563eb', '#ffffff', '#fb5a5a', '#db2777', '#15172b', '#0e9f6e'].map(rgb);
        const lines = 26;
        for (let i = 0; i < count; i++) {
          const line = i % lines;
          const around = Math.floor(count / lines) + (line < count % lines ? 1 : 0);
          const along = Math.floor(i / lines) / around;
          put(shape, i, [along * TAU, (((line + 0.5) / lines) * 2 - 1) * scale * 0.2, 0], scale * 0.0158, inks[Math.floor((line * 8) / lines)], { raw: true });
          shape.delay[i] = 0.8 * along + 0.2 * u[i];
        }
        shape.motion = [Motion.infinity, 0.42, scale, 0];
        return shape;
      }
      const quality = 5;
      const size = 120 * quality;
      const g = createCanvas(size, size, true);
      g.scale(quality, quality);
      g.translate(10, 10);
      art(g);
      const samples = sampleImage(g.getImageData(0, 0, size, size), count);
      const unit = (portrait ? Math.min(aspect * 1.62, room) : Math.min(aspect * 0.96, 1.42)) / (100 * quality);
      for (let i = 0; i < count; i++) {
        const point = samples.at(i, count);
        put(shape, i, [(point[0] - size / 2) * unit, (size / 2 - point[1]) * unit, 0], samples.step * unit * 1.06, samples.color(point));
        shape.delay[i] = 0.55 * (1 - point[1] / size) + 0.45 * u[i];
      }
      shape.motion = [Motion.sway, 0.045, 1.15, 0];
      return shape;
    },

    // 总结页卡片取样
    summary(tiles, artwork) {
      const shape = blankShape(count);
      const samples = sampleImage(artwork, count);
      const unit = 2 / artwork.height;
      for (let i = 0; i < count; i++) {
        const point = samples.at(((i * 0.6180339887) % 1) * count, count);
        put(shape, i, [(point[0] - artwork.width / 2) * unit, (artwork.height / 2 - point[1]) * unit, 0], samples.step * unit * 1.1, samples.color(point));
        shape.delay[i] = 0.55 * ((point[0] / artwork.width) * 0.6 + (point[1] / artwork.height) * 0.4) + 0.45 * u[i];
      }
      shape.tiles = tiles;
      return shape;
    },
  };
}
