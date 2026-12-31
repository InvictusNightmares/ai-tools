import type { Review } from '../review';

export const CARD_COUNT = 34_000;

export interface Cards {
  count: number;
  hour: Uint16Array;
  day: Uint16Array;
  model: Uint16Array;
  color: Uint8Array;
  dayRatio: Float32Array;
  u: Float32Array;
  v: Float32Array;
}

export function dealCards({ activity, tokens, models, days }: Review): Cards {
  const cards: Cards = {
    count: CARD_COUNT,
    hour: new Uint16Array(CARD_COUNT),
    day: new Uint16Array(CARD_COUNT),
    model: new Uint16Array(CARD_COUNT),
    color: new Uint8Array(CARD_COUNT),
    dayRatio: new Float32Array(CARD_COUNT),
    u: new Float32Array(CARD_COUNT),
    v: new Float32Array(CARD_COUNT),
  };
  let state = 7;
  const random = () => (state = (state * 1664525 + 1013904223) >>> 0) / 4294967296;
  let [index, dealt] = [0, 0];
  const denom = Math.max(1, tokens);
  activity.forEach(([hour, model, used], order) => {
    dealt += used;
    const end = order === activity.length - 1 ? CARD_COUNT : Math.round((dealt / denom) * CARD_COUNT);
    for (; index < end; index++) {
      const day = Math.floor(hour / 24);
      cards.hour[index] = hour;
      cards.day[index] = day;
      cards.model[index] = model;
      cards.color[index] = models[model]?.color ?? 7;
      cards.dayRatio[index] = day / Math.max(1, days - 1);
      cards.u[index] = random();
      cards.v[index] = random();
    }
  });
  for (; index < CARD_COUNT; index++) {
    cards.u[index] = random();
    cards.v[index] = random();
  }
  return cards;
}
