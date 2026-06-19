"""
월간 국내 주식 추천 시스템
매월 1일 오전 9시(KST)에 GitHub Actions에서 실행됩니다.
10만원 단위로 투자 가능한 KOSPI/KOSDAQ 종목 추천 (매수가/목표가/손절가/투자기간 포함)
"""
import sys
import os
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from utils import (
    get_price_history, get_current_price, get_stock_name,
    calculate_rsi, calculate_macd, analyze_trend, get_fundamentals,
    format_krw, round_price, PYKRX_AVAILABLE
)
from github_notify import create_issue

try:
    from pykrx import stock as krx
except ImportError:
    krx = None


# ──────────────────────────────────────────
# 종목 스크리닝
# ──────────────────────────────────────────

BUDGET = 100_000  # 투자 예산 10만원


def get_candidate_tickers() -> list[str]:
    """KOSPI + KOSDAQ 에서 시가총액 500억 이상 종목 수집"""
    if not PYKRX_AVAILABLE or krx is None:
        return []

    tickers = []
    today = datetime.now()

    for attempt in range(5):
        date_str = (today - timedelta(days=attempt)).strftime('%Y%m%d')
        try:
            for market in ['KOSPI', 'KOSDAQ']:
                caps = krx.get_market_cap_by_date(date_str, date_str, market)
                if caps is not None and not caps.empty:
                    filtered = caps[caps['시가총액'] >= 50_000_000_000]  # 500억+
                    tickers.extend(filtered.index.tolist())
            if tickers:
                break
        except Exception:
            time.sleep(1)
            continue

    return list(set(tickers))


def score_ticker(ticker: str) -> dict | None:
    """기술적·기본적 분석으로 종목 점수 계산"""
    df = get_price_history(ticker, days=300)
    if df is None or len(df) < 60:
        return None

    closes = df['종가']
    current_price = float(closes.iloc[-1])

    # 10만원으로 최소 1주 매수 가능한 종목
    if current_price < 3000 or current_price > BUDGET:
        return None

    rsi = calculate_rsi(closes)
    macd_data = calculate_macd(closes)
    trend = analyze_trend(df)

    score = 0
    signals = []

    # RSI 점수 (과매도 권역에서 회복 중이 최적)
    if 35 <= rsi <= 55:
        score += 25
        signals.append(f"RSI {rsi:.0f} (매수 적기)")
    elif 55 < rsi <= 65:
        score += 12
    elif rsi < 35:
        score += 18
        signals.append(f"RSI {rsi:.0f} (과매도 구간 — 반등 기대)")

    # MACD 점수
    if macd_data['crossover']:
        score += 30
        signals.append("MACD 골든크로스 발생")
    elif macd_data['bullish']:
        score += 15
        signals.append("MACD 상승 모멘텀")

    # 이동평균 정배열
    if trend['aligned']:
        score += 20
        signals.append("이동평균 정배열 (단기·중기·장기 모두 우상향)")
    elif current_price > trend['ma20']:
        score += 8
        signals.append("20일 이동평균선 위에서 거래")

    # 52주 고점 대비 위치 (저점 매수 기회)
    if -30 <= trend['pct_from_high'] <= -10:
        score += 15
        signals.append(f"52주 고점 대비 {trend['pct_from_high']:.0f}% 조정 후 회복 기회")
    elif -10 < trend['pct_from_high'] <= -5:
        score += 8

    # 거래량 급증
    if trend['vol_ratio'] >= 2.0:
        score += 15
        signals.append(f"거래량 {trend['vol_ratio']:.1f}배 급증 (수급 집중)")
    elif trend['vol_ratio'] >= 1.5:
        score += 8
        signals.append(f"거래량 {trend['vol_ratio']:.1f}배 증가")

    # 최소 점수 필터
    if score < 40:
        return None

    name = get_stock_name(ticker)
    return {
        'ticker': ticker,
        'name': name,
        'current_price': current_price,
        'rsi': rsi,
        'macd': macd_data,
        'trend': trend,
        'score': score,
        'signals': signals,
    }


# ──────────────────────────────────────────
# 추천 종목 선정
# ──────────────────────────────────────────

def recommend_stocks(max_count: int = 5) -> list[dict]:
    print("후보 종목 수집 중...")
    tickers = get_candidate_tickers()
    if not tickers:
        print("⚠️ pykrx 데이터 없음 — 샘플 종목으로 시범 실행")
        tickers = ['005930', '000660', '035720', '051910', '006400',
                   '005380', '068270', '207940', '096770', '034730']

    print(f"총 {len(tickers)}개 후보 분석 중...")
    candidates = []
    errors = 0

    for i, ticker in enumerate(tickers):
        try:
            result = score_ticker(ticker)
            if result:
                fund = get_fundamentals(ticker)
                result['fundamentals'] = fund

                # PER 기반 보정
                per = fund.get('per', 0)
                if 3 < per < 12:
                    result['score'] += 12
                    result['signals'].append(f"PER {per:.1f}배 (저평가 구간)")
                elif 12 <= per <= 20:
                    result['score'] += 5
                elif per > 40 or per < 0:
                    result['score'] -= 10

                # PBR 보정
                pbr = fund.get('pbr', 0)
                if 0 < pbr < 1.0:
                    result['score'] += 8
                    result['signals'].append(f"PBR {pbr:.2f}배 (자산 가치 이하)")

                candidates.append(result)
        except Exception:
            errors += 1
            continue

        if (i + 1) % 20 == 0:
            print(f"  {i+1}/{len(tickers)} 완료 (후보 {len(candidates)}개)")
            time.sleep(0.3)  # API 과부하 방지

    print(f"분석 완료: 후보 {len(candidates)}개 / 오류 {errors}개")
    candidates.sort(key=lambda x: x['score'], reverse=True)
    return candidates[:max_count]


# ──────────────────────────────────────────
# 매수/목표/손절가 계산
# ──────────────────────────────────────────

def calculate_targets(stock: dict) -> dict:
    current = stock['current_price']
    rsi = stock['rsi']
    macd = stock['macd']
    trend = stock['trend']

    # 매수가: 현재가 0.5~1% 아래 (지정가 주문 기준)
    buy_price = round_price(current * 0.995)

    # 투자기간 결정
    if macd['crossover']:
        period_months = 3
        target_rate = 0.15
    elif trend['aligned'] and rsi < 60:
        period_months = 6
        target_rate = 0.25
    elif trend['pct_from_high'] < -20:
        period_months = 12
        target_rate = 0.40
    else:
        period_months = 6
        target_rate = 0.20

    target_price = round_price(buy_price * (1 + target_rate))
    stop_loss = round_price(buy_price * 0.92)  # 8% 손절

    # 10만원으로 살 수 있는 주수
    shares = max(1, BUDGET // buy_price)
    actual_investment = buy_price * shares

    return {
        'buy_price': buy_price,
        'target_price': target_price,
        'stop_loss': stop_loss,
        'period_months': period_months,
        'target_return_pct': target_rate * 100,
        'shares': shares,
        'actual_investment': actual_investment,
    }


# ──────────────────────────────────────────
# 리포트 & 포트폴리오 업데이트
# ──────────────────────────────────────────

def load_portfolio() -> dict:
    try:
        with open('data/portfolio.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"positions": [], "last_checked": None, "last_updated": None}


def save_portfolio(portfolio: dict) -> None:
    with open('data/portfolio.json', 'w', encoding='utf-8') as f:
        json.dump(portfolio, f, ensure_ascii=False, indent=2)


def generate_report(recommendations: list[dict]) -> tuple[str, list[dict]]:
    now = datetime.now()
    y, m = now.year, now.month
    next_m = m + 1 if m < 12 else 1
    next_y = y if m < 12 else y + 1

    report = f"""# 📈 하윤이네 이달의 추천 종목 — {y}년 {m}월

> 매월 1일 자동 업데이트 | 투자 예산: 10만원 단위 | **투자 결정은 본인 책임입니다**

---

## 📌 선정 기준

- **시장**: KOSPI / KOSDAQ (시가총액 500억원 이상)
- **가격대**: 3,000원 ~ 100,000원 (10만원으로 1주 이상 매수 가능)
- **기술적 분석**: RSI · MACD · 이동평균선 · 거래량
- **기본적 분석**: PER · PBR 보정
- **손절 원칙**: 매수가 대비 -8% 도달 시 손절

---

"""
    new_positions = []

    for i, rec in enumerate(recommendations, 1):
        t = calculate_targets(rec)
        name = rec['name']
        ticker = rec['ticker']
        current = rec['current_price']
        rsi = rec['rsi']
        trend = rec['trend']
        fund = rec.get('fundamentals', {})
        signals = rec.get('signals', [])

        per_str = f"{fund['per']:.1f}배" if fund.get('per', 0) > 0 else "N/A"
        pbr_str = f"{fund['pbr']:.2f}배" if fund.get('pbr', 0) > 0 else "N/A"
        period_label = {3: "단기 (3개월)", 6: "중기 (6개월)", 12: "장기 (12개월)"}[t['period_months']]

        report += f"""## {i}. {name} ({ticker})

| 항목 | 내용 |
|------|------|
| 현재가 | {current:,}원 |
| 📌 **매수가** | **{t['buy_price']:,}원** |
| 🎯 **목표가** | **{t['target_price']:,}원** (+{t['target_return_pct']:.0f}%) |
| 🛑 **손절가** | **{t['stop_loss']:,}원** (-8%) |
| ⏱ **투자기간** | **{period_label}** |
| 💰 10만원 매수 시 | {t['shares']}주 / 실투자금 {t['actual_investment']:,}원 |
| RSI (14일) | {rsi:.1f} |
| PER | {per_str} |
| PBR | {pbr_str} |
| 52주 고점 대비 | {trend['pct_from_high']:.1f}% |
| 분석 점수 | {rec['score']}점 |

**선정 이유:**
"""
        for sig in signals:
            report += f"- {sig}\n"

        report += "\n---\n\n"

        new_positions.append({
            "id": f"{y}{m:02d}-{i:03d}",
            "ticker": ticker,
            "name": name,
            "recommended_date": now.strftime('%Y-%m-%d'),
            "buy_price": t['buy_price'],
            "target_price": t['target_price'],
            "stop_loss": t['stop_loss'],
            "investment_period_months": t['period_months'],
            "shares_recommended": t['shares'],
            "status": "watching",
            "bought_date": None,
            "bought_price": None,
            "bought_shares": None,
            "sold_date": None,
            "sold_price": None,
            "alert_sent": False,
            "notes": f"추천이유: {'; '.join(signals)}"
        })

    report += f"""## ⚠️ 투자 유의사항

1. 추천 종목은 기술적·기본적 분석 기반이며 **원금 손실 위험**이 있습니다
2. **손절가 도달 시 즉시 매도**를 원칙으로 하세요 (감정적 판단 금물)
3. 목표가 도달 시 **절반 익절 후 나머지 보유** 전략 고려
4. 한 종목에 집중하지 말고 **분산 투자** 원칙 준수
5. 매수 전 반드시 **최신 뉴스 및 공시 확인** 필수
6. 이 리포트의 추천 종목은 `data/portfolio.json`에 자동 저장됩니다
   - `status`를 `"bought"`로 변경하면 매일 매도 신호를 모니터링합니다
   - `bought_price`와 `bought_shares`도 실제 매수 정보로 업데이트해주세요

---

*다음 업데이트: {next_y}년 {next_m}월 1일*
"""
    return report, new_positions


def main():
    print("📈 월간 주식 추천 분석 시작...")
    recommendations = recommend_stocks(max_count=5)

    if not recommendations:
        print("❌ 추천 종목 없음")
        create_issue(
            f"📈 월간 주식 추천 — {datetime.now().strftime('%Y년 %m월')}",
            "데이터 조회 실패로 추천 종목을 생성하지 못했습니다. pykrx 또는 네트워크 상태를 확인하세요.",
            labels=['주식추천']
        )
        return

    print(f"✅ {len(recommendations)}개 종목 선정 완료")
    report, new_positions = generate_report(recommendations)

    os.makedirs('reports', exist_ok=True)
    now = datetime.now()
    report_path = f"reports/stocks_{now.strftime('%Y%m')}.md"
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(report)
    print(f"리포트 저장: {report_path}")

    # 포트폴리오 업데이트
    portfolio = load_portfolio()
    existing_ids = {p['id'] for p in portfolio.get('positions', [])}
    for pos in new_positions:
        if pos['id'] not in existing_ids:
            portfolio['positions'].append(pos)
    portfolio['last_updated'] = now.strftime('%Y-%m-%d %H:%M:%S')
    save_portfolio(portfolio)
    print("포트폴리오 업데이트 완료")

    title = f"📈 월간 추천 종목 — {now.strftime('%Y년 %m월')}"
    create_issue(title, report, labels=['주식추천'])
    print("완료!")


if __name__ == '__main__':
    main()
