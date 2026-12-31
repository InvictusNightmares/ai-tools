export type PageId =
  | 'total'
  | 'days'
  | 'hours'
  | 'teams'
  | 'lead'
  | 'models'
  | 'tools'
  | 'reading'
  | 'cache'
  | 'cost'
  | 'parallel'
  | 'wait'
  | 'crew'
  | 'rings'
  | 'title'
  | 'summary';

export type HonorId =
  | 'perpetual'
  | 'rookie'
  | 'night'
  | 'early'
  | 'weekend'
  | 'office'
  | 'devoted'
  | 'balanced'
  | 'volcano'
  | 'rocket'
  | 'octopus'
  | 'pillar'
  | 'swarm'
  | 'patient'
  | 'throttle'
  | 'recycler'
  | 'thrifty'
  | 'bookworm'
  | 'chatterbox'
  | 'toolsmith'
  | 'collector'
  | 'patron'
  | 'whale'
  | 'chronicler';

export interface HonorCopy {
  name: string;
  why: (value: number, detail: string) => string;
}

export interface CompactNumber {
  value: string;
  unit: string;
}

export const integer = (value: number) => Math.round(value).toLocaleString('en-US');
export const dollars = (value: number) => `$${integer(value)}`;

const trimmed = (value: number, digits: number) => value.toFixed(digits).replace(/\.0+$/, '');

export const compactHan = (hundredMillion: string, tenThousand: string) => (value: number): CompactNumber => {
  if (value >= 1e8) return { value: trimmed(value / 1e8, value >= 1e10 ? 0 : 1), unit: hundredMillion };
  if (value >= 1e4) return { value: trimmed(value / 1e4, value >= 1e6 ? 0 : 1), unit: tenThousand };
  return { value: integer(value), unit: '' };
};

export function titleLines(name: string): string[] {
  const breaks = [...name.matchAll(/ /g)].map(({ index }) => index);
  if (!breaks.length) return [name];
  const middle = breaks.reduce((best, index) => (Math.abs(index - name.length / 2) < Math.abs(best - name.length / 2) ? index : best));
  return [name.slice(0, middle), name.slice(middle + 1)];
}

const compact = compactHan('亿', '万');
const tokens = (value: number) => {
  const { value: number, unit } = compact(value);
  return unit ? `${number} ${unit}` : number;
};

export interface ReviewCopy {
  script: 'hans';
  separator: string;
  compact: (value: number) => CompactNumber;
  date: (iso: string) => string;
  month: (month: string) => string;
  pages: Record<PageId, string>;
  honors: Record<HonorId, HonorCopy>;
  controls: {
    open: string;
    loading: string;
    failed: string;
    retry: string;
    empty: string;
    start: string;
    startWithSound: string;
    previous: string;
    next: string;
    play: string;
    pause: string;
    soundOn: string;
    soundOff: string;
    fullscreen: string;
    pages: string;
    page: (index: number, name: string) => string;
    save: string;
    listen: string;
    replay: string;
    landscape: string;
    portrait: string;
    showCost: string;
    download: string;
    back: string;
    switchScope: string;
    allDepartment: string;
  };
  cover: (scopeLabel: string, from: string, to: string) => string;
  total: (requests: number) => string;
  days: { caption: string; everyDay: string; streak: (days: number) => string };
  hours: { unit: string; captionDept: string; captionTeam: string; night: (percent: number) => string };
  teams: {
    captionDept: string;
    lineDept: (leader: string, percent: string) => string;
    captionTeam: string;
    lineTeam: (rank: number, total: number) => string;
    rankUnit: string;
  };
  lead: { caption: (family: string) => string; lineSwitches: (switches: number, runnerUp: string) => string; lineSecond: (name: string, percent: number) => string };
  models: { caption: string; newest: (model: string) => string; line: string };
  tools: { caption: (tool: string) => string; since: (date: string) => string };
  reading: { caption: string; line: (count: string) => string; read: string; written: string };
  cache: { caption: string; saved: (amount: string) => string };
  cost: {
    line: string;
    topMonth: (month: string, amount: string) => string;
    unpriced: (requests: number) => string;
    actual: (amount: string) => string;
    saved: (amount: string, percent: string) => string;
    other: string;
  };
  parallel: { caption: string; since: (since: string, at: string) => string };
  wait: {
    minutes: string;
    seconds: string;
    minutesOnly: string;
    caption: string;
    line: (date: string, model: string) => string;
    wrote: (count: string) => string;
    since: (date: string) => string;
  };
  crew: {
    captionDept: string;
    captionTeam: string;
    lineDept: (peakMonth: string, peakUsers: number, avg: string) => string;
    lineTeam: (avg: string, peakMonth: string, peakUsers: number) => string;
    peopleUnit: string;
  };
  rings: { title: (year: number) => string; line: string };
  title: { yours: (scopeLabel: string, year: number) => string; also: string; collected: (total: number, count: number) => string };
  summary: {
    poster: (scopeLabel: string, year: number) => string;
    days: (days: number) => string;
    requests: (requests: number) => string;
    active: string;
    streak: string;
    hour: (hour: number) => string;
    busiest: string;
    lead: string;
    cost: string;
    cache: string;
    tool: (name: string) => string;
    teamsDept: string;
    teamsTeam: (rank: number) => string;
    crewDept: string;
    crewTeam: string;
  };
}

export const zh: ReviewCopy = {
  script: 'hans',
  separator: '，',
  compact,
  date: (iso) => `${Number(iso.slice(5, 7))} 月 ${Number(iso.slice(8, 10))} 日`,
  month: (month) => `${Number(month.slice(5, 7))} 月`,
  pages: {
    total: '总量',
    days: '天数',
    hours: '时段',
    teams: '业务组',
    lead: '主力模型',
    models: '所有模型',
    tools: '工具',
    reading: '读与写',
    cache: '缓存',
    cost: '等效价值',
    parallel: '并发',
    wait: '等待',
    crew: '同行人数',
    rings: '年轮',
    title: '称号',
    summary: '总结',
  },
  honors: {
    perpetual: { name: '永动机', why: (days) => `连续 ${days} 天稳定输出` },
    rookie: { name: '全勤尖兵', why: (days) => `接入 ${days} 天，一天没落` },
    night: { name: '夜航舰队', why: (percent) => `${percent}% 的请求在凌晨发出` },
    early: { name: '早起鸟', why: (percent) => `${percent}% 的请求在早上 5 点到 9 点` },
    weekend: { name: '周末战士', why: (percent) => `${percent}% 的请求发生在周末` },
    office: { name: '朝九晚六', why: (percent) => `${percent}% 的请求都在工作时段` },
    devoted: { name: '专一派', why: (percent, model) => `${percent}% 的算力都给了 ${model}` },
    balanced: { name: '端水大师', why: (percent) => `三家模型并行，最少的也占 ${percent}%` },
    volcano: { name: '火山', why: (times) => `最猛的一天是平时的 ${Math.round(times)} 倍` },
    rocket: { name: '火箭', why: (times) => `最近 30 天，用量是平时的 ${times.toFixed(1)} 倍` },
    octopus: { name: '八爪鱼', why: (count) => `最高同时跑过 ${count} 个请求` },
    pillar: {
      name: '火力中枢',
      why: (value, detail) => (detail === 'dept' ? `${value} 个业务组全面接入` : `扛起全部门 ${value}% 的用量`),
    },
    swarm: { name: '满编出击', why: (count) => `${count} 位同事共同点亮这一年` },
    patient: { name: '耐心王', why: (minutes) => `最久一次深度思考等了 ${Math.floor(minutes)} 分钟` },
    throttle: { name: '满档选手', why: (percent) => `${percent}% 的用量拉满最高推理档` },
    recycler: { name: '回收大师', why: (percent) => `${percent}% 的输入直接命中缓存` },
    thrifty: { name: '精打细算', why: (price) => `每百万 Token 折算仅 $${price.toFixed(2)}` },
    bookworm: { name: '阅读狂', why: (ratio) => `每写 1 个 Token，先读 ${integer(ratio)} 个` },
    chatterbox: { name: '高产输出', why: (count) => `模型累计写下 ${tokens(count)} Token` },
    toolsmith: { name: '工具控', why: (count) => `用 ${count} 种开发工具接入网关` },
    collector: { name: '收藏家', why: (count) => `全年尝鲜用过 ${count} 个模型` },
    patron: { name: '算力大户', why: (amount) => `按目录价折合 ${dollars(amount)} 算力` },
    whale: { name: '巨鲸', why: (count) => `全年吞下 ${tokens(count)} Token` },
    chronicler: { name: '记录者', why: (days) => `与网关并肩走过 ${days} 天` },
  },
  controls: {
    open: '年度回顾',
    loading: '正在整理 2026 年度数据…',
    failed: '年度回顾数据加载失败',
    retry: '重试',
    empty: '该视角 2026 年暂无用量记录',
    start: '开始',
    startWithSound: '有声播放',
    previous: '上一页',
    next: '下一页',
    play: '播放',
    pause: '暂停',
    soundOn: '打开声音',
    soundOff: '关闭声音',
    fullscreen: '全屏',
    pages: '选择页面',
    page: (index, name) => `第 ${index} 页，${name}`,
    save: '保存海报',
    listen: '听这一年',
    replay: '重看',
    landscape: '横版',
    portrait: '竖版',
    showCost: '显示折算金额',
    download: '下载 PNG',
    back: '返回',
    switchScope: '切换视角',
    allDepartment: '全部门',
  },
  cover: (scopeLabel, from, to) => `${scopeLabel} · ${from} – ${to}`,
  total: (requests) => `来自 ${integer(requests)} 次请求`,
  days: {
    caption: '天并肩同行',
    everyDay: '一天都没落下',
    streak: (days) => `最长连着 ${days} 天不间断`,
  },
  hours: {
    unit: '点',
    captionDept: '是全员一天里最忙的时候',
    captionTeam: '是本组一天里最忙的时候',
    night: (percent) => `凌晨 0 点到 6 点，仍有 ${percent}% 的请求在跑`,
  },
  teams: {
    captionDept: '个业务组齐头并进',
    lineDept: (leader, percent) => `${leader} 领跑，贡献了 ${percent}% 的总量`,
    captionTeam: '贡献了全部门用量',
    lineTeam: (rank, total) => `在全部 ${total} 个业务组中位列第 ${rank}`,
    rankUnit: '名',
  },
  lead: {
    caption: (family) => `来自 ${family}`,
    lineSwitches: (switches, runnerUp) =>
      runnerUp ? `${runnerUp}，期间换过 ${switches} 次主力版本` : `一路稳坐第一，期间换过 ${switches} 次主力版本`,
    lineSecond: (name, percent) => `${name}占 ${percent}%，主力一路稳坐第一`,
  },
  models: {
    caption: '个模型',
    newest: (model) => `一条线是一个，最新上线的是 ${model}`,
    line: '一条线是一个模型',
  },
  tools: {
    caption: (tool) => `的请求来自 ${tool}`,
    since: (date) => `${date}起有记录`,
  },
  reading: {
    caption: '读 : 写',
    line: (count) => `每次开口前，先读 ${count} Token`,
    read: '读',
    written: '写',
  },
  cache: {
    caption: '的输入来自缓存',
    saved: (amount) => `按目录价省下约 ${amount}`,
  },
  cost: {
    line: '按官方 API 目录价折算等效价值',
    topMonth: (month, amount) => `${month}最高，约 ${amount}`,
    unpriced: (requests) => `不含 ${integer(requests)} 次未定价请求`,
    actual: (amount) => `实际花费 ${amount}`,
    saved: (amount, percent) => `直接节省 ${amount}（省 ${percent}%）`,
    other: '其他',
  },
  parallel: {
    caption: '个请求同时跑',
    since: (since, at) => `${since}以来，最高在 ${at}`,
  },
  wait: {
    minutes: '分',
    seconds: '秒',
    minutesOnly: '分钟',
    caption: '最久的一次回复',
    line: (date, model) => `${date}，${model}`,
    wrote: (count) => `写了 ${count} Token`,
    since: (date) => `${date}以来`,
  },
  crew: {
    captionDept: '位同事并肩接入',
    captionTeam: '位成员并肩作战',
    lineDept: (peakMonth, peakUsers, avg) => `${peakMonth}最热闹，${peakUsers} 人活跃，人均消耗 ${avg} Token`,
    lineTeam: (avg, peakMonth, peakUsers) => `人均消耗 ${avg} Token，${peakMonth}达 ${peakUsers} 人活跃`,
    peopleUnit: '人',
  },
  rings: {
    title: (year) => `${year} 年轮`,
    line: '一圈是一天，颜色是当时在用的主力模型',
  },
  title: {
    yours: (scopeLabel, year) => `${scopeLabel}的 ${year} 称号`,
    also: '同时解锁了',
    collected: (total, count) => `${total} 个称号，共解锁 ${count} 个`,
  },
  summary: {
    poster: (scopeLabel, year) => `${scopeLabel} · ${year} 年度回顾`,
    days: (days) => `${days} 天`,
    requests: (requests) => `${integer(requests)} 次请求`,
    active: '天在用',
    streak: '天连续在线',
    hour: String,
    busiest: '点最忙',
    lead: '年度主力',
    cost: '等效价值',
    cache: '来自缓存',
    tool: (name) => `来自 ${name}`,
    teamsDept: '个业务组',
    teamsTeam: (rank) => `部门第 ${rank}`,
    crewDept: '位同事同行',
    crewTeam: '位组员同行',
  },
};
