# -*- coding: utf-8 -*-
"""
주소 → 좌표 → 행정동 (담당: 박병찬)

유치원·체육시설·학원 데이터는 주소만 있고 행정동이 없다.
2단계로 해결한다.

  1단계  지오코딩: 카카오 API로 주소를 위경도 좌표로 바꾼다.
  2단계  점-in-폴리곤: 그 좌표가 대구 행정동 경계(GeoJSON) 중
         어느 폴리곤 안에 있는지 shapely로 찾는다.

킥오프 문서 경고: 이 작업이 전체에서 제일 오래 걸린다.
카카오 무료 한도는 하루 10만 건이라 대구 시설 수천 건은 충분하다.

실행 (파일마다 반복):
  python src/geocode/geocode_facilities.py data/processed/전국유치원표준데이터_대구.csv
결과:
  같은 이름 + "_행정동.csv" — 원본 열 그대로 + [경도, 위도, 행정기관코드, 행정동]
"""
import json
import os
import sys
import time

import pandas as pd
import requests
from dotenv import load_dotenv
from shapely.geometry import Point, shape

load_dotenv()
KAKAO_KEY = os.getenv("KAKAO_REST_KEY")
if not KAKAO_KEY:
    raise SystemExit(".env에 KAKAO_REST_KEY가 없다. developers.kakao.com에서 발급.")

GEOJSON = "web/data/daegu_dong.geojson"


def geocode(addr: str):
    """주소 하나 → (경도, 위도). 실패하면 (None, None)."""
    r = requests.get(
        "https://dapi.kakao.com/v2/local/search/address.json",
        headers={"Authorization": f"KakaoAK {KAKAO_KEY}"},
        params={"query": addr}, timeout=10,
    )
    r.raise_for_status()
    docs = r.json().get("documents", [])
    if not docs:
        return None, None
    return float(docs[0]["x"]), float(docs[0]["y"])   # x=경도, y=위도


def load_polygons():
    """행정동 폴리곤을 (코드, 이름, shapely도형) 목록으로 읽는다."""
    with open(GEOJSON, encoding="utf-8") as fp:
        gj = json.load(fp)
    return [(f["properties"]["행정기관코드"],
             f["properties"]["행정동"],
             shape(f["geometry"])) for f in gj["features"]]


def find_dong(lon, lat, polygons):
    """좌표가 들어 있는 행정동을 찾는다. 못 찾으면 (None, None)."""
    pt = Point(lon, lat)
    for code, name, poly in polygons:
        if poly.contains(pt):
            return code, name
    return None, None


def main():
    if len(sys.argv) < 2:
        raise SystemExit("사용법: python src/geocode/geocode_facilities.py <대구_시설.csv>")
    path = sys.argv[1]
    df = pd.read_csv(path, dtype=str)

    # 주소 열 자동 탐색: 도로명 우선, 없으면 지번
    addr_col = next((c for c in df.columns if "도로명" in c and "주소" in c), None) \
        or next((c for c in df.columns if "주소" in c), None)
    if addr_col is None:
        raise SystemExit(f"주소 열을 못 찾았다. 열 목록: {list(df.columns)}")
    print(f"주소 열: {addr_col} / 총 {len(df)}건")

    polygons = load_polygons()
    lons, lats, codes, names = [], [], [], []
    fails = []

    for i, addr in enumerate(df[addr_col].fillna(""), 1):
        lon, lat = geocode(addr) if addr else (None, None)
        if lon is None:
            code, name = None, None
            fails.append(addr)
        else:
            code, name = find_dong(lon, lat, polygons)
            if code is None:
                fails.append(addr)   # 좌표는 나왔는데 대구 경계 밖 (주소 오류 가능성)
        lons.append(lon); lats.append(lat); codes.append(code); names.append(name)
        if i % 100 == 0:
            print(f"  {i}/{len(df)} (실패 {len(fails)})")
        time.sleep(0.05)   # 카카오 예의상 쉼

    df["경도"], df["위도"] = lons, lats
    df["행정기관코드"], df["행정동"] = codes, names

    out = path.replace(".csv", "_행정동.csv")
    df.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"저장: {out} / 매칭 성공 {df['행정기관코드'].notna().sum()}건")

    # 실패 목록은 반드시 별도 파일로 남긴다 — 검수(이정우)가 본다
    if fails:
        fail_path = path.replace(".csv", "_매칭실패.txt")
        with open(fail_path, "w", encoding="utf-8") as fp:
            fp.write("\n".join(fails))
        print(f"! 매칭 실패 {len(fails)}건 → {fail_path} (수작업 확인 필요)")


if __name__ == "__main__":
    main()
