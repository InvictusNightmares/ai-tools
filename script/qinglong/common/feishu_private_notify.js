'use strict';

const { randomUUID } = require('node:crypto');
const { setTimeout: sleep } = require('node:timers/promises');
const CONFIG_KEYS = ['QL_FEISHU_APP_ID', 'QL_FEISHU_APP_SECRET', 'QL_FEISHU_OPEN_ID'];
const TRANSIENT_NET_CODES = new Set([
  'EAI_AGAIN',
  'ENOTFOUND',
  'ETIMEDOUT',
  'ECONNRESET',
  'ECONNREFUSED',
  'EHOSTUNREACH',
  'ENETUNREACH',
  'EPIPE',
  'ECONNABORTED',
  'UND_ERR_CONNECT_TIMEOUT',
  'UND_ERR_HEADERS_TIMEOUT',
  'UND_ERR_BODY_TIMEOUT',
  'UND_ERR_SOCKET',
  'UND_ERR_ABORTED',
]);
const TRANSIENT_NET_RE =
  /\b(?:EAI_AGAIN|ENOTFOUND|ETIMEDOUT|ECONNRESET|ECONNREFUSED|EHOSTUNREACH|ENETUNREACH|EPIPE|ECONNABORTED|UND_ERR_[A-Z_]+)\b|timed? ?out|socket hang up|tls handshake/i;

function isTransientNetworkError(error) {
  const queue = [error];
  const seen = new Set();
  for (let steps = 0; queue.length > 0 && steps < 24; steps++) {
    const current = queue.shift();
    if (!current || typeof current !== 'object' || seen.has(current)) continue;
    seen.add(current);
    if (typeof current.code === 'string' && TRANSIENT_NET_CODES.has(current.code)) return true;
    if (current.name === 'TimeoutError' || current.name === 'AbortError') return true;
    if (typeof current.message === 'string' && TRANSIENT_NET_RE.test(current.message)) return true;
    if (current.cause) queue.push(current.cause);
    if (Array.isArray(current.errors)) {
      for (const inner of current.errors) queue.push(inner);
    }
  }
  return false;
}

function parseRetryDelayMs(value, fallbackMs) {
  if (value === undefined || value === null || String(value).trim() === '') return fallbackMs;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallbackMs;
}

function isEnabled(env = process.env) {
  return CONFIG_KEYS.some(key => Boolean(env[key]));
}

async function postJson(url, body, accessToken, options = {}) {
  const fetchImpl = options.fetchImpl || fetch;
  const sleepImpl = options.sleepImpl || sleep;
  const maxRetries = Number.isInteger(options.retries) && options.retries >= 0 ? options.retries : 2;
  const retryDelayMs = parseRetryDelayMs(options.retryDelayMs ?? process.env.FEISHU_RETRY_MS, 2000);

  let result;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    let response;
    try {
      response = await fetchImpl(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json; charset=utf-8',
          ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(20000),
        redirect: 'error',
      });
    } catch (error) {
      if (attempt < maxRetries && isTransientNetworkError(error)) {
        const waitMs = retryDelayMs * (attempt + 1);
        if (waitMs > 0) await sleepImpl(waitMs);
        continue;
      }
      throw new Error('飞书接口连接失败或超时');
    }
    if (!response.ok) {
      const retryableStatus = response.status === 429 || (response.status >= 500 && response.status < 600);
      await response.body?.cancel?.().catch(() => {});
      if (attempt < maxRetries && retryableStatus) {
        const waitMs = retryDelayMs * (attempt + 1);
        if (waitMs > 0) await sleepImpl(waitMs);
        continue;
      }
      throw new Error(`飞书接口 HTTP ${response.status}`);
    }
    try {
      result = await response.json();
      break;
    } catch (error) {
      if (attempt < maxRetries && isTransientNetworkError(error)) {
        const waitMs = retryDelayMs * (attempt + 1);
        if (waitMs > 0) await sleepImpl(waitMs);
        continue;
      }
      throw new Error(isTransientNetworkError(error) ? '飞书接口连接失败或超时' : '飞书接口返回了无效 JSON');
    }
  }
  if (result.code !== 0) {
    // Do not log request bodies, tokens, or uncontrolled API diagnostics.
    const code = Number.isFinite(Number(result.code)) ? Number(result.code) : '未知';
    throw new Error(`飞书接口业务错误 ${code}`);
  }
  return result;
}

async function sendFeishuDirect(title, message, env = process.env, options = {}) {
  if (!CONFIG_KEYS.every(key => env[key]?.trim())) {
    throw new Error('飞书私聊配置不完整，需要应用 ID、应用密钥和本人 Open ID');
  }
  if (!/^ou_[A-Za-z0-9]+$/.test(env.QL_FEISHU_OPEN_ID.trim())) {
    throw new Error('飞书接收人 Open ID 格式不正确');
  }
  const auth = await postJson(
    'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
    { app_id: env.QL_FEISHU_APP_ID.trim(), app_secret: env.QL_FEISHU_APP_SECRET.trim() },
    undefined,
    options,
  );
  if (!auth.tenant_access_token) throw new Error('飞书未返回应用访问凭证');
  const messageUuid = randomUUID();
  const result = await postJson(
    'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
    {
      receive_id: env.QL_FEISHU_OPEN_ID.trim(),
      msg_type: 'text',
      content: JSON.stringify({ text: `${title}\n\n${message}` }),
      uuid: messageUuid,
    },
    auth.tenant_access_token,
    options,
  );
  if (!result.data?.message_id) throw new Error('飞书未返回消息 ID，无法确认发送结果');
  return true;
}

module.exports = { sendFeishuDirect, isEnabled, CONFIG_KEYS, isTransientNetworkError, postJson };

if (require.main === module) {
  if (process.argv[2] !== '--test') {
    console.error('此文件由签到包装脚本调用；测试推送请使用 --test 参数。');
    process.exitCode = 2;
  } else {
    sendFeishuDirect('青龙个人助手 · 连接测试', '飞书私聊推送连接成功。签到任务执行结果将发送到此会话。')
      .then(() => console.log('飞书私聊测试消息发送成功。'))
      .catch(error => { console.error(error.message); process.exitCode = 1; });
  }
}
