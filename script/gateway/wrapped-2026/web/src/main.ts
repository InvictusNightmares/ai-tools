import { zh } from './wrapped/copy';
import { createPlayer, type Player } from './wrapped/player/player';
import type { ScopeSummaryOption } from './wrapped/player/scenes';
import { buildReview } from './wrapped/review';
import type { ScopePayload, WrappedBundle } from './wrapped/types';
import './wrapped/wrapped.scss';

const app = document.getElementById('app')!;

function renderNotice(message: string, retry?: () => void) {
  app.innerHTML = `<div class="kw-notice" role="status"><p>${message}</p>${retry ? '<div><button type="button" id="kw-retry">重试</button></div>' : ''}</div>`;
  if (retry) document.getElementById('kw-retry')?.addEventListener('click', retry);
}

async function fetchBundle(): Promise<WrappedBundle> {
  const candidates = ['./data/wrapped.json', './data/demo-wrapped.json'];
  let lastError: unknown;
  for (const url of candidates) {
    try {
      const res = await fetch(url, { cache: 'no-store' });
      if (!res.ok) continue;
      return (await res.json()) as WrappedBundle;
    } catch (err) {
      lastError = err;
    }
  }
  throw lastError ?? new Error('Unable to load wrapped bundle');
}

function getInitialScopeId(scopes: readonly ScopePayload[]): string {
  const requested = new URLSearchParams(window.location.search).get('scope')?.trim();
  if (requested && scopes.some((s) => s.id === requested)) return requested;
  return scopes[0]?.id ?? 'department';
}

function syncUrlScope(scopeId: string) {
  const url = new URL(window.location.href);
  if (scopeId === 'department') url.searchParams.delete('scope');
  else url.searchParams.set('scope', scopeId);
  window.history.replaceState(null, '', url.toString());
}

async function boot() {
  renderNotice(zh.controls.loading);
  let bundle: WrappedBundle;
  try {
    bundle = await fetchBundle();
  } catch {
    renderNotice(zh.controls.failed, () => void boot());
    return;
  }

  const validScopes = bundle.scopes.filter((s) => s.summary.days > 0 && s.summary.totals.total_tokens > 0);
  if (!validScopes.length) {
    renderNotice(zh.controls.empty);
    return;
  }

  const scopeMap = new Map(validScopes.map((s) => [s.id, s]));
  const scopeOptions: ScopeSummaryOption[] = validScopes.map((s) => ({
    id: s.id,
    name: s.name,
    region: s.region,
    kind: s.kind,
  }));

  let currentId = getInitialScopeId(validScopes);
  const currentScope = scopeMap.get(currentId) ?? validScopes[0];
  document.title = `${bundle.brand_name} · ${currentScope.name} ${bundle.year} 年度回顾`;

  const root = document.createElement('div');
  root.className = 'kw-root';
  app.replaceChildren(root);

  let player: Player | null = null;
  player = createPlayer(root, {
    review: buildReview(currentScope, bundle.brand_name),
    copy: zh,
    scopes: scopeOptions,
    logoUrl: './gateway-logo.svg',
    onSelectScope(nextId) {
      const target = scopeMap.get(nextId);
      if (!target || nextId === currentId) return;
      currentId = nextId;
      syncUrlScope(nextId);
      document.title = `${bundle.brand_name} · ${target.name} ${bundle.year} 年度回顾`;
      player?.switchReview(buildReview(target, bundle.brand_name));
    },
  });
}

void boot();
