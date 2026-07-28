# -*- coding: utf-8 -*-
"""
대구 행정동 경계 준비 (담당: 박병찬 · 한 명만 실행하면 됨)

GitHub의 vuski/admdongkor 저장소에서 전국 행정동 경계(GeoJSON)를 받아
대구(행정동코드가 27로 시작)만 잘라 web/data/daegu_dong.geojson 으로 저장한다.

실행:
  python src/geocode/prepare_geojson.py
"""
import json
import os

import requests

# admdongkor 최신 버전 경로 — 저장소에서 최신 ver 폴더명을 확인해 갱신할 것
URL = ("https://raw.githubusercontent.com/vuski/admdongkor/master/"
       "ver20250401/HangJeongDong_ver20250401.geojson")

OUT = "web/data/daegu_dong.geojson"


def main():
    print("전국 행정동 경계 내려받는 중 (수십 MB, 시간이 좀 걸린다)...")
    r = requests.get(URL, timeout=300)
    r.raise_for_status()
    gj = r.json()

    # adm_cd2 = 10자리 행정기관코드. 대구는 '27'로 시작한다.
    daegu = [f for f in gj["features"]
             if str(f["properties"].get("adm_cd2", "")).startswith("27")]

    # 화면과 병합에 필요한 속성만 남겨 파일을 가볍게 만든다
    for f in daegu:
        p = f["properties"]
        f["properties"] = {
            "행정기관코드": str(p.get("adm_cd2", "")),
            "행정동": p.get("adm_nm", "").split()[-1],  # "대구광역시 중구 성내1동" → "성내1동"
            "전체이름": p.get("adm_nm", ""),
        }

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump({"type": "FeatureCollection", "features": daegu},
                  fp, ensure_ascii=False)

    print(f"저장 완료: {OUT} (대구 행정동 {len(daegu)}개)")
    if not 130 <= len(daegu) <= 150:
        print("! 행정동 수가 예상 범위(130~150)를 벗어났다. 코드 앞자리를 확인할 것.")


if __name__ == "__main__":
    main()
