import { resolveSessionClientBrand, type Brand } from '@/lib/brands';
import { assignColors, brandOfModel, modelFamily, modelKey, modelLabel, OTHER_COLOR, TEAM_PALETTE, type ReviewModel, type ReviewModelFamily } from './models';
import type { CrewMonthEntry, ReviewHighlights, ReviewSummary, ScopePayload, TeamEntry } from './types';

const DAY_MS = 86_400_000;
const PARTIAL_AFTER_DAYS = 14;

export const daysBetween = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / DAY_MS);
export const addDays = (date: string, days: number) => new Date(Date.parse(date) + days * DAY_MS).toISOString().slice(0, 10);

export interface ReviewClient {
  name: string;
  brand?: Brand;
  requests: number;
  share: number;
}

export interface ReviewCoin {
  name: string;
  brand?: Brand;
  color: number;
  cost: number;
}

export interface ReviewTeamItem extends TeamEntry {
  color: string;
  /** 最大余数法精确配平至合计 100.0% 的一位小数百分比（如 71.5）。 */
  displayPct: number;
}

export interface ReviewTeams {
  totalTeams: number;
  currentId: string | null;
  currentRank: number | null;
  currentShare: number | null;
  currentDisplayPct: number | null;
  unattributedTokens: number;
  items: ReviewTeamItem[];
}

export interface ReviewCrew {
  activeUsers: number;
  avgTokensPerUser: number;
  peakMonth: { month: string; activeUsers: number } | null;
  monthly: CrewMonthEntry[];
}

/** 播放器使用的全年数据；缺失的部分为 null，对应画面不出现。 */
export interface Review {
  scopeId: string;
  scopeName: string;
  scopeKind: 'department' | 'team';
  brandName: string;
  year: number;
  from: string;
  to: string;
  days: number;
  firstUsed: string;
  usedDays: number;
  activeDays: number;
  streakDays: number;
  requests: number;
  tokens: number;
  inputTokens: number;
  outputTokens: number;
  cacheHit: number;
  cacheSaving: number;
  cost: number;
  actualCost: number;
  savedCost: number;
  unpricedRequests: number;
  models: ReviewModel[];
  families: ReviewModelFamily[];
  leadFamily: ReviewModelFamily;
  activity: Array<[hour: number, model: number, tokens: number]>;
  dailyTokens: number[];
  dailyOnly: ReadonlySet<number>;
  hourlyRequests: number[];
  peakHour: number;
  weekendShare: number;
  topEffortShare: number;
  months: Array<{ month: string; start: number; cost: number; top: number }>;
  reigns: Array<{ model: number; start: number; end: number }>;
  coins: ReviewCoin[];
  teams: ReviewTeams | null;
  crew: ReviewCrew | null;
  partialSince: string | null;
  concurrency: { peak: number; at: string } | null;
  longest: { seconds: number; at: string; model: string; outputTokens: number } | null;
  clients: { since: string; items: ReviewClient[] } | null;
}

export const sum = (values: readonly number[]) => values.reduce((total, value) => total + value, 0);
export const indexOfMax = (values: ArrayLike<number>) =>
  Array.from(values).reduce((best, value, index, all) => (value > all[best] ? index : best), 0);

/** 用最大余数法（Hamilton method）将各业务组占比精确配平为一位小数且合计严格等于 100.0%。 */
function balancedTeamPercentages(items: readonly TeamEntry[]): number[] {
  const pool = items.reduce((acc, it) => acc + Math.max(0, it.tokens), 0);
  if (pool <= 0) return items.map(() => 0);
  const exactTenths = items.map((it) => (Math.max(0, it.tokens) * 1000) / pool);
  const floored = exactTenths.map((v) => Math.floor(v));
  let remainder = 1000 - floored.reduce((acc, v) => acc + v, 0);
  const order = exactTenths
    .map((v, idx) => ({ idx, frac: v - floored[idx], tokens: items[idx].tokens }))
    .sort((a, b) => b.frac - a.frac || b.tokens - a.tokens);
  for (let i = 0; i < remainder && i < order.length; i++) {
    floored[order[i].idx] += 1;
  }
  return floored.map((v) => v / 10);
}

export function buildReview(scope: ScopePayload, brandName: string): Review {
  const { summary, highlights } = scope;
  const { totals, from, days } = summary;
  const hourlyRequests = summary.hourly_requests ?? [];
  const dailyOnly = new Set<number>();
  const { models, activity } = mergeModels(summary, summary.activity);
  const families = groupModelFamilies(models, totals.total_tokens);
  const leadFamily: ReviewModelFamily = families[0] ?? {
    key: 'unknown',
    name: models[0]?.name ?? '-',
    tokens: models[0]?.tokens ?? 0,
    cost: models[0]?.cost ?? 0,
    share: 1,
    brand: models[0]?.brand,
  };

  const dailyTokens = Array<number>(days).fill(0);
  activity.forEach(([hour, , tokens]) => {
    const day = Math.floor(hour / 24);
    if (day >= 0 && day < days) dailyTokens[day] += tokens;
  });

  const months = summary.months.map(({ month, cost_usd: cost }) => ({
    month,
    cost,
    start: Math.max(0, daysBetween(from, `${month}-01`)),
    top: -1,
  }));
  months.forEach((month, index) => {
    const end = months[index + 1]?.start ?? days;
    const used = models.map(() => 0);
    activity.forEach(([hour, model, tokens]) => {
      if (hour >= month.start * 24 && hour < end * 24) used[model] += tokens;
    });
    if (sum(used) > 0) month.top = indexOfMax(used);
  });

  const reigns: Review['reigns'] = [];
  months.forEach(({ top, start }, index) => {
    const end = months[index + 1]?.start ?? days;
    const last = reigns.at(-1);
    if (top < 0) return;
    if (last?.model === top) last.end = end;
    else reigns.push({ model: top, start, end });
  });

  const teamPcts = scope.teams && scope.teams.items.length >= 2 ? balancedTeamPercentages(scope.teams.items) : [];
  const teams: ReviewTeams | null =
    scope.teams && scope.teams.items.length >= 2
      ? (() => {
          const items: ReviewTeamItem[] = scope.teams.items.map((item, idx) => ({
            ...item,
            color: TEAM_PALETTE[idx % TEAM_PALETTE.length],
            displayPct: teamPcts[idx] ?? 0,
          }));
          const activeItem = scope.teams.current_id ? items.find((it) => it.id === scope.teams!.current_id) : undefined;
          return {
            totalTeams: scope.teams.total_teams,
            currentId: scope.teams.current_id,
            currentRank: scope.teams.current_rank,
            currentShare: scope.teams.current_share,
            currentDisplayPct: activeItem ? activeItem.displayPct : null,
            unattributedTokens: scope.teams.unattributed_tokens,
            items,
          };
        })()
      : null;

  const crew: ReviewCrew | null =
    scope.crew && scope.crew.active_users >= 2
      ? {
          activeUsers: scope.crew.active_users,
          avgTokensPerUser: scope.crew.avg_tokens_per_user,
          peakMonth: scope.crew.peak_month
            ? { month: scope.crew.peak_month.month, activeUsers: scope.crew.peak_month.active_users }
            : null,
          monthly: scope.crew.monthly,
        }
      : null;

  return {
    scopeId: scope.id,
    scopeName: scope.name,
    scopeKind: scope.kind,
    brandName,
    year: summary.year,
    from,
    to: summary.to,
    days,
    firstUsed: summary.first_used,
    usedDays: daysBetween(summary.first_used, summary.to) + 1,
    activeDays: summary.active_days,
    streakDays: summary.streak_days,
    requests: totals.requests,
    tokens: totals.total_tokens,
    inputTokens: totals.input_tokens,
    outputTokens: totals.output_tokens,
    cacheHit: totals.input_tokens > 0 ? totals.cache_read_tokens / totals.input_tokens : 0,
    cacheSaving: summary.cache_saving_usd,
    cost: totals.cost_usd ?? 0,
    actualCost: totals.actual_cost_usd ?? 0,
    savedCost: totals.saved_cost_usd ?? 0,
    unpricedRequests: totals.unpriced_requests,
    models,
    families,
    leadFamily,
    activity,
    dailyTokens,
    dailyOnly,
    hourlyRequests,
    peakHour: hourlyRequests.length ? indexOfMax(hourlyRequests) : 0,
    weekendShare: summary.weekend_requests / Math.max(1, totals.requests),
    topEffortShare: summary.top_effort_tokens / Math.max(1, totals.total_tokens),
    months,
    reigns,
    coins: buildCoins(models),
    teams,
    crew,
    ...buildHighlights(highlights, from),
  };
}

function groupModelFamilies(models: readonly ReviewModel[], totalTokens: number): ReviewModelFamily[] {
  const denom = Math.max(1, totalTokens);
  const map = new Map<string, ReviewModelFamily>();
  for (const model of models) {
    const existing = map.get(model.familyKey);
    if (!existing) {
      map.set(model.familyKey, {
        key: model.familyKey,
        name: model.familyName,
        tokens: model.tokens,
        cost: model.cost,
        share: model.tokens / denom,
        brand: model.brand,
      });
    } else {
      existing.tokens += model.tokens;
      existing.cost += model.cost;
      existing.share = existing.tokens / denom;
      if (!existing.brand && model.brand) existing.brand = model.brand;
    }
  }
  return [...map.values()].sort((left, right) => right.tokens - left.tokens);
}

function mergeModels(
  { models: rows, activity: original }: ReviewSummary,
  cells: ReviewSummary['activity'],
): Pick<Review, 'models' | 'activity'> {
  const merged = new Map<string, ReviewModel>();
  const keys = rows.map(({ id, total_tokens: tokens, cost_usd: cost, first_day: firstDay }) => {
    const key = modelKey(id);
    const model = merged.get(key);
    if (!model) {
      const fam = modelFamily(id);
      merged.set(key, {
        name: modelLabel(id),
        familyKey: fam.key,
        familyName: fam.name,
        tokens,
        cost,
        firstDay,
        brand: brandOfModel(id),
        color: OTHER_COLOR,
      });
    } else {
      model.tokens += tokens;
      model.cost += cost;
      if (firstDay < model.firstDay) model.firstDay = firstDay;
    }
    return key;
  });
  const order = [...merged.entries()].sort(([, left], [, right]) => right.tokens - left.tokens);
  const position = new Map(order.map(([key], index) => [key, index]));
  const models = order.map(([, model]) => model);
  const indices = keys.map((key) => position.get(key)!);
  const activity = cells.map(([hour, model, tokens]): [number, number, number] => [hour, indices[model], tokens]);
  const weight = models.map(() => 0);
  original.forEach(([hour, model, tokens]) => {
    weight[indices[model]] += hour * tokens;
  });
  const colors = assignColors(
    models,
    weight.map((value, index) => value / Math.max(1, models[index].tokens)),
  );
  models.forEach((model, index) => {
    model.color = colors[index];
  });
  return { models, activity };
}

function buildCoins(models: readonly ReviewModel[]): ReviewCoin[] {
  const priced = models.filter(({ cost }) => cost > 0).sort((left, right) => right.cost - left.cost);
  if (!priced.length) return [];
  const totalCost = sum(priced.map((model) => model.cost));
  const small = priced.findIndex(({ cost }) => cost < totalCost * 0.012);
  const shown = priced.slice(0, Math.min(9, small < 0 ? 9 : Math.max(1, small)));
  const rest = sum(priced.slice(shown.length).map(({ cost }) => cost));
  const coins = shown.map(({ name, brand, color, cost }): ReviewCoin => ({ name, brand, color, cost }));
  return rest > 0 ? [...coins, { name: '', color: OTHER_COLOR, cost: rest }] : coins;
}

function buildHighlights(
  highlights: ReviewHighlights | null,
  from: string,
): Pick<Review, 'partialSince' | 'concurrency' | 'longest' | 'clients'> {
  if (!highlights) return { partialSince: null, concurrency: null, longest: null, clients: null };
  const { since, concurrency, longest, clients } = highlights;
  return {
    partialSince: since && daysBetween(from, since) >= PARTIAL_AFTER_DAYS ? since : null,
    concurrency: concurrency && { peak: concurrency.peak, at: concurrency.peak_at },
    longest: longest && {
      seconds: longest.seconds,
      at: longest.at,
      model: modelLabel(longest.model),
      outputTokens: longest.output_tokens,
    },
    clients: clients && buildClients(clients),
  };
}

function buildClients({ since, items }: NonNullable<ReviewHighlights['clients']>): NonNullable<Review['clients']> {
  const total = sum(items.map(({ requests }) => requests));
  const merged = new Map<string, ReviewClient>();
  items.forEach(({ id, requests }) => {
    const brand = resolveSessionClientBrand(id === 'codex-cli' ? 'codex' : id);
    if (!brand || requests < Math.min(200, total * 0.002)) return;
    const client = merged.get(brand.id) ?? { name: brand.name, brand, requests: 0, share: 0 };
    client.requests += requests;
    client.share = client.requests / Math.max(1, total);
    merged.set(brand.id, client);
  });
  return {
    since,
    items: [...merged.values()].sort((left, right) => right.requests - left.requests).slice(0, 6),
  };
}
