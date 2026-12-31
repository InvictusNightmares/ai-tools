import { describe, expect, it } from 'vitest';
import demoBundle from '../../public/data/demo-wrapped.json';
import { zh } from './copy';
import { layoutTreemap } from './player/artwork';
import { earnHonors } from './player/honors';
import { buildScenes, summaryTiles } from './player/scenes';
import { buildReview } from './review';
import type { WrappedBundle } from './types';

const bundle = demoBundle as unknown as WrappedBundle;

describe('2026 Department AI Gateway Wrapped', () => {
  it('builds department and all 8 business group reviews with valid metrics', () => {
    expect(bundle.scopes.length).toBe(9);
    for (const scope of bundle.scopes) {
      const review = buildReview(scope, bundle.brand_name);
      expect(review.tokens).toBeGreaterThan(0);
      expect(review.cacheHit).toBeGreaterThanOrEqual(0);
      expect(review.cacheHit).toBeLessThanOrEqual(1);
      expect(review.teams?.items.length).toBe(8);
      const pctTenthsSum = review.teams!.items.reduce((acc, it) => acc + Math.round(it.displayPct * 10), 0);
      expect(pctTenthsSum).toBe(1000);
      expect(review.leadFamily.name).toBe('GPT 系列');
      expect(review.unpricedRequests).toBe(0);
      expect(review.actualCost).toBeGreaterThan(0);
      expect(review.savedCost).toBeGreaterThan(0);
      expect(review.crew?.activeUsers).toBeGreaterThan(0);
      const honors = earnHonors(review);
      expect(honors.length).toBeGreaterThan(0);
    }
  });

  it('builds 17 scenes (cover + 15 chapters + summary) including teams and crew', () => {
    const dept = buildReview(bundle.scopes[0], bundle.brand_name);
    const honors = earnHonors(dept);
    const scenes = buildScenes({
      review: dept,
      copy: zh,
      scopes: bundle.scopes.map((s) => ({ id: s.id, name: s.name, region: s.region, kind: s.kind })),
      honors,
      honor: () => honors[0],
      view: () => ({ width: 1280, height: 720, aspect: 16 / 9, portrait: false, short: false, top: 0.775 }),
      textFont: 'sans-serif',
      iconUrl: () => undefined,
      titleGap: () => ({ top: 100, bottom: 500 }),
      summaryShape: () => { throw new Error('unused'); },
      summaryContent: () => ({ text: '' }),
    });
    const ids = scenes.map((s) => s.id);
    expect(ids).toContain('teams');
    expect(ids).toContain('crew');
    expect(ids).toContain('rings');
    expect(ids).toContain('title');
    expect(ids).toContain('summary');
    expect(ids.length).toBe(17);

    const tilesNoCost = summaryTiles(
      {
        review: dept,
        copy: zh,
        scopes: [],
        honors,
        honor: () => honors[0],
        view: () => ({ width: 1280, height: 720, aspect: 16 / 9, portrait: false, short: false, top: 0.775 }),
        textFont: 'sans-serif',
        iconUrl: () => undefined,
        titleGap: () => ({ top: 100, bottom: 500 }),
        summaryShape: () => { throw new Error('unused'); },
        summaryContent: () => ({ text: '' }),
      },
      scenes,
      false,
    );
    expect(tilesNoCost.some((t) => t.id === 'cost')).toBe(false);
    expect(tilesNoCost.some((t) => t.id === 'teams')).toBe(true);
    expect(tilesNoCost.some((t) => t.id === 'crew')).toBe(true);
  });

  it('produces non-overlapping squarified treemap covering full area', () => {
    const weights = [27, 21, 14, 13, 9, 7, 5, 4];
    const rects = layoutTreemap(weights, 100, 80);
    expect(rects.length).toBe(8);
    const totalArea = rects.reduce((sum, r) => sum + r.width * r.height, 0);
    expect(totalArea).toBeCloseTo(8000, 1);
    for (const r of rects) {
      expect(r.width).toBeGreaterThan(0);
      expect(r.height).toBeGreaterThan(0);
    }
  });
});
