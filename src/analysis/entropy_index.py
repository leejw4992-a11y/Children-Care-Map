# -*- coding: utf-8 -*-
"""
엔트로피 가중치 → 복합지수 → 중앙값 사분면 (담당: 배근우)

흐름:
  1) 지표 방향 통일 + 0~1 정규화 (min-max)
  2) 엔트로피 가중치: 동네끼리 차이가 큰 지표일수록 가중치가 커진다
  3) X축(수요)·Y축(공급) 지수를 각각 계산
  4) 중앙값으로 십자 분할 → 사분면 4유형
  5) K-means로 교차검증

주의 (킥오프 문서 6장):
  - X축 지표는 전부 "클수록 수요가 크다", Y축은 전부 "클수록 공급이 좋다"로 방향 통일
  - 기준선은 평균이 아니라 중앙값 — 시설이 몰린 소수 동이 평균을 끌어올리기 때문
  - 유아 학원 밀도는 축에 넣지 않는다 (검증 변수)

실행:
  python src/analysis/entropy_index.py
결과:
  data/processed/index_by_dong.csv + web/data/index_by_dong.csv
"""
import shutil

import numpy as np
import pandas as pd

# ---- 축 구성: 마스터 테이블 열 이름에 맞춰 수정한다 -------------------------
X_COLS = ["영유아인구밀도", "영유아인구", "맞벌이비율"]          # 수요 (클수록 수요↑)
Y_COLS = ["커버율", "유치원정원비", "체육시설밀도"]              # 공급 (클수록 공급↑)

LABELS = {
    ("high", "low"):  "최우선",    # 수요 높은데 공급 낮음 → 정책 1순위
    ("high", "high"): "대응완료",  # 수요 높고 공급도 높음
    ("low",  "low"):  "잠재위험",  # 수요 낮고 공급도 낮음 → 인구 유입 시 위험
    ("low",  "high"): "여유",      # 수요 낮은데 공급 높음
}


def minmax(df: pd.DataFrame) -> pd.DataFrame:
    """열마다 0~1로 정규화. (값 - 최소) / (최대 - 최소)"""
    return (df - df.min()) / (df.max() - df.min())


def entropy_weights(P_raw: pd.DataFrame) -> pd.Series:
    """엔트로피 가중치법.
      P = 각 값 / 열 합계          (동별 비중)
      E = -k · Σ P·lnP,  k = 1/ln(n)  (열의 엔트로피, 골고루면 1에 가깝다)
      d = 1 - E                     (차이의 정도)
      w = d / Σd                    (가중치)
    P가 0인 칸은 0·ln0 = 0으로 처리한다 (수학적 극한값)."""
    n = len(P_raw)
    P = P_raw / P_raw.sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        plogp = np.where(P > 0, P * np.log(P), 0.0)
    E = -plogp.sum(axis=0) / np.log(n)
    d = 1 - E
    return pd.Series(d / d.sum(), index=P_raw.columns)


def build_axis(df: pd.DataFrame, cols: list[str]) -> tuple[pd.Series, pd.Series]:
    """지표 묶음 하나 → (지수, 가중치)"""
    Z = minmax(df[cols].astype(float))
    Z = Z.fillna(Z.median())        # 결측은 중앙값으로 보수적으로 채움
    w = entropy_weights(Z + 1e-9)   # 전부 0인 열이 있어도 죽지 않게 아주 작은 수를 더함
    return (Z * w).sum(axis=1), w


def main():
    df = pd.read_csv("data/processed/master.csv", dtype={"행정기관코드": str})

    missing = [c for c in X_COLS + Y_COLS if c not in df.columns]
    if missing:
        raise SystemExit(f"마스터 테이블에 없는 열: {missing}\n"
                         f"→ 이 파일 위쪽 X_COLS / Y_COLS 를 실제 열 이름으로 고칠 것.")

    df["수요지수"], wx = build_axis(df, X_COLS)
    df["공급지수"], wy = build_axis(df, Y_COLS)

    print("X축(수요) 가중치:"); print((wx * 100).round(1).astype(str) + "%")
    print("Y축(공급) 가중치:"); print((wy * 100).round(1).astype(str) + "%")

    # ---- 중앙값 사분면 ----------------------------------------------------
    mx, my = df["수요지수"].median(), df["공급지수"].median()
    df["사분면"] = [
        LABELS[("high" if x >= mx else "low", "high" if y >= my else "low")]
        for x, y in zip(df["수요지수"], df["공급지수"])
    ]
    print("\n사분면 분포:"); print(df["사분면"].value_counts())
    print("→ 한 칸에 다 몰렸다면 기준선이 잘못됐다는 신호다 (검수 항목).")

    # ---- K-means 교차검증 --------------------------------------------------
    try:
        from sklearn.cluster import KMeans
        km = KMeans(n_clusters=4, n_init=10, random_state=42)
        df["군집"] = km.fit_predict(df[["수요지수", "공급지수"]])
        cross = pd.crosstab(df["사분면"], df["군집"])
        print("\n사분면 × K-means 교차표 (대각선에 몰릴수록 지수가 자의적이지 않다는 증거):")
        print(cross)
    except ImportError:
        print("scikit-learn 미설치 — 교차검증 건너뜀 (pip install scikit-learn)")

    out_cols = ["행정기관코드", "행정동", "수요지수", "공급지수", "사분면"] + \
               [c for c in ("커버율", "충원율", "영유아인구", "평당가_중위") if c in df.columns]
    out = df[out_cols].round(4)
    out.to_csv("data/processed/index_by_dong.csv", index=False, encoding="utf-8-sig")
    shutil.copy("data/processed/index_by_dong.csv", "web/data/index_by_dong.csv")
    print(f"\n저장: data/processed/index_by_dong.csv ({len(out)}행)")

    top = df[df["사분면"] == "최우선"].nlargest(10, "수요지수")
    print(f"\n최우선 동 {len(df[df['사분면']=='최우선'])}개 중 수요 상위 10:")
    print(top[["행정동", "수요지수", "공급지수"]].to_string(index=False))


if __name__ == "__main__":
    main()
