import { resolveModelBrand, type Brand } from '@/lib/brands';

/** 七个彩色加末位的灰色；颜色取自六张卡片扇标，另加紫色。 */
export const PALETTE = ['#2563eb', '#06b6d4', '#10b981', '#fbbf24', '#fb5a5a', '#db2777', '#8b5cf6', '#94a3b8'] as const;
export const OTHER_COLOR = 7;
/** 堆叠时从下到上的颜色次序。 */
export const STACK_ORDER = [0, 1, 7, 2, 3, 5, 6, 4] as const;

/** 8 大业务组专用调色板（高饱和撞色，与暖珊瑚底色协调） */
export const TEAM_PALETTE = [
  '#14172a',
  '#2563eb',
  '#06b6d4',
  '#10b981',
  '#fbbf24',
  '#8b5cf6',
  '#db2777',
  '#0f766e',
] as const;

const COLOR_ORDER = [0, 1, 2, 4, 6, 5, 3];
const MIN_FAMILY_SHARE = 0.02;

export interface ReviewModel {
  name: string;
  familyKey: string;
  familyName: string;
  tokens: number;
  cost: number;
  firstDay: string;
  brand?: Brand;
  color: number;
}

export interface ReviewModelFamily {
  key: string;
  name: string;
  tokens: number;
  cost: number;
  share: number;
  brand?: Brand;
}

const FAMILY_LABELS: Record<string, string> = {
  openai: 'GPT 系列',
  deepseek: 'DeepSeek 系列',
  claude: 'Claude 系列',
  gemini: 'Gemini 系列',
  qwen: 'Qwen 系列',
  zai: 'GLM 系列',
  kimi: 'Kimi 系列',
  minimax: 'MiniMax 系列',
  grok: 'Grok 系列',
  mistral: 'Mistral 系列',
  meta: 'Llama 系列',
  doubao: '豆包系列',
  hunyuan: '混元系列',
  stepfun: '阶跃系列',
  xiaomimimo: 'MiMo 系列',
  cohere: 'Command 系列',
};

/** 同一模型系列（如所有 GPT 版本、所有 DeepSeek 版本）合并归口，用于年度主力与专一派统计。 */
export function modelFamily(id: string): { key: string; name: string; brand?: Brand } {
  const brand = resolveModelBrand(id);
  const low = id.slice(id.lastIndexOf('/') + 1).toLowerCase();
  if (low.startsWith('gpt') || low.startsWith('chatgpt') || low.startsWith('codex') || /^o[134](?:-|$)/.test(low)) {
    return { key: 'openai', name: 'GPT 系列', brand };
  }
  if (low.startsWith('deepseek')) return { key: 'deepseek', name: 'DeepSeek 系列', brand };
  if (low.startsWith('claude')) return { key: 'claude', name: 'Claude 系列', brand };
  if (low.startsWith('gemini')) return { key: 'gemini', name: 'Gemini 系列', brand };
  if (low.startsWith('qwen') || low.startsWith('qwq')) return { key: 'qwen', name: 'Qwen 系列', brand };
  if (low.startsWith('glm')) return { key: 'zai', name: 'GLM 系列', brand };
  if (low.startsWith('kimi') || low.startsWith('moonshot')) return { key: 'kimi', name: 'Kimi 系列', brand };
  if (low.startsWith('minimax')) return { key: 'minimax', name: 'MiniMax 系列', brand };
  if (brand && FAMILY_LABELS[brand.id]) {
    return { key: brand.id, name: FAMILY_LABELS[brand.id], brand };
  }
  const label = modelLabel(id);
  return { key: modelKey(id), name: label, brand };
}

const EFFORT_SUFFIX = /-(minimal|low|medium|high|xhigh|max)$/;
const WORDS: Record<string, string> = {
  gpt: 'GPT',
  glm: 'GLM',
  deepseek: 'DeepSeek',
  minimax: 'MiniMax',
  mimo: 'MiMo',
  chatgpt: 'ChatGPT',
  v4: 'V4',
  v3: 'V3',
};

/** 同一模型的不同推理档位、不同写法算一个。 */
export const modelKey = (id: string) => id.toLowerCase().replace(EFFORT_SUFFIX, '').replace(/(\d)\.(\d)/g, '$1-$2');

const MAX_LABEL = 28;

/** gpt-6.3-astra-high → GPT-6.3 Astra；带渠道前缀的只留最后一段，太长的截断。 */
export function modelLabel(id: string): string {
  const parts = id
    .slice(id.lastIndexOf('/') + 1)
    .replace(EFFORT_SUFFIX, '')
    .replace(/(\d)-(\d{1,2})(?=-|$)/g, '$1.$2')
    .split('-')
    .filter(Boolean);
  const words = parts.map((part) => WORDS[part.toLowerCase()] ?? part.charAt(0).toUpperCase() + part.slice(1));
  const label = words[0] === 'GPT' && words.length > 1 ? [`GPT-${words[1]}`, ...words.slice(2)].join(' ') : words.join(' ') || id;
  return label.length > MAX_LABEL ? `${label.slice(0, MAX_LABEL - 1)}…` : label;
}

export const brandOfModel = (id: string) => resolveModelBrand(id);

export function assignColors(models: ReadonlyArray<Pick<ReviewModel, 'tokens' | 'brand'>>, weights: readonly number[]): number[] {
  const colors = models.map(() => OTHER_COLOR);
  const total = models.reduce((sum, model) => sum + model.tokens, 0);
  const families = new Map<string, number[]>();
  models.forEach(({ brand }, index) => {
    if (brand) families.set(brand.logo.id, [...(families.get(brand.logo.id) ?? []), index]);
  });
  const tokensOf = (members: number[]) => members.reduce((sum, index) => sum + models[index].tokens, 0);
  let groups = [...families.values()]
    .filter((members) => tokensOf(members) >= total * MIN_FAMILY_SHARE)
    .sort((left, right) => tokensOf(right) - tokensOf(left))
    .slice(0, 5)
    .map((members) => members.sort((left, right) => models[right].tokens - models[left].tokens));
  const singles: number[] = [];
  while (groups.length + singles.length < COLOR_ORDER.length) {
    const largest = groups
      .filter((members) => members.length > 1)
      .sort((left, right) => models[right[0]].tokens - models[left[0]].tokens)[0];
    if (!largest) break;
    singles.push(largest.shift()!);
  }
  singles.push(...groups.filter((members) => members.length === 1).flat());
  groups = groups.filter((members) => members.length > 1);
  singles.sort((left, right) => weights[left] - weights[right]).forEach((index, order) => {
    colors[index] = COLOR_ORDER[order];
  });
  groups.forEach((members, order) =>
    members.forEach((index) => {
      colors[index] = COLOR_ORDER[COLOR_ORDER.length - 1 - order];
    }),
  );
  return colors;
}
