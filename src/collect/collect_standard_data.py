# -*- coding: utf-8 -*-
"""
전국 표준데이터 내려받기 (전원 공용)

승인이 필요 없는 표준데이터들은 API 파라미터가 전부 같은 방식이라
스크립트 하나로 모두 받는다. 각자 자기 담당 데이터의 주석을 참고할 것.

  유치원(박병찬)   : 전국유치원표준데이터        15096279
  어린이집(배근우) : 전국어린이집표준데이터      15013108
  학원(진효창)     : 전국학원및교습소표준데이터  15096277
  체육시설(박병찬) : 전국체육시설표준데이터      15096288

실행:
  python src/collect/collect_standard_data.py
결과:
  data/raw/YYYYMMDD_<이름>.csv  (대구만 걸러낸 것은 data/processed/에)
"""
import os

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()
KEY = os.getenv("DATA_GO_KR_KEY")
if not KEY:
    raise SystemExit(".env에 DATA_GO_KR_KEY가 없다.")

# 표준데이터 공통 엔드포인트: api.odcloud.kr (파일데이터 API)
# ※ 각 데이터셋 상세 페이지의 '오픈API' 탭에서 UDDI 주소를 복사해 넣는다.
#   아래 uddi는 예시 형태이므로, 활용신청 후 본인 페이지의 실제 주소로 바꿀 것.
DATASETS = {
    # 이름: (odcloud API 경로, 담당자)
    "전국유치원표준데이터":       ("uddi:여기에-유치원-UDDI",   "박병찬"),
    "전국어린이집표준데이터":     ("uddi:여기에-어린이집-UDDI", "배근우"),
    "전국학원및교습소표준데이터": ("uddi:여기에-학원-UDDI",     "진효창"),
    "전국체육시설표준데이터":     ("uddi:여기에-체육시설-UDDI", "박병찬"),
}


def fetch_all_pages(uddi: str) -> pd.DataFrame:
    """odcloud 파일데이터 API는 페이지 단위(최대 1000행)로 준다. 끝까지 돈다."""
    url = f"https://api.odcloud.kr/api/15077586/v1/{uddi}"  # 경로의 숫자도 데이터셋마다 다름!
    rows, page = [], 1
    while True:
        r = requests.get(url, params={
            "serviceKey": KEY, "page": page, "perPage": 1000, "returnType": "JSON",
        }, timeout=30)
        r.raise_for_status()
        data = r.json().get("data", [])
        if not data:
            break
        rows.extend(data)
        print(f"  {page}페이지 {len(data)}행")
        page += 1
    return pd.DataFrame(rows)


def main():
    os.makedirs("data/raw", exist_ok=True)
    os.makedirs("data/processed", exist_ok=True)
    today = pd.Timestamp.now().strftime("%Y%m%d")

    for name, (uddi, owner) in DATASETS.items():
        if uddi.startswith("uddi:여기에"):
            print(f"건너뜀: {name} — {owner}가 UDDI 주소를 채워야 함")
            continue
        print(f"{name} 받는 중 (담당: {owner})")
        df = fetch_all_pages(uddi)

        # 원본은 전국 그대로 저장
        df.to_csv(f"data/raw/{today}_{name}.csv", index=False, encoding="utf-8-sig")

        # 대구만 걸러서 가공본 저장 — 주소 열 이름이 데이터마다 다르므로 있는 것을 찾는다
        addr_col = next((c for c in df.columns if "주소" in c), None)
        if addr_col:
            daegu = df[df[addr_col].astype(str).str.contains("대구", na=False)]
            daegu.to_csv(f"data/processed/{name}_대구.csv", index=False, encoding="utf-8-sig")
            print(f"  전국 {len(df)}행 → 대구 {len(daegu)}행 저장")


if __name__ == "__main__":
    main()
