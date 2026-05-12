/**
 * OBB Packer 메인 클래스
 *
 * Extreme Points (EP) 알고리즘 기반 3D Bin Packing
 * - Python obb_packer.py의 extreme_points_pack 로직을 TypeScript로 변환
 * - 70% 지지 규칙 적용
 * - 수평 회전만 허용 (LWH, WLH)
 * - Corner-first 배치 지원
 */

import {
  OBBItem,
  PlacedBox,
  PackingResult,
  ExtremePoint,
  TruckPreset,
  Orientation,
  PackingOptions,
  MultiTruckResult,
  TruckPlacement,
} from './types';
import {
  TRUCK_PRESETS, TRUCK_ORDER, DEFAULT_SUPPORT_RATIO, TOLERANCE,
} from './constants';
import { SortStrategy } from './types';
import { checkSupport, checkOverlap, checkBoundary } from './support';

/**
 * 회전 적용된 치수 반환
 */
function getRotatedDims(
  width: number,
  depth: number,
  height: number,
  orientation: Orientation
): [number, number, number] {
  if (orientation === Orientation.WLH) {
    // 90도 수평 회전: width와 depth 교환
    return [depth, width, height];
  }
  // 기본 방향
  return [width, depth, height];
}

/**
 * 부피 계산
 */
function calculateVolume(item: OBBItem): number {
  return item.width * item.depth * item.height;
}

/**
 * Mulberry32 PRNG — 작고 빠른 결정론적 난수 생성기 (seed → reproducible shuffle).
 */
function makeRng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * 정렬 전략별 아이템 정렬 (in-place로 새 배열 반환).
 * multi-start 휴리스틱의 핵심 — greedy EP가 한 순서에서 실패해도 다른 순서에서 성공 가능.
 */
export function sortItems(
  items: OBBItem[],
  strategy: SortStrategy,
  seed: number,
): OBBItem[] {
  const arr = [...items];
  switch (strategy) {
    case SortStrategy.VolumeDesc:
      return arr.sort((a, b) => calculateVolume(b) - calculateVolume(a));
    case SortStrategy.LongestDim:
      return arr.sort(
        (a, b) =>
          Math.max(b.width, b.depth, b.height) - Math.max(a.width, a.depth, a.height),
      );
    case SortStrategy.BaseAreaDesc:
      return arr.sort((a, b) => b.width * b.depth - a.width * a.depth);
    case SortStrategy.HeightDesc:
      return arr.sort((a, b) => b.height - a.height);
    case SortStrategy.RandomSeeded: {
      const rng = makeRng(seed);
      for (let i = arr.length - 1; i > 0; i--) {
        const j = Math.floor(rng() * (i + 1));
        [arr[i], arr[j]] = [arr[j], arr[i]];
      }
      return arr;
    }
    case SortStrategy.AsIs:
      return arr;  // 입력 순서 보존 — swap LS / BRKGA 디코더 호출부에서 사용
  }
  return arr;
}

export { makeRng };

/**
 * EP 정렬 비교 함수 (Z → X → Y 우선순위)
 * 뒤쪽(Z 작은 값)부터, 왼쪽부터 오른쪽으로, 마지막으로 위로 쌓기
 */
function compareExtremePoints(a: ExtremePoint, b: ExtremePoint): number {
  if (a.z !== b.z) return a.z - b.z;
  if (a.x !== b.x) return a.x - b.x;
  return a.y - b.y;
}

/**
 * EP가 다른 박스 내부에 있는지 확인 (경계는 유효)
 */
function isEPValid(ep: ExtremePoint, placed: PlacedBox[]): boolean {
  for (const box of placed) {
    const boxXMin = box.x - box.width / 2 + TOLERANCE;
    const boxXMax = box.x + box.width / 2 - TOLERANCE;
    const boxYMin = box.y + TOLERANCE;
    const boxYMax = box.y + box.height - TOLERANCE;
    const boxZMin = box.z - box.depth / 2 + TOLERANCE;
    const boxZMax = box.z + box.depth / 2 - TOLERANCE;

    // EP가 박스 내부에 완전히 들어가 있는 경우만 무효
    if (
      ep.x > boxXMin &&
      ep.x < boxXMax &&
      ep.y > boxYMin &&
      ep.y < boxYMax &&
      ep.z > boxZMin &&
      ep.z < boxZMax
    ) {
      return false;
    }
  }
  return true;
}

/**
 * 배치 후 새 EP 생성
 * - EP1: +X 방향 (오른쪽)
 * - EP2: +Z 방향 (앞쪽)
 * - EP3: +Y 방향 (위쪽)
 */
function generateNewExtremePoints(
  box: PlacedBox,
  truckW: number,
  truckD: number,
  truckH: number
): ExtremePoint[] {
  const newEPs: ExtremePoint[] = [];

  // EP1: 오른쪽 (+X)
  const epX = box.x + box.width / 2;
  if (epX < truckW / 2) {
    newEPs.push({
      x: epX,
      y: box.y,
      z: box.z - box.depth / 2,
    });
  }

  // EP2: 앞쪽 (+Z)
  const epZ = box.z + box.depth / 2;
  if (epZ < truckD / 2) {
    newEPs.push({
      x: box.x - box.width / 2,
      y: box.y,
      z: epZ,
    });
  }

  // EP3: 위쪽 (+Y)
  const epY = box.y + box.height;
  if (epY < truckH) {
    newEPs.push({
      x: box.x - box.width / 2,
      y: epY,
      z: box.z - box.depth / 2,
    });
  }

  return newEPs;
}

/**
 * 뒤쪽-왼쪽 코너 배치 시도
 */
function tryCornerPlacement(
  item: OBBItem,
  placed: PlacedBox[],
  truckW: number,
  truckD: number,
  truckH: number
): {
  orientation: Orientation;
  dims: [number, number, number];
  position: [number, number, number];
} | null {
  const orientations = [Orientation.LWH, Orientation.WLH];

  for (const orientation of orientations) {
    const [w, d, h] = getRotatedDims(item.width, item.depth, item.height, orientation);

    const cx = -truckW / 2 + w / 2;
    const cy = 0;
    const cz = -truckD / 2 + d / 2;

    if (!checkBoundary(cx, cy, cz, w, d, h, truckW, truckD, truckH)) continue;
    if (checkOverlap(cx, cy, cz, w, d, h, placed)) continue;

    if (d >= w) {
      return { orientation, dims: [w, d, h], position: [cx, cy, cz] };
    }
  }

  for (const orientation of orientations) {
    const [w, d, h] = getRotatedDims(item.width, item.depth, item.height, orientation);
    const cx = -truckW / 2 + w / 2;
    const cy = 0;
    const cz = -truckD / 2 + d / 2;

    if (checkBoundary(cx, cy, cz, w, d, h, truckW, truckD, truckH) &&
        !checkOverlap(cx, cy, cz, w, d, h, placed)) {
      return { orientation, dims: [w, d, h], position: [cx, cy, cz] };
    }
  }

  return null;
}

/**
 * 최적 배치 위치 찾기
 */
function findBestPlacement(
  item: OBBItem,
  extremePoints: ExtremePoint[],
  placed: PlacedBox[],
  truckW: number,
  truckD: number,
  truckH: number,
  supportRatio: number
): {
  ep: ExtremePoint;
  orientation: Orientation;
  dims: [number, number, number];
} | null {
  let bestPlacement: {
    ep: ExtremePoint;
    orientation: Orientation;
    dims: [number, number, number];
  } | null = null;
  let bestScore: [number, number, number, number] = [Infinity, Infinity, Infinity, 1];

  const orientations = [Orientation.LWH, Orientation.WLH];

  for (const ep of extremePoints) {
    for (const orientation of orientations) {
      const [w, d, h] = getRotatedDims(item.width, item.depth, item.height, orientation);

      // EP에서 중심 좌표 계산
      const cx = ep.x + w / 2;
      const cy = ep.y;
      const cz = ep.z + d / 2;

      // 1. 경계 검사
      if (!checkBoundary(cx, cy, cz, w, d, h, truckW, truckD, truckH)) {
        continue;
      }

      // 2. 충돌 검사
      if (checkOverlap(cx, cy, cz, w, d, h, placed)) {
        continue;
      }

      // 3. 지지 검사 (70% 규칙)
      if (!checkSupport(cx, cy, cz, w, d, placed, supportRatio)) {
        continue;
      }

      // 점수 계산 (Z → X → Y 우선순위, 자연스러운 방향 마지막)
      const natural = d >= w ? 0 : 1;
      const score: [number, number, number, number] = [cz, cx, cy, natural];

      // 점수 비교 (낮을수록 좋음)
      if (
        score[0] < bestScore[0] ||
        (score[0] === bestScore[0] && score[1] < bestScore[1]) ||
        (score[0] === bestScore[0] && score[1] === bestScore[1] && score[2] < bestScore[2]) ||
        (score[0] === bestScore[0] &&
          score[1] === bestScore[1] &&
          score[2] === bestScore[2] &&
          score[3] < bestScore[3])
      ) {
        bestScore = score;
        bestPlacement = { ep, orientation, dims: [w, d, h] };
      }
    }
  }

  return bestPlacement;
}

/**
 * Extreme Points 알고리즘으로 3D Bin Packing 수행
 */
export function extremePointsPack(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions = {}
): PackingResult {
  const {
    supportRatio = DEFAULT_SUPPORT_RATIO,
    cornerFirst = true,
    sortStrategy = SortStrategy.VolumeDesc,
    randomSeed = 42,
  } = options;

  const truckW = truckDims.width;
  const truckD = truckDims.depth;
  const truckH = truckDims.height;
  const truckVolume = truckW * truckD * truckH;

  // 정렬 전략 적용 (기본: 부피 내림차순)
  const sortedItems = sortItems([...items], sortStrategy, randomSeed);

  // 초기 EP: 뒤쪽-왼쪽-바닥 코너
  let extremePoints: ExtremePoint[] = [{ x: -truckW / 2, y: 0, z: -truckD / 2 }];

  const placed: PlacedBox[] = [];
  const unplaced: string[] = [];
  let placedVolume = 0;
  let cornerPhaseDone = !cornerFirst;

  for (const item of sortedItems) {
    let box: PlacedBox | null = null;

    // Phase 1: Corner-first 배치
    if (!cornerPhaseDone) {
      const cornerResult = tryCornerPlacement(
        item, placed, truckW, truckD, truckH,
      );

      if (cornerResult) {
        const { orientation, dims, position } = cornerResult;
        const [w, d, h] = dims;
        const [cx, cy, cz] = position;

        box = {
          itemId: item.id,
          x: cx,
          y: cy,
          z: cz,
          width: w,
          depth: d,
          height: h,
          orientation,
        };

        placed.push(box);
        placedVolume += w * d * h;

        // 새 EP 생성
        const newEPs = generateNewExtremePoints(box, truckW, truckD, truckH);
        extremePoints.push(...newEPs);
        extremePoints = extremePoints.filter((ep) => isEPValid(ep, placed));
        extremePoints.sort(compareExtremePoints);

        // 코너 단계 완료
        cornerPhaseDone = true;
        continue;
      }
    }

    // Phase 2: EP 기반 일반 배치
    const placement = findBestPlacement(
      item,
      extremePoints,
      placed,
      truckW,
      truckD,
      truckH,
      supportRatio
    );

    if (!placement) {
      unplaced.push(item.id);
      continue;
    }

    const { ep, orientation, dims } = placement;
    const [w, d, h] = dims;
    const cx = ep.x + w / 2;
    const cy = ep.y;
    const cz = ep.z + d / 2;

    box = {
      itemId: item.id,
      x: cx,
      y: cy,
      z: cz,
      width: w,
      depth: d,
      height: h,
      orientation,
    };

    placed.push(box);
    placedVolume += w * d * h;

    // 새 EP 생성
    const newEPs = generateNewExtremePoints(box, truckW, truckD, truckH);
    extremePoints.push(...newEPs);

    // 무효 EP 제거
    extremePoints = extremePoints.filter((ep) => isEPValid(ep, placed));

    // EP 정렬 (Z → X → Y)
    extremePoints.sort(compareExtremePoints);
  }

  const volumeUtilization = truckVolume > 0 ? (placedVolume / truckVolume) * 100 : 0;

  return {
    success: unplaced.length === 0,
    truckType: '',
    placedItems: placed,
    unplacedItems: unplaced,
    volumeUtilization: Math.round(volumeUtilization * 10) / 10,
    message: `${placed.length}개 배치, ${unplaced.length}개 미배치`,
  };
}

/**
 * Multi-start: 여러 정렬 전략으로 돌려서 가장 많이 배치된 결과 선택.
 * 동률이면 적재율 높은 쪽. 원본 EP 알고리즘의 greedy 한계를 보완 —
 * 물리 제약(70% support, boundary)은 엄격히 유지.
 */
export function packMultiStart(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions,
): PackingResult {
  const strategies: SortStrategy[] = [
    SortStrategy.VolumeDesc,
    SortStrategy.LongestDim,
    SortStrategy.BaseAreaDesc,
    SortStrategy.HeightDesc,
    SortStrategy.RandomSeeded,
  ];
  let best: PackingResult | null = null;
  for (const strat of strategies) {
    const r = extremePointsPack(items, truckDims, { ...options, sortStrategy: strat });
    if (
      !best ||
      r.placedItems.length > best.placedItems.length ||
      (r.placedItems.length === best.placedItems.length &&
        r.volumeUtilization > best.volumeUtilization)
    ) {
      best = r;
    }
    // 완전 성공이면 조기 종료 (더 나은 결과 불가능)
    if (best.placedItems.length === items.length) break;
  }
  return best!;
}

/**
 * 모든 아이템을 배치할 수 있는 가장 작은 트럭 선택.
 * multiStart=true (기본)이면 각 트럭마다 5가지 정렬 전략 시도 후 best 선택.
 */
export function selectSmallestFittingTruck(
  items: OBBItem[],
  options: PackingOptions = {}
): { truckType: string; result: PackingResult } {
  const { multiStart = true } = options;

  for (const truckType of TRUCK_ORDER) {
    const truckDims = TRUCK_PRESETS[truckType];
    const result = multiStart
      ? packMultiStart(items, truckDims, options)
      : extremePointsPack(items, truckDims, options);
    result.truckType = truckType;

    if (result.success) {
      return { truckType, result };
    }
  }

  // 모든 트럭에서 실패 → 5ton 최대 트럭 결과 반환
  const result = multiStart
    ? packMultiStart(items, TRUCK_PRESETS['5ton'], options)
    : extremePointsPack(items, TRUCK_PRESETS['5ton'], options);
  result.truckType = '5ton';

  return { truckType: '5ton', result };
}

/**
 * 단일 트럭 또는 자동 선택 패킹.
 * 기본값 multiStart=true — 트럭 종류 고정 시에도 5가지 정렬 전략 중 best 선택.
 */
export function optimizeOBB(
  items: OBBItem[],
  truckType?: string,
  options: PackingOptions = {}
): PackingResult {
  const { multiStart = true } = options;

  if (truckType && TRUCK_PRESETS[truckType]) {
    const truckDims = TRUCK_PRESETS[truckType];
    const result = multiStart
      ? packMultiStart(items, truckDims, options)
      : extremePointsPack(items, truckDims, options);
    result.truckType = truckType;
    return result;
  }

  const { result } = selectSmallestFittingTruck(items, options);
  return result;
}

/**
 * 멀티 트럭 패킹 (자동 최적 트럭 선택)
 *
 * 알고리즘:
 * 1. 모든 아이템이 단일 트럭에 들어가면 최적 트럭 반환
 * 2. 안 들어가면 5톤 트럭을 채우고, 남은 아이템으로 재귀적 호출
 * 3. 최종적으로 최소 트럭 수 + 최대 적재율 조합 반환
 */
export function packMultiTruck(
  items: OBBItem[],
  options: PackingOptions = {}
): MultiTruckResult {
  if (items.length === 0) {
    return {
      success: true,
      trucks: [],
      totalTrucks: 0,
      unplacedItems: [],
      message: '배치할 아이템 없음',
    };
  }

  // 1. 먼저 단일 트럭으로 시도 (작은 것부터)
  for (const truckType of TRUCK_ORDER) {
    const truckDims = TRUCK_PRESETS[truckType];
    const result = extremePointsPack(items, truckDims, options);

    if (result.success) {
      const truckVolume = truckDims.width * truckDims.depth * truckDims.height;
      const placedVolume = result.placedItems.reduce(
        (sum, b) => sum + b.width * b.depth * b.height,
        0
      );
      const utilization = Math.round((placedVolume / truckVolume) * 1000) / 10;

      return {
        success: true,
        trucks: [
          {
            type: truckType,
            placements: result.placedItems,
            utilization,
          },
        ],
        totalTrucks: 1,
        unplacedItems: [],
        message: `${truckType} 트럭 1대로 모두 배치 (적재율 ${utilization}%)`,
      };
    }
  }

  // 2. 단일 트럭으로 불가 → 멀티 트럭 모드
  // 핵심: 먼저 5ton으로 채우고, 남은 아이템에 대해서만 작은 트럭 체크
  // 예: 5t+1t → 5t+2.5t → 5t+5t → 5t+5t+1t → ...
  const trucks: TruckPlacement[] = [];
  let remainingItems = [...items];

  while (remainingItems.length > 0) {
    // 5ton으로 최대한 채우기 (먼저 실행)
    const fiveTonDims = TRUCK_PRESETS['5ton'];
    const fiveTonResult = extremePointsPack(remainingItems, fiveTonDims, options);

    if (fiveTonResult.placedItems.length === 0) {
      // 5ton에도 아무것도 못 넣음 - 실패
      return {
        success: false,
        trucks,
        totalTrucks: trucks.length,
        unplacedItems: remainingItems.map((i) => i.id),
        message: `배치 불가: ${remainingItems.length}개 아이템이 트럭 크기 초과`,
      };
    }

    const truckVolume = fiveTonDims.width * fiveTonDims.depth * fiveTonDims.height;
    const placedVolume = fiveTonResult.placedItems.reduce(
      (sum, b) => sum + b.width * b.depth * b.height,
      0
    );
    const utilization = Math.round((placedVolume / truckVolume) * 1000) / 10;

    trucks.push({
      type: '5ton',
      placements: fiveTonResult.placedItems,
      utilization,
    });

    // 배치된 아이템 제거
    const placedIds = new Set(fiveTonResult.placedItems.map((p) => p.itemId));
    remainingItems = remainingItems.filter((item) => !placedIds.has(item.id));

    // 남은 아이템이 작은 트럭에 전부 들어가는지 확인 (마지막 트럭 최적화)
    if (remainingItems.length > 0) {
      for (const truckType of TRUCK_ORDER) {
        const truckDims = TRUCK_PRESETS[truckType];
        const result = extremePointsPack(remainingItems, truckDims, options);

        if (result.success) {
          // 모든 남은 아이템이 이 트럭에 들어감
          const smallTruckVolume = truckDims.width * truckDims.depth * truckDims.height;
          const smallPlacedVolume = result.placedItems.reduce(
            (sum, b) => sum + b.width * b.depth * b.height,
            0
          );
          const smallUtilization = Math.round((smallPlacedVolume / smallTruckVolume) * 1000) / 10;

          trucks.push({
            type: truckType,
            placements: result.placedItems,
            utilization: smallUtilization,
          });
          remainingItems = [];
          break;
        }
      }
    }
  }

  const totalTrucks = trucks.length;
  const truckSummary = trucks.map((t) => `${t.type}(${t.utilization}%)`).join(' + ');

  return {
    success: true,
    trucks,
    totalTrucks,
    unplacedItems: [],
    message: `${totalTrucks}대 필요: ${truckSummary}`,
  };
}
