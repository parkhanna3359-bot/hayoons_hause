"""
매도 시점 모니터링 시스템
평일 오전 9시(KST) 장 시작 시점에 GitHub Actions에서 실행됩니다.
portfolio.json의 포지션을 매일 점검해 매도 신호 발생 시 GitHub Issue로 알림.
"""
import sys
import os
import json
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from utils import get_current_price, get_price_history, calculate_rsi, calculate_macd, format_krw
from github_notify import create_issue


# ──────────────────────────────────────────
# 포트폴리오 로드/저장
# ──────────────────────────────────────────

def load_portfolio() -> dict:
    try:
        with open('data/portfolio.json', 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"positions": [], "last_checked": None}


def save_portfolio(portfolio: dict) -> None:
    with open('data/portfolio.json', 'w', encoding='utf-8') as f:
        json.dump(portfolio, f, ensure_ascii=False, indent=2)


# ──────────────────────────────────────────
# 매도 신호 분석
# ──────────────────────────────────────────

def check_sell_signals(position: dict, current_price: float) -> list[dict]:
    """포지션에 대한 매도 신호 목록 반환"""
    signals = []

    ref_price = position.get('bought_price') or position.get('buy_price', 0)
    stop_loss = position.get('stop_loss', 0)
    target_price = position.get('target_price', 0)
    status = position.get('status', 'watching')

    # 손절가 도달
    if stop_loss > 0 and current_price <= stop_loss:
        loss_pct = (current_price - ref_price) / ref_price * 100
        signals.append({
            'type': 'stop_loss',
            'urgency': 'critical',
            'message': (
                f"🛑 **손절가 도달!** ({format_krw(stop_loss)})\n"
                f"   현재가 {format_krw(current_price)} | 손실률 {loss_pct:.1f}%\n"
                f"   **즉시 매도를 강력 권장합니다**"
            )
        })

    # 목표가 도달
    if target_price > 0 and current_price >= target_price:
        gain_pct = (current_price - ref_price) / ref_price * 100
        signals.append({
            'type': 'target',
            'urgency': 'high',
            'message': (
                f"🎯 **목표가 달성!** ({format_krw(target_price)})\n"
                f"   현재가 {format_krw(current_price)} | 수익률 +{gain_pct:.1f}%\n"
                f"   절반 익절 또는 트레일링 스탑 전환 고려"
            )
        })

    # 기술적 매도 신호 (실제 보유 포지션에만 추가 체크)
    if status == 'bought':
        df = get_price_history(position['ticker'], days=100)
        if df is not None and len(df) >= 30:
            closes = df['종가']
            rsi = calculate_rsi(closes)
            macd_data = calculate_macd(closes)

            # RSI 과매수 (70 초과)
            if rsi > 72:
                signals.append({
                    'type': 'rsi_overbought',
                    'urgency': 'medium',
                    'message': (
                        f"📊 **RSI 과매수 구간** (RSI {rsi:.0f})\n"
                        f"   단기 과열 가능성 — 일부 익절 또는 관망 고려"
                    )
                })

            # MACD 데드크로스
            if macd_data.get('death_cross'):
                signals.append({
                    'type': 'macd_death_cross',
                    'urgency': 'high',
                    'message': (
                        f"📉 **MACD 데드크로스 발생**\n"
                        f"   단기 하락 전환 신호 — 손절가 조정 및 보유 여부 재검토 필요"
                    )
                })

    # 투자기간 만료 체크
    rec_date_str = position.get('recommended_date')
    period_months = position.get('investment_period_months', 6)
    if rec_date_str:
        try:
            rec_date = datetime.strptime(rec_date_str, '%Y-%m-%d')
            expiry = rec_date + timedelta(days=period_months * 30)
            days_left = (expiry - datetime.now()).days
            if days_left <= 7 and days_left >= 0:
                gain_pct = (current_price - ref_price) / ref_price * 100 if ref_price > 0 else 0
                signals.append({
                    'type': 'period_expiry',
                    'urgency': 'medium',
                    'message': (
                        f"⏰ **투자기간 만료 임박** (D-{days_left})\n"
                        f"   추천 투자기간 {period_months}개월 종료 예정\n"
                        f"   현재 수익률 {gain_pct:+.1f}% — 보유 연장 또는 정리 결정 필요"
                    )
                })
        except ValueError:
            pass

    return signals


# ──────────────────────────────────────────
# 알림 생성
# ──────────────────────────────────────────

def build_alert_body(alerts: list[dict]) -> str:
    now = datetime.now()
    body = f"""# 🚨 매도 알림 — {now.strftime('%Y년 %m월 %d일')}

> 자동 생성 | 장 시작 전 점검 결과

---

"""
    for alert in alerts:
        pos = alert['position']
        signals = alert['signals']
        current = alert['current_price']
        ref_price = pos.get('bought_price') or pos.get('buy_price', 0)
        gain_pct = (current - ref_price) / ref_price * 100 if ref_price > 0 else 0
        status_label = {'watching': '관망 중', 'bought': '보유 중'}.get(pos.get('status', ''), pos.get('status', ''))

        body += f"## {pos['name']} ({pos['ticker']}) — {status_label}\n\n"
        body += f"| 항목 | 값 |\n|------|----|\n"
        body += f"| 현재가 | **{current:,}원** |\n"
        body += f"| 매수가(기준) | {ref_price:,}원 |\n"
        body += f"| 현재 수익률 | **{gain_pct:+.1f}%** |\n"
        body += f"| 목표가 | {pos.get('target_price', 0):,}원 |\n"
        body += f"| 손절가 | {pos.get('stop_loss', 0):,}원 |\n\n"

        body += "### 발생 신호\n\n"
        for sig in signals:
            urgency_icon = {'critical': '🔴', 'high': '🟠', 'medium': '🟡'}.get(sig['urgency'], '⚪')
            body += f"{urgency_icon} {sig['message']}\n\n"

        body += "---\n\n"

    body += """## 📋 매도 원칙 리마인더

- **손절** (`critical`): 지체 없이 당일 장중 매도
- **목표가 달성** (`high`): 절반 익절 후 나머지 보유 또는 전량 매도
- **기술적 신호** (`medium`): 상황 파악 후 판단 (손절가 조정 고려)

*portfolio.json에서 `status`를 `"sold"`로 업데이트하면 이 종목의 추적이 종료됩니다.*
"""
    return body


# ──────────────────────────────────────────
# 메인
# ──────────────────────────────────────────

def main():
    print("🔍 매도 시점 점검 시작...")
    portfolio = load_portfolio()
    positions = portfolio.get('positions', [])

    active = [p for p in positions if p.get('status') in ('watching', 'bought')]
    print(f"활성 포지션: {len(active)}개")

    if not active:
        print("모니터링 대상 포지션 없음 — 종료")
        portfolio['last_checked'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        save_portfolio(portfolio)
        return

    triggered_alerts = []

    for pos in active:
        ticker = pos['ticker']
        name = pos['name']
        print(f"  점검 중: {name} ({ticker})")

        current_price = get_current_price(ticker)
        if current_price is None:
            print(f"    가격 조회 실패 — 건너뜀")
            continue

        signals = check_sell_signals(pos, current_price)

        if signals:
            triggered_alerts.append({
                'position': pos,
                'current_price': current_price,
                'signals': signals,
            })
            print(f"    ⚠️ 신호 {len(signals)}개 발생!")

            # 손절/목표가 알림은 한 번만 보내도록 플래그 관리
            critical_types = {s['type'] for s in signals if s['urgency'] in ('critical', 'high')}
            already_alerted = pos.get('alert_sent_types', [])
            new_critical = critical_types - set(already_alerted)

            if new_critical:
                pos['alert_sent_types'] = list(set(already_alerted) | new_critical)
        else:
            print(f"    정상 (현재가 {current_price:,}원)")

    # 알림 발송
    if triggered_alerts:
        # 긴급도별 분류
        has_critical = any(
            any(s['urgency'] == 'critical' for s in a['signals'])
            for a in triggered_alerts
        )
        title_prefix = "🔴 긴급 매도 알림" if has_critical else "🟠 매도 신호 알림"
        stock_names = ', '.join(a['position']['name'] for a in triggered_alerts)
        title = f"{title_prefix} — {stock_names} ({datetime.now().strftime('%m/%d')})"

        body = build_alert_body(triggered_alerts)
        create_issue(title, body, labels=['매도알림'])
        print(f"✅ 알림 발송 완료: {len(triggered_alerts)}건")
    else:
        print("✅ 매도 신호 없음 — 모든 포지션 정상")

    # 마지막 점검 시간 업데이트
    portfolio['last_checked'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    save_portfolio(portfolio)
    print("포트폴리오 업데이트 완료")


if __name__ == '__main__':
    main()
