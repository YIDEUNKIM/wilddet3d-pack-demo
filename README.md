# wilddet3d-pack-demo

단일 이미지를 업로드하면 WildDet3D로 3D 객체를 검출하고, 검출된 박스를 TS 패커로
트럭에 적재한 결과를 Three.js로 시각화하는 데모.

> **모델 라이선스 주의** — 이 레포는
> [allenai/WildDet3D](https://github.com/allenai/WildDet3D) (SAM License,
> 연구·교육 목적) 와 통합됩니다. 모델 가중치와 WildDet3D 소스는 이 레포에
> 포함되지 않으며, 다운로드와 사용은 원 라이선스에 따릅니다.

## 구조

```
wilddet3d-pack-demo/
├── server.py                # FastAPI (업로드 → pipeline → JSON)
├── pipeline.py              # 이미지 → Detector → 패킹 후보 JSON
├── camera.py                # EXIF → 핀홀 intrinsics
├── depth_refinement.py      # depth 기반 사이즈 보정 (옵션, 1차엔 사용 안 함)
├── detectors/
│   ├── base.py              # Detector Protocol + DetectionResult
│   ├── stub.py              # 로컬용 가짜 검출기 (모델 없이 파이프라인 검증)
│   └── wilddet3d.py         # 실모델 어댑터 (CUDA 박스에서만 동작)
├── static/                  # Vite 빌드 산출물 (React + Three.js)
├── binPacking_src/          # TS 패커 (Isajjim-Frontend 기반)
├── scripts/
│   ├── setup_cuda.sh
│   ├── download_ckpt.sh
│   └── run_server.sh
├── tests/                   # pytest (로컬에서 실행 가능 — 모델 불필요)
└── docs/wilddet3d_migration_plan.html
```

## 로컬 (macOS / CPU 전용) — stub 디텍터로 동작 확인

```bash
cd wilddet3d-pack-demo
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

pytest -m unit                              # 단위 테스트
BOXERWEB_DETECTOR=stub bash scripts/run_server.sh
# → http://127.0.0.1:8765/
```

`stub` 디텍터는 결정론적 가짜 박스 3개를 반환합니다. 프론트엔드/패커/시각화 전체
경로가 정상 동작하는지 확인하기 위한 용도입니다.

## CUDA 박스 — 실모델로 실행

```bash
git clone --recurse-submodules https://github.com/<user>/wilddet3d-pack-demo.git
cd wilddet3d-pack-demo

bash scripts/setup_cuda.sh        # conda env + torch 2.5.1 (cu121) + vis4d + WildDet3D
bash scripts/download_ckpt.sh     # HuggingFace에서 wilddet3d_alldata_all_prompt_v1.0.pt
BOXERWEB_DETECTOR=wilddet3d bash scripts/run_server.sh
```

**시스템 요구사항** (WildDet3D 기준):
- Linux + NVIDIA GPU (CUDA 12.1)
- Python 3.11
- PyTorch 2.5.1
- vis4d 1.0.0 + CUDA ops (소스 빌드)

## 검출기 선택

`BOXERWEB_DETECTOR` 환경변수로 런타임 선택:

| 값 | 동작 | 필요 환경 |
|---|---|---|
| `stub` (기본) | 가짜 박스 반환 | CPU 가능 |
| `wilddet3d` | 실모델 | CUDA + 가중치 |

`/api/health` 가 현재 디텍터를 반환합니다.

## 좌표계 매핑

WildDet3D 의 3D 박스 출력은 **OpenCV 카메라 좌표계** (`+X right, +Y down, +Z forward`)
이고, 우리 패커/프론트는 **gravity-aligned world 좌표계** (`-Z = gravity`) 를 가정합니다.
`detectors/wilddet3d.py::_camera_to_world_obb` 가 다음 매핑(옵션 A — 카메라 수평
가정)으로 변환합니다.

```
tx =  cx       sx = w   (width,  left-right)
ty =  cz       sy = l   (depth,  forward)
tz = -cy       sz = h   (height, vertical)
```

자세한 배경과 옵션 B/C(EXIF 자세 보정, 모델 내부 phi/theta 활용)는
[`docs/wilddet3d_migration_plan.html`](docs/wilddet3d_migration_plan.html) §5 참조.

## 응답 스키마

`/api/process` 의 JSON:

```jsonc
{
  "job_id": "...",
  "image_url": "/api/image/<job_id>",
  "frame_width": 4032,
  "frame_height": 3024,
  "bb2d":     [{ "x1":..., "y1":..., "x2":..., "y2":..., "name":..., "prob":..., "img_width":..., "img_height":... }],
  "bb3d_all": [{ "tx":..., "ty":..., "tz":..., "qw":..., "qx":..., "qy":..., "qz":...,
                 "sx":..., "sy":..., "sz":..., "sem_id":..., "prob":..., "name":... }],
  "bb3d_for_packing": [...],
  "pack_items":       [{ "id":..., "width":..., "depth":..., "height":..., "prob":..., "label":... }],
  "timings":  { "intrinsics_ms":..., "detect_ms":..., "total_ms":... },
  "detector": "stub" | "wilddet3d"
}
```

## 테스트

테스트 절차는 [`docs/TESTING.md`](docs/TESTING.md) 참조 — 로컬(stub) / CUDA 박스(실모델)
양쪽의 단위 / 통합 / E2E 테스트 방법과 골든셋 회귀 측정을 정리해 두었습니다.

## 라이선스

본 레포 코드는 [MIT](LICENSE). WildDet3D 모델/가중치는 별도 [SAM License](https://github.com/allenai/WildDet3D/blob/main/LICENSE) 적용.
