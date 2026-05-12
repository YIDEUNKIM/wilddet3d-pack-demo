/**
 * Unified dispatcher for all packer algorithms.
 *
 * 모든 알고리즘이 같은 시그니처를 노출하고, 내부적으로 EP(extremePointsPack)를
 * 디코더로 사용하여 overlap/boundary/70%지지 제약을 자동으로 보장한다.
 *
 * 사용 예:
 *   packWithAlgorithm(items, TRUCK_PRESETS['2.5ton'],
 *       { algorithm: PackerAlgorithm.BRKGA });
 *   selectSmallestTruckWithAlgorithm(items,
 *       { algorithm: PackerAlgorithm.SwapLS });
 */

import { OBBItem, PackingResult, PackingOptions, TruckPreset,
         PackerAlgorithm } from './types';
import { TRUCK_PRESETS, TRUCK_ORDER } from './constants';
import { extremePointsPack, packMultiStart, selectSmallestFittingTruck } from './packer';
import { packWithSwapLS } from './packer_swap';
import { packWithBRKGA } from './packer_brkga';

/**
 * 지정된 알고리즘으로 특정 트럭에 패킹 실행.
 */
export function packWithAlgorithm(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions = {},
): PackingResult {
  const algo = options.algorithm ?? PackerAlgorithm.EPMultiStart;
  const t0 = now();
  let result: PackingResult;

  switch (algo) {
    case PackerAlgorithm.BRKGA:
      result = packWithBRKGA(items, truckDims, options);
      break;
    case PackerAlgorithm.SwapLS:
      result = packWithSwapLS(items, truckDims, options);
      break;
    case PackerAlgorithm.EPMultiStart:
    default: {
      // multiStart=false면 단일 EP, 아니면 packer.ts의 packMultiStart 재사용.
      // (중복 구현 지양 — packer.ts가 single source of truth)
      const { multiStart = true } = options;
      result = multiStart
        ? packMultiStart(items, truckDims, options)
        : extremePointsPack(items, truckDims, options);
      if (!result.meta) {
        result.meta = {
          algorithm: PackerAlgorithm.EPMultiStart,
          iterations: 1,
          evaluations: multiStart ? 5 : 1,  // 근사; packMultiStart가 내부에서 정확한 값 채울 수도 있음
          elapsedMs: 0,
        };
      }
      break;
    }
  }

  // 디스패처는 측정한 wall-clock을 덮어씌움 (내부 알고리즘의 elapsedMs를 상위 기준으로 교정).
  if (result.meta && result.meta.elapsedMs === 0) {
    result.meta.elapsedMs = Math.round(now() - t0);
  }
  return result;
}

/**
 * 알고리즘 명시된 상태로 "작은 것부터" 트럭 자동 선택.
 */
export function selectSmallestTruckWithAlgorithm(
  items: OBBItem[],
  options: PackingOptions = {},
): PackingResult {
  const algo = options.algorithm ?? PackerAlgorithm.EPMultiStart;

  // EPMultiStart는 기존 selectSmallestFittingTruck 재사용 (최적화)
  if (algo === PackerAlgorithm.EPMultiStart) {
    const { result } = selectSmallestFittingTruck(items, options);
    if (!result.meta) {
      result.meta = {
        algorithm: algo,
        iterations: 1,
        evaluations: 5,  // multi-start 5 strategies
        elapsedMs: 0,
      };
    }
    return result;
  }

  // 그 외 알고리즘: 1ton → 2.5ton → 5ton 순서로 시도, 첫 완전 배치 반환
  const t0 = now();
  let fallback: PackingResult | null = null;
  for (const truckType of TRUCK_ORDER) {
    const r = packWithAlgorithm(items, TRUCK_PRESETS[truckType], options);
    r.truckType = truckType;
    if (r.placedItems.length === items.length) {
      return r;
    }
    if (!fallback ||
        r.placedItems.length > fallback.placedItems.length ||
        (r.placedItems.length === fallback.placedItems.length &&
         r.volumeUtilization > fallback.volumeUtilization)) {
      fallback = r;
    }
  }
  // 모두 실패 → 가장 좋은 결과(보통 5ton)를 반환
  const result = fallback!;
  result.truckType = result.truckType || '5ton';
  if (result.meta) {
    result.meta.elapsedMs = Math.round(now() - t0);
  }
  return result;
}

function now(): number {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}
