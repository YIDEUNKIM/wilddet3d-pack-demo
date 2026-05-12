/**
 * Biased Random-Key Genetic Algorithm (BRKGA) for 3D Bin Packing.
 *
 * Gonçalves & Resende 2011 기반. 각 염색체는 길이 N의 실수 벡터 (N=아이템 수).
 * 디코더: 염색체 값으로 아이템을 정렬 → EP로 배치 → 적합도 반환.
 *
 * 세대별:
 *   - 엘리트(top 20%) 복제
 *   - 엘리트 × 비엘리트 crossover (엘리트 쪽 유전자 ρ=0.7 편향)
 *   - 돌연변이(10%) 무작위 삽입
 *   - 조기 종료: 완전 배치 발견 시
 *
 * 제약 보장:
 *   디코더가 EP를 쓰므로 overlap, boundary, 70% 지지가 자동 보장.
 *   BRKGA는 "어떤 순서로 배치할지"만 탐색 — 실제 배치는 EP가 담당.
 */

import { OBBItem, PackingResult, PackingOptions, TruckPreset,
         PackerAlgorithm, SortStrategy } from './types';
import { extremePointsPack, makeRng } from './packer';

type Chromosome = number[];

interface Individual {
  chromosome: Chromosome;
  placed: number;
  utilization: number;
  result: PackingResult;
}

interface BRKGADebug {
  generations: number;
  evaluations: number;
}

function decode(
  chromosome: Chromosome,
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions,
): PackingResult {
  // 염색체 값으로 아이템 정렬 (작은 값이 먼저 배치)
  const ordered = items
    .map((item, idx) => ({ item, key: chromosome[idx] }))
    .sort((a, b) => a.key - b.key)
    .map((x) => x.item);
  return extremePointsPack(ordered, truckDims, {
    ...options,
    sortStrategy: SortStrategy.AsIs,
  });
}

function evaluate(
  chromosome: Chromosome,
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions,
  debug: BRKGADebug,
): Individual {
  const result = decode(chromosome, items, truckDims, options);
  debug.evaluations++;
  return {
    chromosome,
    placed: result.placedItems.length,
    utilization: result.volumeUtilization,
    result,
  };
}

function compareIndividuals(a: Individual, b: Individual): number {
  // primary: placed count desc, secondary: utilization desc
  if (a.placed !== b.placed) return b.placed - a.placed;
  return b.utilization - a.utilization;
}

function crossover(
  elite: Chromosome,
  nonElite: Chromosome,
  rho: number,
  rng: () => number,
): Chromosome {
  const n = elite.length;
  const child = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    child[i] = rng() < rho ? elite[i] : nonElite[i];
  }
  return child;
}

function randomChromosome(n: number, rng: () => number): Chromosome {
  const arr = new Array<number>(n);
  for (let i = 0; i < n; i++) arr[i] = rng();
  return arr;
}

export function packWithBRKGA(
  items: OBBItem[],
  truckDims: TruckPreset,
  options: PackingOptions = {},
): PackingResult {
  assertUniqueIds(items);  // CRITICAL: BRKGA breaks silently on duplicate ids.

  const t0 = now();
  const debug: BRKGADebug = { generations: 0, evaluations: 0 };

  const { brkga = {}, randomSeed = 42 } = options;
  const POP = brkga.populationSize ?? 30;
  const ELITE = Math.max(1, Math.floor(POP * (brkga.elitePct ?? 0.2)));
  const MUTANTS = Math.max(1, Math.floor(POP * (brkga.mutantPct ?? 0.1)));
  const RHO = brkga.rho ?? 0.7;
  const GENS = brkga.generations ?? 50;
  const BUDGET = brkga.timeBudgetMs ?? 3000;

  const rng = makeRng(randomSeed);
  const n = items.length;

  // Seed population: include 5 deterministic structured orders + random mutants.
  // (Structured orders bias the search toward known-good heuristics; faster convergence.)
  const structuredSeeds: Chromosome[] = [
    // Chromosome that maps to VolumeDesc ordering
    orderToChromosome(items, [...items].sort((a, b) =>
      b.width * b.depth * b.height - a.width * a.depth * a.height,
    )),
    // LongestDim
    orderToChromosome(items, [...items].sort((a, b) =>
      Math.max(b.width, b.depth, b.height) - Math.max(a.width, a.depth, a.height),
    )),
    // BaseAreaDesc
    orderToChromosome(items, [...items].sort((a, b) => b.width * b.depth - a.width * a.depth)),
    // HeightDesc
    orderToChromosome(items, [...items].sort((a, b) => b.height - a.height)),
    // Original input order
    orderToChromosome(items, items),
  ];

  let population: Individual[] = [];
  for (const seed of structuredSeeds) {
    population.push(evaluate(seed, items, truckDims, options, debug));
  }
  while (population.length < POP) {
    population.push(evaluate(randomChromosome(n, rng), items, truckDims, options, debug));
  }
  population.sort(compareIndividuals);

  // Evolve
  for (let gen = 0; gen < GENS; gen++) {
    debug.generations++;
    if (now() - t0 > BUDGET) break;
    if (population[0].placed === n) break;  // perfect fit found

    const nextGen: Individual[] = [];

    // 1) Elite 그대로 복제
    for (let i = 0; i < ELITE; i++) nextGen.push(population[i]);

    // 2) Crossover (Elite × Non-Elite), RHO 편향
    while (nextGen.length < POP - MUTANTS) {
      const eliteIdx = Math.floor(rng() * ELITE);
      const nonEliteIdx = ELITE + Math.floor(rng() * (POP - ELITE));
      const child = crossover(
        population[eliteIdx].chromosome,
        population[nonEliteIdx].chromosome,
        RHO, rng,
      );
      nextGen.push(evaluate(child, items, truckDims, options, debug));
      if (now() - t0 > BUDGET) break;
    }

    // 3) Mutants
    while (nextGen.length < POP) {
      nextGen.push(evaluate(randomChromosome(n, rng), items, truckDims, options, debug));
      if (now() - t0 > BUDGET) break;
    }

    // CRITICAL fix: if BUDGET was hit mid-generation, nextGen may be empty or
    // smaller than elite count. Never replace current population with empty.
    if (nextGen.length === 0) break;
    nextGen.sort(compareIndividuals);
    population = nextGen;
  }

  const best = population[0];
  if (!best) {
    // Shouldn't happen after assertUniqueIds + initial population, but belt-and-suspenders
    throw new Error('BRKGA: internal error — empty population');
  }
  best.result.meta = {
    algorithm: PackerAlgorithm.BRKGA,
    iterations: debug.generations,
    evaluations: debug.evaluations,
    elapsedMs: Math.round(now() - t0),
  };
  return best.result;
}

/**
 * Convert a permutation of items into a chromosome that reproduces it when decoded.
 * If item at position k in `permutation` is items[j], then chromosome[j] = k / n.
 */
function orderToChromosome(items: OBBItem[], permutation: OBBItem[]): Chromosome {
  const idxMap = new Map<string, number>();
  for (let i = 0; i < items.length; i++) {
    if (idxMap.has(items[i].id)) {
      // Duplicate id: degrade gracefully. All subsequent callers already validate
      // uniqueness upstream (packWithBRKGA). Here we just overwrite so the map
      // is non-empty; the mandatory validation is in packWithBRKGA entry.
    }
    idxMap.set(items[i].id, i);
  }
  const chromo = new Array<number>(items.length).fill(0);  // default to 0 (not undefined)
  permutation.forEach((p, k) => {
    const origIdx = idxMap.get(p.id);
    if (origIdx === undefined) return;  // skip unknown ids silently
    chromo[origIdx] = k / permutation.length;
  });
  return chromo;
}

function assertUniqueIds(items: OBBItem[]): void {
  const seen = new Set<string>();
  for (const it of items) {
    if (seen.has(it.id)) {
      throw new Error(`BRKGA: duplicate item id "${it.id}" — all OBBItem.id values must be unique.`);
    }
    seen.add(it.id);
  }
}

function now(): number {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}
