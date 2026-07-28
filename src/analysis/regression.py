# -*- coding: utf-8 -*-
"""
회귀 검증 두 모델 (담당: 배근우)

sklearn이 아니라 statsmodels를 쓴다.
이유: p-value가 없으면 "유의미하게 영향을 준다"는 문장을 발표에서 쓸 수 없다.

  모델 A (정책 검증): 충원율 = 영유아인구 + 맞벌이비율 + 주변시설수
  모델 B (생활 검증): 집값   = 체육시설수 + 학원정원 + 영유아인프라 + 학군더미

절대 금지 (킥오프 문서 6장):
  - 자기 지수를 자기 지수를 만든 변수로 예측하기
  - 어린이집 이용률·재원아동비율을 맞벌이 대리지표로 쓰기 (y를 x에 다시 넣는 순환)

실행:
  python src/analysis/regression.py
"""
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.outliers_influence import variance_inflation_factor

# 마스터 테이블 열 이름에 맞춰 수정
MODEL_A = {"y": "충원율",    "X": ["영유아인구", "맞벌이비율", "체육시설수"]}
MODEL_B = {"y": "㎡당가_중위", "X": ["체육시설수", "유아학원수", "커버율", "학군더미"]}


def run_model(df: pd.DataFrame, spec: dict, name: str):
    cols = [spec["y"]] + spec["X"]
    missing = [c for c in cols if c not in df.columns]
    if missing:
        print(f"[{name}] 건너뜀 — 없는 열: {missing}")
        return

    d = df[cols].dropna().astype(float)
    print(f"\n{'='*60}\n[{name}] n={len(d)} (결측 제거 후)")

    # 표준화 — 단위가 제각각이라 계수 크기를 서로 비교하려면 필수
    dz = (d - d.mean()) / d.std()
    X = sm.add_constant(dz[spec["X"]])
    model = sm.OLS(dz[spec["y"]], X).fit()
    print(model.summary())

    # VIF — 10을 넘는 변수는 다른 변수와 겹친다는 뜻. 하나를 빼는 걸 검토.
    print("\nVIF (다중공선성, 10 이상이면 위험):")
    for i, c in enumerate(spec["X"], start=1):
        print(f"  {c}: {variance_inflation_factor(X.values, i):.2f}")


def main():
    df = pd.read_csv("data/processed/master.csv", dtype={"행정기관코드": str})
    run_model(df, MODEL_A, "모델 A: 충원율(정책 검증)")
    run_model(df, MODEL_B, "모델 B: 집값(생활 검증)")

    print("\n해석 요령:")
    print("  - P>|t| 가 0.05보다 작으면 그 변수는 '유의미'하다고 말할 수 있다")
    print("  - coef 부호: +면 같이 오르고, -면 반대로 움직인다 (표준화했으니 크기 비교 가능)")
    print("  - R-squared: 이 변수들로 y의 변동을 몇 % 설명하는가")


if __name__ == "__main__":
    main()
