'use strict';

const { spawn } = require('node:child_process');
const path = require('node:path');
const { randomInt } = require('node:crypto');
const { setTimeout: delay } = require('node:timers/promises');
const { sendFeishuDirect, isEnabled, CONFIG_KEYS } = require('./feishu_private_notify');

const TRANSIENT_OUTPUT_RE =
  /\b(?:EAI_AGAIN|ENOTFOUND|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EHOSTUNREACH|ENETUNREACH|EPIPE|ECONNABORTED|ERR_NETWORK|UND_ERR_[A-Z_]+)\b|timeout of \d+\s*ms exceeded|timed? ?out|AxiosError:\s*Network Error|socket hang up|network timeout|Client network socket disconnected|TLS handshake|getaddrinfo\b/i;

function parseTokens(env = process.env) {
  return (env.weilai || '').split(/[&\n]/).map(x => x.split('#')[0].trim()).filter(Boolean);
}

function collectSecrets(env = process.env) {
  const tokens = parseTokens(env);
  return [...tokens, env.PUSH_PLUS_TOKEN, env.FSKEY, env.FSSECRET,
    ...CONFIG_KEYS.map(key => env[key])].filter(Boolean);
}

function sanitize(text, secrets = collectSecrets()) {
  let result = String(text);
  for (const secret of secrets) result = result.split(secret).join('[令牌已隐藏]');
  return result.replace(/Bearer\s+[A-Za-z0-9._~+\/=\-]+/gi, 'Bearer [令牌已隐藏]');
}

function isTransientOutput(output) {
  return TRANSIENT_OUTPUT_RE.test(String(output || ''));
}

function evaluateRun(run, tokenCount) {
  const output = String(run.output || '');
  const accountLines = output.split('\n').filter(line => /账号\[\d+\]/.test(line));
  const failed = Boolean(run.timedOut || run.exceeded || run.spawnFailed || run.code !== 0 ||
    /签到-失败|AxiosError|Error:|共找到0个账号/.test(output) || accountLines.length < tokenCount);
  let details = accountLines.map(line => line.trim().slice(0, 500)).slice(0, 10).join('\n');
  if (run.timedOut) details = '签到请求超时（90 秒），请检查网络或登录状态。';
  else if (run.exceeded) details = '日志输出异常，任务已停止。';
  else if (run.spawnFailed) details = '无法启动蔚来签到脚本。';
  else if (failed && !details) details = '签到执行失败，请查看青龙任务日志。';
  const transient = failed && !run.exceeded && !run.spawnFailed && (Boolean(run.timedOut) || isTransientOutput(output));
  return { failed, details, transient };
}

function runChildOnce(childEnv, scriptPath = path.join(__dirname, 'smallfawn_QLScriptPublic_main/daily/weilai.js')) {
  return new Promise(resolve => {
    let output = '';
    let exceeded = false;
    let timedOut = false;
    let spawnFailed = false;
    const child = spawn(process.execPath, [scriptPath], {
      env: childEnv, stdio: ['ignore', 'pipe', 'pipe'],
    });
    const append = chunk => {
      if (exceeded) return;
      output += chunk.toString();
      if (output.length > 1024 * 1024) {
        output = output.slice(0, 1024 * 1024);
        exceeded = true;
        child.kill('SIGTERM');
      }
    };
    child.stdout.on('data', append);
    child.stderr.on('data', append);
    let settled = false;
    const finish = code => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve({ code, output, timedOut, exceeded, spawnFailed });
    };
    const timer = setTimeout(() => { timedOut = true; child.kill('SIGTERM'); }, 90000);
    child.on('error', () => { spawnFailed = true; finish(null); });
    child.on('close', finish);
  });
}

async function runWithRetry(runner, tokenCount, options = {}) {
  const maxRetries = Number.isInteger(options.maxRetries) && options.maxRetries >= 0 ? options.maxRetries : 2;
  const rawDelay = options.retryDelayMs ?? process.env.WEILAI_RETRY_MS;
  const parsedDelay = rawDelay === undefined || rawDelay === null || String(rawDelay).trim() === '' ? NaN : Number(rawDelay);
  const retryDelayMs = Number.isFinite(parsedDelay) && parsedDelay >= 0 ? parsedDelay : 5000;
  const sleepImpl = options.sleepImpl || delay;
  const log = options.log || console.warn;

  let lastResult;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const run = await runner(attempt);
    const evaluated = evaluateRun(run, tokenCount);
    lastResult = { run, ...evaluated, attempts: attempt + 1 };
    if (!evaluated.failed || !evaluated.transient || attempt >= maxRetries) {
      return lastResult;
    }
    const waitMs = retryDelayMs * (attempt + 1);
    log(`检测到瞬态网络/DNS 错误，等待 ${Math.round(waitMs / 1000)} 秒后进行第 ${attempt + 1}/${maxRetries} 次重试...`);
    if (waitMs > 0) await sleepImpl(waitMs);
  }
  return lastResult;
}

async function notify(failed, details, env = process.env) {
  if (!isEnabled(env)) return true;
  const secrets = collectSecrets(env);
  const time = new Date().toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
  try {
    await sendFeishuDirect(`蔚来签到 · ${failed ? '失败' : '成功'}`, `${time}（北京时间）\n${sanitize(details, secrets)}`, env);
    console.log('飞书私聊通知发送成功。');
    return true;
  } catch (error) {
    console.error(`飞书私聊通知失败：${sanitize(error.message, secrets)}。`);
    return false;
  }
}

async function main(argv = process.argv.slice(2)) {
  const tokens = parseTokens(process.env);
  const secrets = collectSecrets(process.env);
  const privateNotify = isEnabled(process.env);
  if (!tokens.length) {
    const message = '尚未配置 weilai 登录令牌，请在青龙环境变量中更新。';
    console.error(message);
    await notify(true, message);
    process.exitCode = 2;
    return;
  }
  if (!argv.includes('--now')) {
    const seconds = randomInt(0, 15 * 60 + 1);
    const startAt = new Date(Date.now() + seconds * 1000).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai' });
    console.log(`随机启动：等待 ${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒，预计北京时间 ${startAt} 签到。`);
    await delay(seconds * 1000);
  }
  const childEnv = { ...process.env, HITOKOTO: 'false' };
  for (const key of Object.keys(childEnv)) {
    if (/^ACCOUNT_\d+_|^QL_FEISHU_|^QL_MS_LOGIN_INPUT$/.test(key)) delete childEnv[key];
  }
  if (privateNotify) {
    childEnv.SKIP_PUSH_TITLE = [...new Set([...(childEnv.SKIP_PUSH_TITLE || '').split('\n'), '蔚来签到'])].filter(Boolean).join('\n');
  }
  const { run, failed, details } = await runWithRetry(() => runChildOnce(childEnv), tokens.length);
  const output = sanitize(run.output, secrets);
  process.stdout.write(output);
  if (failed) console.error('蔚来签到未确认成功，请查看以上日志。');
  const notified = await notify(failed, details);
  process.exitCode = failed || !notified ? 1 : 0;
}

module.exports = { parseTokens, sanitize, isTransientOutput, evaluateRun, runWithRetry, main };

if (require.main === module) {
  main().catch(() => { console.error('蔚来任务初始化失败。'); process.exitCode = 1; });
}
