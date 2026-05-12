/**
 * Swap-based Local Search for 3D Bin Packing.
 *
 * 전략: EP greedy(multi-start) 의 초기 해에서 시작 → unplaced 아이템을
 * 배치 순서의 **맨 앞**으로 승격(promote)하여 재배치 → 개선되면 채택.
 * 여러 unplaced에 대해 수렴할 때까지 반복.
 *
 * 제약 보장:
 *   이 알고리즘은 배치 자체를 수행하지 않는다. 내부적으로 `extremePointsPack`
 *   (=원본 EP 디코더)를 호출하기 때문에, 모든 후보는 자동으로:
 *     - 박스-박스 overlap 금지
 *     - 트럭 boundary 내부
 *     - 70% 지지 규칙
 *     - 2방향 회전(수평만)
 *   을 준수한다. Swap LS 레이어는 **순서만** 바꾼다.
 */

import { OBBItem, PackingResult, PackingOptions, TruckPreset,
         PackerAlgorithm, SortStrategy } from './types';
import { extremePointsPack, sortItems } from './packer';

interface SwapLSDebug {
  iterations: number;
  evaluations: number;
}

function evalOrder(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions,
): PackingResult {
  return extremePointsPack(items, truckDims, {
    ...options,
    sortStrategy: SortStrategy.AsIs,  // 호출자가 정한 순서 보존
  });
}

/**
 * Candidate solution is better if:
 *   - more items placed, OR
 *   - same placed count but higher utilization.
 */
function isBetter(a: PackingResult, b: PackingResult): boolean {
  if (a.placedItems.length !== b.placedItems.length) {
    return a.placedItems.length > b.placedItems.length;
  }
  return a.volumeUtilization > b.volumeUtilization;
}

/**
 * 모든 5가지 정렬 전략 결과 중 best (multi-start seed).
 * 이긴 전략의 실제 정렬 순서를 함께 반환 — Phase 2 promote 루프가 이 순서를
 * 기반으로 동작하도록 해서 local search의 탐색 출발점을 강화.
 */
function initialSolution(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions,
  debug: SwapLSDebug,
): { result: PackingResult; order: OBBItem[] } {
  const strategies = [
    SortStrategy.VolumeDesc,
    SortStrategy.LongestDim,
    SortStrategy.BaseAreaDesc,
    SortStrategy.HeightDesc,
    SortStrategy.RandomSeeded,
  ];
  const seed = options.randomSeed ?? 42;
  let best: PackingResult | null = null;
  let bestOrder: OBBItem[] = items;
  for (const strat of strategies) {
    const r = extremePointsPack(items, truckDims, { ...options, sortStrategy: strat });
    debug.evaluations++;
    if (!best || isBetter(r, best)) {
      best = r;
      // Remember the actual permutation that produced this best — Phase 2 will
      // promote unplaced items to the front of THIS order, not the raw input.
      bestOrder = sortItems(items, strat, seed);
    }
    if (best.placedItems.length === items.length) break;
  }
  return { result: best!, order: bestOrder };
}

export function packWithSwapLS(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions = {},
): PackingResult {
  const t0 = (typeof performance !== 'undefined' ? performance.now() : Date.now());
  const debug: SwapLSDebug = { iterations: 0, evaluations: 0 };

  const { swapLS = {} } = options;
  const maxIter = swapLS.maxIterations ?? 5;
  const budgetMs = swapLS.timeBudgetMs ?? 500;

  // Phase 1: multi-start seed (initialSolution also returns best's permutation)
  let { result: best, order: baseOrder } =
    initialSolution(items, truckDims, options, debug);
  if (best.placedItems.length === items.length) {
    return finalize(best, debug, t0);
  }

  // Phase 2: iteratively promote each unplaced item to the FRONT of the best
  // permutation so far, and repack. If the candidate improves (more placed,
  // or same count with higher util), accept AND update baseOrder.
  for (let iter = 0; iter < maxIter; iter++) {
    debug.iterations++;
    if (now() - t0 > budgetMs) break;

    const unplacedIds = best.unplacedItems;
    if (unplacedIds.length === 0) break;  // perfect fit already

    let improved = false;
    for (const uid of unplacedIds) {
      const u = items.find((i) => i.id === uid);
      if (!u) continue;
      // Reorder on top of baseOrder (not raw items) — this is the LS move.
      const reordered = [u, ...baseOrder.filter((i) => i.id !== uid)];
      const cand = evalOrder(reordered, truckDims, options);
      debug.evaluations++;
      if (isBetter(cand, best)) {
        best = cand;
        baseOrder = reordered;
        improved = true;
        if (best.placedItems.length === items.length) break;
      }
      if (now() - t0 > budgetMs) break;
    }

    // Try ALL unplaced pairs as a 2-promote move (not just first two)
    if (!improved && best.unplacedItems.length >= 2) {
      const remaining = best.unplacedItems;
      outer: for (let i = 0; i < remaining.length; i++) {
        for (let j = i + 1; j < remaining.length; j++) {
          const u1 = remaining[i], u2 = remaining[j];
          const i1 = items.find((it) => it.id === u1);
          const i2 = items.find((it) => it.id === u2);
          if (!i1 || !i2) continue;
          const reordered = [i1, i2, ...baseOrder.filter((it) => it.id !== u1 && it.id !== u2)];
          const cand = evalOrder(reordered, truckDims, options);
          debug.evaluations++;
          if (isBetter(cand, best)) {
            best = cand;
            baseOrder = reordered;
            improved = true;
            break outer;
          }
          if (now() - t0 > budgetMs) break outer;
        }
      }
    }

    if (!improved) break;
  }

  return finalize(best, debug, t0);
}

function now(): number {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}

function finalize(
  result: PackingResult,
  debug: SwapLSDebug,
  t0: number,
): PackingResult {
  result.meta = {
    algorithm: PackerAlgorithm.SwapLS,
    iterations: debug.iterations,
    evaluations: debug.evaluations,
    elapsedMs: Math.round(now() - t0),
  };
  return result;
}
