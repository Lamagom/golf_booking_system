"""정산 계산과 POS 기준정보 (DB 세션·외부 서비스에 의존하지 않는 순수 로직).
API(EC2), Lambda, 시드 데이터가 함께 사용합니다.

정산 규칙 (국내 골프장 프런트 관행)
  - 그린피: 1인 요금을 각자에게 부과
  - 카트비: 팀 요금을 인원수로 나눠 각자에게 부과 (나머지 원 단위는 대표에게)
  - 캐디피: 캐디에게 현장 현금 지급 → 골프장 매출·정산에서 제외 (안내만 표시)
  - 부대 매출(그늘집·식당·프로숍): 락커 번호로 개인에게 달거나 '팀 공동'으로 달아 인원수로 균등 분배
  - 결제: 개인별 결제(여러 번·여러 수단 가능), 대표 일괄 결제, 1/N 균등 분할 결제를 섞어 쓸 수 있음
    대표 일괄 결제와 개인 초과 결제는 잔액이 남은 팀원에게 순번대로 충당
"""
from typing import Any, Hashable, Iterable, Optional

CATEGORY_LABEL = {
    "GREEN_FEE": "그린피", "CART_FEE": "카트비", "FNB": "식음료", "PRO_SHOP": "프로숍",
    "RENTAL": "대여", "PENALTY": "위약금(노쇼·취소)", "ETC": "기타",
}
OUTLETS = {
    "FRONT": "프런트", "SNACK_OUT": "그늘집(전반)", "SNACK_IN": "그늘집(후반)",
    "RESTAURANT": "클럽하우스 식당", "PRO_SHOP": "프로숍",
}
METHOD_LABEL = {"CARD": "카드", "CASH": "현금", "TRANSFER": "계좌이체"}
INSTALLMENTS = [0, 2, 3, 6, 12]                      # 카드 할부 개월 (0 = 일시불)
CASH_RECEIPT_TYPES = {"NONE": "미발행", "INCOME": "소득공제", "EXPENSE": "지출증빙"}

# 회원 구분별 그린피 (비회원 요금 대비 비율, 천 원 단위 반올림)
# 회원 구분별 1인 그린피. fixed = 정액(원), rate = 비회원 요금 대비 비율.
# 정회원 2.3만 원은 회원권 거래 사이트에 공개된 창녕 힐마루CC 회원 그린피, 가족·지역주민 비율은 추정값.
MEMBER_TYPES = {
    "GUEST": {"label": "비회원", "rate": 1.0},
    "MEMBER": {"label": "정회원", "rate": None, "fixed": 23_000},
    "FAMILY": {"label": "가족회원", "rate": 0.5},
    "LOCAL": {"label": "지역주민", "rate": 0.8},
}

# 직원 권한
ROLES = {"MANAGER": "지배인", "FRONT": "프런트", "POS": "그늘집·식당"}

# POS 메뉴 (코드, 영업장, 분류, 품목, 단가)
MENU: list[dict[str, Any]] = [
    {"code": f"M{i:02d}", "outlet": o, "category": c, "name": n, "price": p}
    for i, (o, c, n, p) in enumerate([
        ("SNACK_OUT", "FNB", "생맥주", 9_000), ("SNACK_OUT", "FNB", "막걸리", 8_000),
        ("SNACK_OUT", "FNB", "어묵탕", 15_000), ("SNACK_OUT", "FNB", "이온음료", 5_000),
        ("SNACK_OUT", "FNB", "아메리카노", 6_000), ("SNACK_OUT", "FNB", "삶은 달걀", 4_000),
        ("SNACK_IN", "FNB", "생맥주", 9_000), ("SNACK_IN", "FNB", "막걸리", 8_000),
        ("SNACK_IN", "FNB", "순대 모둠", 18_000), ("SNACK_IN", "FNB", "컵라면", 6_000),
        ("SNACK_IN", "FNB", "아이스크림", 4_000), ("SNACK_IN", "FNB", "생수", 3_000),
        ("RESTAURANT", "FNB", "해장국", 18_000), ("RESTAURANT", "FNB", "비빔밥", 17_000),
        ("RESTAURANT", "FNB", "한우 국밥", 22_000), ("RESTAURANT", "FNB", "제육 정식", 19_000),
        ("PRO_SHOP", "PRO_SHOP", "골프공(12구)", 60_000), ("PRO_SHOP", "PRO_SHOP", "골프 장갑", 25_000),
        ("PRO_SHOP", "RENTAL", "우산 대여", 5_000), ("PRO_SHOP", "RENTAL", "클럽 대여(세트)", 50_000),
    ], start=1)
]
MENU_BY_CODE = {m["code"]: m for m in MENU}

REVENUE_GROUPS = {  # 통계 집계 그룹
    "GREEN_FEE": "realized_revenue", "CART_FEE": "realized_revenue", "FNB": "fnb_revenue",
    "PRO_SHOP": "other_revenue", "RENTAL": "other_revenue", "ETC": "other_revenue", "PENALTY": "no_show_penalty",
}


def member_green_fee(base_price: int, member_type: str) -> int:
    """회원 구분 적용 1인 그린피."""
    spec = MEMBER_TYPES.get(member_type or "GUEST", MEMBER_TYPES["GUEST"])
    if spec.get("fixed") is not None:
        return int(spec["fixed"])
    rate = spec["rate"]
    return int(round(base_price * rate, -3)) if rate != 1.0 else int(base_price)


def split_even(total: int, n: int) -> list[int]:
    """total을 n명에게 원 단위로 나눔. 나머지는 첫 번째(대표)에게."""
    if n <= 0:
        return []
    base, rest = divmod(int(total), n)
    return [base + rest] + [base] * (n - 1)


def compute(member_keys: list[Hashable], charges: Iterable[tuple[Optional[Hashable], int]],
            payments: Iterable[tuple[Optional[Hashable], int]],
            solo_keys: Iterable[Hashable] = ()) -> dict[str, Any]:
    """팀 정산표 계산. member_keys는 순번(대표 먼저) 순서. key가 None인 전표·결제는 팀 공동.
    solo_keys = 조인(다른 일행) 팀원: 팀 공동 전표를 나눠 내지 않고, 대표 일괄 결제도 일행을 먼저 충당한 뒤 남을 때만 충당."""
    charges, payments = list(charges), list(payments)
    solo = set(solo_keys)
    party = [k for k in member_keys if k not in solo] or list(member_keys)
    own = {k: 0 for k in member_keys}
    shared = 0
    for key, amount in charges:
        if key is None or key not in own:
            shared += amount
        else:
            own[key] += amount
    shares = dict(zip(party, split_even(shared, len(party)))) if party else {}
    paid = {k: 0 for k in member_keys}
    team_paid_pool = 0
    for key, amount in payments:
        if key is None or key not in paid:
            team_paid_pool += amount
        else:
            paid[key] += amount

    due = {k: own[k] + shares.get(k, 0) for k in member_keys}
    pool = team_paid_pool + sum(max(0, paid[k] - due[k]) for k in member_keys)
    covered = {}
    for k in party + [k for k in member_keys if k not in party]:   # 일행 먼저, 조인 팀원은 나중에 충당
        remain = max(0, due[k] - paid[k])
        covered[k] = min(remain, pool)
        pool -= covered[k]
    rows = [{"key": k, "own": own[k], "shared": shares.get(k, 0), "due": due[k], "paid": paid[k],
             "covered_by_team": covered[k], "balance": max(0, due[k] - paid[k]) - covered[k],
             "solo": k in solo} for k in member_keys]
    total = sum(a for _, a in charges)
    total_paid = sum(a for _, a in payments)
    return {"members": rows, "shared_total": shared, "total": total, "paid": total_paid,
            "balance": total - total_paid, "settled": total - total_paid <= 0}
