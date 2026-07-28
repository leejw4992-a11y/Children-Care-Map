# -*- coding: utf-8 -*-
"""
마스터 테이블 병합 (담당: 박병찬)

네 사람이 만든 가공본을 전부 모아 "행정동 한 줄짜리" 마스터 테이블을 만든다.
분석(배근우)과 화면(이정우)은 이 파일 하나만 바라본다.

절대 규칙 세 가지:
  1) 병합 키는 10자리 행정기관코드. 동 이름 병합 금지 (대구에 같은 이름 동이 있다).
  2) 코드는 반드시 문자열로 읽는다. dtype=str 안 쓰면 앞자리 0이 날아간다.
  3) 시설이 없는 동은 결측이 아니라 0. 그 동이 우리가 찾는 공백 지역이다.

실행:
  python src/merge/build_master.py
결과:
  data/processed/master.csv
  web/data/master.csv   (화면용 복사본)
"""
import json
import shutil

import pandas as pd

GEOJSON = "web/data/daegu_dong.geojson"


def dong_skeleton() -> pd.DataFrame:
    """GeoJSON에서 대구 행정동 전체 목록을 뼈대로 만든다.
    이렇게 하면 '시설이 하나도 없어서 어느 파일에도 안 나오는 동'이 누락되지 않는다."""
    with open(GEOJSON, encoding="utf-8") as fp:
        gj = json.load(fp)
    rows = [{"행정기관코드": f["properties"]["행정기관코드"],
             "행정동": f["properties"]["행정동"]} for f in gj["features"]]
    return pd.DataFrame(rows)


def count_by_dong(path: str, value_col: str = None, new_name: str = None) -> pd.DataFrame:
    """시설 파일 하나 → 행정동별 개수(또는 합계) 한 열.
    value_col이 없으면 행 수를 센다 (시설 개수). 있으면 그 열을 합친다 (정원 등)."""
    df = pd.read_csv(path, dtype={"행정기관코드": str})
    df = df.dropna(subset=["행정기관코드"])
    if value_col:
        s = df.groupby("행정기관코드")[value_col].sum()
    else:
        s = df.groupby("행정기관코드").size()
    return s.rename(new_name).reset_index()


def main():
    master = dong_skeleton()
    print(f"뼈대: 대구 행정동 {len(master)}개")

    # ------------------------------------------------------------------
    # 각자 가공본이 준비되는 대로 아래 블록의 주석을 풀어 연결한다.
    # 파일 경로와 열 이름은 실제 가공본에 맞춰 수정.
    # ------------------------------------------------------------------
    sources = [
        # (파일 경로, 합칠 값 열(없으면 None=개수), 마스터에 붙일 열 이름)
        # ("data/processed/전국유치원표준데이터_대구_행정동.csv", None,       "유치원수"),        # 박병찬
        # ("data/processed/전국유치원표준데이터_대구_행정동.csv", "정원수",    "유치원정원"),      # 박병찬
        # ("data/processed/어린이집_대구_행정동.csv",             None,       "어린이집수"),      # 배근우
        # ("data/processed/어린이집_대구_행정동.csv",             "정원",      "어린이집정원"),    # 배근우
        # ("data/processed/어린이집_대구_행정동.csv",             "현원",      "어린이집현원"),    # 배근우 ← 현원 필드 확인이 최우선!
        # ("data/processed/체육시설_대구_행정동.csv",             None,       "체육시설수"),      # 박병찬
        # ("data/processed/유아학원_대구_행정동.csv",             None,       "유아학원수"),      # 진효창
    ]
    for path, value_col, name in sources:
        piece = count_by_dong(path, value_col, name)
        master = master.merge(piece, on="행정기관코드", how="left")
        print(f"  + {name}: {piece[name].sum():,.0f}")

    # 영유아 인구(배근우): 행안부 주민등록 인구는 이미 행정동 단위로 온다
    # pop = pd.read_csv("data/processed/영유아인구_행정동.csv", dtype={"행정기관코드": str})
    # master = master.merge(pop[["행정기관코드", "영유아인구"]], on="행정기관코드", how="left")

    # 평당가(진효창): 법정동 기준이라 법정동→행정동 대응을 거친 파일을 붙인다
    # price = pd.read_csv("data/processed/price_by_hangjeongdong.csv", dtype={"행정기관코드": str})
    # master = master.merge(price[["행정기관코드", "㎡당가_중위"]], on="행정기관코드", how="left")

    # 구 단위 변수(이정우): 맞벌이비율·안전지표는 행정기관코드 앞 5자리로 붙인다
    # master["구군코드"] = master["행정기관코드"].str[:5]
    # gu = pd.read_csv("data/processed/구군_맞벌이_안전.csv", dtype={"구군코드": str})
    # master = master.merge(gu, on="구군코드", how="left")

    # ------------------------------------------------------------------
    # 시설 개수·정원 열의 NaN은 전부 0으로. (평당가·비율 열은 진짜 결측이므로 놔둔다)
    # ------------------------------------------------------------------
    count_cols = [c for c in master.columns
                  if any(k in c for k in ("수", "정원", "현원", "인구")) and c != "행정기관코드"]
    master[count_cols] = master[count_cols].fillna(0)

    # 파생 지표
    if {"어린이집정원", "영유아인구"} <= set(master.columns):
        master["커버율"] = master["어린이집정원"] / master["영유아인구"].replace(0, pd.NA)
    if {"어린이집현원", "어린이집정원"} <= set(master.columns):
        master["충원율"] = master["어린이집현원"] / master["어린이집정원"].replace(0, pd.NA)

    master.to_csv("data/processed/master.csv", index=False, encoding="utf-8-sig")
    shutil.copy("data/processed/master.csv", "web/data/master.csv")
    print(f"저장: data/processed/master.csv ({len(master)}행 × {len(master.columns)}열)")

    # ---- 자체 검수 (이정우가 보는 것과 같은 항목) -------------------------
    assert master["행정기관코드"].is_unique, "행정기관코드 중복! 병합이 잘못됐다."
    if "커버율" in master:
        over = master[master["커버율"] > 1.5]
        if len(over):
            print(f"! 커버율 1.5 초과 동 {len(over)}개 — 데이터 확인 필요:\n{over[['행정동','커버율']]}")


if __name__ == "__main__":
    main()
