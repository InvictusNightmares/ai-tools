import { dollars, integer, titleLines, type CompactNumber, type HonorId, type PageId, type ReviewCopy } from '../copy';
import { PALETTE } from '../models';
import type { Review } from '../review';
import { hoursShare, type Honor } from './honors';
import { html, type Markup } from './markup';
import type { SummaryTile } from './poster';
import type { Shapes, View } from './shapes';
import type { Flight, Shape, Vec3 } from './stage';

export interface Label {
  kind: string;
  at: Vec3;
  content: Markup;
}

export interface ScopeSummaryOption {
  id: string;
  name: string;
  region: string;
  kind: 'department' | 'team';
}

export interface Scene {
  id: 'cover' | PageId;
  key: string;
  background: string;
  ink: string;
  accent: string;
  duration: number;
  flight: Flight;
  reveal: number;
  lighting?: number;
  shape: (shapes: Shapes) => Shape;
  content: () => Markup;
  labels?: (shape: Shape) => Label[];
}

export interface SceneContext {
  review: Review;
  copy: ReviewCopy;
  scopes: readonly ScopeSummaryOption[];
  honors: Honor[];
  honor: () => Honor;
  view: () => View;
  textFont: string;
  iconUrl: (id: string) => string | undefined;
  titleGap: () => { top: number; bottom: number };
  summaryShape: (shapes: Shapes) => Shape;
  summaryContent: () => Markup;
}

const percent = (share: number) => Math.round(share * 100);

function toolShare(share: number) {
  const prefix = share > 0 && share < 0.01 ? '<' : share > 0.99 && share < 1 ? '>' : '';
  const value = prefix === '<' ? 1 : prefix === '>' ? 99 : share * 100;
  return { prefix, value, text: `${prefix}${integer(value)}%` };
}

const honorCopy = (copy: ReviewCopy, { id, value, detail }: Honor) => ({
  name: copy.honors[id].name,
  why: copy.honors[id].why(value, detail),
});
const FULL_ATTENDANCE: readonly HonorId[] = ['perpetual', 'rookie'];

const counter = (value: number, format: 'integer' | 'dollars' | 'decimal1' = 'integer') =>
  html`<span data-count="${value}" data-format="${format}" aria-hidden="true">0</span><span class="kw-sr">${format === 'dollars' ? dollars(value) : format === 'decimal1' ? value.toFixed(1) : integer(value)}</span>`;
const unit = (text: string) => html`<i>${text}</i>`;
const line = (text: string | false | Markup) => html`${text !== '' && html`<p class="kw-line kw-rise">${text}</p>`}`;
const compactLabel = ({ value, unit: suffix }: CompactNumber) => html`<b>${value}<small>${suffix}</small></b>`;

export function buildScenes(context: SceneContext): Scene[] {
  const { review, copy, scopes, honors, honor, view } = context;
  const compact = (value: number, spaced = copy.compact(value)) =>
    spaced.unit && copy.separator === '，' ? `${spaced.value} ${spaced.unit}` : spaced.value + spaced.unit;
  const join = (...parts: Array<string | false | null | undefined>) => parts.filter(Boolean).join(copy.separator);

  const hero = (place: 'top' | 'side', digits: number, number: Markup, caption: string, text: string | false | Markup = false) =>
    html`<section class="kw-copy-block kw-${place}"><h2><span class="kw-reveal"><span class="kw-number" style="--digits:${Math.max(3, digits)}">${number}</span></span><span class="kw-caption kw-rise">${caption}</span></h2>${text && line(text)}</section>`;
  const width = (value: number, extra = 0) => {
    const text = integer(value);
    const marks = text.replace(/\d/g, '').length;
    return text.length - marks / 2 + extra;
  };
  const scenes: Scene[] = [];
  const add = (
    id: Scene['id'],
    colors: [background: string, ink: string, accent: string],
    duration: number,
    flight: [duration: number, spread: number, chaos: number],
    scene: Pick<Scene, 'content'> & Partial<Scene>,
  ) => {
    const base: Scene = {
      id,
      key: id,
      background: colors[0],
      ink: colors[1],
      accent: colors[2],
      duration,
      flight: { duration: flight[0], spread: flight[1], chaos: flight[2] },
      reveal: 0.42,
      shape: (shapes) => shapes[id as Exclude<Scene['id'], 'total' | 'title' | 'summary'>](),
      content: scene.content,
    };
    scenes.push(Object.defineProperties(base, Object.getOwnPropertyDescriptors(scene)));
  };
  const anchored = <T extends Shape>(shape: (shapes: Shapes) => T, labels: (shape: T) => Label[]): Pick<Scene, 'shape' | 'labels'> => ({
    shape,
    labels: (built) => labels(built as T),
  });
  const monthLabels = (x: (day: number) => number, y: number) =>
    review.months.map(
      ({ month, start }): Label => ({
        kind: 'below month',
        at: [x(Math.min(review.days - 1, start + Math.min(14, (review.days - start) / 2))), y, 0],
        content: html`${copy.month(month)}`,
      }),
    );
  const hourTicks = (tick: (hour: number) => Vec3) => [0, 6, 12, 18].map((hour): Label => ({ kind: 'tick', at: tick(hour), content: html`${hour}` }));

  const scopeTitle = review.scopeKind === 'department' ? review.brandName : `${review.brandName} · ${review.scopeName}`;

  // 0. 封面（附快速视角切换条）
  add('cover', ['#ffffff', '#14172a', '#14172a'], 0, [2, 0.5, 1], {
    content: () =>
      html`<section class="kw-copy-block kw-cover">
        <p class="kw-eyebrow kw-rise">${scopeTitle}</p>
        <h1><span class="kw-reveal"><span>${review.year}</span></span></h1>
        <div class="kw-actions kw-rise">
          <button type="button" class="kw-button" data-action="start">${copy.controls.start}</button>
          <button type="button" class="kw-button kw-quiet" data-action="startWithSound">${copy.controls.startWithSound}</button>
        </div>
        ${scopes.length > 1 &&
        html`<div class="kw-cover-scopes kw-rise" role="group" aria-label="${copy.controls.switchScope}">
          ${scopes.map(
            (s) =>
              html`<button type="button" data-scope="${s.id}" aria-pressed="${s.id === review.scopeId ? 'true' : 'false'}">${s.name}</button>`,
          )}
        </div>`}
      </section>`,
  });

  // 1. 总量（深蓝）
  add('total', ['#10163a', '#ffffff', '#ffffff'], 6, [2.5, 0.7, 1.15], {
    reveal: 0.62,
    shape: (shapes) => shapes.total(copy.compact(review.tokens), context.textFont),
    content: () =>
      html`<section class="kw-copy-block kw-total"><p class="kw-full kw-rise">${counter(review.tokens)}<small>Token</small></p>${line(copy.total(review.requests))}</section>`,
  });

  // 2. 天数（浅蓝天际线）
  if (review.activeDays >= 5) {
    const { usedDays, streakDays, dailyTokens } = review;
    add('days', ['#dbe7ff', '#101a3d', '#2563eb'], 6.5, [2.4, 0.8, 0.75], {
      content: () =>
        hero(
          'top',
          width(usedDays),
          counter(usedDays),
          copy.days.caption,
          streakDays >= 3 && (streakDays === review.activeDays && streakDays === usedDays ? copy.days.everyDay : copy.days.streak(streakDays)),
        ),
      ...anchored(
        (shapes) => shapes.days(),
        ({ daily, x, top, baseline }) => {
          const busiest = dailyTokens.indexOf(Math.max(...dailyTokens));
          const date = new Date(Date.parse(review.from) + busiest * 86_400_000).toISOString();
          return [
            ...(daily ? [{ kind: 'above pin', at: [x(busiest), top(busiest) + 0.02, 0] as Vec3, content: html`${compactLabel(copy.compact(dailyTokens[busiest]))}${copy.date(date)}` }] : []),
            ...monthLabels(x, baseline - 0.03),
          ];
        },
      ),
    });
  }

  // 3. 时段（深靛 24 小时花瓣）
  if (review.activeDays >= 5 && review.hourlyRequests.length) {
    const night = hoursShare(review, 0, 6);
    add('hours', ['#1b1449', '#ffffff', '#ffd44a'], 6, [2.2, 0.7, 0.8], {
      content: () =>
        hero(
          'side',
          width(review.peakHour, 1.5),
          html`${counter(review.peakHour)}${unit(copy.hours.unit)}`,
          review.scopeKind === 'department' ? copy.hours.captionDept : copy.hours.captionTeam,
          night >= 0.05 && copy.hours.night(percent(night)),
        ),
      ...anchored((shapes) => shapes.hours(), ({ tick }) => hourTicks(tick)),
    });
  }

  // 4. 8 大业务组版图 / 组内席位（暖珊瑚色块阵；各组占比经最大余数法配平合计严格 100.0%）
  if (review.teams && review.teams.items.length >= 2) {
    const { totalTeams, items, currentId, currentRank, currentDisplayPct } = review.teams;
    const leader = items[0];
    const teamPct = currentDisplayPct ?? 0;
    const pctDigits = teamPct.toFixed(1).length - 0.5;
    add('teams', ['#ff8a75', '#3b0a14', '#3b0a14'], 7, [2.3, 0.7, 0.8], {
      content: () =>
        currentId === null
          ? hero('side', width(totalTeams), counter(totalTeams), copy.teams.captionDept, copy.teams.lineDept(leader.name, leader.displayPct.toFixed(1)))
          : hero(
              'side',
              pctDigits + 0.8,
              html`${counter(teamPct, 'decimal1')}${unit('%')}`,
              copy.teams.captionTeam,
              copy.teams.lineTeam(currentRank ?? 1, totalTeams),
            ),
      ...anchored(
        (shapes) => shapes.teams(),
        ({ blocks }) =>
          blocks.flatMap(({ item, at, width: bw, height: bh, active }): Label[] => {
            const pxW = (bw * view().height) / 2;
            const pxH = (bh * view().height) / 2;
            if (pxW < 40 || pxH < 26) return [];
            const pctText = `${item.displayPct.toFixed(1)}%`;
            const isLightBlock = item.color === '#fbbf24' && currentId === null;
            const chars = [...item.name].reduce((sum, ch) => sum + (ch.charCodeAt(0) > 127 ? 1 : 0.62), 0);
            const showPct = pxH >= 40 && pxW >= 48;
            const fitW = (pxW * 0.84) / Math.max(2, chars);
            const fitH = pxH * (showPct ? 0.25 : 0.38);
            const size = Math.min(24, Math.max(10.5, Math.min(fitW, fitH)));
            return [
              {
                kind: `team ${active ? 'team-active' : 'team-muted'} ${isLightBlock ? 'dark' : ''}`,
                at,
                content: html`<div style="font-size:${size.toFixed(1)}px"><strong>${item.name}</strong>${showPct && html`<span>${pctText}</span>`}</div>`,
              },
            ];
          }),
      ),
    });
  }

  // 5. 所有模型（玄黑脊线）
  if (review.models.length >= 4) {
    const count = review.models.length;
    const newest = review.models
      .filter(({ tokens }) => tokens / review.tokens > 0.0005)
      .sort((left, right) => right.firstDay.localeCompare(left.firstDay))[0];
    add('models', ['#101216', '#ffffff', '#ffd65a'], 6.5, [2.6, 0.8, 0.8], {
      content: () =>
        hero('top', width(count), counter(count), copy.models.caption, newest && newest.firstDay > review.from ? copy.models.newest(newest.name) : copy.models.line),
      ...anchored(
        (shapes) => shapes.models(),
        ({ rows, x, baseline }) => {
          const { portrait, aspect } = view();
          const kept: Label[] = [];
          [...rows]
            .sort((left, right) => right.tokens - left.tokens)
            .slice(0, 9)
            .forEach(({ name, tokens, color, peak }) => {
              const at: Vec3 = [peak[0], peak[1] + 0.035, 0];
              const underTitle = at[0] / aspect < (portrait ? 0.8 : 0.04) && at[1] > (portrait ? 0.32 : 0.28);
              const crowded = kept.some((other) => Math.abs(other.at[0] - at[0]) < 0.44 && Math.abs(other.at[1] - at[1]) < 0.104);
              if (kept.length < (portrait ? 4 : 6) && tokens / review.tokens >= 0.008 && !underTitle && !crowded)
                kept.push({ kind: 'above ridge', at, content: html`<i style="--dot:${PALETTE[color]}"></i>${name}` });
            });
          return [...kept, ...monthLabels(x, baseline - 0.035)];
        },
      ),
    });
  }

  // 6. 主力模型（纯白模型之河；按模型系列归口主力，不再将同系多版本拆散）
  if (review.models.length >= 2 && review.days >= 7) {
    const { leadFamily, reigns } = review;
    const leadPct = Math.max(1, percent(leadFamily.share));
    const switches = Math.max(0, reigns.length - 1);
    const second = review.families[1];
    const secondPct = second ? percent(second.share) : 0;
    add('lead', ['#ffffff', '#14172a', '#fb5a5a'], 6.5, [2.3, 0.8, 0.7], {
      content: () =>
        hero(
          'top',
          width(leadPct, 0.8),
          html`${counter(leadPct)}${unit('%')}`,
          copy.lead.caption(leadFamily.name),
          switches >= 1
            ? copy.lead.lineSwitches(switches, second && secondPct >= 5 ? `${second.name}占 ${secondPct}%` : '')
            : second && secondPct >= 5
              ? copy.lead.lineSecond(second.name, secondPct)
              : '从头到尾稳坐第一',
        ),
      ...anchored(
        (shapes) => shapes.lead(),
        ({ band, edge }) =>
          review.reigns.map(({ model, start, end }, index): Label => {
            const middle = (start + end) / 2;
            const { name, color } = review.models[model];
            if (view().portrait) return { kind: 'chip reign', at: band(middle, color), content: html`${name}` };
            const under = index % 2 === 1 && middle < review.days * 0.55;
            const [x, y, z] = edge(middle, under ? -1 : 1);
            return { kind: `${under ? 'below' : 'above'} reign`, at: [x, y + (under ? -0.05 : 0.05), z], content: html`${name}` };
          }),
      ),
    });
  }

  // 7. 缓存（深青万花筒）
  if (review.cacheHit >= 0.25) {
    const saving = review.cacheSaving > 1e4 ? Math.round(review.cacheSaving / 1e3) * 1e3 : review.cacheSaving;
    add('cache', ['#062a3a', '#eafffb', '#5eead4'], 6.5, [2.4, 0.6, 0.7], {
      content: () =>
        hero('side', width(review.cacheHit * 100, 0.6), html`${counter(review.cacheHit * 100)}${unit('%')}`, copy.cache.caption, saving >= 1 && copy.cache.saved(dollars(saving))),
    });
  }

  // 8. 工具（浅杏贴纸）
  if (review.clients && review.clients.items.length >= 2) {
    const { items, since } = review.clients;
    const lead = toolShare(items[0].share);
    const others = items.slice(1, 3).map(({ name, share }) => `${name} ${toolShare(share).text}`);
    add('tools', ['#ffe2d1', '#2a1710', '#14172a'], 6, [2.1, 0.6, 0.8], {
      content: () =>
        hero(
          'side',
          width(lead.value, 0.6 + lead.prefix.length),
          html`${lead.prefix}${counter(lead.value)}${unit('%')}`,
          copy.tools.caption(items[0].name),
          join(...others, since > review.firstUsed && copy.tools.since(copy.date(since))),
        ),
      ...anchored(
        (shapes) => shapes.tools(),
        ({ stickers }) =>
          stickers.flatMap(({ client, at, side, tilt }): Label[] => {
            const size = (side * view().height) / 2;
            const url = client.brand && context.iconUrl(client.brand.logo.id);
            return url && size >= 18
              ? [{ kind: 'icon', at, content: html`<img alt="" src="${url}" style="width:${Math.round(size * 0.54)}px;transform:rotate(${(-tilt * 57.3).toFixed(1)}deg)">` }]
              : [];
          }),
      ),
    });
  }

  // 9. 读与写（冰山海面）
  const ratio = review.outputTokens > 0 ? review.inputTokens / review.outputTokens : 0;
  if (ratio >= 8) {
    add('reading', ['#d8effb', '#0b2c4d', '#0a6fc0'], 6.5, [2.4, 0.7, 0.7], {
      content: () =>
        hero('top', width(ratio, 1), html`${counter(ratio)}${unit(':1')}`, copy.reading.caption, copy.reading.line(compact(review.inputTokens / Math.max(1, review.requests)))),
      ...anchored(
        (shapes) => shapes.reading(),
        ({ tip, slope, body }) => [
          {
            ...(view().portrait || view().short ? { kind: 'beside', at: slope } : { kind: 'above pin', at: tip }),
            content: html`${compactLabel(copy.compact(review.outputTokens))}${copy.reading.written}`,
          },
          { kind: 'deep', at: body, content: html`${compactLabel(copy.compact(review.inputTokens))}${copy.reading.read}` },
        ],
      ),
    });
  }

  // 10. 峰值并发（电光蓝光速跑道）
  if (review.concurrency && review.concurrency.peak >= 5) {
    const { peak, at } = review.concurrency;
    const moment = `${copy.date(at)} ${at.slice(11, 16)}`;
    add('parallel', ['#2138f2', '#ffffff', '#ffd84d'], 6.5, [2, 0.5, 0.6], {
      content: () =>
        hero('top', width(peak), counter(peak), copy.parallel.caption, review.partialSince ? copy.parallel.since(copy.date(review.partialSince), moment) : moment),
    });
  }

  // 11. 折算价值（浅紫金币堆）
  if (review.cost >= 1 && review.coins.length) {
    const priced = review.months.filter(({ cost }) => cost > 0);
    const top = priced.reduce((best, month) => (month.cost > best.cost ? month : best), priced[0]);
    const hasSavings = review.actualCost > 0 && review.savedCost > 0;
    const savedPct = hasSavings ? ((review.savedCost / Math.max(1, review.cost)) * 100).toFixed(1) : '';
    add('cost', ['#ece6ff', '#1d1640', '#1d1640'], 7, [2.4, 0.75, 0.75], {
      content: () =>
        html`<section class="kw-copy-block kw-top">
          <h2>
            <span class="kw-reveal"><span class="kw-number" style="--digits:${Math.max(3, width(review.cost, 1.8))}">${unit('≈')}${counter(review.cost, 'dollars')}</span></span>
          </h2>
          ${line(
            join(
              copy.cost.line,
              review.unpricedRequests > 0
                ? copy.cost.unpriced(review.unpricedRequests)
                : priced.length > 1 && top && copy.cost.topMonth(copy.month(top.month), dollars(top.cost)),
            ),
          )}
          ${hasSavings &&
          html`<div class="kw-cost-save kw-rise">
            <span class="kw-cost-actual">${copy.cost.actual(dollars(review.actualCost))}</span>
            <span class="kw-cost-saved">${copy.cost.saved(dollars(review.savedCost), savedPct)}</span>
          </div>`}
        </section>`,
      ...anchored(
        (shapes) => shapes.cost(),
        ({ coins }) =>
          coins.flatMap(({ name, brand, color, cost, at, radius }): Label[] => {
            const size = (radius * view().height) / 2;
            const url = brand && context.iconUrl(brand.logo.id);
            const text = Math.min(32, size * 0.215);
            const label = name || copy.cost.other;
            if (size < 15 || (!url && size < 21)) return [];
            if (size < 46)
              return [
                {
                  kind: `coin ${color === 3 ? 'dark' : ''}`,
                  at,
                  content: url ? html`<img alt="" src="${url}" style="width:${Math.round(size * 0.95)}px">` : html`<b style="font-size:${(size * 0.47).toFixed(1)}px">${dollars(cost)}</b>`,
                },
              ];
            const named = size > 58 && label.length * text * 0.58 < size * 1.62;
            return [
              {
                kind: `coin ${color === 3 ? 'dark' : ''}`,
                at,
                content: html`<div style="font-size:${text.toFixed(1)}px">${url && size > 62 && html`<img alt="" src="${url}" style="width:${Math.round(size * 0.48)}px">`}<b>${dollars(cost)}</b>${named && label}</div>`,
              },
            ];
          }),
      ),
    });
  }

  // 12. 最久等待（深紫沙漏）
  if (review.longest && review.longest.seconds >= 60) {
    const { at, model, outputTokens } = review.longest;
    const total = Math.round(review.longest.seconds);
    const [minutes, seconds] = [Math.floor(total / 60), total % 60];
    add('wait', ['#4d1d88', '#ffffff', '#ffd678'], 7.5, [2.3, 0.7, 0.8], {
      content: () =>
        hero(
          'side',
          width(minutes, seconds ? width(seconds) + 1.2 : 1.6),
          seconds
            ? html`${counter(minutes)}${unit(copy.wait.minutes)}${counter(seconds)}${unit(copy.wait.seconds)}`
            : html`${counter(minutes)}${unit(copy.wait.minutesOnly)}`,
          copy.wait.caption,
          join(
            review.partialSince && copy.wait.since(copy.date(review.partialSince)),
            copy.wait.line(copy.date(at), model),
            outputTokens >= 500 && copy.wait.wrote(compact(outputTokens)),
          ),
        ),
    });
  }

  // 13. 同行人数规模（薄荷绿月度阶梯）
  if (review.crew && review.crew.activeUsers >= 2) {
    const { activeUsers, avgTokensPerUser, peakMonth } = review.crew;
    const avgStr = compact(avgTokensPerUser);
    const peakM = peakMonth ? copy.month(peakMonth.month) : '';
    const peakU = peakMonth?.activeUsers ?? activeUsers;
    add('crew', ['#c3f2db', '#06382a', '#0a7d58'], 6.5, [2.4, 0.7, 0.85], {
      content: () =>
        hero(
          'side',
          width(activeUsers),
          counter(activeUsers),
          review.scopeKind === 'department' ? copy.crew.captionDept : copy.crew.captionTeam,
          peakMonth
            ? review.scopeKind === 'department'
              ? copy.crew.lineDept(peakM, peakU, avgStr)
              : copy.crew.lineTeam(avgStr, peakM, peakU)
            : false,
        ),
      ...anchored(
        (shapes) => shapes.crew(),
        ({ columns }) =>
          columns.flatMap(({ month, activeUsers: users, at, base, isPeak }): Label[] => [
            { kind: `above crew ${isPeak ? 'crew-peak' : ''}`, at, content: html`<b>${users}</b>` },
            { kind: 'below month', at: base, content: html`${copy.month(month)}` },
          ]),
      ),
    });
  }

  // 14. 2026 年轮（午夜黑）
  add('rings', ['#0b0e1c', '#ffffff', '#fbbf24'], 8, [2.6, 0.7, 0.9], {
    lighting: 4,
    content: () =>
      html`<section class="kw-copy-block kw-side kw-rings"><h2><span class="kw-reveal"><span>${copy.rings.title(review.year)}</span></span></h2>${line(copy.rings.line)}</section>`,
    ...anchored((shapes) => shapes.rings(), ({ tick }) => (review.hourlyRequests.length ? hourTicks(tick) : [])),
  });

  // 15. 专属称号（撞色）
  add('title', ['', '', ''], 8, [2.2, 0.6, 1], {
    get key() {
      return `title:${honor().id}`;
    },
    get background() {
      return honor().background;
    },
    get ink() {
      return honor().ink;
    },
    get accent() {
      return honor().ink;
    },
    reveal: 0.72,
    shape: (shapes) => shapes.title(honor().id, context.titleGap()),
    content: () => {
      const { name, why } = honorCopy(copy, honor());
      const lines = view().height < (view().portrait ? 700 : 560) ? [name] : titleLines(name);
      return html`<section class="kw-copy-block kw-side kw-title"><p class="kw-line kw-rise">${honor() === honors[0] ? copy.title.yours(review.scopeName, review.year) : copy.title.also}</p><h2 data-fit="${lines.join('\n')}">${lines.map((part) => html`<span class="kw-reveal"><span>${part}</span></span>`)}</h2><p class="kw-line kw-rise">${why}</p>${honors.length > 1 && html`<div class="kw-chips kw-rise">${honors.map((item) => html`<button type="button" data-honor="${item.id}" aria-pressed="${item === honor() ? 'true' : 'false'}">${copy.honors[item.id].name}</button>`)}</div>`}</section>`;
    },
  });

  // 16. 总结海报（纯白 Bento）
  add('summary', ['#ffffff', '#14172a', '#14172a'], 0, [2.8, 0.75, 1], {
    reveal: 0.62,
    shape: context.summaryShape,
    content: context.summaryContent,
  });

  return scenes;
}

export function summaryTiles({ review, copy, honor }: SceneContext, scenes: readonly Scene[], withCost: boolean): SummaryTile[] {
  const { name, why } = honorCopy(copy, honor());
  const { summary } = copy;
  const tiles: SummaryTile[] = [];
  const add = (id: PageId, value: string, caption: string, extra: Partial<SummaryTile> = {}) => {
    const scene = scenes.find((item) => item.id === id);
    if (scene) tiles.push({ id, wide: false, value, caption, background: scene.background, ink: scene.ink, ...extra });
  };
  add('rings', name, summary.days(review.usedDays), { reason: !withCost && why.includes('$') ? undefined : why });
  add('total', 'Token', summary.requests(review.requests), { number: copy.compact(review.tokens) });
  const showStreak = review.streakDays >= 3 && !FULL_ATTENDANCE.includes(honor().id);
  const days = showStreak ? review.streakDays : review.activeDays;
  add('days', String(days), showStreak ? summary.streak : summary.active, { wide: true });
  if (review.teams) {
    if (review.scopeKind === 'department') add('teams', String(review.teams.totalTeams), summary.teamsDept);
    else add('teams', `${(review.teams.currentDisplayPct ?? 0).toFixed(1)}%`, summary.teamsTeam(review.teams.currentRank ?? 1));
  }
  add('lead', review.leadFamily.name, summary.lead, { wide: true, background: '#eef1f8' });
  if (withCost && review.cost >= 1) add('cost', dollars(review.cost), summary.cost);
  if (review.crew) {
    add('crew', String(review.crew.activeUsers), review.scopeKind === 'department' ? summary.crewDept : summary.crewTeam);
  }
  add('cache', `${percent(review.cacheHit)}%`, summary.cache);
  add('hours', summary.hour(review.peakHour), summary.busiest);
  if (review.clients?.items.length) add('tools', toolShare(review.clients.items[0].share).text, summary.tool(review.clients.items[0].name));
  if (review.concurrency) add('parallel', integer(review.concurrency.peak), copy.parallel.caption);
  add('models', integer(review.models.length), copy.models.caption);
  add('reading', `${integer(review.inputTokens / Math.max(1, review.outputTokens))}:1`, copy.reading.caption, {
    background: '#2f8fdc',
    ink: '#ffffff',
  });
  return tiles;
}
