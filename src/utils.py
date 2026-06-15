"""공통 유틸리티: 기술적 지표 계산 및 주가 조회"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

try:
    from pykrx import stock as krx
    PYKRX_AVAILABLE = True
except ImportError:
    PYKRX_AVAILABLE = False


def get_price_history(ticker: str, days: int = 300) -> pd.DataFrame | None:
    """pykrx로 주가 히스토리 조회"""
    if not PYKRX_AVAILABLE:
        return None
    try:
        today = datetime.now()
        from_date = (today - timedelta(days=days)).strftime('%Y%m%d')
        to_date = today.strftime('%Y%m%d')
        df = krx.get_market_ohlcv_by_date(from_date, to_date, ticker)
        if df is None or df.empty or len(df) < 20:
            return None
        return df
    except Exception:
        return None


def get_current_price(ticker: str) -> float | None:
    """현재가 조회"""
    df = get_price_history(ticker, days=5)
    if df is None:
        return None
    return float(df['종가'].iloc[-1])


def get_stock_name(ticker: str) -> str:
    """종목명 조회"""
    if not PYKRX_AVAILABLE:
        return ticker
    try:
        return krx.get_market_ticker_name(ticker)
    except Exception:
        return ticker


def calculate_rsi(prices: pd.Series, period: int = 14) -> float:
    """RSI 계산"""
    if len(prices) < period + 1:
        return 50.0
    delta = prices.diff()
    gain = delta.where(delta > 0, 0.0).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(window=period).mean()
    rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    val = rsi.iloc[-1]
    return float(val) if not np.isnan(val) else 50.0


def calculate_macd(prices: pd.Series) -> dict:
    """MACD 계산 — 골든크로스/데드크로스 신호 포함"""
    ema12 = prices.ewm(span=12, adjust=False).mean()
    ema26 = prices.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    hist = macd - signal

    bullish = bool(hist.iloc[-1] > 0 and hist.iloc[-1] > hist.iloc[-2])
    crossover = bool(macd.iloc[-2] < signal.iloc[-2] and macd.iloc[-1] > signal.iloc[-1])
    death_cross = bool(macd.iloc[-2] > signal.iloc[-2] and macd.iloc[-1] < signal.iloc[-1])

    return {
        'macd': float(macd.iloc[-1]),
        'signal': float(signal.iloc[-1]),
        'histogram': float(hist.iloc[-1]),
        'bullish': bullish,
        'crossover': crossover,
        'death_cross': death_cross,
    }


def analyze_trend(df: pd.DataFrame) -> dict:
    """이동평균, 52주 고점, 거래량 분석"""
    closes = df['종가']
    volumes = df['거래량']
    highs = df['고가']

    current = float(closes.iloc[-1])
    ma5 = float(closes.rolling(5).mean().iloc[-1])
    ma20 = float(closes.rolling(20).mean().iloc[-1])
    ma60 = float(closes.rolling(60).mean().iloc[-1]) if len(closes) >= 60 else ma20

    aligned = current > ma5 > ma20 > ma60

    high_52w = float(highs.tail(252).max()) if len(df) >= 252 else float(highs.max())
    low_52w = float(df['저가'].tail(252).min()) if len(df) >= 252 else float(df['저가'].min())
    pct_from_high = (current - high_52w) / high_52w * 100
    pct_from_low = (current - low_52w) / low_52w * 100

    vol_avg20 = float(volumes.tail(20).mean())
    vol_recent5 = float(volumes.tail(5).mean())
    vol_ratio = vol_recent5 / vol_avg20 if vol_avg20 > 0 else 1.0

    month_return = 0.0
    if len(closes) >= 22:
        month_return = (current - float(closes.iloc[-22])) / float(closes.iloc[-22]) * 100

    return {
        'current': current,
        'ma5': ma5,
        'ma20': ma20,
        'ma60': ma60,
        'aligned': aligned,
        'pct_from_high': pct_from_high,
        'pct_from_low': pct_from_low,
        'vol_ratio': vol_ratio,
        'month_return': month_return,
        'high_52w': high_52w,
        'low_52w': low_52w,
    }


def get_fundamentals(ticker: str) -> dict:
    """PER, PBR, EPS 등 기본적 분석 데이터"""
    if not PYKRX_AVAILABLE:
        return {}
    try:
        today = datetime.now()
        from_date = (today - timedelta(days=30)).strftime('%Y%m%d')
        to_date = today.strftime('%Y%m%d')
        df = krx.get_market_fundamental_by_date(from_date, to_date, ticker)
        if df is None or df.empty:
            return {}
        latest = df.iloc[-1]
        return {
            'per': float(latest.get('PER', 0) or 0),
            'pbr': float(latest.get('PBR', 0) or 0),
            'eps': float(latest.get('EPS', 0) or 0),
            'bps': float(latest.get('BPS', 0) or 0),
            'dps': float(latest.get('DPS', 0) or 0),
        }
    except Exception:
        return {}


def format_krw(amount: float) -> str:
    """원화 포맷 (억/만 단위 자동)"""
    if abs(amount) >= 1_0000_0000:
        return f"{amount / 1_0000_0000:.2f}억원"
    elif abs(amount) >= 10000:
        return f"{amount / 10000:.0f}만원"
    else:
        return f"{amount:,.0f}원"


def round_price(price: float, unit: int = 100) -> int:
    """주가 반올림 (호가 단위)"""
    if price < 1000:
        unit = 1
    elif price < 5000:
        unit = 5
    elif price < 10000:
        unit = 10
    elif price < 50000:
        unit = 50
    elif price < 100000:
        unit = 100
    else:
        unit = 500
    return int(price / unit) * unit


def get_week_label() -> str:
    """현재 주차 레이블"""
    now = datetime.now()
    week_num = (now.day - 1) // 7 + 1
    return f"{now.year}년 {now.month}월 {week_num}주차"
