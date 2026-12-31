import antigravityIcon from '@/assets/icons/antigravity.svg';
import cdpaIcon from '@/assets/icons/cdpa.svg';
import cindyIcon from '@/assets/icons/cindy.svg';
import claudeIcon from '@/assets/icons/claude.svg';
import clineIcon from '@/assets/icons/cline.svg';
import codeBuddyIcon from '@/assets/icons/codebuddy.svg';
import codexIcon from '@/assets/icons/codex.svg';
import cohereIcon from '@/assets/icons/cohere.svg';
import deepseekIcon from '@/assets/icons/deepseek.svg';
import devinIcon from '@/assets/icons/devin.svg';
import doubaoIcon from '@/assets/icons/doubao-color.svg';
import geminiIcon from '@/assets/icons/gemini.svg';
import githubCopilotIcon from '@/assets/icons/githubcopilot.svg';
import grokIcon from '@/assets/icons/grok.svg';
import hunyuanIcon from '@/assets/icons/hunyuan.svg';
import kimiIcon from '@/assets/icons/kimi.svg';
import metaIcon from '@/assets/icons/meta.svg';
import minimaxIcon from '@/assets/icons/minimax.svg';
import mistralIcon from '@/assets/icons/mistral.svg';
import museIcon from '@/assets/icons/muse.svg';
import openCodeIcon from '@/assets/icons/opencode.svg';
import openaiIcon from '@/assets/icons/openai.svg';
import orcaIcon from '@/assets/icons/orca.svg';
import piIcon from '@/assets/icons/pi.svg';
import qoderIcon from '@/assets/icons/qoder-color.svg';
import qwenIcon from '@/assets/icons/qwen.svg';
import rooCodeIcon from '@/assets/icons/roocode.svg';
import stepfunIcon from '@/assets/icons/stepfun.svg';
import t3CodeIcon from '@/assets/icons/t3-code.svg';
import traeIcon from '@/assets/icons/trae-color.svg';
import vertexIcon from '@/assets/icons/vertex.svg';
import workbuddyIcon from '@/assets/icons/workbuddy.svg';
import xiaomiMiMoIcon from '@/assets/icons/xiaomimimo.svg';
import zaiIcon from '@/assets/icons/zai.svg';

export type BrandKind = 'brand' | 'product' | 'client';

export interface BrandLogoStyle {
  readonly src: string;
  readonly background?: string;
  readonly scale?: number;
  readonly invert?: boolean;
}

export interface BrandLogo extends BrandLogoStyle {
  readonly id: BrandId;
}

export interface Brand {
  readonly id: BrandId;
  readonly kind: BrandKind;
  readonly name: string;
  readonly logo: BrandLogo;
}

interface BrandDefinition {
  readonly kind: BrandKind;
  readonly name: string;
  readonly logo: BrandLogoStyle | string;
  readonly types?: readonly string[];
  readonly owners?: readonly string[];
  readonly model?: RegExp;
  readonly sessionClients?: readonly string[];
}

export const BRAND_DEFINITIONS = {
  antigravity: {
    kind: 'brand', name: 'Antigravity',
    logo: { src: antigravityIcon, background: '#fff', scale: 0.7 },
    types: ['antigravity'], sessionClients: ['antigravity'],
  },
  claude: {
    kind: 'brand', name: 'Claude',
    logo: { src: claudeIcon, background: '#d97757', scale: 0.75, invert: true },
    types: ['claude'], owners: ['anthropic'], model: /^claude(?:[-_.:]|\d|$)/,
  },
  codex: {
    kind: 'brand', name: 'Codex',
    logo: { src: codexIcon, background: '#fff', scale: 0.7 },
    types: ['codex'], sessionClients: ['codex'],
  },
  cohere: {
    kind: 'brand', name: 'Cohere',
    logo: { src: cohereIcon, background: '#39594d', scale: 0.6, invert: true },
    types: ['cohere'], model: /^command-a(?:[-_.:]|$)/,
  },
  deepseek: {
    kind: 'brand', name: 'DeepSeek',
    logo: { src: deepseekIcon, background: '#4d6bfe', scale: 0.75, invert: true },
    types: ['deepseek'], model: /^deepseek(?:[-_.:]|\d|$)/,
  },
  devin: {
    kind: 'brand', name: 'Devin',
    logo: { src: devinIcon, background: '#000', scale: 0.75, invert: true },
    types: ['devin'],
  },
  doubao: {
    kind: 'brand', name: 'Doubao',
    logo: { src: doubaoIcon, background: '#fff', scale: 0.75 },
    types: ['doubao'], model: /^doubao(?:[-_.:]|\d|$)/,
  },
  gemini: {
    kind: 'brand', name: 'Gemini',
    logo: { src: geminiIcon, background: '#fff', scale: 0.8 },
    types: ['gemini', 'gemini-cli'], owners: ['google', 'google-ai'], model: /^gemini(?:[-_.:]|\d|$)/,
  },
  githubcopilot: {
    kind: 'brand', name: 'GitHub Copilot',
    logo: { src: githubCopilotIcon, background: '#000', scale: 0.75, invert: true },
    types: ['copilot', 'githubcopilot'],
  },
  hunyuan: {
    kind: 'brand', name: 'Hunyuan',
    logo: { src: hunyuanIcon, background: '#0053e0', scale: 0.75, invert: true },
    types: ['hunyuan'], model: /^(?:hunyuan(?:[-_.:]|\d|$)|hy4(?:[-_.:]|$))/,
  },
  kimi: {
    kind: 'brand', name: 'Kimi',
    logo: { src: kimiIcon, background: '#000', scale: 0.6 },
    types: ['kimi'], model: /^(?:kimi|moonshot)(?:[-_.:]|\d|$)/,
  },
  meta: {
    kind: 'brand', name: 'Meta',
    logo: { src: metaIcon, background: '#0866ff', scale: 0.9, invert: true },
    types: ['meta'], model: /^(?:meta[-_])?llama(?:[-_.:]|\d|$)/,
  },
  minimax: {
    kind: 'brand', name: 'MiniMax',
    logo: { src: minimaxIcon, background: '#e2167e', scale: 0.75, invert: true },
    types: ['minimax'], model: /^minimax(?:[-_.:]|\d|$)/,
  },
  mistral: {
    kind: 'brand', name: 'Mistral',
    logo: { src: mistralIcon, background: '#fa520f', scale: 0.75, invert: true },
    types: ['mistral'], model: /^(?:mistral|mixtral|codestral|ministral|devstral|pixtral|magistral|voxtral)(?:[-_.:]|\d|$)/,
  },
  muse: {
    kind: 'brand', name: 'Muse',
    logo: { src: museIcon, background: '#fff', scale: 0.75 },
    types: ['muse'], model: /^muse(?:[-_.:]|\d|$)/,
  },
  opencode: {
    kind: 'brand', name: 'OpenCode',
    logo: { src: openCodeIcon, background: '#000', scale: 0.75, invert: true },
    types: ['opencode'], sessionClients: ['opencode'],
  },
  openai: {
    kind: 'brand', name: 'OpenAI',
    logo: { src: openaiIcon, background: '#000', scale: 0.75, invert: true },
    types: ['openai'], model: /^(?:(?:gpt|chatgpt|codex)(?:[-_.:]|\d|$)|o[134](?:[-_.:]|$))/,
  },
  qoder: {
    kind: 'brand', name: 'Qoder',
    logo: { src: qoderIcon, background: '#000', scale: 0.7 },
    types: ['qoder'],
  },
  qwen: {
    kind: 'brand', name: 'Qwen',
    logo: { src: qwenIcon, background: '#082dff', scale: 0.6, invert: true },
    types: ['qwen'], model: /^qwen(?:[-_.:]|\d|$)/,
  },
  stepfun: {
    kind: 'brand', name: 'StepFun',
    logo: { src: stepfunIcon, background: '#fff', scale: 0.65 },
    types: ['stepfun'], model: /^step-\d/,
  },
  trae: {
    kind: 'brand', name: 'Trae',
    logo: { src: traeIcon, background: '#000', scale: 0.65 },
    types: ['trae'],
  },
  vertex: {
    kind: 'brand', name: 'Vertex AI',
    logo: { src: vertexIcon, background: '#4285f4', scale: 0.6, invert: true },
    types: ['vertex'],
  },
  workbuddy: {
    kind: 'brand', name: 'WorkBuddy',
    logo: { src: workbuddyIcon, background: '#01c886', scale: 1, invert: true },
    types: ['workbuddy'], sessionClients: ['workbuddy'],
  },
  xai: {
    kind: 'brand', name: 'xAI',
    logo: { src: grokIcon, background: '#000', scale: 0.75, invert: true },
    types: ['xai'], owners: ['x-ai', 'x.ai'], model: /^grok(?:[-_.:]|\d|$)/,
  },
  xiaomimimo: {
    kind: 'brand', name: 'Xiaomi MiMo',
    logo: { src: xiaomiMiMoIcon, background: '#000', scale: 0.7, invert: true },
    types: ['xiaomimimo', 'mimo'], model: /^mimo(?:[-_.:]|\d|$)/,
  },
  zai: {
    kind: 'brand', name: 'Z.ai',
    logo: { src: zaiIcon, background: '#000', scale: 0.6, invert: true },
    types: ['zai', 'zhipu', 'glm', 'chatglm'], owners: ['zcode'], model: /^(?:chat)?glm(?:[-_.:]|\d|$)/,
  },
  zcode: { kind: 'product', name: 'ZCode', logo: 'zai', types: ['zcode'], sessionClients: ['zcode'] },
  'claude-code': { kind: 'product', name: 'Claude Code', logo: 'claude', sessionClients: ['claude-code'] },
  'codex-cli': { kind: 'product', name: 'Codex CLI', logo: 'codex', sessionClients: ['codex-cli'] },
  codegeex: { kind: 'product', name: 'CodeGeeX', logo: 'zai', sessionClients: ['codegeex'] },
  'deepseek-harness': { kind: 'product', name: 'DeepSeek Harness', logo: 'deepseek', sessionClients: ['deepseek-harness'] },
  'gemini-cli': { kind: 'product', name: 'Gemini CLI', logo: 'gemini', sessionClients: ['gemini-cli'] },
  'github-copilot-chat': { kind: 'product', name: 'GitHub Copilot Chat', logo: 'githubcopilot', sessionClients: ['github-copilot-chat'] },
  'grok-build': { kind: 'product', name: 'Grok Build', logo: 'xai', sessionClients: ['grok-build'] },
  'kimi-cli': { kind: 'product', name: 'Kimi CLI', logo: 'kimi', sessionClients: ['kimi-cli'] },
  'qwen-code': { kind: 'product', name: 'Qwen Code', logo: 'qwen', sessionClients: ['qwen-code'] },
  cdpa: { kind: 'client', name: 'Coding Professional Agent', logo: { src: cdpaIcon, background: '#000', scale: 0.75, invert: true }, sessionClients: ['cdpa'] },
  cline: { kind: 'client', name: 'Cline', logo: { src: clineIcon, background: '#323b43', scale: 0.6, invert: true }, sessionClients: ['cline'] },
  codebuddy: { kind: 'client', name: 'CodeBuddy', logo: { src: codeBuddyIcon, background: '#6c4dff', scale: 1, invert: true }, sessionClients: ['codebuddy'] },
  pi: { kind: 'client', name: 'Pi', logo: { src: piIcon, background: '#000', scale: 0.65, invert: true }, sessionClients: ['pi'] },
  roocode: { kind: 'client', name: 'Roo Code', logo: { src: rooCodeIcon, background: '#000', scale: 0.75, invert: true }, sessionClients: ['roo-code'] },
  't3-code': { kind: 'client', name: 'T3 Code', logo: { src: t3CodeIcon }, sessionClients: ['t3-code'] },
  orca: { kind: 'client', name: 'Orca', logo: { src: orcaIcon }, sessionClients: ['orca'] },
  cindy: { kind: 'client', name: 'Cindy', logo: { src: cindyIcon }, sessionClients: ['cindy'] },
} as const satisfies Record<string, BrandDefinition>;

export type BrandId = keyof typeof BRAND_DEFINITIONS;

const definitions = Object.entries(BRAND_DEFINITIONS) as Array<[BrandId, BrandDefinition]>;

function logoOf(id: BrandId): BrandLogo {
  const { logo } = BRAND_DEFINITIONS[id] as BrandDefinition;
  return typeof logo === 'string' ? logoOf(logo as BrandId) : { ...logo, id };
}

export const BRANDS: ReadonlyMap<BrandId, Brand> = new Map(
  definitions.map(([id, definition]) => [id, { id, kind: definition.kind, name: definition.name, logo: logoOf(id) }]),
);

const byType = new Map<string, Brand>();
const byOwner = new Map<string, Brand>();
const bySessionClient = new Map<string, Brand>();
const modelRules: Array<readonly [RegExp, Brand]> = [];

for (const [id, def] of definitions) {
  const brand = BRANDS.get(id)!;
  def.types?.forEach((a) => byType.set(a, brand));
  def.owners?.forEach((a) => byOwner.set(a, brand));
  def.sessionClients?.forEach((a) => bySessionClient.set(a, brand));
  if (def.model) modelRules.push([def.model, brand] as const);
}

const normalize = (value: string | null | undefined) => value?.trim().toLowerCase() ?? '';

export function resolveModelBrand(modelId: string, owner?: string): Brand | undefined {
  const name = normalize(modelId.trim().split('/').pop());
  const ownerKey = normalize(owner);
  return modelRules.find(([pattern]) => pattern.test(name))?.[1] ?? byOwner.get(ownerKey) ?? byType.get(ownerKey);
}

export function resolveSessionClientBrand(id: string | null | undefined): Brand | undefined {
  return id ? bySessionClient.get(id) : undefined;
}
