# 테스트 가이드

이 레포는 두 가지 환경을 가정합니다:

- **로컬 (macOS / 모든 OS, CPU 전용)** — 모델 없이 파이프라인 · 서버 · 프론트엔드 정합성만 검증
- **CUDA 박스 (Linux + NVIDIA GPU)** — WildDet3D 실모델 추론까지 검증

각 환경에서 무엇을 어떻게 돌리는지 정리합니다.

---

## 1. 로컬 (CUDA 없음)

### 1.1 환경 준비

```bash
git clone git@github.com:YIDEUNKIM/wilddet3d-pack-demo.git
cd wilddet3d-pack-demo

python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

`[gpu]` extra 는 일부러 빼고 설치합니다. torch / vis4d / WildDet3D 는 로컬에 없어도 됩니다.

### 1.2 단위 테스트 — `pytest`

```bash
pytest -m unit -v
```

검증 대상:

| 파일 | 무엇을 검증 |
|---|---|
| `tests/test_camera.py` | EXIF → 핀홀 intrinsics 추출, 35mm equiv → pixel focal 변환, 기본/대체/오버라이드 분기 |
| `tests/test_pipeline_contract.py` | `process_image()` 응답 스키마(프론트엔드 의존 키 전부), stub 검출기 동작, 구조물 클래스 필터, 3D NMS |

**기대 결과**: 모든 테스트 통과 (총 11개 케이스).

선택적으로 커버리지:

```bash
pytest -m unit --cov=. --cov-report=term-missing
```

### 1.3 정적 검증 — lint / type check

```bash
ruff check .
mypy .
```

- `ruff` — PEP 8 + import 정렬 + 일반적인 버그 패턴
- `mypy` — `ignore_missing_imports = true` 로 설정되어 있어 torch / wilddet3d 가 없어도 동작

### 1.4 서버 부팅 — stub 검출기

```bash
BOXERWEB_DETECTOR=stub bash scripts/run_server.sh
```

다른 터미널에서:

```bash
curl -s http://127.0.0.1:8765/api/health
# {"ok": true, "jobs": 0, "detector": "stub"}
```

이미지 업로드 테스트 (아무 JPG):

```bash
curl -s -F "image=@/path/to/any.jpg" \
  http://127.0.0.1:8765/api/process | python3 -m json.tool | head -40
```

검증 포인트:
- HTTP 200 응답
- 응답 JSON에 `bb2d`, `bb3d_all`, `pack_items`, `detector: "stub"` 포함
- `pack_items` 길이 == 3 (stub의 가짜 박스 개수)
- `frame_width`, `frame_height` 가 업로드한 이미지의 실제 크기와 일치

### 1.5 프론트엔드 E2E — 수동 확인

```bash
BOXERWEB_DETECTOR=stub bash scripts/run_server.sh
# 브라우저에서 http://127.0.0.1:8765/ 열기
```

체크리스트:
- [ ] 페이지가 로드되고 React 번들이 동작 (DevTools 콘솔에 에러 없음)
- [ ] 이미지 업로드 → "🚀 실행" 클릭
- [ ] 좌측 패널: 원본 + 2D 박스 3개
- [ ] 중앙 패널: 3D 박스 3개 (Three.js)
- [ ] 우측 패널: 트럭 + 적재된 박스 (TS 패커 결과)
- [ ] 같은 이미지로 다시 업로드해도 결과가 결정론적 (stub은 입력 의존이 없으므로 동일)
- [ ] 히스토리 항목이 좌측 사이드바에 추가됨

> **주의**: stub 검출기는 이미지 내용과 무관한 고정 박스를 반환합니다. **실제 검출 품질 확인은 CUDA 박스에서만 가능**합니다.

---

## 2. CUDA 박스 (실모델)

### 2.1 환경 준비

```bash
git clone --recurse-submodules git@github.com:YIDEUNKIM/wilddet3d-pack-demo.git
cd wilddet3d-pack-demo

bash scripts/setup_cuda.sh        # conda env 'wd3d' + torch 2.5.1 (cu121) + vis4d + WildDet3D
bash scripts/download_ckpt.sh     # HuggingFace에서 가중치 다운로드
```

### 2.2 환경 sanity check

```bash
source "$(conda info --base)/etc/profile.d/conda.sh" && conda activate wd3d

python -c "import torch; print('CUDA:', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
python -c "import wilddet3d; print('wilddet3d OK')"
ls -lh ckpts/wilddet3d/wilddet3d_alldata_all_prompt_v1.0.pt
```

기대:
- `CUDA: True NVIDIA <GPU 이름>`
- `wilddet3d OK`
- 체크포인트 파일 사이즈가 수 GB

### 2.3 모델 콜드 스타트 smoke test

처음 검출기를 만들 때 모델이 로드됩니다. 시간 측정 겸 검증:

```bash
python - <<'PY'
import numpy as np
import time
from detectors.wilddet3d import WildDet3DDetector

det = WildDet3DDetector()
img = np.random.randint(0, 256, (1024, 768, 3), dtype=np.uint8)
K = np.array([[1500, 0, 384], [0, 1500, 512], [0, 0, 1]], dtype=np.float64)

t0 = time.perf_counter()
out = det.detect(img, K, ["chair", "table"])
print(f"first detect: {(time.perf_counter()-t0)*1000:.0f}ms")
print(f"  bb2d: {len(out.bb2d)}, bb3d: {len(out.bb3d)}, depth: {out.depth_map.shape if out.depth_map is not None else None}")

t0 = time.perf_counter()
out = det.detect(img, K, ["chair", "table"])
print(f"second detect (warm): {(time.perf_counter()-t0)*1000:.0f}ms")
PY
```

검증 포인트:
- 모델 로드 + 첫 추론이 무사히 완료 (OOM / NaN / import 에러 없음)
- 두 번째 호출이 첫 호출보다 훨씬 빠름 (모델 재사용 확인)
- `depth_map` 이 `(H, W)` 형태로 반환됨

### 2.4 End-to-end 파이프라인 — 실 이미지

준비된 골든 이미지로 풀 파이프라인 검증:

```bash
BOXERWEB_DETECTOR=wilddet3d python pipeline.py \
  --image tests/fixtures/golden/livingroom_01.jpg \
  --out_json /tmp/wd3d_result.json

python - <<'PY'
import json
r = json.load(open("/tmp/wd3d_result.json"))
print("frame:", r["frame_width"], "x", r["frame_height"])
print("bb2d:", len(r["bb2d"]))
print("bb3d_all:", len(r["bb3d_all"]))
print("pack_items:", len(r["pack_items"]))
print("timings:", r["timings"])
print("detector:", r["detector"])
PY
```

기대:
- `detector: wilddet3d`
- `bb2d`, `bb3d_all` 가 0 이상
- `pack_items` 의 width / depth / height 가 합리적인 범위 (예: 가구라면 0.3~2.0m)

### 2.5 서버 모드

```bash
BOXERWEB_DETECTOR=wilddet3d bash scripts/run_server.sh
```

다른 머신/브라우저에서:

```bash
ssh -L 8765:127.0.0.1:8765 <cuda-box-user>@<cuda-box-host>
# 브라우저: http://127.0.0.1:8765/
```

로컬에서 확인했던 E2E 체크리스트(§1.5)를 동일하게 수행하되, 이번엔 **실제 검출 품질**도 함께 확인:
- [ ] 사진에 보이는 가구가 대체로 검출되는가 (false negative 적은가)
- [ ] 박스 크기가 실제 가구 크기와 합리적 (소파 ~ 2m, 의자 ~ 0.5m)
- [ ] 박스 위치가 화면상 위치와 일치 (좌표계 매핑 정상 작동)
- [ ] 패킹 결과가 합리적 (적재율 30~80% 정도)

---

## 3. 골든셋 회귀 측정 (선택)

좌표계 옵션(A vs C) 비교나 모델 업데이트 회귀 확인을 위해 작은 골든셋을 유지:

```
tests/fixtures/golden/
├── livingroom_01.jpg
├── livingroom_02.jpg
└── bedroom_01.jpg
```

각 이미지에 대해 기대값 JSON 보관:

```bash
# 새 기준 만들기 (현재 출력을 기대값으로 저장)
BOXERWEB_DETECTOR=wilddet3d python pipeline.py \
  --image tests/fixtures/golden/livingroom_01.jpg \
  --out_json tests/fixtures/golden/livingroom_01.expected.json

# 회귀 측정 (모델 / 좌표계 변경 후)
BOXERWEB_DETECTOR=wilddet3d python pipeline.py \
  --image tests/fixtures/golden/livingroom_01.jpg \
  --out_json /tmp/new.json
diff <(jq '.bb3d_all | length' tests/fixtures/golden/livingroom_01.expected.json) \
     <(jq '.bb3d_all | length' /tmp/new.json)
```

회귀 지표(이상치 임계):

| 지표 | 허용 변동 |
|---|---|
| 검출 개수 (`len(bb2d)`) | ±20% |
| 패킹 가능 개수 (`len(pack_items)`) | ±25% |
| 박스 부피 중앙값 | ±15% |
| 최소 z 좌표 (바닥 추정) | ±0.1 m |

---

## 4. 트러블슈팅

| 증상 | 원인 / 조치 |
|---|---|
| `pip install -e ".[gpu]"` 가 torch 빌드 실패 | CUDA 12.1 + Python 3.11 환경인지 재확인. nvcc 가 PATH 에 있어야 vis4d ops 빌드 가능 |
| `FileNotFoundError: checkpoint not found` | `bash scripts/download_ckpt.sh` 가 끝났는지, `WILDDET3D_CKPT` 환경변수 경로가 맞는지 |
| 로컬에서 `pytest` 가 import 에러 | `pip install -e ".[dev]"` 안 했거나 가상환경 활성화 안 됨 |
| 박스가 90° 뉘여서 보임 | 좌표계 옵션 A 한계 — 카메라가 세로/가로 모드로 기울어진 사진. 옵션 C(모델 phi/theta 활용) 도입 검토 (`docs/wilddet3d_migration_plan.html` §5) |
| 박스 크기가 모두 비현실적으로 큼 | EXIF 의 35mm equiv 가 누락되어 `fallback_focal_pix=3029.0` 이 사용됐을 가능성. 실제 카메라 focal 과 다를 수 있음 |
| 서버 502 / 모델 로드 실패 | `BOXERWEB_DETECTOR=wilddet3d` 가 export 됐는지. `/api/health` 응답의 `detector` 필드 확인 |

---

## 5. CI 권장 (미구현)

향후 추가 검토:

- `.github/workflows/lint.yml` — GitHub Actions 의 무료 CPU runner 에서 `ruff` + `mypy` + `pytest -m unit`
- `.github/workflows/smoke-cuda.yml` — self-hosted GPU runner 가 있다면 §2.3 smoke test + §3 골든셋 회귀

자세한 설계는 `docs/wilddet3d_migration_plan.html` §5b 참조.
