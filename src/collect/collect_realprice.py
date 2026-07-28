# -*- coding: utf-8 -*-
"""
아파트 매매 실거래가 수집 (담당: 진효창)

국토교통부 실거래가 API는 한 번에 "구 하나 × 한 달"만 준다.
그래서 대구 8개 구·군(+군위) × 24개월 = 최대 216회를 루프로 돈다.

사용 전:
  1) data.go.kr에서 「국토교통부_아파트 매매 실거래가 상세 자료」 활용신청 (승인 필요)
  2) .env 에 DATA_GO_KR_KEY 채우기

실행:
  python src/collect/collect_realprice.py
결과:
  data/raw/20260728_실거래가_원본.csv        ← 받은 그대로 (수정 금지)
  data/processed/price_by_dong.csv           ← 법정동별 ㎡당가 중위값
"""
import os
import time
import xml.etree.ElementTree as ET

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()  # .env 파일에서 키를 읽어온다
KEY = os.getenv("DATA_GO_KR_KEY")
if not KEY:
    raise SystemExit(".env에 DATA_GO_KR_KEY가 없다. .env.example을 복사해서 채울 것.")

# 대구 구·군별 법정동코드 앞 5자리 (LAWD_CD)
LAWD = {
    "중구": "27110", "동구": "27140", "서구": "27170", "남구": "27200",
    "북구": "27230", "수성구": "27260", "달서구": "27290",
    "달성군": "27710", "군위군": "27720",   # 군위는 2023.7 대구 편입 (경북 47720 → 27720)
}

# 수집 기간: 2024-07 ~ 2026-06, 24개월 고정 (기획서 규칙)
MONTHS = pd.period_range("2024-07", "2026-06", freq="M").strftime("%Y%m").tolist()

URL = "http://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"


def fetch_one(lawd_cd: str, deal_ymd: str) -> list[dict]:
    """구 하나, 한 달치를 받아서 dict 목록으로 돌려준다."""
    params = {
        "serviceKey": KEY,
        "LAWD_CD": lawd_cd,
        "DEAL_YMD": deal_ymd,
        "numOfRows": "1000",   # 한 구의 한 달 거래가 1000건을 넘는 일은 거의 없다
        "pageNo": "1",
    }
    r = requests.get(URL, params=params, timeout=30)
    r.raise_for_status()
    root = ET.fromstring(r.text)

    # 에러 응답이면 이유를 보여주고 빈 목록 반환 (루프는 계속 돈다)
    code = root.findtext(".//resultCode")
    if code not in (None, "00", "000"):
        print(f"  ! {lawd_cd} {deal_ymd} 실패: {root.findtext('.//resultMsg')}")
        return []

    rows = []
    for item in root.iter("item"):
        rows.append({
            "구군코드": lawd_cd,
            "법정동": (item.findtext("umdNm") or "").strip(),
            "아파트": (item.findtext("aptNm") or "").strip(),
            "전용면적": item.findtext("excluUseAr"),          # ㎡
            "거래금액": (item.findtext("dealAmount") or "").replace(",", "").strip(),  # 만원
            "년": item.findtext("dealYear"),
            "월": item.findtext("dealMonth"),
        })
    return rows


def main():
    all_rows = []
    total = len(LAWD) * len(MONTHS)
    done = 0
    for gu, code in LAWD.items():
        for ym in MONTHS:
            done += 1
            rows = fetch_one(code, ym)
            all_rows.extend(rows)
            print(f"[{done}/{total}] {gu} {ym}: {len(rows)}건")
            time.sleep(0.5)  # 예의상 쉼. 없으면 트래픽 초과로 차단될 수 있다.

    df = pd.DataFrame(all_rows)
    os.makedirs("data/raw", exist_ok=True)
    os.makedirs("data/processed", exist_ok=True)

    # 원본은 그대로 저장 (파일명 앞에 수집일자)
    today = pd.Timestamp.now().strftime("%Y%m%d")
    df.to_csv(f"data/raw/{today}_실거래가_원본.csv", index=False, encoding="utf-8-sig")

    # ---- 가공: ㎡당가 → 법정동별 중위값 --------------------------------
    df["전용면적"] = pd.to_numeric(df["전용면적"], errors="coerce")
    df["거래금액"] = pd.to_numeric(df["거래금액"], errors="coerce")
    df = df.dropna(subset=["전용면적", "거래금액"])
    df = df[df["전용면적"] > 0]

    df["㎡당가"] = df["거래금액"] / df["전용면적"]          # 만원/㎡ — 계산은 ㎡로

    g = df.groupby(["구군코드", "법정동"])["㎡당가"]
    out = g.agg(㎡당가_중위="median", 거래건수="count").reset_index()

    # 거래 5건 미만인 동은 값이 흔들리므로 결측 처리 (기획서 규칙)
    out.loc[out["거래건수"] < 5, "㎡당가_중위"] = pd.NA

    # 평당가는 '보여줄 때만' 변환한다 (1평 = 3.3058㎡)
    out["평당가_중위"] = out["㎡당가_중위"] * 3.3058

    out.to_csv("data/processed/price_by_dong.csv", index=False, encoding="utf-8-sig")
    print(f"\n저장 완료: data/processed/price_by_dong.csv ({len(out)}개 법정동)")
    print("※ 이 파일은 '법정동' 기준이다. 행정동 변환은 src/geocode/ 담당(박병찬)과 함께.")


if __name__ == "__main__":
    main()
