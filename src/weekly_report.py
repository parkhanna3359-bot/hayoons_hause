"""
주간 재무 관리 리포트 생성기
매주 월요일 오전 9시(KST)에 GitHub Actions에서 실행됩니다.
"""
import sys
import os
import json
import yaml
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from utils import get_current_price, get_stock_name, format_krw, get_week_label
from github_notify import create_issue, ensure_labels


# ──────────────────────────────────────────
# 자산 로드
# ──────────────────────────────────────────

def load_assets() -> dict:
    with open('data/assets.yaml', 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


# ──────────────────────────────────────────
# 자산 계산
# ──────────────────────────────────────────

def calc_net_worth(assets: dict) -> dict:
    total_assets = 0.0
    total_debt = 0.0
    breakdown = {}

    # 부동산
    re_gross = sum(p['current_value'] for p in assets.get('real_estate', []))
    re_debt = sum(p.get('mortgage_remaining', 0) for p in assets.get('real_estate', []))
    breakdown['real_estate_gross'] = re_gross
    breakdown['real_estate_debt'] = re_debt
    total_assets += re_gross
    total_debt += re_debt

    fa = assets.get('financial_assets', {})

    # 예금/적금
    deposits = sum(d['amount'] for d in fa.get('bank_deposits', []))
    breakdown['bank_deposits'] = deposits
    total_assets += deposits

    # 주식 (현재가로 평가)
    stocks_value = 0.0
    for s in fa.get('stocks', []):
        price = get_current_price(s['ticker'])
        if price is None:
            price = s['avg_buy_price']
        stocks_value += price * s['shares']
    breakdown['stocks'] = stocks_value
    total_assets += stocks_value

    # 펀드/ETF
    funds_value = sum(f['amount'] for f in fa.get('funds', []))
    breakdown['funds'] = funds_value
    total_assets += funds_value

    # 연금
    pension_value = sum(p['amount'] for p in fa.get('pension', []))
    breakdown['pension'] = pension_value
    total_assets += pension_value

    # ISA
    isa_value = sum(i['amount'] for i in fa.get('isa', []))
    breakdown['isa'] = isa_value
    total_assets += isa_value

    # 보험 해지환급금
    ins_value = sum(i.get('surrender_value', 0) for i in fa.get('insurance', []))
    breakdown['insurance'] = ins_value
    total_assets += ins_value

    # 기타 부채
    other_debt = sum(d['amount'] for d in assets.get('other_debts', []))
    breakdown['other_debt'] = other_debt
    total_debt += other_debt

    breakdown['total_assets'] = total_assets
    breakdown['total_debt'] = total_debt
    breakdown['net_worth'] = total_assets - total_debt
    breakdown['debt_ratio'] = (total_debt / total_assets * 100) if total_assets > 0 else 0
    return breakdown


def calc_cashflow(assets: dict) -> dict:
    cf = assets.get('monthly_cashflow', {})
    income = cf.get('income', {})
    expenses = cf.get('expenses', {})

    total_income = sum(v for v in income.values() if isinstance(v, (int, float)))
    total_expense = sum(v for v in expenses.values() if isinstance(v, (int, float)))
    saving = total_income - total_expense
    saving_rate = (saving / total_income * 100) if total_income > 0 else 0

    return {
        'total_income': total_income,
        'total_expense': total_expense,
        'saving': saving,
        'saving_rate': saving_rate,
        'income': income,
        'expenses': expenses,
    }


# ──────────────────────────────────────────
# 주식 포트폴리오 현황
# ──────────────────────────────────────────

def calc_stock_portfolio(assets: dict) -> list[dict]:
    result = []
    for s in assets.get('financial_assets', {}).get('stocks', []):
        name = s.get('name') or get_stock_name(s['ticker'])
        current = get_current_price(s['ticker'])
        avg = s['avg_buy_price']
        shares = s['shares']
        if current is None:
            current = avg

        cost = avg * shares
        value = current * shares
        pnl = value - cost
        pnl_pct = (pnl / cost * 100) if cost > 0 else 0

        result.append({
            'ticker': s['ticker'],
            'name': name,
            'shares': shares,
            'avg_price': avg,
            'current_price': current,
            'cost': cost,
            'value': value,
            'pnl': pnl,
            'pnl_pct': pnl_pct,
        })
    return result


# ──────────────────────────────────────────
# 월별 절세 포인트
# ──────────────────────────────────────────

def get_tax_tips(month: int, assets: dict) -> list[str]:
    tips = []
    fa = assets.get('financial_assets', {})
    pensions = fa.get('pension', [])
    isas = fa.get('isa', [])
    real_estate = assets.get('real_estate', [])

    # 연금저축/IRP 세액공제 현황
    total_pension_annual = sum(p.get('annual_contribution', 0) for p in pensions)
    pension_limit = 7000000  # 연금저축400 + IRP300 합산 최대 700만원
    pension_deduction_max = int(min(total_pension_annual, pension_limit) * 0.165)
    remaining_pension_capacity = pension_limit - total_pension_annual

    if month in [10, 11, 12]:
        if remaining_pension_capacity > 0:
            tips.append(
                f"⚠️ **[긴급] 연금저축/IRP 연말 납입 마감 임박!**\n"
                f"   - 연간 세액공제 한도(700만원) 중 **{format_krw(remaining_pension_capacity)} 여력** 남음\n"
                f"   - 12월 31일까지 납입하면 최대 **{format_krw(remaining_pension_capacity * 0.165)} 세액공제** 가능\n"
                f"   - 현재 납입액 기준 예상 세액공제: **{format_krw(pension_deduction_max)}**"
            )
        # ISA 연간 한도 체크
        for isa in isas:
            used = isa.get('annual_contribution', 0)
            limit = isa.get('annual_limit', 20000000)
            remaining = limit - used
            if remaining > 0:
                tips.append(
                    f"💰 **ISA 연간 납입 여력**: {format_krw(remaining)} 남음 (한도 {format_krw(limit)})\n"
                    f"   - 연말 전 ISA 최대 활용 시 이자·배당 비과세 혜택 극대화"
                )

    elif month == 1:
        tips.append(
            "📋 **연말정산 간소화 서비스 기간 (1/15 ~ 2/15)**\n"
            "   - 국세청 홈택스(hometax.go.kr) → '연말정산 간소화' 자료 조회 후 회사 제출\n"
            "   - 확인 항목: 의료비, 교육비, 기부금, 신용카드, 보험료, 연금저축"
        )
        tips.append(
            "💡 **공제 누락 항목 점검**: 안경 구입비, 산후조리원 비용, 중고차 구매 등\n"
            "   - 월세액 세액공제 (총급여 7천만원 이하, 월세 75만원 한도)"
        )

    elif month == 2:
        tips.append(
            "📋 **연말정산 제출 마감 확인** (회사별 상이, 보통 2월 말)\n"
            "   - 추가 공제 증빙서류 마감 전 제출 완료 여부 확인"
        )

    elif month == 5:
        tips.append(
            "📋 **종합소득세 신고 기간 (5/1 ~ 5/31)**\n"
            "   - 금융소득(이자+배당) 합계 **2,000만원 초과** 시 반드시 종합과세 신고\n"
            "   - 홈택스에서 '모두채움 신고' 활용 (간편)"
        )
        tips.append(
            "💡 금융소득 2천만원 이하라도 사업·근로 외 소득 있으면 신고 대상일 수 있음"
        )

    elif month == 7:
        if real_estate:
            tips.append(
                "📋 **재산세 1기분 납부 기간 (7/16 ~ 7/31)**\n"
                "   - 부동산 보유자 납부 필요 (주택 1/2, 토지·건물 전액)\n"
                "   - 카드 납부 시 무이자 할부 활용 가능"
            )

    elif month == 9:
        if real_estate:
            tips.append(
                "📋 **재산세 2기분 납부 기간 (9/16 ~ 9/30)**\n"
                "   - 주택 재산세 나머지 1/2 납부\n"
                "   - 납부 후 세금 영수증 보관 (소득공제 증빙)"
            )

    # 항시 적용 절세 팁
    tips.append(
        "💎 **연금저축/IRP 핵심 절세 전략**\n"
        f"   - 현재 연간 납입: {format_krw(total_pension_annual)} → 세액공제: {format_krw(pension_deduction_max)}\n"
        "   - IRP는 위험자산 70% 한도 (나머지 30%는 채권·예금 권장)\n"
        "   - 55세 이전 해지 시 기타소득세(16.5%) 부과 — 장기 유지 필수"
    )

    if real_estate:
        primary = [r for r in real_estate if r.get('is_primary_residence')]
        if primary:
            r = primary[0]
            purchase_year = r.get('purchase_year', 2022)
            holding_years = datetime.now().year - purchase_year
            tips.append(
                f"🏠 **1세대 1주택 비과세 요건 관리**\n"
                f"   - 현재 보유기간: 약 {holding_years}년\n"
                "   - 비과세 요건: 2년 이상 보유 (조정지역은 2년 거주 추가)\n"
                "   - 양도가액 12억원 초과분은 과세 — 매도 전 세무사 상담 권장"
            )

    # ISA 비과세 안내
    for isa in isas:
        tips.append(
            "🎯 **ISA(개인종합자산관리계좌) 활용 포인트**\n"
            f"   - 이자·배당 **200만원(서민형 400만원) 비과세**, 초과분 9.9% 분리과세\n"
            "   - 의무가입 3년 후 비과세 혜택 실현 — 주식·ETF·예금 자유 편입 가능\n"
            f"   - 현재 잔액: {format_krw(isa['amount'])} | 올해 납입: {format_krw(isa.get('annual_contribution', 0))}"
        )
        break

    return tips


# ──────────────────────────────────────────
# 액션 아이템
# ──────────────────────────────────────────

def get_action_items(assets: dict, cashflow: dict, bw: dict) -> list[str]:
    items = []
    now = datetime.now()

    # 저축률 체크
    if cashflow['saving_rate'] < 20:
        items.append(f"📉 이번 달 저축률 {cashflow['saving_rate']:.1f}% — 20% 이상 목표 달성 필요")
    else:
        items.append(f"✅ 저축률 {cashflow['saving_rate']:.1f}% — 목표 달성 중")

    # 부채비율
    if bw['debt_ratio'] > 40:
        items.append(f"⚠️ 부채비율 {bw['debt_ratio']:.1f}% — 40% 초과, 조기 상환 검토")
    else:
        items.append(f"✅ 부채비율 {bw['debt_ratio']:.1f}% — 양호")

    # 예금 만기 체크
    for dep in assets.get('financial_assets', {}).get('bank_deposits', []):
        if 'maturity' in dep:
            try:
                mat = datetime.strptime(dep['maturity'], '%Y-%m-%d')
                days_left = (mat - now).days
                if 0 < days_left <= 60:
                    items.append(
                        f"⏰ '{dep['name']}' 만기 **{days_left}일 후** ({dep['maturity']}) — "
                        "만기 후 고금리 상품으로 이동 검토"
                    )
            except ValueError:
                pass

    # 긴급 자금 체크 (생활비 3개월치)
    monthly_expense = cashflow['total_expense']
    emergency_fund_needed = monthly_expense * 3
    liquid = bw.get('bank_deposits', 0)
    if liquid < emergency_fund_needed:
        items.append(
            f"🚨 긴급 자금 부족: 현재 예금 {format_krw(liquid)} < 권장 긴급자금 {format_krw(emergency_fund_needed)} (3개월 생활비)"
        )

    return items


# ──────────────────────────────────────────
# 리포트 생성
# ──────────────────────────────────────────

def generate_report(assets: dict) -> str:
    now = datetime.now()
    week_label = get_week_label()
    month = now.month

    bw = calc_net_worth(assets)
    cashflow = calc_cashflow(assets)
    stocks = calc_stock_portfolio(assets)
    tax_tips = get_tax_tips(month, assets)
    action_items = get_action_items(assets, cashflow, bw)

    # 주식 총 평가손익
    total_pnl = sum(s['pnl'] for s in stocks)
    total_stock_value = sum(s['value'] for s in stocks)

    r = f"""# 🏠 하윤이네 주간 재무 리포트 — {week_label}

> 생성일: {now.strftime('%Y년 %m월 %d일')} (자동 생성)

---

## 📊 자산 현황 요약

| 구분 | 금액 |
|------|------|
| 🏘️ 부동산 (시세) | **{format_krw(bw['real_estate_gross'])}** |
| 💰 금융 자산 | **{format_krw(bw['bank_deposits'] + bw['stocks'] + bw['funds'] + bw['pension'] + bw['isa'] + bw['insurance'])}** |
| 📈 **합계 총자산** | **{format_krw(bw['total_assets'])}** |
| 💳 총 부채 | {format_krw(bw['total_debt'])} |
| 💎 **순자산** | **{format_krw(bw['net_worth'])}** |
| 📉 부채비율 | {bw['debt_ratio']:.1f}% |

---

## 💰 금융 자산 상세

| 구분 | 금액 | 비고 |
|------|------|------|
| 예금/적금 | {format_krw(bw['bank_deposits'])} | |
| 주식 (직접투자) | {format_krw(bw['stocks'])} | 시가 평가 |
| 펀드/ETF | {format_krw(bw['funds'])} | |
| 연금저축/IRP | {format_krw(bw['pension'])} | 세액공제 운용 중 |
| ISA | {format_krw(bw['isa'])} | 비과세 계좌 |
| 보험 해지환급금 | {format_krw(bw['insurance'])} | |

---

## 📈 주식 포트폴리오 현황

"""

    if stocks:
        r += "| 종목 | 보유주 | 평균단가 | 현재가 | 평가금액 | 손익 | 수익률 |\n"
        r += "|------|--------|----------|--------|----------|------|--------|\n"
        for s in stocks:
            pnl_sign = "+" if s['pnl'] >= 0 else ""
            r += (
                f"| {s['name']}({s['ticker']}) | {s['shares']}주 | "
                f"{s['avg_price']:,}원 | {s['current_price']:,}원 | "
                f"{format_krw(s['value'])} | "
                f"{pnl_sign}{format_krw(s['pnl'])} | "
                f"{pnl_sign}{s['pnl_pct']:.1f}% |\n"
            )
        pnl_sign = "+" if total_pnl >= 0 else ""
        r += f"\n**총 평가금액**: {format_krw(total_stock_value)} | **총 손익**: {pnl_sign}{format_krw(total_pnl)}\n"
    else:
        r += "_주식 보유 없음_\n"

    r += f"""
---

## 💵 월간 현금흐름

| 구분 | 금액 |
|------|------|
| 수입 합계 | {format_krw(cashflow['total_income'])} |
| 지출 합계 | {format_krw(cashflow['total_expense'])} |
| **순 저축액** | **{format_krw(cashflow['saving'])}** |
| 저축률 | **{cashflow['saving_rate']:.1f}%** |

### 지출 세부 내역

"""
    for k, v in cashflow['expenses'].items():
        label = {
            'mortgage_payment': '주택 대출 상환',
            'credit_loan_payment': '신용대출 상환',
            'pension_savings': '연금저축 납입',
            'isa_deposit': 'ISA 납입',
            'savings': '적금',
            'food': '식비',
            'transport': '교통비',
            'education': '교육비',
            'insurance_premium': '보험료',
            'utility': '공과금',
            'entertainment': '여가/문화',
            'health': '의료/건강',
            'clothing': '의류',
            'other': '기타',
        }.get(k, k)
        if v > 0:
            r += f"- {label}: {format_krw(v)}\n"

    r += f"""
---

## 💡 이번 주 절세 포인트 ({month}월 기준)

"""
    for i, tip in enumerate(tax_tips, 1):
        r += f"### {i}.\n{tip}\n\n"

    r += f"""---

## ✅ 이번 주 액션 아이템

"""
    for item in action_items:
        r += f"- {item}\n"

    r += f"""
---

## 📅 주요 세금 일정

| 시기 | 내용 |
|------|------|
| 1월 15일~2월 15일 | 연말정산 간소화 서비스 |
| 5월 1일~5월 31일 | 종합소득세 신고 |
| 7월 16일~7월 31일 | 재산세 1기분 납부 |
| 9월 16일~9월 30일 | 재산세 2기분 납부 |
| 12월 31일 | 연금저축/IRP/ISA 연간 납입 마감 |

---
*⚠️ 본 리포트는 자동 생성된 참고 자료입니다. 중요 재무 결정은 전문가와 상담하세요.*
"""
    return r


# ──────────────────────────────────────────
# 메인
# ──────────────────────────────────────────

def main():
    print("📊 주간 재무 리포트 생성 중...")

    ensure_labels([
        {'name': '재무리포트', 'color': '0075ca', 'description': '주간 재무 리포트'},
        {'name': '주식추천', 'color': 'e4e669', 'description': '월간 주식 추천'},
        {'name': '매도알림', 'color': 'd73a4a', 'description': '매도 시점 알림'},
    ])

    assets = load_assets()
    report = generate_report(assets)

    # 파일 저장
    week_label = get_week_label().replace(' ', '_').replace('년', 'y').replace('월', 'm').replace('주차', 'w')
    os.makedirs('reports', exist_ok=True)
    report_path = f"reports/weekly_{week_label}.md"
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(report)
    print(f"리포트 저장: {report_path}")

    # GitHub Issue 생성
    title = f"🏠 주간 재무 리포트 — {get_week_label()}"
    create_issue(title, report, labels=['재무리포트'])
    print("완료!")


if __name__ == '__main__':
    main()
