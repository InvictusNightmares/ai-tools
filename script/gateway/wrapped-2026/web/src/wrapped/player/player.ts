import { dollars, integer, titleLines, type PageId, type ReviewCopy } from '../copy';
import { addDays, type Review } from '../review';
import { dealCards } from './cards';
import { createCanvas, FALLBACK_FONTS, NUMBER_FONT, rgb, TEXT_FONT, type Rgb } from './draw';
import { carryHonor, earnHonors, type Honor } from './honors';
import { loadIcons } from './icons';
import { html, type Markup } from './markup';
import { drawPoster, fitTiles, layoutTiles, type PlacedTile } from './poster';
import { buildScenes, summaryTiles, type Scene, type SceneContext, type ScopeSummaryOption } from './scenes';
import { createShapes, type Shapes, type View } from './shapes';
import { paintSketches, type Icons, type Reveal, type SketchBox } from './sketches';
import { createSoundtrack } from './soundtrack';
import { createStage, Motion, type Shape, type Stage } from './stage';

export interface PlayerOptions {
  review: Review;
  copy: ReviewCopy;
  scopes: readonly ScopeSummaryOption[];
  logoUrl: string;
  onSelectScope: (scopeId: string) => void;
}

export interface Player {
  switchReview: (review: Review) => void;
  destroy: () => void;
}

const MAX_PIXELS = 4.6e6;
const MIN_SIZE = 120;
const SWIPE_DISTANCE = 46;

const unitColor = (hex: string): Rgb => {
  const [red, green, blue] = rgb(hex);
  return [red / 255, green / 255, blue / 255];
};
const icon = (...paths: string[]) => html`<svg viewBox="0 0 24 24" aria-hidden="true">${paths.map((path) => html`<path d="${path}"/>`)}</svg>`;

function frameMarkup(review: Review, { controls }: ReviewCopy, scopes: readonly ScopeSummaryOption[], logoUrl: string): Markup {
  const button = (action: string, label: string, content: Markup) =>
    html`<button type="button" data-action="${action}" aria-label="${label}">${content}</button>`;
  return html`
    <canvas class="kw-stage" aria-hidden="true"></canvas>
    <canvas class="kw-artwork" aria-hidden="true"></canvas>
    <div class="kw-labels" aria-hidden="true"></div>
    <div class="kw-copy" aria-live="polite"></div>
    <header class="kw-bar">
      <div class="kw-progress"></div>
      <div class="kw-row">
        <div class="kw-brand-wrap">
          <span class="kw-brand"><img alt="" src="${logoUrl}"><span>${review.brandName}</span></span>
          ${scopes.length > 1 &&
          html`<div class="kw-scope-menu">
            <button type="button" class="kw-scope-pill" data-action="toggleScope" aria-expanded="false" aria-label="${controls.switchScope}">
              <span class="kw-scope-label">${review.scopeName}</span>
              ${icon('m6 9 6 6 6-6')}
            </button>
            <div class="kw-scope-dropdown" hidden>
              ${scopes.map(
                (s) =>
                  html`<button type="button" class="kw-scope-item" data-scope="${s.id}" aria-current="${s.id === review.scopeId ? 'true' : 'false'}">
                    <strong>${s.name}</strong>
                    <small>${s.region}</small>
                  </button>`,
              )}
            </div>
          </div>`}
        </div>
        <span class="kw-tools">
          ${button('pages', controls.pages, icon('M4 5.5A1.5 1.5 0 0 1 5.5 4H9a1.5 1.5 0 0 1 1.5 1.5V9A1.5 1.5 0 0 1 9 10.5H5.5A1.5 1.5 0 0 1 4 9zM13.5 5.5A1.5 1.5 0 0 1 15 4h3.5A1.5 1.5 0 0 1 20 5.5V9a1.5 1.5 0 0 1-1.5 1.5H15A1.5 1.5 0 0 1 13.5 9zM4 15a1.5 1.5 0 0 1 1.5-1.5H9a1.5 1.5 0 0 1 1.5 1.5v3.5A1.5 1.5 0 0 1 9 20H5.5A1.5 1.5 0 0 1 4 18.5zM13.5 15a1.5 1.5 0 0 1 1.5-1.5h3.5A1.5 1.5 0 0 1 20 15v3.5a1.5 1.5 0 0 1-1.5 1.5H15a1.5 1.5 0 0 1-1.5-1.5z'))}
          ${button('sound', controls.soundOn, html`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5v5h3.5l4.5 4v-13l-4.5 4z"/><path class="kw-on" d="M15.5 8.5a5 5 0 0 1 0 7M18 6a8.5 8.5 0 0 1 0 12"/><path class="kw-off" d="m16 9.5 5 5m0-5-5 5"/></svg>`)}
          ${document.fullscreenEnabled && button('fullscreen', controls.fullscreen, icon('M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'))}
          ${button('play', controls.play, html`<svg viewBox="0 0 24 24" aria-hidden="true"><path class="kw-on" d="M9 6v12M15 6v12"/><path class="kw-off kw-solid" d="M8 5.5v13l10.5-6.5z"/></svg>`)}
        </span>
      </div>
    </header>
    <nav class="kw-nav">${button('previous', controls.previous, icon('m14.5 6-6 6 6 6'))}${button('next', controls.next, icon('m9.5 6 6 6-6 6'))}</nav>
    <div class="kw-pages" inert></div>
    <div class="kw-tip" role="status"></div>
    <dialog class="kw-poster" aria-label="${controls.save}">
      <div class="kw-sheet"></div>
      <div class="kw-poster-bar">
        <div class="kw-switch" role="group"><button type="button" data-layout="landscape">${controls.landscape}</button><button type="button" data-layout="portrait">${controls.portrait}</button></div>
        <label class="kw-check"><input type="checkbox"><span></span>${controls.showCost}</label>
        <button type="button" class="kw-primary" data-action="download">${controls.download}</button>
        <button type="button" data-action="closePoster">${controls.back}</button>
      </div>
    </dialog>`;
}

export function createPlayer(root: HTMLElement, { review: initialReview, copy, scopes, logoUrl, onSelectScope }: PlayerOptions): Player {
  const abort = new AbortController();
  const { signal } = abort;
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const textFont = `${TEXT_FONT},${FALLBACK_FONTS}`;
  root.innerHTML = frameMarkup(initialReview, copy, scopes, logoUrl).text;
  root.dataset.script = copy.script;
  root.dataset.scene = 'cover';

  const find = <T extends HTMLElement = HTMLElement>(selector: string) => root.querySelector<T>(selector)!;
  const findOpt = <T extends HTMLElement = HTMLElement>(selector: string) => root.querySelector<T>(selector);
  const canvas = find<HTMLCanvasElement>('.kw-stage');
  const artwork = find<HTMLCanvasElement>('.kw-artwork');
  const [labelLayer, copyLayer, progressBar, pagePanel, tip] = ['.kw-labels', '.kw-copy', '.kw-progress', '.kw-pages', '.kw-tip'].map((s) => find(s));
  const poster = find<HTMLDialogElement>('.kw-poster');
  const costSwitch = find<HTMLInputElement>('.kw-check input');
  const soundtrack = createSoundtrack();

  let review = initialReview;
  let honors: Honor[] = [];
  let honor!: Honor;
  let scenes: Scene[] = [];
  let context: SceneContext;
  let icons: Icons = new Map();
  let iconUrls = new Map<string, string>();

  let stage: Stage | null = null;
  let shapes: Shapes | null = null;
  const built = new Map<string, Shape>();
  let cards = dealCards(review);
  let view: View = { width: 0, height: 0, aspect: 1, portrait: false, short: false, top: 0.775 };

  let current = 0;
  let visit = 0;
  let switchToken = 0;
  let switching = false;
  let [playing, held, sounding, running, warming] = [false, false, false, false, false];
  let [elapsed, clock, lastFrame, frameRequest] = [0, 0, 0, 0];
  let counters: Array<{ element: HTMLElement; value: number; format: (value: number) => string; start: number }> = [];
  let year: { start: number; seconds: number } | null = null;

  const scene = () => scenes[current];
  const pagesOpen = () => pagePanel.classList.contains('kw-open');
  const later = (task: () => void, delay: number) => window.setTimeout(() => { if (!signal.aborted) task(); }, delay);
  const laterInScene = (task: () => void, delay: number) => { const ticket = visit; later(() => { if (ticket === visit) task(); }, delay); };
  const format = (kind: string | undefined) =>
    kind === 'dollars' ? dollars : kind === 'decimal1' ? (value: number) => value.toFixed(1) : integer;

  function setScopeMenuOpen(open: boolean) {
    const dd = findOpt('.kw-scope-dropdown');
    const pill = findOpt('.kw-scope-pill');
    if (!dd || !pill) return;
    dd.hidden = !open;
    pill.setAttribute('aria-expanded', String(open));
  }

  function updateScopeChrome() {
    const label = findOpt('.kw-scope-label');
    if (label) label.textContent = review.scopeName;
    root.querySelectorAll<HTMLElement>('.kw-scope-item').forEach((el) => {
      el.setAttribute('aria-current', String(el.dataset.scope === review.scopeId));
    });
  }

  function load(next: Review, resetToCover = false) {
    review = next;
    const earned = earnHonors(review);
    honor = resetToCover ? earned[0] : carryHonor(honor, honors, earned);
    honors = earned;
    context = {
      review,
      copy,
      scopes,
      honors,
      honor: () => honor,
      view: () => view,
      textFont,
      iconUrl: (id) => iconUrls.get(id),
      titleGap,
      summaryShape,
      summaryContent,
    };
    const prevId = resetToCover ? 'cover' : (scene()?.id ?? 'cover');
    const wasInside = !resetToCover && current > 0;
    scenes = buildScenes(context);
    const matched = scenes.findIndex((item) => item.id === prevId);
    current = matched >= 0 ? matched : wasInside ? Math.min(1, scenes.length - 1) : 0;
    find('.kw-check').hidden = !scenes.some((item) => item.id === 'cost');
    updateScopeChrome();
    renderPages();
  }

  async function loadBrandIcons() {
    icons = await loadIcons(review);
    iconUrls = new Map([...icons].map(([id, bitmap]) => [id, bitmap.toDataURL()]));
  }

  function renderPages() {
    const pages = scenes.slice(1).map(({ id, background, ink }, index) => ({
      id: id as PageId,
      name: copy.pages[id as PageId],
      background,
      ink,
      order: index + 1,
    }));
    progressBar.innerHTML = html`${pages.map(({ id, name, order }) => html`<button type="button" data-jump="${id}" aria-label="${copy.controls.page(order, name)}"><i><b></b></i><em>${order} ${name}</em></button>`)}`.text;
    pagePanel.innerHTML = html`<div>${pages.map(({ id, name, order, background, ink }) => html`<button type="button" data-jump="${id}" style="background:${background};color:${ink};--order:${order}"><b>${order}</b>${name}</button>`)}</div>`.text;
    renderProgress();
  }

  function renderProgress() {
    const { duration } = scene();
    progressBar.querySelectorAll('b').forEach((bar, index) => {
      const filled = index + 1 < current ? 1 : index + 1 > current ? 0 : duration ? Math.min(1, elapsed / duration) : 1;
      bar.style.transform = `scaleX(${filled})`;
    });
  }

  const shapeOf = (item: Scene) => {
    let shape = built.get(item.key);
    if (!shape) {
      shape = item.shape(shapes!);
      built.set(item.key, shape);
    }
    stage!.upload(shape);
    return shape;
  };
  const forget = (key: string) => {
    const shape = built.get(key);
    built.delete(key);
    if (shape) later(() => { if (stage?.shape !== shape) stage?.release(shape); }, 6000);
  };
  function warmUp() {
    if (warming || switching || !stage?.landed || !shapes) return;
    const next = [...scenes.slice(current + 1), ...scenes].find(({ key }) => !built.has(key));
    if (!next) return;
    warming = true;
    const run = () => {
      warming = false;
      if (!signal.aborted && !switching && stage?.landed && shapes) shapeOf(next);
    };
    if ('requestIdleCallback' in window) window.requestIdleCallback(run);
    else later(run, 60);
  }

  let paintArtwork: (() => void) | null = null;
  let artworkFull: HTMLCanvasElement | null = null;
  let artworkBoxes: SketchBox[] = [];
  let reveals = new Map<PageId, Reveal>();
  let [artworkOpacity, artworkScan] = [0, -1];
  let placedTiles: PlacedTile[] = [];

  function summaryShape(all: Shapes): Shape {
    const { width, height, portrait, top } = view;
    const areaWidth = portrait ? width * 0.92 : Math.min(width * 0.945, height * 1.8);
    const area = portrait ? { y: height * 0.115, height: height * 0.7725 } : { y: ((1 - top) / 2) * height, height: Math.min(0.76, (top + 0.775) / 2) * height };
    placedTiles = layoutTiles(
      fitTiles(summaryTiles(context, scenes, true), portrait, height < 680),
      { x: (width - areaWidth) / 2, width: areaWidth, ...area },
      height * (portrait ? 0.011 : 0.013),
      portrait,
    );
    const scaled = (scale: number) =>
      placedTiles.map((tile): SketchBox => ({
        ...tile,
        x: tile.x * scale,
        y: tile.y * scale,
        width: tile.width * scale,
        height: tile.height * scale,
        room: portrait ? 'narrow' : undefined,
      }));
    const paint = (scale: number, readable: boolean) => {
      const g = createCanvas(width * scale, height * scale, readable);
      return { g, reveals: paintSketches(g, review, scaled(scale), height * 0.021 * scale, icons, textFont, false) };
    };
    paintArtwork = () => {
      paintArtwork = null;
      const scale = Math.min(devicePixelRatio || 1, 2);
      const full = paint(scale, false);
      artworkFull = full.g.canvas;
      reveals = full.reveals;
      artworkBoxes = scaled(scale);
      artwork.width = artworkFull.width;
      artwork.height = artworkFull.height;
      renderArtwork(-1);
    };
    const { g } = paint(1100 / Math.max(width, height), true);
    const toStage = ({ x, y, width: tileWidth, height: tileHeight, background }: PlacedTile) => ({
      x: (((x + tileWidth / 2) / width) * 2 - 1) * view.aspect,
      y: 1 - ((y + tileHeight / 2) / height) * 2,
      width: (tileWidth / height) * 2,
      height: (tileHeight / height) * 2,
      color: unitColor(background),
    });
    return all.summary(placedTiles.map(toStage), g.getImageData(0, 0, g.canvas.width, g.canvas.height));
  }

  function summaryContent(): Markup {
    const share = (value: number, total: number) => `${((value / total) * 100).toFixed(3)}%`;
    const { controls } = copy;
    const inner = ({ id, value, caption, reason }: PlacedTile) => {
      if (id === 'rings') return html`<b data-fit="${titleLines(value).join('\n')}">${titleLines(value).map((part) => html`<span>${part}</span>`)}</b>${reason && html`<em>${reason}</em>`}<span>${caption}</span>`;
      if (id === 'total') return html`<span>${value}<em>${caption}</em></span>`;
      return html`<b>${value}</b><span>${caption}</span>`;
    };
    return html`<section class="kw-summary">${placedTiles.map((tile, index) => html`<button type="button" class="kw-tile kw-tile-${tile.id}${tile.wide ? ' kw-wide' : ''}" data-jump="${tile.id}" aria-label="${tile.id === 'total' ? `${integer(review.tokens)} Token` : tile.value} ${tile.caption}" style="left:${share(tile.x, view.width)};top:${share(tile.y, view.height)};width:${share(tile.width, view.width)};height:${share(tile.height, view.height)};color:${tile.ink};--order:${index}">${inner(tile)}</button>`)}<div class="kw-actions kw-rise"><button type="button" class="kw-button" data-action="save">${controls.save}</button><button type="button" class="kw-button kw-quiet" data-action="listen">${controls.listen}</button><button type="button" class="kw-button kw-quiet" data-action="replay">${controls.replay}</button></div></section>`;
  }

  function renderArtwork(progress: number) {
    artworkScan = progress;
    if (!artworkFull) return;
    const g = artwork.getContext('2d')!;
    g.clearRect(0, 0, artwork.width, artwork.height);
    g.drawImage(artworkFull, 0, 0);
    if (progress < 0) return;
    artworkBoxes.forEach((box) => {
      const reveal = reveals.get(box.id);
      if (!reveal) return;
      const area = [Math.floor(box.x), Math.floor(box.y), Math.ceil(box.width), Math.ceil(box.height)] as const;
      g.clearRect(...area);
      g.globalAlpha = 0.16;
      g.drawImage(artworkFull!, ...area, ...area);
      g.globalAlpha = 1;
      g.save();
      g.beginPath();
      if (reveal.kind === 'ring') g.arc(reveal.x, reveal.y, reveal.from + (reveal.to - reveal.from) * progress, 0, Math.PI * 2);
      else {
        const done = reveal.progress ? reveal.progress[Math.min(reveal.progress.length - 1, Math.floor(progress * reveal.progress.length))] : progress;
        g.rect(area[0], area[1], reveal.from - area[0] + (reveal.to - reveal.from) * done, area[3]);
      }
      g.clip();
      g.drawImage(artworkFull!, ...area, ...area);
      g.restore();
    });
  }

  function show(index: number, cut = false) {
    if (!stage || !scenes[index]) return;
    stopYear();
    setScopeMenuOpen(false);
    visit++;
    current = index;
    elapsed = 0;
    counters = [];
    const item = scene();
    const shape = shapeOf(item);
    const landing = cut ? 0 : item.flight.duration * 1000;
    root.dataset.scene = item.id;
    tip.classList.remove('kw-open');
    applyColors(item);
    artwork.style.opacity = '0';
    artworkOpacity = 0;
    if (shape.motion[0] === Motion.drink || shape.motion[0] === Motion.sand) shape.motion[3] = clock + (landing / 1000) * 0.75;
    const flight = reducedMotion ? { duration: 0.5, spread: 0, chaos: 0 } : item.flight;
    stage.go(shape, unitColor(item.background), cut ? undefined : flight);
    if (!cut) soundtrack.whoosh(item.flight.chaos);
    soundtrack.scene(item.id);
    swapCopy(item, cut, landing);
    placeLabels(item, shape, cut ? 0 : Math.max(0, landing * 0.82 - 290));
    renderProgress();
    find<HTMLButtonElement>('[data-action=previous]').disabled = index <= 1;
    find<HTMLButtonElement>('[data-action=next]').disabled = index === scenes.length - 1;
    if (item.lighting && !cut && !reducedMotion) {
      stage.scan = 0;
      laterInScene(() => lightYear(item.lighting!), landing + 100);
    }
  }

  function applyColors({ background, ink, accent }: Scene) {
    const light = parseInt(ink.slice(1, 3), 16) > 128;
    const colors = {
      '--ink': ink,
      '--accent': accent,
      '--paper': background,
      '--faint': light ? 'rgba(255,255,255,.22)' : `color-mix(in srgb, ${ink} 14%, transparent)`,
      '--soft': light ? 'rgba(255,255,255,.82)' : `color-mix(in srgb, ${ink} 74%, transparent)`,
    };
    Object.entries(colors).forEach(([name, value]) => root.style.setProperty(name, value));
  }

  function swapCopy(item: Scene, cut: boolean, landing: number) {
    const leaving = copyLayer.lastElementChild;
    [...copyLayer.children].forEach((element) => {
      if (element !== leaving || element.classList.contains('kw-leaving')) element.remove();
    });
    leaving?.classList.add('kw-leaving');
    const enter = () => {
      copyLayer.innerHTML = item.content().text;
      const element = copyLayer.firstElementChild as HTMLElement;
      element.style.setProperty('--wait', `${Math.round(landing * item.reveal)}ms`);
      fitTitles(element);
      startCounters(element, cut ? 0 : landing * item.reveal + 150);
      requestAnimationFrame(() => requestAnimationFrame(() => element.classList.add('kw-in')));
    };
    if (cut || !leaving) enter();
    else laterInScene(enter, 240);
  }

  function titleGap() {
    const probe = document.createElement('div');
    probe.className = 'kw-copy';
    probe.style.visibility = 'hidden';
    probe.innerHTML = scenes.find(({ id }) => id === 'title')!.content().text;
    root.append(probe);
    fitTitles(probe);
    const block = probe.firstElementChild as HTMLElement;
    const reason = block.querySelector<HTMLElement>('h2 + .kw-line')!;
    const chips = block.querySelector<HTMLElement>('.kw-chips');
    const gap = { top: block.offsetTop + reason.offsetTop + reason.offsetHeight, bottom: block.offsetTop + (chips ? chips.offsetTop : block.offsetHeight) };
    probe.remove();
    return gap;
  }

  function fitTitles(element: HTMLElement) {
    const g = createCanvas(1, 1);
    g.font = `900 100px ${textFont}`;
    element.querySelectorAll<HTMLElement>('[data-fit]').forEach((title) =>
      title.style.setProperty('--ems', (Math.max(...title.dataset.fit!.split('\n').map((text) => g.measureText(text).width)) / 100).toFixed(2)),
    );
  }

  function startCounters(element: HTMLElement, wait: number) {
    const start = performance.now() + wait;
    counters = [...element.querySelectorAll<HTMLElement>('[data-count]')].map((target) => ({
      element: target,
      value: Number(target.dataset.count),
      format: format(target.dataset.format),
      start,
    }));
    counters.forEach(({ element: target, value, format: text }) => {
      target.textContent = text(reducedMotion ? value : 0);
    });
    if (reducedMotion) counters = [];
  }

  function runCounters(now: number) {
    counters = counters.filter(({ element, value, format: text, start }) => {
      const progress = Math.max(0, Math.min(1, (now - start) / 1400));
      element.textContent = text(value * (1 - (1 - progress) ** 4));
      return progress < 1;
    });
  }

  function placeLabels(item: Scene, shape: Shape, wait: number) {
    labelLayer.classList.remove('kw-in');
    laterInScene(() => {
      const labels = item.labels?.(shape) ?? [];
      labelLayer.innerHTML = html`${labels.map(({ kind, content }) => html`<div class="${kind.trim().split(/\s+/).filter(Boolean).map((name) => `kw-label-${name}`).join(' ')}"><div>${content}</div></div>`)}`.text;
      const widths = [...labelLayer.children].map((element) => (element.firstElementChild as HTMLElement).offsetWidth);
      [...labelLayer.children].forEach((element, index) => {
        const [x, y] = stage!.project(labels[index].at);
        const margin = widths[index] / 2 + 10;
        (element as HTMLElement).style.transform = `translate(${Math.max(margin, Math.min(view.width - margin, x)).toFixed(1)}px,${y.toFixed(1)}px)`;
      });
      labelLayer.style.setProperty('--wait', `${wait}ms`);
      requestAnimationFrame(() => labelLayer.classList.add('kw-in'));
    }, wait ? 290 : 0);
  }

  function lightYear(seconds: number) {
    stopYear();
    year = { start: performance.now(), seconds };
    stage!.scan = 0;
    if (scene().id === 'rings') soundtrack.swell(review.dailyTokens, seconds);
    else soundtrack.playYear(review.dailyTokens, seconds);
  }
  function stopYear() {
    if (year) soundtrack.stopYear();
    year = null;
    if (stage) stage.scan = -1;
  }

  const awake = () => stage !== null && shapes !== null && !signal.aborted && root.clientWidth >= MIN_SIZE && root.clientHeight >= MIN_SIZE;
  function run() {
    if (running || !awake()) return;
    running = true;
    lastFrame = performance.now();
    frameRequest = requestAnimationFrame(loop);
  }

  const quality = { scale: 1, previous: 1, slowest: 0, settled: false, time: 0, frames: 0 };
  function adjustQuality(delta: number) {
    if (quality.settled || document.hidden || delta <= 0 || delta >= 0.9) return;
    quality.time += delta;
    quality.frames++;
    if (quality.time < 1.5) return;
    const average = (quality.time / quality.frames) * 1000;
    quality.time = quality.frames = 0;
    if (average <= 24) return;
    if (quality.slowest && average > quality.slowest * 0.85) {
      quality.scale = quality.previous;
      quality.settled = true;
    } else {
      quality.slowest = average;
      quality.previous = quality.scale;
      quality.scale *= 0.82;
      quality.settled = quality.scale < 0.5;
    }
    stage!.resize(pixelRatio());
  }
  const pixelRatio = () =>
    Math.max(0.75, Math.min(devicePixelRatio || 1, 2, Math.sqrt(MAX_PIXELS / Math.max(1, root.clientWidth * root.clientHeight))) * quality.scale);

  function loop(now: number) {
    if (!awake()) {
      running = false;
      return;
    }
    frameRequest = requestAnimationFrame(loop);
    const theatre = stage!;
    const real = Math.max(0, Math.min(1, (now - lastFrame) / 1000));
    const delta = Math.min(0.05, real);
    lastFrame = now;
    if (reducedMotion) theatre.push = 0;
    else clock += held ? delta * 0.15 : delta;
    adjustQuality(real);
    const item = scene();
    if (playing && !held && item.duration && !poster.open && !pagesOpen()) {
      elapsed += real;
      renderProgress();
      if (elapsed >= item.duration) {
        move(1);
        return;
      }
    }
    if (counters.length) runCounters(now);
    if (year) {
      const progress = (now - year.start) / 1000 / year.seconds;
      theatre.scan = Math.min(1, progress);
      if (progress > 1.05) stopYear();
    }
    if (paintArtwork && theatre.landed && !warming) paintArtwork();
    if (item.id === 'summary' && theatre.landed) {
      if (artworkOpacity < 1) artwork.style.opacity = String((artworkOpacity = Math.min(1, artworkOpacity + real / 0.32)));
      else if (theatre.opacity > 0) theatre.opacity = Math.max(0, theatre.opacity - real / 0.18);
      if (artworkScan !== theatre.scan) renderArtwork(theatre.scan);
    }
    theatre.frame(clock, real > 0.05 ? Math.min(real, 0.12) : delta);
    warmUp();
  }

  function measure() {
    stage!.resize(pixelRatio());
    const { width, height, aspect } = stage!;
    const portrait = aspect < 1;
    view = { width, height, aspect, portrait, short: !portrait && height < 560, top: Math.min(0.775, 1 - 128 / Math.max(300, height)) };
    shapes = createShapes(review, cards, view);
  }

  function relayout() {
    if (!stage || switching || root.clientWidth < MIN_SIZE || root.clientHeight < MIN_SIZE) return;
    if (root.clientWidth !== view.width || root.clientHeight !== view.height) {
      const oldShapes = [...built.values()];
      built.clear();
      measure();
      show(current, true);
      oldShapes.forEach((shape) => stage!.release(shape));
    }
    run();
  }

  function move(step: 1 | -1) {
    if (current === 0 && step === 1) setPlaying(true);
    const target = current + step;
    if (target >= 1 && target < scenes.length) show(target);
  }
  function setPlaying(value: boolean) {
    playing = value;
    root.classList.toggle('kw-playing', value);
    find('[data-action=play]').setAttribute('aria-label', value ? copy.controls.pause : copy.controls.play);
  }
  function setSound(value: boolean, silentStart = false): Promise<void> {
    sounding = value;
    const button = find('[data-action=sound]');
    button.setAttribute('aria-label', value ? copy.controls.soundOff : copy.controls.soundOn);
    button.setAttribute('aria-pressed', String(value));
    if (value) return soundtrack.enable(silentStart);
    soundtrack.disable();
    return Promise.resolve();
  }
  function openPages(value: boolean) {
    const was = pagesOpen();
    setScopeMenuOpen(false);
    pagePanel.classList.toggle('kw-open', value);
    pagePanel.inert = !value;
    root.classList.toggle('kw-choosing', value);
    const button = find('[data-action=pages]');
    button.setAttribute('aria-expanded', String(value));
    if (value) {
      pagePanel.querySelectorAll<HTMLElement>('[data-jump]').forEach((item) => item.toggleAttribute('aria-current', item.dataset.jump === scene().id));
      (pagePanel.querySelector<HTMLElement>('[aria-current]') ?? pagePanel.querySelector<HTMLElement>('button'))?.focus({ preventScroll: true });
    } else if (was) button.focus({ preventScroll: true });
  }
  function jump(id: string) {
    openPages(false);
    const index = scenes.findIndex((item) => item.id === id);
    if (index < 0) return;
    setPlaying(false);
    if (index !== current) show(index);
  }

  const actions: Record<string, () => void> = {
    start: () => move(1),
    startWithSound: () => {
      void setSound(true);
      move(1);
    },
    listen: () => {
      const ticket = visit;
      const seconds = Math.max(5, Math.min(14, review.days * 0.12));
      const wasSounding = sounding;
      void setSound(true, !wasSounding).then(() => {
        if (ticket === visit && !signal.aborted) lightYear(seconds);
      });
    },
    replay: () => {
      setPlaying(true);
      show(1);
    },
    save: openPoster,
    pages: () => openPages(!pagesOpen()),
    sound: () => {
      void setSound(!sounding);
    },
    fullscreen: () => {
      void (document.fullscreenElement ? document.exitFullscreen() : root.requestFullscreen()).catch(() => {});
    },
    play: () => setPlaying(!playing),
    previous: () => move(-1),
    next: () => move(1),
    download: downloadPoster,
    closePoster: () => poster.close(),
    toggleScope: () => {
      const dd = findOpt('.kw-scope-dropdown');
      if (dd) setScopeMenuOpen(dd.hidden);
    },
  };

  let posterPortrait = root.clientWidth < root.clientHeight;
  function renderPoster() {
    poster.querySelectorAll<HTMLElement>('[data-layout]').forEach((button) =>
      button.setAttribute('aria-pressed', String((button.dataset.layout === 'portrait') === posterPortrait)),
    );
    find('.kw-sheet').replaceChildren(
      drawPoster({
        review,
        copy,
        tiles: summaryTiles(context, scenes, costSwitch.checked),
        portrait: posterPortrait,
        icons,
        logo: find<HTMLImageElement>('.kw-brand img'),
        textFont,
      }),
    );
  }
  function openPoster() {
    renderPoster();
    if (!poster.open) poster.showModal();
  }
  function downloadPoster() {
    find<HTMLCanvasElement>('.kw-sheet canvas').toBlob((blob) => {
      if (!blob) return;
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = `ai-gateway-${review.year}-${review.scopeId}-${posterPortrait ? 'portrait' : 'landscape'}.png`;
      link.click();
      later(() => URL.revokeObjectURL(link.href), 4000);
    }, 'image/png');
  }
  function showPosterOnly() {
    root.classList.add('kw-still');
    openPoster();
  }
  costSwitch.addEventListener('change', renderPoster, { signal });

  let press: { x: number; y: number; time: number } | null = null;
  let swipedAt = -Infinity;
  root.addEventListener('click', ({ target }) => {
    if (!(target instanceof Element) || performance.now() - swipedAt < 350) return;
    if (!target.closest('.kw-scope-menu')) setScopeMenuOpen(false);
    const button = target.closest<HTMLElement>('button');
    if (!button) {
      if (target.closest('.kw-pages')) openPages(false);
      return;
    }
    const { action, jump: page, honor: honorId, layout, scope } = button.dataset;
    if (scope) {
      setScopeMenuOpen(false);
      if (scope !== review.scopeId) onSelectScope(scope);
      return;
    }
    if (action) actions[action]?.();
    else if (page) jump(page);
    else if (layout) {
      posterPortrait = layout === 'portrait';
      renderPoster();
    } else if (honorId && honorId !== honor.id) {
      setPlaying(false);
      honor = honors.find(({ id }) => id === honorId) ?? honor;
      forget('summary');
      show(current);
    }
  }, { signal });

  root.addEventListener('pointermove', (event) => {
    if (!stage) return;
    const bounds = root.getBoundingClientRect();
    const [x, y] = [event.clientX - bounds.left, event.clientY - bounds.top];
    stage.pointer = [((x / bounds.width) * 2 - 1) * view.aspect, 1 - (y / bounds.height) * 2];
    stage.push = scene().id !== 'summary' && (event.pointerType === 'mouse' || press) ? 1 : 0;
    if (scene().id === 'rings') showRingTip(x, y);
  }, { signal });
  root.addEventListener('pointerleave', () => {
    if (stage) stage.pointer = null;
    tip.classList.remove('kw-open');
  }, { signal });
  root.addEventListener('pointerdown', ({ target, clientX, clientY }) => {
    if ((target as Element).closest('.kw-poster,.kw-pages,.kw-bar,.kw-nav,.kw-actions,.kw-cover-scopes')) return;
    press = { x: clientX, y: clientY, time: performance.now() };
    held = true;
  }, { signal });
  window.addEventListener('pointerup', ({ target, clientX, clientY, pointerType }) => {
    held = false;
    if (!press) return;
    const [x, y, quick] = [clientX - press.x, clientY - press.y, performance.now() - press.time < 280];
    press = null;
    if (pointerType !== 'mouse' && stage) stage.pointer = null;
    if (Math.abs(x) > SWIPE_DISTANCE && Math.abs(x) > Math.abs(y)) {
      swipedAt = performance.now();
      move(x < 0 ? 1 : -1);
    } else if (quick && Math.hypot(x, y) < 9 && current > 0 && scene().id !== 'summary' && !(target instanceof Element && target.closest('button'))) {
      move(clientX < root.getBoundingClientRect().left + view.width * 0.28 ? -1 : 1);
    }
  }, { signal });
  window.addEventListener('pointercancel', () => {
    held = false;
    press = null;
  }, { signal });
  document.addEventListener('keydown', (event) => {
    if (poster.open || event.metaKey || event.ctrlKey || event.altKey) return;
    if (pagesOpen()) {
      if (event.key === 'Escape') {
        event.preventDefault();
        openPages(false);
      }
      return;
    }
    if (event.key === 'Escape') {
      setScopeMenuOpen(false);
    } else if (event.key === 'ArrowRight') move(1);
    else if (event.key === 'ArrowLeft') move(-1);
    else if (event.key === ' ' && !(event.target instanceof Element && event.target.closest('button'))) {
      event.preventDefault();
      if (current === 0) move(1);
      else setPlaying(!playing);
    }
  }, { signal });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopYear();
  }, { signal });

  function showRingTip(x: number, y: number) {
    const shape = stage?.shape as Partial<ReturnType<Shapes['rings']>> | null;
    if (switching || !stage?.pointer || !shape || typeof shape.inner !== 'number' || typeof shape.outer !== 'number') {
      tip.classList.remove('kw-open');
      return;
    }
    const [dx, dy] = [stage.pointer[0] - shape.center![0], stage.pointer[1] - shape.center![1]];
    const day = Math.floor((Math.hypot(dx, dy) - shape.inner) / ((shape.outer - shape.inner) / Math.max(1, review.days)));
    const daily = review.dailyOnly.has(day);
    const hour = daily ? 0 : Math.floor(((Math.atan2(dx, dy) / (Math.PI * 2)) * 24 + 24) % 24);
    const used = day >= 0 && day < review.days ? review.activity.filter(([at]) => at === day * 24 + hour) : [];
    tip.classList.toggle('kw-open', used.length > 0);
    if (!used.length) return;
    const [, model] = used.reduce((best, cell) => (cell[2] > best[2] ? cell : best));
    tip.innerHTML = html`${copy.date(addDays(review.from, day))}${daily ? '' : ` ${hour}:00`}<b>${review.models[model]?.name ?? ''}</b>`.text;
    tip.style.transform = `translate(${Math.min(view.width - tip.offsetWidth - 10, x + 16)}px,${Math.max(8, y - 58)}px)`;
  }

  load(initialReview, true);
  void setSound(false);
  setPlaying(false);

  const samples = `${review.year}${Object.values(copy.honors).map(({ name }) => name).join('')}`;
  const fonts = Promise.all([
    document.fonts.load(`800 40px ${NUMBER_FONT}`, '0123456789'),
    document.fonts.load(`900 40px ${TEXT_FONT}`, samples),
  ]);
  void Promise.race([
    Promise.allSettled([fonts, loadBrandIcons()]),
    new Promise((resolve) => {
      later(() => resolve(undefined), 3000);
    }),
  ]).then(() => {
    if (signal.aborted) return;
    try {
      stage = createStage(canvas, cards.dayRatio);
    } catch {
      stage = null;
    }
    if (!stage) {
      showPosterOnly();
      return;
    }
    canvas.addEventListener('webglcontextlost', (event) => {
      event.preventDefault();
      setPlaying(false);
      void setSound(false);
      stopYear();
      stage = null;
      showPosterOnly();
    }, { signal });
    let timer = 0;
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = later(relayout, view.width ? 160 : 0);
    });
    observer.observe(root);
    signal.addEventListener('abort', () => observer.disconnect());
    root.classList.add('kw-ready');
  });

  return {
    switchReview(next) {
      const token = ++switchToken;
      switching = true;
      stopYear();
      setPlaying(false);
      tip.classList.remove('kw-open');
      paintArtwork = null;
      artworkFull = null;
      artwork.style.opacity = '0';
      artworkOpacity = 0;
      if (poster.open) poster.close();
      openPages(false);
      const oldShapes = [...built.values()];
      built.clear();
      cards = dealCards(next);
      load(next, false);
      void loadBrandIcons().then(() => {
        if (signal.aborted || token !== switchToken) return;
        switching = false;
        if (!stage) {
          showPosterOnly();
          return;
        }
        stage.setDayRatio(cards.dayRatio);
        shapes = createShapes(review, cards, view);
        show(current, false);
        later(() => {
          oldShapes.forEach((shape) => stage?.release(shape));
        }, 4000);
      });
    },
    destroy() {
      cancelAnimationFrame(frameRequest);
      soundtrack.destroy();
      abort.abort();
      stage?.destroy();
      stage = null;
      root.replaceChildren();
    },
  };
}
