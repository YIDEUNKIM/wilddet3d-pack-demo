/**
 * 3D Bin Packing 타입 정의
 *
 * Python obb_packer.py의 타입을 TypeScript로 변환
 * - PlacedBox: 배치된 박스 정보
 * - PackingResult: 단일 트럭 패킹 결과
 * - MultiTruckResult: 멀티 트럭 패킹 결과
 */

/**
 * 트럭 프리셋 치수 (cm)
 */
export interface TruckPreset {
  width: number;
  depth: number;
  height: number;
}

/**
 * OBB 아이템 (입력용)
 */
export interface OBBItem {
  id: string;
  width: number; // X축 (cm)
  depth: number; // Z축 (cm)
  height: number; // Y축 (cm)
}

/**
 * 회전 방향 (수평 회전만 허용)
 * LWH: 기본 방향 (Length, Width, Height)
 * WLH: 90도 수평 회전 (Width, Length, Height)
 */
export enum Orientation {
  LWH = 0, // 기본 (L, W, H) - 원래 방향
  WLH = 2, // 90도 회전 (W, L, H) - 수평 회전
}

/**
 * 배치된 박스 정보
 *
 * 좌표계: 트럭 중심이 원점 (Python과 동일)
 * - X: 좌우 (-width/2 ~ +width/2)
 * - Y: 바닥 기준 (0 ~ height)
 * - Z: 앞뒤 (-depth/2 ~ +depth/2)
 */
export interface PlacedBox {
  itemId: string;
  x: number; // 중심 좌표
  y: number; // 바닥 좌표 (중심 아님)
  z: number; // 중심 좌표
  width: number; // X축
  depth: number; // Z축
  height: number; // Y축
  orientation: Orientation;
}

/**
 * Extreme Point (EP) - 배치 후보 위치
 */
export interface ExtremePoint {
  x: number;
  y: number;
  z: number;
}

/**
 * 단일 트럭 패킹 결과
 */
export interface PackingResult {
  success: boolean;
  truckType: string;
  placedItems: PlacedBox[];
  unplacedItems: string[];
  volumeUtilization: number;
  message: string;
  meta?: PackerMeta;
}

/**
 * 트럭 배치 정보 (멀티 트럭용)
 */
export interface TruckPlacement {
  type: string;
  placements: PlacedBox[];
  utilization: number;
}

/**
 * 멀티 트럭 패킹 결과
 */
export interface MultiTruckResult {
  success: boolean;
  trucks: TruckPlacement[];
  totalTrucks: number;
  unplacedItems: string[];
  message: string;
}

/**
 * 아이템 정렬 전략 (multi-start 휴리스틱용).
 */
export enum SortStrategy {
  VolumeDesc    = 'volume_desc',     // 부피 내림차순 (원본 기본)
  LongestDim    = 'longest_dim',     // 최장 축 내림차순
  BaseAreaDesc  = 'base_area',       // 밑면(w × d) 내림차순
  HeightDesc    = 'height_desc',     // 높이 내림차순
  RandomSeeded  = 'random_seeded',   // 시드 기반 셔플 (결정론적)
  AsIs          = 'as_is',           // 입력 순서 그대로 (swap LS / BRKGA 디코더용)
}

/**
 * 패커 알고리즘 선택.
 * 모두 동일한 기본 제약(overlap 금지, boundary, 70% 지지)을 준수하며,
 * 내부적으로 EP를 디코더로 사용해 제약 충족을 보장.
 */
export enum PackerAlgorithm {
  EPMultiStart = 'ep_multistart',   // EP + 5가지 정렬 전략 (빠름, 기본)
  SwapLS       = 'swap_ls',          // EP → unplaced 승격 local search (중간, ~50-200ms)
  BRKGA        = 'brkga',            // Biased Random-Key GA (느림, ~1-3s, 품질 최고)
}

/**
 * 패킹 알고리즘 실행 메타데이터 (UI 표시용).
 */
export interface PackerMeta {
  algorithm: PackerAlgorithm;
  iterations: number;       // 내부 반복 횟수 (LS 패스 or GA 세대)
  evaluations: number;      // EP 호출 횟수
  elapsedMs: number;
}

/**
 * 패킹 옵션
 */
export interface PackingOptions {
  supportRatio?: number; // 지지 비율 (기본 0.7 = 70%)
  allowTilt?: boolean; // 6방향 회전 허용 (기본 false)
  cornerFirst?: boolean; // 코너 우선 배치 (기본 true)
  /** 단일 정렬 전략 (기본: VolumeDesc). multiStart=true면 무시됨. */
  sortStrategy?: SortStrategy;
  /**
   * Multi-start: 여러 정렬 전략으로 돌려서 가장 많이 배치된 결과 채택 (기본 true).
   * 원본 EP 알고리즘의 greedy 한계 완화용 — 물리 제약은 그대로.
   */
  multiStart?: boolean;
  /** RandomSeeded 전략의 시드 (기본 42). 결정론적 재현성 보장. */
  randomSeed?: number;
  /** 상위 알고리즘 선택 (기본 EPMultiStart). packWith()에서 사용. */
  algorithm?: PackerAlgorithm;
  /** BRKGA 하이퍼파라미터 (algorithm=BRKGA일 때만). */
  brkga?: {
    populationSize?: number;   // default 30
    elitePct?: number;         // default 0.2
    mutantPct?: number;        // default 0.1
    rho?: number;              // default 0.7 (crossover bias)
    generations?: number;      // default 50
    timeBudgetMs?: number;     // default 3000 — 시간 제한 시 조기 종료
  };
  /** Swap LS 하이퍼파라미터 (algorithm=SwapLS일 때만). */
  swapLS?: {
    maxIterations?: number;    // default 5
    timeBudgetMs?: number;     // default 500
  };
}
