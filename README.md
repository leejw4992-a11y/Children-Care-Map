# Children-Care-Map

공공데이터 기반 대구시 행정동별 돌봄 인프라 격차와 주거비용 교차분석

**화면 제목**: 대구시 영유아 돌봄지도 — 동네마다 다른 온도와 정책 우선지역

## 팀 분담

| 이름 | 데이터 조사 | 구현 역할 | 작업 폴더 |
|---|---|---|---|
| 배근우 | 영유아 인구(수요), 어린이집(공급·현원) | 분석 리드 | `src/analysis/` |
| 진효창 | 학원(공급·유아), 부동산 실거래가(비용축) | 백엔드(수집) | `src/collect/` |
| 박병찬 | 유치원(공급), 체육시설(공급·유아) | 지오코딩·병합 | `src/geocode/` `src/merge/` |
| 이정우 | 맞벌이비율(보조수요), 안전지표 | 프론트엔드+검수 | `web/` |

## 폴더 구조

```
data/raw/         원본. 수정 금지, 깃에 올리지 않음. 파일명 앞에 수집일자.
data/processed/   가공본 CSV. 작은 파일만 깃에 올림.
src/collect/      공공데이터 API 수집 스크립트
src/geocode/      주소 → 좌표 → 행정동 변환
src/merge/        네 사람 데이터를 마스터 테이블로 병합
src/analysis/     엔트로피 지수, 사분면, 회귀
web/              지도 화면 (index.html 단일 파일)
web/data/         화면이 읽는 GeoJSON과 CSV
notebooks/        개인 탐색용. 파일명에 본인 이름을 붙일 것.
```

## 처음 세팅 (전원, 딱 한 번)

```bash
git clone https://github.com/leejw4992-a11y/Children-Care-Map.git
cd Children-Care-Map
pip install -r requirements.txt
cp .env.example .env      # 그리고 .env 안에 각자 키를 채운다
```

## 실행 순서 (파이프라인 전체)

```bash
# 0. 대구 행정동 경계 준비 (한 명만 하면 됨 — 결과가 web/data/에 커밋됨)
python src/geocode/prepare_geojson.py

# 1. 수집 — 각자 담당분
python src/collect/collect_realprice.py      # 진효창 (승인 필요, 192회 루프)
python src/collect/collect_standard_data.py  # 전원 공용 (표준데이터 내려받기)

# 2. 지오코딩 — 주소를 행정동으로 (박병찬)
python src/geocode/geocode_facilities.py

# 3. 병합 — 마스터 테이블 생성 (박병찬)
python src/merge/build_master.py

# 4. 분석 — 지수·사분면·회귀 (배근우)
python src/analysis/entropy_index.py
python src/analysis/regression.py

# 5. 지도 확인 (이정우)
cd web && python -m http.server 8000
# 브라우저에서 http://localhost:8000 접속
```

## 아직 진짜 데이터가 없을 때 (이정우용)

```bash
python src/analysis/make_dummy_data.py   # 가짜 master.csv 생성
python src/analysis/entropy_index.py     # 가짜 데이터로 지수 계산
cd web && python -m http.server 8000     # 지도가 뜬다
```

나중에 진짜 데이터가 오면 파일만 갈아끼워지고 화면 코드는 그대로다.

## 협업 규칙

- 브랜치: `feat/이름-작업` (예: `feat/jhc-realprice`). main 직접 푸시 금지.
- 커밋 메시지: `[수집] [지오] [분석] [화면] [수정]` 중 하나로 시작.
- 노트북(.ipynb)은 개인용. 공유할 코드는 반드시 `.py`로 옮긴다.
- `data/raw/` 원본은 절대 수정하지 않는다. 가공은 `data/processed/`에.
- 시설이 없는 동은 결측이 아니라 **0**이다. 그 동이 우리가 찾는 공백 지역이다.
- 병합은 반드시 10자리 **행정기관코드**로. 동 이름 병합 금지.
