'use strict';
// All credentials and tokens in these offline unit tests are synthetic.

const test = require('node:test');
const assert = require('node:assert/strict');

const feishu = require('./feishu_private_notify');
const common = require('./daily_checkin_common');
const weilai = require('./weilai_checkin');

function makeNetworkError(code) {
  return Object.assign(new TypeError('fetch failed'), {
    cause: Object.assign(new Error(`network error ${code}`), { code }),
  });
}

test('feishu_private_notify retries transient DNS/network and 5xx errors while reusing message uuid', async () => {
  const env = {
    QL_FEISHU_APP_ID: 'cli_synthetic',
    QL_FEISHU_APP_SECRET: 'secret_synthetic',
    QL_FEISHU_OPEN_ID: 'ou_synthetic12345',
  };
  let authCalls = 0;
  let msgCalls = 0;
  const seenUuids = [];
  const sleeps = [];

  const fetchImpl = async (url, init) => {
    if (url.includes('tenant_access_token')) {
      authCalls++;
      if (authCalls === 1) throw makeNetworkError('EAI_AGAIN');
      return new Response(JSON.stringify({ code: 0, tenant_access_token: 'tok_synth' }), { status: 200 });
    }
    msgCalls++;
    const body = JSON.parse(init.body);
    seenUuids.push(body.uuid);
    if (msgCalls === 1) return new Response('{}', { status: 502 });
    if (msgCalls === 2) throw makeNetworkError('ETIMEDOUT');
    return new Response(JSON.stringify({ code: 0, data: { message_id: 'om_synth' } }), { status: 200 });
  };

  const ok = await feishu.sendFeishuDirect('标题', '正文', env, {
    fetchImpl,
    retryDelayMs: 100,
    sleepImpl: ms => { sleeps.push(ms); return Promise.resolve(); },
  });
  assert.equal(ok, true);
  assert.equal(authCalls, 2);
  assert.equal(msgCalls, 3);
  assert.equal(new Set(seenUuids).size, 1);
  assert.deepEqual(sleeps, [100, 100, 200]);

  // 400 client error must NOT retry.
  let badCalls = 0;
  await assert.rejects(
    feishu.postJson('https://open.feishu.cn/test', {}, undefined, {
      fetchImpl: async () => { badCalls++; return new Response('{}', { status: 400 }); },
      retryDelayMs: 0,
    }),
    /HTTP 400/,
  );
  assert.equal(badCalls, 1);

  // Feishu business error (code != 0) must NOT retry.
  let bizCalls = 0;
  await assert.rejects(
    feishu.postJson('https://open.feishu.cn/test', {}, undefined, {
      fetchImpl: async () => { bizCalls++; return new Response(JSON.stringify({ code: 99991663 }), { status: 200 }); },
      retryDelayMs: 0,
    }),
    /业务错误 99991663/,
  );
  assert.equal(bizCalls, 1);

  // Node 20/24 Happy Eyeballs AggregateError (empty message, undefined code, errors inside .errors) must retry.
  const aggErr = Object.assign(new TypeError('fetch failed'), {
    cause: new AggregateError(
      [Object.assign(new Error('connect'), { code: 'ECONNREFUSED' }), Object.assign(new Error('connect'), { code: 'ETIMEDOUT' })],
      '',
    ),
  });
  assert.equal(feishu.isTransientNetworkError(aggErr), true);

  // Mid-body transport failure during response.json() retries, while SyntaxError invalid JSON does NOT retry.
  let bodyDropCalls = 0;
  const recoveredBody = await feishu.postJson('https://open.feishu.cn/test', {}, undefined, {
    fetchImpl: async () => {
      bodyDropCalls++;
      if (bodyDropCalls === 1) {
        return { ok: true, status: 200, async json() { throw aggErr; } };
      }
      return new Response(JSON.stringify({ code: 0, ok: true }), { status: 200 });
    },
    retryDelayMs: 0,
  });
  assert.equal(recoveredBody.ok, true);
  assert.equal(bodyDropCalls, 2);

  let badJsonCalls = 0;
  await assert.rejects(
    feishu.postJson('https://open.feishu.cn/test', {}, undefined, {
      fetchImpl: async () => { badJsonCalls++; return new Response('not-json', { status: 200 }); },
      retryDelayMs: 0,
    }),
    /无效 JSON/,
  );
  assert.equal(badJsonCalls, 1);

  // Empty FEISHU_RETRY_MS env var must fall back to default 2000ms instead of 0ms.
  const prevFeishuDelay = process.env.FEISHU_RETRY_MS;
  process.env.FEISHU_RETRY_MS = '   ';
  const blankEnvSleeps = [];
  let blankEnvCalls = 0;
  try {
    await feishu.postJson('https://open.feishu.cn/test', {}, undefined, {
      fetchImpl: async () => {
        blankEnvCalls++;
        if (blankEnvCalls === 1) throw makeNetworkError('EAI_AGAIN');
        return new Response(JSON.stringify({ code: 0 }), { status: 200 });
      },
      sleepImpl: ms => { blankEnvSleeps.push(ms); return Promise.resolve(); },
    });
    assert.deepEqual(blankEnvSleeps, [2000]);
  } finally {
    if (prevFeishuDelay === undefined) delete process.env.FEISHU_RETRY_MS;
    else process.env.FEISHU_RETRY_MS = prevFeishuDelay;
  }
});

test('daily_checkin_common postJson retries transient DNS/network errors and preserves non-retry semantics', async () => {
  let attempts = 0;
  const sleeps = [];
  const res = await common.postJson(
    'https://example.invalid/checkin',
    { Cookie: 'k=v' },
    { a: 1 },
    async () => {
      attempts++;
      if (attempts === 1) throw makeNetworkError('ECONNRESET');
      if (attempts === 2) {
        const timeoutErr = new Error('The operation was aborted due to timeout');
        timeoutErr.name = 'TimeoutError';
        throw timeoutErr;
      }
      return new Response(JSON.stringify({ success: true }), { status: 200 });
    },
    { retryDelayMs: 50, sleepImpl: ms => { sleeps.push(ms); return Promise.resolve(); } },
  );
  assert.deepEqual(res, { success: true });
  assert.equal(attempts, 3);
  assert.deepEqual(sleeps, [50, 100]);

  // Exhausted retries throw clean connection error.
  let exhaustCalls = 0;
  await assert.rejects(
    common.postJson(
      'https://example.invalid/checkin',
      {},
      {},
      async () => { exhaustCalls++; throw makeNetworkError('ECONNREFUSED'); },
      { retryDelayMs: 0 },
    ),
    /请求超时或连接失败/,
  );
  assert.equal(exhaustCalls, 3);

  // Non-transient generic error stops immediately.
  let nonTransientCalls = 0;
  await assert.rejects(
    common.postJson(
      'https://example.invalid/checkin',
      {},
      {},
      async () => { nonTransientCalls++; throw new Error('unexpected redirect'); },
      { retryDelayMs: 0 },
    ),
    /请求超时或连接失败/,
  );
  assert.equal(nonTransientCalls, 1);
});

test('weilai_checkin retries transient EAI_AGAIN/timeout child failures and skips retries for permanent failures', async () => {
  const logs = [];
  const sleeps = [];
  let calls = 0;
  const recovered = await weilai.runWithRetry(
    async () => {
      calls++;
      if (calls === 1) {
        return {
          code: 0,
          output: 'AxiosError: getaddrinfo EAI_AGAIN gateway-front-external.nio.com\n',
          timedOut: false,
          exceeded: false,
          spawnFailed: false,
        };
      }
      return {
        code: 0,
        output: '账号[1] 签到-成功，积分 +5\n',
        timedOut: false,
        exceeded: false,
        spawnFailed: false,
      };
    },
    1,
    {
      retryDelayMs: 1000,
      sleepImpl: ms => { sleeps.push(ms); return Promise.resolve(); },
      log: msg => logs.push(msg),
    },
  );
  assert.equal(recovered.failed, false);
  assert.equal(recovered.attempts, 2);
  assert.equal(calls, 2);
  assert.deepEqual(sleeps, [1000]);
  assert.match(recovered.details, /账号\[1\] 签到-成功/);
  assert.equal(logs.length, 1);

  // Timeout is transient and retried up to maxRetries=2 (3 attempts total).
  let timeoutCalls = 0;
  const timedOutAll = await weilai.runWithRetry(
    async () => {
      timeoutCalls++;
      return { code: null, output: '', timedOut: true, exceeded: false, spawnFailed: false };
    },
    1,
    { retryDelayMs: 0, sleepImpl: () => Promise.resolve(), log: () => {} },
  );
  assert.equal(timedOutAll.failed, true);
  assert.equal(timeoutCalls, 3);
  assert.match(timedOutAll.details, /超时/);

  // Non-transient business failure (e.g. invalid token) must NOT retry.
  let bizCalls = 0;
  const permanent = await weilai.runWithRetry(
    async () => {
      bizCalls++;
      return { code: 0, output: '账号[1] 签到-失败，token 已过期\n', timedOut: false, exceeded: false, spawnFailed: false };
    },
    1,
    { retryDelayMs: 0, sleepImpl: () => Promise.resolve(), log: () => {} },
  );
  assert.equal(permanent.failed, true);
  assert.equal(permanent.transient, false);
  assert.equal(bizCalls, 1);

  // Axios timeout ("timeout of 15000ms exceeded") and "Network Error" must also be treated as transient.
  let axiosTimeoutCalls = 0;
  const axiosRecovered = await weilai.runWithRetry(
    async () => {
      axiosTimeoutCalls++;
      if (axiosTimeoutCalls === 1) {
        return { code: 0, output: 'AxiosError: timeout of 15000ms exceeded\n', timedOut: false, exceeded: false, spawnFailed: false };
      }
      if (axiosTimeoutCalls === 2) {
        return { code: 0, output: 'AxiosError: Network Error\n', timedOut: false, exceeded: false, spawnFailed: false };
      }
      return { code: 0, output: '账号[1] 签到-成功\n', timedOut: false, exceeded: false, spawnFailed: false };
    },
    1,
    { retryDelayMs: 0, sleepImpl: () => Promise.resolve(), log: () => {} },
  );
  assert.equal(axiosRecovered.failed, false);
  assert.equal(axiosTimeoutCalls, 3);

  // Sanitization hides synthetic tokens and bearer credentials.
  const sanitized = weilai.sanitize('token=SYNTH_TOK Bearer abc.def.ghi', ['SYNTH_TOK']);
  assert.doesNotMatch(sanitized, /SYNTH_TOK|abc\.def\.ghi/);
  assert.match(sanitized, /\[令牌已隐藏\]/);
});
