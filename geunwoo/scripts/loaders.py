"""
1단계: 원본 적재 + 스키마 검증 전용 모듈.

원칙
  - 가공하지 않는다. 컬럼명 표준화와 dtype 고정, 검증 리포트 출력까지만.
  - 지역코드 매핑, 파생변수, 집계는 2단계 이후 모듈에서 한다.
  - 모든 코드성 컬럼은 문자열(str)로 유지한다. int로 읽으면 앞자리 0이 날아간다.

사용
  python loaders.py --mig data/raw/mdis_2025.txt \
                    --pop data/raw/pop_202606.csv \
                    --cc  data/raw/childcare.csv \
                    --kg  data/raw/kindergarten.csv
"""

from __future__ import annotations

import argparse
import codecs
import sys
from pathlib import Path

import pandas as pd

# ---------------------------------------------------------------------------
# MDIS 국내인구이동통계 레코드 명세 (파일설계서 2025 기준)
# ---------------------------------------------------------------------------
# 항목 41개, 고정길이 총 85바이트.
# 전입/전출 지역코드는 시도(2) + 시군구(3) + 읍면동(5) = 10자리로 이어붙으면
# 코드집 [전입·전출행정구역코드] 시트의 10자리 코드와 그대로 일치한다.

MIG_FIELDS: list[tuple[str, int]] = [
    ("in_sido",   2),
    ("in_sgg",    3),
    ("in_emd",    5),
    ("in_year",   4),
    ("in_month",  2),
    ("in_day",    2),
    ("out_sido",  2),
    ("out_sgg",   3),
    ("out_emd",   5),
    ("reason",    1),
]
# 전입자 1~10: 세대주관계(1) + 만연령(3) + 성별(1)
for _i in range(1, 11):
    MIG_FIELDS += [(f"p{_i}_rel", 1), (f"p{_i}_age", 3), (f"p{_i}_sex", 1)]
MIG_FIELDS += [("seq", 6)]

MIG_RECORD_LEN = sum(w for _, w in MIG_FIELDS)  # == 85

REASON_LABEL = {
    "1": "직업", "2": "가족", "3": "주택", "4": "교육",
    "5": "주거환경", "6": "자연환경", "9": "기타",
}
REL_LABEL = {
    "1": "세대주", "2": "배우자", "3": "자녀", "4": "부모", "5": "손자녀",
    "6": "조부모", "7": "형제자매", "8": "기타친척", "9": "동거인",
}
# 성별코드는 주민번호 뒷자리 첫 숫자. 홀수=남, 짝수=여.
SEX_LABEL = {"0": "여", "2": "여", "4": "여", "1": "남", "3": "남", "9": "남"}

DAEGU_SIDO = "27"

CODE_COLS_MIG = (
    ["in_sido", "in_sgg", "in_emd", "in_year", "in_month", "in_day",
     "out_sido", "out_sgg", "out_emd", "reason", "seq"]
    + [f"p{i}_{k}" for i in range(1, 11) for k in ("rel", "age", "sex")]
)


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------

def _sniff_encoding(path: Path) -> str:
    """
    인코딩 판별. 증분 디코더를 써서 청크 끝에서 잘린 멀티바이트 문자를
    실패로 오판하지 않는다 (UTF-8 한글은 3바이트라 자주 잘린다).
    """
    head = path.open("rb").read(400_000)

    # 0) 확장자가 csv인데 실제로 엑셀/압축 파일인 경우
    if head[:2] == b"PK":
        raise ValueError(
            f"{path.name}: 실제 내용이 xlsx(zip)입니다. 확장자만 csv입니다.\n"
            f"  -> 파일명을 .xlsx로 바꾸거나, 엑셀에서 'CSV UTF-8'로 다시 저장하세요."
        )
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError(f"{path.name}: 구형 엑셀(.xls) 파일입니다. 확장자를 .xls로 바꾸세요.")

    # 1) BOM 우선
    for bom, enc in (
        (b"\xef\xbb\xbf", "utf-8-sig"),
        (b"\xff\xfe", "utf-16-le"),
        (b"\xfe\xff", "utf-16-be"),
    ):
        if head.startswith(bom):
            return enc

    # 2) 순차 시도. 끝이 잘린 문자는 final=False로 흘려보낸다.
    for enc in ("utf-8", "cp949", "euc-kr", "utf-16", "latin1"):
        try:
            dec = codecs.getincrementaldecoder(enc)()
            text = dec.decode(head, final=False)
        except (UnicodeDecodeError, LookupError):
            continue
        # latin1은 무엇이든 통과하므로 마지막 수단으로만 채택
        if enc == "latin1":
            print(f"  [경고] {path.name}: 인코딩 판별 실패. latin1로 강제 읽습니다. "
                  f"한글이 깨지면 --enc 로 직접 지정하세요.")
            return enc
        # 한글이 하나도 없고 구분자도 없으면 잘못 맞춘 것으로 본다
        if not any("\uac00" <= ch <= "\ud7a3" for ch in text[:5000]) \
                and "," not in text[:5000] and "\t" not in text[:5000]:
            continue
        return enc

    raise ValueError(
        f"{path.name}: 인코딩을 판별하지 못했습니다.\n"
        f"  -> 엑셀에서 열어 'CSV UTF-8(쉼표로 분리)'로 다시 저장해 보세요."
    )


def _norm_cols(df: pd.DataFrame) -> pd.DataFrame:
    """컬럼명 정리: 좌우 공백, 잔류 BOM(\ufeff), 내부 중복 공백 제거."""
    df.columns = [
        " ".join(str(c).replace("\ufeff", "").split()) for c in df.columns
    ]
    return df


def _report(name: str, df: pd.DataFrame, key_cols: list[str] | None = None) -> None:
    """검증 리포트. 1단계의 산출물은 사실상 이 출력이다."""
    print(f"\n{'=' * 62}\n[{name}] rows={len(df):,}  cols={len(df.columns)}\n{'=' * 62}")
    info = pd.DataFrame({
        "dtype": df.dtypes.astype(str),
        "null": df.isna().sum(),
        "null%": (df.isna().mean() * 100).round(2),
        "nunique": df.nunique(dropna=True),
    })
    print(info.to_string())
    if key_cols:
        dup = df.duplicated(subset=key_cols).sum()
        print(f"\n키 {key_cols} 중복: {dup:,}건" + ("  <-- 확인 필요" if dup else ""))
    print("\n샘플 3행:")
    print(df.head(3).to_string())


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _save(df: pd.DataFrame, outdir: Path, stem: str) -> None:
    """parquet 우선, 엔진이 없으면 csv로 저장. (pip install pyarrow 권장)"""
    try:
        df.to_parquet(outdir / f"{stem}.parquet", index=False)
        print(f"  saved -> {outdir / (stem + '.parquet')}")
    except ImportError:
        df.to_csv(outdir / f"{stem}.csv", index=False, encoding="utf-8-sig")
        print(f"  saved -> {outdir / (stem + '.csv')}  (parquet 엔진 없음)")


# ---------------------------------------------------------------------------
# (1) MDIS 국내인구이동통계
# ---------------------------------------------------------------------------

def load_migration(path: str | Path, encoding: str | None = None,
                   sido_filter: str | None = DAEGU_SIDO,
                   chunksize: int = 500_000) -> pd.DataFrame:
    """
    확장자로 형식을 판별해 적재한다.

    sido_filter: 시도코드. 지정하면 (전입 시도 == X) OR (전출 시도 == X) 행만 남긴다.
        MDIS는 전국 자료라 한 해가 500만 행을 넘는다. 3년치를 그대로 concat하면
        메모리가 버티지 못하므로, 읽는 즉시 청크 단위로 걸러 낸다.
        전국 분석이 필요하면 None.
    chunksize: CSV 청크 크기.

    확장자별 처리:
      .txt/.dat  -> 고정길이. 명세대로 슬라이싱.
      .csv       -> 구분자. 헤더 없으면 명세 순서대로 컬럼명 부여.
      .sav/.dta  -> SPSS/STATA (pyreadstat 또는 pandas)
    """
    path = Path(path)
    ext = path.suffix.lower()

    if ext in (".txt", ".dat", ".asc"):
        df = _load_migration_fwf(path, encoding, sido_filter)
    elif ext in (".csv", ".tsv"):
        df = _load_migration_csv(path, encoding, "\t" if ext == ".tsv" else ",",
                                 sido_filter, chunksize)
    elif ext == ".sav":
        import pyreadstat
        df, _ = pyreadstat.read_sav(str(path))
        df.columns = [c.lower() for c in df.columns]
    elif ext == ".dta":
        df = pd.read_stata(str(path))
        df.columns = [c.lower() for c in df.columns]
    else:
        raise ValueError(f"지원하지 않는 확장자: {ext}")

    # 코드성 컬럼 전부 문자열 고정
    for c in df.columns:
        if c in CODE_COLS_MIG:
            df[c] = df[c].astype(str).str.strip()

    # 파일 출처 태깅. seq는 파일 내부 식별자라 전역 고유키가 아니다.
    df["src_file"] = path.name
    df["src_year"] = _guess_src_year(path.name)
    # seq(6자리)는 값 공간이 100만뿐이라 500만 행 파일에서 고유하지 않다.
    # 식별자가 필요하면 이 row_id를 쓴다.
    df["row_id"] = df["src_year"] + "_" + pd.Series(range(len(df)), dtype=str).astype(str).str.zfill(8)

    _validate_migration(df)
    return df


def _guess_src_year(filename: str) -> str:
    """파일명에서 4자리 연도를 추출. 못 찾으면 빈 문자열."""
    import re
    m = re.search(r"(20\d{2})", filename)
    return m.group(1) if m else ""


def load_migration_many(paths: list[str | Path], encoding: str | None = None,
                        sido_filter: str | None = DAEGU_SIDO) -> pd.DataFrame:
    """
    연도별 파일 여러 개를 적재해 하나로 합친다.
    스키마가 연도마다 다르면 여기서 드러난다 (컬럼 집합 비교).
    """
    frames, schemas = [], {}
    for p in paths:
        print(f"\n######## {Path(p).name} ########")
        d = load_migration(p, encoding, sido_filter=sido_filter)
        schemas[Path(p).name] = tuple(d.columns)
        frames.append(d)

    uniq = set(schemas.values())
    if len(uniq) > 1:
        print("\n  [경고] 파일 간 컬럼 구성이 다릅니다:")
        for k, v in schemas.items():
            print(f"    {k}: {len(v)}개")
        raise AssertionError("연도별 명세 불일치 — 각 연도 설계서를 확인하세요.")

    df = pd.concat(frames, ignore_index=True)

    print(f"\n--- 통합 검증 ---")
    print(f"  총 {len(df):,}건")
    print(f"  src_year × in_year 교차:")
    print(pd.crosstab(df["src_year"], df["in_year"]).to_string())
    print(f"  row_id 중복: {int(df['row_id'].duplicated().sum()):,}건")
    mask = (df["in_sido"] == DAEGU_SIDO) | (df["out_sido"] == DAEGU_SIDO)
    print(f"  대구 관련 총계: {int(mask.sum()):,}건  (보유 94만건과 대조)")
    # 대구 내부 / 유입 / 유출 3분해
    ins, outs = df["in_sido"] == DAEGU_SIDO, df["out_sido"] == DAEGU_SIDO
    print(f"    시내이동 {int((ins & outs).sum()):,} / "
          f"순유입 {int((ins & ~outs).sum()):,} / 순유출 {int((~ins & outs).sum()):,}")
    return df


def _load_migration_fwf(path: Path, encoding: str | None,
                        sido_filter: str | None = None) -> pd.DataFrame:
    """고정길이 파싱. 바이트 단위로 자른다 (전 필드가 ASCII 숫자라 안전)."""
    enc = encoding or "ascii"

    # 검증 먼저: 첫 줄 길이가 명세와 맞는지 확인하고, 틀리면 즉시 중단.
    with path.open("rb") as f:
        first = f.readline().rstrip(b"\r\n")
    _require(
        len(first) == MIG_RECORD_LEN,
        f"레코드 길이 불일치: 파일 {len(first)}바이트 vs 명세 {MIG_RECORD_LEN}바이트.\n"
        f"  -> 설계서 항목 길이나 연도별 명세를 다시 확인하세요.\n"
        f"  첫 줄: {first!r}",
    )

    # 슬라이스 경계 계산
    bounds, pos = [], 0
    for name, width in MIG_FIELDS:
        bounds.append((name, pos, pos + width))
        pos += width

    rows, bad = [], 0
    with path.open("rb") as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.rstrip(b"\r\n")
            if not line:
                continue
            if len(line) != MIG_RECORD_LEN:
                bad += 1
                if bad <= 5:
                    print(f"  [경고] {lineno}행 길이 {len(line)} != {MIG_RECORD_LEN}", file=sys.stderr)
                continue
            if sido_filter and (line[0:2].decode(enc) != sido_filter
                                and line[20:22].decode(enc) != sido_filter):
                continue  # 전입 시도(0:2), 전출 시도(20:22) 둘 다 아니면 버림
            rows.append([line[s:e].decode(enc).strip() for _, s, e in bounds])

    if bad:
        print(f"  [경고] 길이 불일치로 건너뛴 행: {bad:,}건", file=sys.stderr)

    return pd.DataFrame(rows, columns=[n for n, _, _ in bounds], dtype="string")


def _load_migration_csv(path: Path, encoding: str | None, sep: str,
                        sido_filter: str | None, chunksize: int) -> pd.DataFrame:
    enc = encoding or _sniff_encoding(path)
    names = [n for n, _ in MIG_FIELDS]

    # 헤더 유무 판별: 첫 셀이 숫자면 헤더 없음
    probe = pd.read_csv(path, sep=sep, encoding=enc, nrows=1, header=None, dtype=str)
    has_header = not str(probe.iloc[0, 0]).strip().isdigit()
    if not has_header:
        _require(
            probe.shape[1] == len(names),
            f"컬럼 수 불일치: 파일 {probe.shape[1]}개 vs 명세 {len(names)}개",
        )

    kw = dict(sep=sep, encoding=enc, dtype=str, chunksize=chunksize)
    reader = (pd.read_csv(path, **kw) if has_header
              else pd.read_csv(path, header=None, names=names, **kw))

    kept, total = [], 0
    for chunk in reader:
        if has_header:
            chunk.columns = [c.replace("\ufeff", "").strip().lower()
                             for c in chunk.columns]
        total += len(chunk)
        if sido_filter:
            m = ((chunk["in_sido"].str.strip() == sido_filter)
                 | (chunk["out_sido"].str.strip() == sido_filter))
            chunk = chunk.loc[m]
        if len(chunk):
            kept.append(chunk)
        print(f"    읽음 {total:,}행 / 유지 {sum(len(c) for c in kept):,}행", end="\r")

    print(f"    읽음 {total:,}행 / 유지 {sum(len(c) for c in kept):,}행")
    if not kept:
        raise ValueError(f"{path.name}: 조건에 맞는 행이 없습니다 (sido={sido_filter})")
    return pd.concat(kept, ignore_index=True)


def _validate_migration(df: pd.DataFrame) -> None:
    """1단계 검증. 통과 못하면 2단계로 넘어가면 안 된다."""
    print("\n--- MDIS 검증 ---")

    # 지역코드 조립 가능성
    for side in ("in", "out"):
        code = df[f"{side}_sido"] + df[f"{side}_sgg"] + df[f"{side}_emd"]
        bad_len = (code.str.len() != 10).sum()
        print(f"  {side} 10자리 코드 조립 실패: {bad_len:,}건")

    # 사유 코드 분포 — 명세에 없는 값이 있으면 명세가 틀린 것
    vc = df["reason"].value_counts(dropna=False)
    print("\n  전입사유 분포:")
    for k, v in vc.items():
        label = REASON_LABEL.get(k, "*** 명세에 없는 코드 ***")
        print(f"    {k} {label:<10} {v:>10,}  ({v / len(df) * 100:5.2f}%)")

    # 세대주관계 분포. 전입자1이 세대주가 아닌 레코드가 상당수 존재한다
    # (자녀만 전입 = 조부모 집으로 보내는 경우 등). 오류가 아니다.
    r1 = df["p1_rel"].value_counts(dropna=False).head(5)
    print(f"\n  전입자1 세대주관계: "
          f"{ {k: f'{REL_LABEL.get(k, k)} {v:,}' for k, v in r1.items()} }")
    rel_cols = [f"p{i}_rel" for i in range(1, 11)]
    has_head = (df[rel_cols] == "1").any(axis=1)
    print(f"  세대주 포함 레코드 {int(has_head.sum()):,} / "
          f"미포함 {int((~has_head).sum()):,}  "
          f"(미포함은 '가구 이동'이 아니라 개별 전입)")

    # 만연령 수치 변환 가능성 + 이상값
    ages = pd.to_numeric(df["p1_age"], errors="coerce")
    nonnum = df["p1_age"].notna().sum() - ages.notna().sum()
    print(f"  p1_age 숫자변환 실패: {nonnum:,}건 / "
          f"범위 {ages.min()}~{ages.max()} / 130 초과 {int((ages > 130).sum()):,}건")

    # 대구 관련 건수 (전입 OR 전출) — 확보하신 94만 건과 대조용
    mask = (df["in_sido"] == DAEGU_SIDO) | (df["out_sido"] == DAEGU_SIDO)
    print(f"\n  대구 관련(전입 OR 전출 시도=27): {int(mask.sum()):,}건")
    print(f"    전입만: {int((df['in_sido'] == DAEGU_SIDO).sum()):,} / "
          f"전출만: {int((df['out_sido'] == DAEGU_SIDO).sum()):,}")

    # seq는 고유키가 아니다(6자리 = 값 100만개). 참고용으로만 출력.
    print(f"  seq 고유값 {df['seq'].nunique():,}개 / 행 {len(df):,}개 "
          f"-> 고유키 아님. row_id 사용")


# ---------------------------------------------------------------------------
# (2) 행안부 연령별 인구현황 (행정동)
# ---------------------------------------------------------------------------

# 파일마다 헤더 표기가 다르다. 실제 컬럼명을 확인해서 여기만 고치면 된다.
POP_RENAME = {
    "행정기관코드": "adm_cd",
    "행정구역코드": "adm_cd",
    "행정기관": "adm_nm",
    "행정구역": "adm_nm",
    "행정구역명": "adm_nm",
}

def load_population(path: str | Path, age_max: int = 6,
                    encoding: str | None = None) -> pd.DataFrame:
    """
    행정동 × 1세 단위 인구를 pop_0 ... pop_6 으로 표준화한다.
    1세 단위를 살려서 반환한다 (분모 가정을 나중에 되돌릴 수 있게).
    """
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str)
    else:
        enc = encoding or _sniff_encoding(path)
        df = pd.read_csv(path, encoding=enc, dtype=str, thousands=",", sep=None, engine="python")
    df = _norm_cols(df)
    _pop_lower = {k.lower(): v for k, v in POP_RENAME.items()}
    df = df.rename(columns={c: _pop_lower[c.lower()]
                            for c in df.columns if c.lower() in _pop_lower})

    # "0세", "1세", "만0세", "0 세" 등 표기 변형을 흡수
    age_cols: dict[int, str] = {}
    for col in df.columns:
        digits = "".join(ch for ch in col if ch.isdigit())
        if digits and "세" in col and "이상" not in col and "계" not in col:
            age = int(digits)
            if 0 <= age <= age_max:
                age_cols[age] = col

    missing = [a for a in range(age_max + 1) if a not in age_cols]
    _require(
        not missing,
        f"연령 컬럼 누락: {missing}세.\n  실제 컬럼: {list(df.columns)[:25]}",
    )

    out = pd.DataFrame({"adm_cd": df.get("adm_cd"), "adm_nm": df.get("adm_nm")})
    for age in range(age_max + 1):
        out[f"pop_{age}"] = (
            df[age_cols[age]].astype(str)
            .str.replace(",", "", regex=False).str.strip()
            .pipe(pd.to_numeric, errors="coerce").fillna(0).astype(int)
        )
    out["pop_0_6"] = out[[f"pop_{a}" for a in range(age_max + 1)]].sum(axis=1)

    # 행정동만 남기기: 상위 행정구역 합계 행이 섞여 있으면 이중계산된다.
    # 행안부 파일은 보통 "대구광역시 수성구 범어1동" 형태의 3단 명칭.
    if "adm_nm" in out and out["adm_nm"].notna().any():
        depth = out["adm_nm"].str.split().str.len()
        print(f"\n  명칭 토큰 수 분포(1=시도, 2=시군구, 3=행정동): {dict(depth.value_counts())}")

    print(f"\n  0~6세 합계: {out['pop_0_6'].sum():,}명 "
          f"(0~2세 {out[[f'pop_{a}' for a in range(3)]].sum().sum():,} / "
          f"3~6세 {out[[f'pop_{a}' for a in range(3, 7)]].sum().sum():,})")
    _report("POPULATION", out, key_cols=["adm_cd"])
    return out


# ---------------------------------------------------------------------------
# (3) 어린이집 / 유치원
# ---------------------------------------------------------------------------

CC_RENAME = {  # 어린이집정보공개포털 (API 필드명 + 한글 헤더 둘 다 흡수)
    "stcode": "fac_id",              # 어린이집 표준코드 = 고유키
    "어린이집코드": "fac_id", "표준코드": "fac_id",
    "crname": "fac_nm", "어린이집명": "fac_nm", "시설명": "fac_nm",
    "crtypenm": "fac_type", "어린이집유형구분": "fac_type", "설립유형": "fac_type",
    "crspecnm": "fac_spec", "어린이집특성": "fac_spec",
    "craddr": "addr", "상세주소": "addr", "주소": "addr", "도로명주소": "addr",
    "crcapat": "capacity", "정원": "capacity", "정원수": "capacity",
    "crchcnt": "enrolled", "현원": "enrolled", "현원수": "enrolled",
    "frstcnfmdt": "auth_date",       # 최초인가일자 -> 개원 시계열
    "최초인가일자": "auth_date",
    "class_sum_num": "class_cnt", "인가반수": "class_cnt",
    "nrtrroom_cnt": "room_cnt", "보육실수": "room_cnt",
    "plgrdco_cnt": "playground_cnt", "놀이터수": "playground_cnt",
    "tchertcnt": "teacher_cnt", "보육교직원수": "teacher_cnt",
    "etnrtrynnm": "op_status",       # 운영상태: 운영 / 미 운영
    "운영현황": "op_status", "운영상태": "op_status",
    "tel_no": "tel", "전화번호": "tel",
    "stsmrycn": "note",
    "lat": "lat", "위도": "lat", "la": "lat",
    "lng": "lng", "경도": "lng", "lo": "lng",
    "_signgu_code": "sgg_cd", "시군구코드": "sgg_cd",
    "_signgu_name": "sgg_nm", "시군구명": "sgg_nm",
}

# 유치원 파일도 동일한 포털 스키마로 내려오는 경우가 있어 CC를 상속한다.
KG_RENAME = {
    **CC_RENAME,
    # 유치원알리미 고유 표기 (있을 경우 대비)
    "정보공시_학교코드": "fac_id", "학교코드": "fac_id",
    "유치원명": "fac_nm", "학교명": "fac_nm",
    "설립유형": "fac_type", "설립구분": "fac_type",
    "원아수": "enrolled", "총원아수": "enrolled",
    "총정원": "capacity",
    "학급수": "class_cnt", "총학급수": "class_cnt",
    "교원수": "teacher_cnt",
    "개원일": "auth_date", "설립일": "auth_date",
    "소재지": "addr",
}

# 표준 코어 컬럼. 이 외의 원본 컬럼은 버리지 않고 그대로 보존한다.
FAC_CORE = ["fac_id", "fac_nm", "fac_type", "fac_spec", "op_status",
            "capacity", "enrolled", "addr", "beopjeong_dong", "lat", "lng",
            "auth_date", "class_cnt", "room_cnt", "playground_cnt",
            "teacher_cnt", "sgg_cd", "sgg_nm"]
FAC_REQUIRED = ["fac_nm", "capacity", "enrolled", "addr"]


def load_facility(path: str | Path, kind: str,
                  encoding: str | None = None,
                  exclude_closed: bool = True) -> pd.DataFrame:
    """
    kind: 'childcare' | 'kindergarten'
    exclude_closed=True 이면 op_status가 '미 운영'인 시설을 제외한다.
    미운영 시설은 과거 정원 값을 그대로 들고 있어 공급을 과대계상시킨다.
    """
    path = Path(path)
    rename = CC_RENAME if kind == "childcare" else KG_RENAME
    if path.suffix.lower() in (".xlsx", ".xls"):
        df = pd.read_excel(path, dtype=str)
    else:
        enc = encoding or _sniff_encoding(path)
        df = pd.read_csv(path, encoding=enc, dtype=str, sep=None, engine="python")
    df = _norm_cols(df)

    # 대소문자 무시 매핑 (CRCAPAT / crcapat / stcode / STCODE 모두 흡수)
    lower_map = {k.lower(): v for k, v in rename.items()}
    mapped = {c: lower_map[c.lower()] for c in df.columns if c.lower() in lower_map}
    df = df.rename(columns=mapped)
    # 이미 표준명인 컬럼(capacity 등)이 중복되지 않도록 최종 컬럼명 기준으로 분류
    unmapped = [c for c in df.columns if c not in FAC_CORE]

    missing = [c for c in FAC_REQUIRED if c not in df.columns]
    _require(
        not missing,
        f"{kind}: 필수 컬럼 매핑 실패 {missing}.\n"
        f"  실제 컬럼: {list(df.columns)}\n"
        f"  -> {'CC_RENAME' if kind == 'childcare' else 'KG_RENAME'}에 추가하세요.",
    )

    # 코어를 앞으로, 매핑 안 된 원본 컬럼은 뒤에 보존
    order = [c for c in FAC_CORE if c in df.columns] + unmapped
    order = list(dict.fromkeys(order))  # 중복 제거
    out = df[order].copy()

    for c in ("capacity", "enrolled", "class_cnt", "room_cnt",
              "playground_cnt", "teacher_cnt"):
        if c in out:
            out[c] = pd.to_numeric(
                out[c].astype(str).str.replace(",", "", regex=False), errors="coerce"
            )
    for c in ("lat", "lng"):
        if c in out:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    if "auth_date" in out:
        out["auth_date"] = pd.to_datetime(
            out["auth_date"].astype(str).str.replace(r"[^0-9]", "", regex=True),
            format="%Y%m%d", errors="coerce",
        )
    # 어린이집 주소는 도로명 뒤 괄호에 법정동이 들어 있다.
    #   "대구광역시 중구 국채보상로140길 24-7(동인동 2가)" -> "동인동"
    if "addr" in out:
        out["beopjeong_dong"] = (
            out["addr"].astype(str)
            .str.extract(r"\(([^)]*)\)", expand=False)          # 괄호 안
            .astype("string")                                    # 전부 NaN이면 float가 되므로 고정
            .str.split(",").str[0]                               # 첫 항목만
            .str.strip()
            .str.replace(r"\s*\d+\s*가$", "", regex=True)        # "동인동 2가" -> "동인동"
            .str.extract(r"([가-힣]+동|[가-힣]+리|[가-힣]+가)", expand=False)
        )

    out["kind"] = kind

    # ---- 운영상태 필터 ----
    if "op_status" in out.columns:
        closed = out["op_status"].astype(str).str.replace(" ", "") == "미운영"
        n_closed = int(closed.sum())
        cap_closed = out.loc[closed, "capacity"].sum()
        print(f"\n--- {kind} 운영상태 ---")
        print(f"  운영 {int((~closed).sum()):,}곳 / 미운영 {n_closed:,}곳")
        print(f"  미운영 시설이 들고 있던 정원: {cap_closed:,.0f}  "
              f"(전체의 {cap_closed / max(out['capacity'].sum(), 1) * 100:.1f}%)")
        if exclude_closed and n_closed:
            out = out.loc[~closed].reset_index(drop=True)
            print(f"  -> 제외했습니다. 남은 {len(out):,}곳, 정원 {out['capacity'].sum():,.0f}")
        elif n_closed:
            print("  -> exclude_closed=False 이므로 유지합니다 (공급 과대계상 주의)")

    # ---- 검증 ----
    print(f"\n--- {kind} 검증 ---")
    print(f"  매핑됨 {len(mapped)}개 / 미매핑(보존) {len(unmapped)}개: {unmapped}")
    print(f"  정원 결측 {int(out['capacity'].isna().sum()):,} / "
          f"현원 결측 {int(out['enrolled'].isna().sum()):,}")
    over = int((out["enrolled"] > out["capacity"]).sum())
    print(f"  현원 > 정원: {over:,}건 (정상 발생 가능, 규모만 파악)")
    print(f"  정원 0 또는 음수: {int((out['capacity'].fillna(0) <= 0).sum()):,}건")
    print(f"  정원 합계 {out['capacity'].sum():,.0f} / 현원 합계 {out['enrolled'].sum():,.0f}")
    if "lat" in out:
        bad_geo = int((~out["lat"].between(35.5, 36.3)).sum())
        print(f"  대구 위도범위(35.5~36.3) 밖 또는 결측: {bad_geo:,}건")
    if "fac_type" in out:
        print(f"  설립유형: {dict(out['fac_type'].value_counts(dropna=False).head(8))}")
    if "auth_date" in out:
        ok = out["auth_date"].notna()
        print(f"  최초인가일자 파싱 성공 {int(ok.sum()):,} / 실패 {int((~ok).sum()):,}")
        if ok.any():
            print(f"    범위 {out['auth_date'].min().date()} ~ {out['auth_date'].max().date()}")
            recent = out[out["auth_date"] >= "2023-01-01"]
            print(f"    2023년 이후 신규 인가: {len(recent):,}곳")
            future = int((out["auth_date"] > pd.Timestamp.today()).sum())
            if future:
                print(f"    [경고] 미래 날짜 {future:,}건 — 인가예정 또는 입력오류. "
                      f"시계열 분석 전 확인 필요")
    if "beopjeong_dong" in out:
        ok = out["beopjeong_dong"].notna()
        print(f"  주소 괄호에서 법정동 추출: 성공 {int(ok.sum()):,} / "
              f"실패 {int((~ok).sum()):,}  -> 실패분은 좌표로 판정")
    if "sgg_nm" in out:
        gunwi = int(out["sgg_nm"].astype(str).str.contains("군위").sum())
        print(f"  군위군: {gunwi:,}곳 (본분석 제외 방침이면 2단계에서 필터)")

    key = ["fac_id"] if "fac_id" in out.columns else ["fac_nm", "addr"]
    _report(f"FACILITY-{kind}", out, key_cols=key)
    return out


def check_facility_overlap(cc: pd.DataFrame, kg: pd.DataFrame) -> None:
    """
    어린이집·유치원 파일이 실은 같은 데이터인지 검사한다.
    같은 데이터를 이중계산하면 커버율이 두 배로 뜨는데, 발표 직전까지
    발견되지 않는 종류의 오류라서 여기서 반드시 잡는다.
    """
    print(f"\n{'=' * 62}\n[교차 검증] 어린이집 vs 유치원\n{'=' * 62}")

    for label, df in (("어린이집", cc), ("유치원", kg)):
        types = dict(df["fac_type"].value_counts(dropna=False).head(8))
        print(f"  {label:<5} {len(df):>5,}곳  정원 {df['capacity'].sum():>9,.0f}  유형 {types}")

    warn = False
    if "fac_id" in cc.columns and "fac_id" in kg.columns:
        inter = set(cc["fac_id"].dropna()) & set(kg["fac_id"].dropna())
        rate = len(inter) / max(len(kg), 1) * 100
        print(f"\n  fac_id 교집합: {len(inter):,}건 (유치원 대비 {rate:.1f}%)")
        if rate > 5:
            warn = True

    # 유형 라벨로 판별. 유치원은 공립/사립 체계여야 한다.
    kg_types = set(kg["fac_type"].dropna().astype(str))
    cc_like = {"국공립", "민간", "가정", "사회복지법인", "법인·단체등", "협동", "직장"}
    if kg_types and kg_types <= cc_like:
        print(f"  [경고] 유치원 파일의 설립유형이 어린이집 체계입니다: {sorted(kg_types)}")
        print("         유치원은 공립/사립 체계여야 합니다.")
        warn = True

    if warn:
        print("\n  *** 두 파일이 동일한 데이터일 가능성이 높습니다. ***")
        print("  *** 이대로 합치면 정원이 이중계산됩니다. 원본 출처를 확인하세요. ***")
    else:
        print("\n  이중계산 징후 없음.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="1단계: 적재 + 스키마 검증")
    ap.add_argument("--mig", nargs="+", help="MDIS 원자료 (연도별 여러 개 가능)")
    ap.add_argument("--pop", help="행안부 연령별 인구현황")
    ap.add_argument("--cc", help="어린이집 목록")
    ap.add_argument("--kg", help="유치원 목록")
    ap.add_argument("--out", default="data/interim", help="중간 산출물 디렉터리")
    ap.add_argument("--all-sido", action="store_true",
                    help="MDIS를 대구 필터 없이 전국 전체 적재 (메모리 주의)")
    ap.add_argument("--keep-closed", action="store_true",
                    help="미운영(폐원·휴원) 시설도 유지 (기본은 제외)")
    ap.add_argument("--enc", default=None,
                    help="인코딩 강제 지정 (예: cp949). 자동판별 실패 시 사용")
    args = ap.parse_args()

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    if args.pop:
        _save(load_population(args.pop, encoding=args.enc), outdir, "pop")
    cc = kg = None
    if args.cc:
        cc = load_facility(args.cc, "childcare", encoding=args.enc,
                           exclude_closed=not args.keep_closed)
        _save(cc, outdir, "cc")
    if args.kg:
        kg = load_facility(args.kg, "kindergarten", encoding=args.enc,
                           exclude_closed=not args.keep_closed)
        _save(kg, outdir, "kg")
    if cc is not None and kg is not None:
        check_facility_overlap(cc, kg)
    if args.mig:
        mig = load_migration_many(args.mig, encoding=args.enc,
                                  sido_filter=None if args.all_sido else DAEGU_SIDO)
        _report("MIGRATION", mig, key_cols=["row_id"])
        _save(mig, outdir, "mig")

    print(f"\n완료. 중간 산출물 -> {outdir}/")


if __name__ == "__main__":
    main()