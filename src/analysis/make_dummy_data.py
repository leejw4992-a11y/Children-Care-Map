# -*- coding: utf-8 -*-
"""
가짜 마스터 테이블 생성 (이정우용 — 화면을 먼저 만들기 위한 도구)

진짜 데이터가 모이기 전에 지도와 분석 파이프라인 전체를 돌려보기 위해
web/data/daegu_dong.geojson 의 실제 동 목록에 그럴듯한 난수를 붙인다.

실행:
  python src/geocode/prepare_geojson.py   # 먼저 경계 파일이 있어야 함
  python src/analysis/make_dummy_data.py
  python src/analysis/entropy_index.py    # 가짜 데이터로 지수까지 계산
그 다음:
  cd web && python -m http.server 8000    # 지도가 뜬다

진짜 master.csv가 생기면 이 파일은 더 이상 쓰지 않는다.
"""
import json
import shutil

import numpy as np
import pandas as pd

rng = np.random.default_rng(42)   # 시드 고정 — 누가 돌려도 같은 가짜 데이터

with open("web/data/daegu_dong.geojson", encoding="utf-8") as fp:
    gj = json.load(fp)

rows = []
for f in gj["features"]:
    p = f["properties"]
    pop = int(rng.integers(50, 2500))                    # 영유아 인구
    capacity = int(pop * rng.uniform(0.1, 1.2))          # 어린이집 정원
    rows.append({
        "행정기관코드": p["행정기관코드"],
        "행정동": p["행정동"],
        "영유아인구": pop,
        "영유아인구밀도": round(pop / rng.uniform(0.5, 15), 1),
        "맞벌이비율": round(rng.uniform(45, 65), 1),
        "어린이집수": int(rng.integers(0, 25)),           # 0인 동도 일부러 만든다
        "어린이집정원": capacity,
        "어린이집현원": int(capacity * rng.uniform(0.6, 1.0)),
        "유치원수": int(rng.integers(0, 10)),
        "유치원정원비": round(rng.uniform(0, 0.5), 3),
        "체육시설수": int(rng.integers(0, 15)),
        "체육시설밀도": round(rng.uniform(0, 3), 2),
        "유아학원수": int(rng.integers(0, 20)),
        "㎡당가_중위": round(rng.uniform(150, 900), 1),    # 만원/㎡
    })

df = pd.DataFrame(rows)
df["커버율"] = (df["어린이집정원"] / df["영유아인구"]).round(3)
df["충원율"] = (df["어린이집현원"] / df["어린이집정원"].replace(0, pd.NA)).round(3)
df["평당가_중위"] = (df["㎡당가_중위"] * 3.3058).round(1)   # 보여줄 때만 평 단위

df.to_csv("data/processed/master.csv", index=False, encoding="utf-8-sig")
shutil.copy("data/processed/master.csv", "web/data/master.csv")
print(f"가짜 master.csv 생성: {len(df)}개 동 (진짜 데이터가 오면 덮어쓰면 된다)")
