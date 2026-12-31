"""
공유 실시간 시세 허브 (realtime_hub.py).

키움 API 실시간 WebSocket(`kiwoomcli domestic streams trades`, 0B 주식체결)을 통해
현재가·등락률·누적 거래대금·당일 고가를 실시간 수신하고 메모리 캐시에 보관하며,
등록된 콜백(자동매매 봇 즉각 매매 트리거 + 웹 컨트롤러 SSE 푸시 + 추후 합병될 대시보드)으로
즉시 브로드캐스트하는 독립 모듈입니다.

설계 특징:
1. 우선순위 구독 API: `subscribe(codes, priority='high'|'normal')` / `unsubscribe(...)` / `set_subscriptions(...)`
   - J존 자동매매 감시 종목: `priority='high'` (최우선 슬롯 배정)
   - 추후 합병될 트레이딩 대시보드 종목: `priority='normal'` (동일 WebSocket 엔진 공유)
2. KRX + NXT 거래소 대응:
   - 모의(demo): KRX 정규장(09:00~15:30)
   - 실전(real): NXT 프리마켓(08:00~08:50) + KRX 정규장(09:00~15:30) + NXT 애프터마켓(15:40~20:00)
3. 안정성:
   - WebSocket 단절 시 지수 백오프(1→2→4→8→15→30초)로 자동 재연결
   - WebSocket 연결 불가/재연결 대기 중에는 기존 REST API(`quotes price`, 429 보호)로 자동 폴백
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

logger = logging.getLogger("fzone_realtime_hub")

BASE_DIR = Path(__file__).resolve().parent
TRADING_CONFIG_PATH = BASE_DIR / "fzone_trading_config.json"

KST = timezone(timedelta(hours=9))
ALLOWED_PROFILES: dict[str, str] = {
    "모의계좌": "demo",
    "실전계좌": "real",
}
DEFAULT_MAX_BUY_SLOTS = 4
MIN_MAX_BUY_SLOTS = 1
MAX_MAX_BUY_SLOTS = 10
STATE_FILE_PATH = BASE_DIR / "fzone_state.json"
TEST_STATE_FILE_PATH = BASE_DIR / "fzone_state_test.json"

DEFAULT_TRADING_CONFIG: dict[str, Any] = {
    "profile": "실전계좌",
    "mode": "real",
    "real_max_per_stock_krw": 0,
    "max_slots": DEFAULT_MAX_BUY_SLOTS,
    "nxt_enabled": True,
    "nxt_premarket_ref_high_enabled": False,
    "pyramid_mode_enabled": False,
    "jzone_enabled": True,
    "nzone_enabled": True,
}


def normalize_max_slots(raw_value: Any, default: int = DEFAULT_MAX_BUY_SLOTS) -> int:
    """최대 통합 매수 슬롯 수(1~10 정수, 기본 4)를 안전하게 정규화합니다."""
    if raw_value in (None, ""):
        return default
    try:
        val = int(raw_value)
    except (TypeError, ValueError):
        return default
    if val < MIN_MAX_BUY_SLOTS:
        return MIN_MAX_BUY_SLOTS
    if val > MAX_MAX_BUY_SLOTS:
        return MAX_MAX_BUY_SLOTS
    return val


def _read_max_slots_from_state_file(state_path: Path) -> int | None:
    if not state_path.exists():
        return None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return None
        settings_raw = raw.get("_settings")
        if isinstance(settings_raw, dict) and settings_raw.get("max_slots") is not None:
            return normalize_max_slots(settings_raw.get("max_slots"))
        if raw.get("max_slots") is not None:
            return normalize_max_slots(raw.get("max_slots"))
    except Exception:
        return None
    return None


def _persist_max_slots_to_state_files(max_slots: int) -> None:
    """사용자 설정 max_slots를 fzone_state.json(및 존재하는 fzone_state_test.json)에 영구 동기화합니다."""
    slots = normalize_max_slots(max_slots)
    targets = [STATE_FILE_PATH]
    if TEST_STATE_FILE_PATH.exists():
        targets.append(TEST_STATE_FILE_PATH)
    for st_path in targets:
        try:
            if st_path.exists():
                raw = json.loads(st_path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    raw = {}
            else:
                raw = {}
            settings_obj = raw.get("_settings")
            if not isinstance(settings_obj, dict):
                settings_obj = {}
            settings_obj["max_slots"] = slots
            raw["_settings"] = settings_obj
            tmp = st_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(st_path)
        except Exception as exc:
            logger.warning("상태 파일(%s) max_slots 동기화 오류: %s", st_path.name, exc)

# 거래 시간대 상수 (KST)
NXT_PRE_START = dt_time(8, 0, 0)
NXT_PRE_END = dt_time(8, 50, 0)
KRX_OPEN = dt_time(9, 0, 0)
KRX_CLOSE = dt_time(15, 30, 0)
NXT_AFTER_START = dt_time(15, 40, 0)
NXT_AFTER_END = dt_time(20, 0, 0)

MAX_SUBSCRIBED_CODES = 95
STOCK_CODE_RE = re.compile(r"^[0-9A-Za-z]{6}$")


def now_kst() -> datetime:
    return datetime.now(KST)


def find_kiwoomcli() -> str:
    found = shutil.which("kiwoomcli")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "kiwoomcli.exe"
    if candidate.exists():
        return str(candidate)
    return "kiwoomcli"


def build_safe_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("KIWOOM_MODE", None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def normalize_stock_code(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if "_" in text:
        text = text.split("_", 1)[0]
    if len(text) == 7 and text.startswith("A"):
        text = text[1:]
    return text


def parse_abs_int(raw: Any) -> int:
    if raw is None:
        return 0
    text = str(raw).strip().replace(",", "").replace("+", "").replace("-", "").replace(" ", "")
    if not text:
        return 0
    try:
        return abs(int(text))
    except ValueError:
        try:
            return abs(int(round(float(text))))
        except ValueError:
            return 0


def parse_float(raw: Any) -> float:
    if raw is None:
        return 0.0
    text = str(raw).strip().replace(",", "").replace("%", "").replace(" ", "")
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def format_hhmmss(raw: Any) -> str:
    text = str(raw or "").strip()
    if len(text) == 6 and text.isdigit():
        return f"{text[0:2]}:{text[2:4]}:{text[4:6]}"
    return text or now_kst().strftime("%H:%M:%S")


def _parse_hhmmss_time(raw: Any) -> dt_time | None:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    if len(digits) < 6:
        return None
    try:
        hh, mm, ss = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
        if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
            return dt_time(hh, mm, ss)
    except ValueError:
        return None
    return None


def is_nxt_trade_timestamp(raw_tm: Any) -> bool:
    """체결시각이 순수 NXT 거래시간(프리마켓 08:00~08:55 또는 16:00:01~20:05 애프터마켓)인지 판별합니다."""
    t = _parse_hhmmss_time(raw_tm)
    if t is None:
        return False
    return (dt_time(8, 0, 0) <= t < dt_time(8, 55, 0)) or (dt_time(16, 0, 1) <= t <= dt_time(20, 5, 0))


def is_nxt_window_timestamp(raw_tm: Any) -> bool:
    """체결시각이 NXT 운영 구간(프리마켓 08:00~08:55 또는 애프터마켓 15:40~20:05) 내인지 판별합니다."""
    t = _parse_hhmmss_time(raw_tm)
    if t is None:
        return False
    return (dt_time(8, 0, 0) <= t < dt_time(8, 55, 0)) or (dt_time(15, 40, 0) <= t <= dt_time(20, 5, 0))


def load_trading_config() -> dict[str, Any]:
    """공유 계좌 프로필(기본 실전계좌), 최대 매수 슬롯(1~10), 실전 1종목 최대 매수 한도를 로드합니다."""
    cfg = dict(DEFAULT_TRADING_CONFIG)
    has_file_max_slots = False
    if TRADING_CONFIG_PATH.exists():
        try:
            raw = json.loads(TRADING_CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                has_file_max_slots = raw.get("max_slots") is not None
                cfg.update(raw)
        except Exception as exc:
            logger.warning("fzone_trading_config.json 읽기 오류(기본 실전계좌 유지): %s", exc)
    profile = str(cfg.get("profile") or "실전계좌").strip()
    if profile not in ALLOWED_PROFILES:
        profile = "실전계좌"
    mode = ALLOWED_PROFILES[profile]
    try:
        raw_cap = cfg.get("real_max_per_stock_krw")
        if raw_cap in (None, ""):
            real_cap = 0
        else:
            parsed_cap = int(raw_cap)
            real_cap = 0 if parsed_cap <= 0 else parsed_cap
    except (TypeError, ValueError):
        real_cap = 0
    if has_file_max_slots:
        max_slots = normalize_max_slots(cfg.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
    else:
        state_slots = _read_max_slots_from_state_file(STATE_FILE_PATH)
        max_slots = state_slots if state_slots is not None else DEFAULT_MAX_BUY_SLOTS
    return {
        "profile": profile,
        "mode": mode,
        "real_max_per_stock_krw": real_cap,
        "max_slots": max_slots,
        "nxt_enabled": bool(cfg.get("nxt_enabled", True)),
        "nxt_premarket_ref_high_enabled": bool(cfg.get("nxt_premarket_ref_high_enabled", False)),
        "pyramid_mode_enabled": bool(cfg.get("pyramid_mode_enabled", False)),
        "jzone_enabled": bool(cfg.get("jzone_enabled", True)),
        "nzone_enabled": bool(cfg.get("nzone_enabled", True)),
    }


def save_trading_config(
    *,
    profile: str,
    real_max_per_stock_krw: int,
    max_slots: int | None = None,
    nxt_enabled: bool = True,
    nxt_premarket_ref_high_enabled: bool = False,
    pyramid_mode_enabled: bool | None = None,
    jzone_enabled: bool | None = None,
    nzone_enabled: bool | None = None,
) -> dict[str, Any]:
    if profile not in ALLOWED_PROFILES:
        raise ValueError(f"허용되지 않은 계좌 프로필입니다: {profile}")
    cap = int(real_max_per_stock_krw or 0)
    if cap < 0:
        raise ValueError("실전 1종목 최대 매수 한도는 0원(제한 없음) 또는 양의 금액이어야 합니다.")
    need_existing = (
        max_slots is None
        or pyramid_mode_enabled is None
        or jzone_enabled is None
        or nzone_enabled is None
    )
    existing_cfg = load_trading_config() if need_existing else {}
    if max_slots is None:
        eff_max_slots = normalize_max_slots(existing_cfg.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
    else:
        try:
            parsed_slots = int(max_slots)
        except (TypeError, ValueError) as exc:
            raise ValueError("최대 매수 슬롯 수는 1~10 사이의 정수여야 합니다.") from exc
        if parsed_slots < MIN_MAX_BUY_SLOTS or parsed_slots > MAX_MAX_BUY_SLOTS:
            raise ValueError(f"최대 매수 슬롯 수는 {MIN_MAX_BUY_SLOTS}~{MAX_MAX_BUY_SLOTS} 사이의 정수여야 합니다.")
        eff_max_slots = parsed_slots
    eff_pyramid = bool(existing_cfg.get("pyramid_mode_enabled", False)) if pyramid_mode_enabled is None else bool(pyramid_mode_enabled)
    eff_jzone = bool(existing_cfg.get("jzone_enabled", True)) if jzone_enabled is None else bool(jzone_enabled)
    eff_nzone = bool(existing_cfg.get("nzone_enabled", True)) if nzone_enabled is None else bool(nzone_enabled)
    payload = {
        "profile": profile,
        "mode": ALLOWED_PROFILES[profile],
        "real_max_per_stock_krw": cap,
        "max_slots": eff_max_slots,
        "nxt_enabled": bool(nxt_enabled),
        "nxt_premarket_ref_high_enabled": bool(nxt_premarket_ref_high_enabled),
        "pyramid_mode_enabled": eff_pyramid,
        "jzone_enabled": eff_jzone,
        "nzone_enabled": eff_nzone,
        "updated_at": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
    }
    tmp = TRADING_CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(TRADING_CONFIG_PATH)
    _persist_max_slots_to_state_files(eff_max_slots)
    return payload


# ==============================================================================
# 한국 증시(KRX) 휴장일 판별 유틸리티 (주말 · 법정 공휴일 · 대체공휴일 · 근로자의 날 · 연말 휴장일)
# ==============================================================================
KRX_FIXED_ANNUAL_HOLIDAYS: dict[tuple[int, int], str] = {
    (1, 1): "신정",
    (3, 1): "삼일절",
    (5, 1): "근로자의 날",
    (5, 5): "어린이날",
    (6, 6): "현충일",
    (8, 15): "광복절",
    (10, 3): "개천절",
    (10, 9): "한글날",
    (12, 25): "성탄절",
    (12, 31): "연말 휴장일",
}

# 음력 공휴일 · 대체공휴일 · 선거일 · 임시공휴일 (KRX 휴장일 테이블: 2025~2030)
KRX_HOLIDAYS_BY_DATE: dict[str, str] = {
    # 2025
    "2025-01-27": "설날 임시공휴일",
    "2025-01-28": "설날 연휴",
    "2025-01-29": "설날",
    "2025-01-30": "설날 연휴",
    "2025-03-03": "삼일절 대체공휴일",
    "2025-05-06": "부처님오신날·어린이날 대체공휴일",
    "2025-06-03": "대통령 선거일",
    "2025-10-05": "추석 연휴",
    "2025-10-06": "추석",
    "2025-10-07": "추석 연휴",
    "2025-10-08": "추석 대체공휴일",
    # 2026
    "2026-02-16": "설날 연휴",
    "2026-02-17": "설날",
    "2026-02-18": "설날 연휴",
    "2026-03-02": "삼일절 대체공휴일",
    "2026-05-24": "부처님오신날",
    "2026-05-25": "부처님오신날 대체공휴일",
    "2026-06-03": "전국동시지방선거일",
    "2026-08-17": "광복절 대체공휴일",
    "2026-09-24": "추석 연휴",
    "2026-09-25": "추석",
    "2026-09-26": "추석 연휴",
    "2026-10-05": "개천절 대체공휴일",
    # 2027
    "2027-02-06": "설날 연휴",
    "2027-02-07": "설날",
    "2027-02-08": "설날 연휴",
    "2027-02-09": "설날 대체공휴일",
    "2027-05-13": "부처님오신날",
    "2027-08-16": "광복절 대체공휴일",
    "2027-09-14": "추석 연휴",
    "2027-09-15": "추석",
    "2027-09-16": "추석 연휴",
    "2027-10-04": "개천절 대체공휴일",
    "2027-10-11": "한글날 대체공휴일",
    "2027-12-27": "성탄절 대체공휴일",
    # 2028
    "2028-01-26": "설날 연휴",
    "2028-01-27": "설날",
    "2028-01-28": "설날 연휴",
    "2028-04-12": "국회의원 선거일",
    "2028-05-02": "부처님오신날",
    "2028-10-02": "추석 연휴",
    "2028-10-03": "추석·개천절",
    "2028-10-04": "추석 연휴",
    "2028-10-05": "추석 대체공휴일",
    # 2029
    "2029-02-12": "설날 연휴",
    "2029-02-13": "설날",
    "2029-02-14": "설날 연휴",
    "2029-05-07": "어린이날 대체공휴일",
    "2029-05-20": "부처님오신날",
    "2029-05-21": "부처님오신날 대체공휴일",
    "2029-09-21": "추석 연휴",
    "2029-09-22": "추석",
    "2029-09-23": "추석 연휴",
    "2029-09-24": "추석 대체공휴일",
    # 2030
    "2030-02-02": "설날 연휴",
    "2030-02-03": "설날",
    "2030-02-04": "설날 연휴",
    "2030-02-05": "설날 대체공휴일",
    "2030-05-06": "어린이날 대체공휴일",
    "2030-05-09": "부처님오신날",
    "2030-06-05": "전국동시지방선거일",
    "2030-09-11": "추석 연휴",
    "2030-09-12": "추석",
    "2030-09-13": "추석 연휴",
}

_OPTIONAL_KR_HOLIDAYS_CACHE: dict[int, Any] = {}


def _get_optional_kr_holidays(year: int) -> Any:
    """선택적으로 holidays 라이브러리가 설치된 경우 한국 공휴일 객체를 캐싱해 보조 판별에 활용합니다."""
    if year in _OPTIONAL_KR_HOLIDAYS_CACHE:
        return _OPTIONAL_KR_HOLIDAYS_CACHE[year]
    try:
        import holidays as _holidays_pkg  # type: ignore

        kr_cal = _holidays_pkg.KR(years=year)
    except Exception:
        kr_cal = None
    _OPTIONAL_KR_HOLIDAYS_CACHE[year] = kr_cal
    return kr_cal


def get_krx_holiday_reason(target: date | datetime | None = None) -> str:
    """
    주어진 날짜가 한국 증시(KRX) 휴장일이면 휴장 사유 문자열을, 개장일(영업일)이면 빈 문자열을 반환합니다.
    - 주말(토·일)
    - 매년 고정 휴장일(신정 1/1, 삼일절 3/1, 근로자의 날 5/1, 어린이날 5/5, 현충일 6/6,
      광복절 8/15, 개천절 10/3, 한글날 10/9, 성탄절 12/25, 연말 휴장일 12/31)
    - 음력 공휴일·대체공휴일·선거일·임시공휴일 (2025~2030 KRX 테이블 + 선택적 holidays.KR 보조)
    """
    if target is None:
        d = now_kst().date()
    elif isinstance(target, datetime):
        d = target.date()
    else:
        d = target

    if d.weekday() >= 5:
        return "주말"

    fixed_name = KRX_FIXED_ANNUAL_HOLIDAYS.get((d.month, d.day))
    if fixed_name:
        return fixed_name

    iso = d.strftime("%Y-%m-%d")
    table_name = KRX_HOLIDAYS_BY_DATE.get(iso)
    if table_name:
        return table_name

    kr_cal = _get_optional_kr_holidays(d.year)
    if kr_cal is not None and d in kr_cal:
        return str(kr_cal.get(d) or "법정 공휴일")

    return ""


def is_krx_holiday(target: date | datetime | None = None) -> bool:
    """주어진 날짜가 한국 증시(KRX) 휴장일(주말·공휴일·근로자의 날·연말 휴장일)인지 반환합니다."""
    return bool(get_krx_holiday_reason(target))


def is_krx_business_day(target: date | datetime | None = None) -> bool:
    """주어진 날짜가 한국 증시(KRX) 정상 영업일(개장일)인지 반환합니다."""
    return not is_krx_holiday(target)


@dataclass(frozen=True)
class MarketSessionInfo:
    session: str        # "KRX_REGULAR" | "NXT_PRE" | "NXT_AFTER" | "CLOSED"
    exchange: str       # "KRX" | "NXT"
    tradable: bool
    is_nxt: bool
    order_type: str     # "market" | "limit"
    label: str


def get_market_session(
    current_dt: datetime | None = None,
    mode: str = "real",
    *,
    nxt_enabled: bool = True,
) -> MarketSessionInfo:
    """현재 시각과 모드(demo/real)·NXT 사용 여부에 따라 KRX 정규장 / NXT 프리·애프터마켓 세션을 판별합니다."""
    dt = current_dt or now_kst()
    holiday_reason = get_krx_holiday_reason(dt.date())
    if holiday_reason:
        lbl = "주말 휴장" if holiday_reason == "주말" else f"휴장일({holiday_reason})"
        return MarketSessionInfo("CLOSED", "KRX", False, False, "market", lbl)

    t = dt.time()
    if KRX_OPEN <= t <= KRX_CLOSE:
        return MarketSessionInfo("KRX_REGULAR", "KRX", True, False, "market", "KRX 정규장")

    if mode == "real" and nxt_enabled:
        if NXT_PRE_START <= t <= NXT_PRE_END:
            return MarketSessionInfo("NXT_PRE", "NXT", True, True, "limit", "NXT 프리마켓")
        if NXT_AFTER_START <= t <= NXT_AFTER_END:
            return MarketSessionInfo("NXT_AFTER", "NXT", True, True, "limit", "NXT 애프터마켓")

    return MarketSessionInfo("CLOSED", "KRX", False, False, "market", "장외 시간")


@dataclass
class RealtimeTick:
    code: str
    name: str
    current_price: int
    change_rate: float
    open_price: int
    high_price: int
    low_price: int
    prev_close: int
    volume: int
    trading_value_eok: float
    market_cap_eok: float
    quote_time: str
    exchange: str          # "KRX" | "NXT"
    source: str            # "ws" | "rest_fallback"
    received_at: float
    received_ts: str
    combined_trading_value_eok: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_ws_stream_line(raw_line: str, *, default_exchange: str = "KRX") -> tuple[str, list[RealtimeTick]]:
    """
    `kiwoomcli domestic streams trades --format jsonl` 의 1줄을 파싱합니다.
    반환값: (event_kind, ticks)
      - event_kind: "reg_ok" | "reg_err" | "real" | "ignore"
    """
    text = raw_line.strip()
    if not text or not text.startswith("{"):
        return "ignore", []
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return "ignore", []
    if not isinstance(payload, dict):
        return "ignore", []

    trnm = str(payload.get("trnm") or "").upper()
    if trnm == "REG":
        rc = payload.get("return_code")
        return ("reg_ok" if rc in (0, "0", None) else "reg_err"), []

    if trnm != "REAL":
        return "ignore", []

    items = payload.get("data")
    if not isinstance(items, list):
        return "ignore", []

    now_mono = time.monotonic()
    now_ts = now_kst().strftime("%H:%M:%S")
    ticks: list[RealtimeTick] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        ev_type = str(item.get("type") or item.get("event") or "").upper()
        if ev_type and ev_type != "0B":
            continue

        code = normalize_stock_code(item.get("code") or item.get("item"))
        if not code:
            continue

        # --named 형식("data")과 원시 FID 형식("values") 모두 지원
        vals = item.get("data") if isinstance(item.get("data"), dict) else item.get("values")
        if not isinstance(vals, dict):
            continue

        cur_prc = parse_abs_int(vals.get("현재가") if "현재가" in vals else vals.get("10"))
        if cur_prc <= 0:
            continue

        open_px = parse_abs_int(vals.get("시가") if "시가" in vals else vals.get("16"))
        high_px = parse_abs_int(vals.get("고가") if "고가" in vals else vals.get("17"))
        low_px = parse_abs_int(vals.get("저가") if "저가" in vals else vals.get("18"))
        chg_rt = parse_float(vals.get("등락율") if "등락율" in vals else vals.get("12"))
        vol = parse_abs_int(vals.get("누적거래량") if "누적거래량" in vals else vals.get("13"))
        # 키움 0B 누적거래대금(FID 14) 단위 = 백만원 -> 억원 환산 (/100)
        tv_m = parse_abs_int(vals.get("누적거래대금") if "누적거래대금" in vals else vals.get("14"))
        tv_eok = round(tv_m / 100.0, 2)
        mac_eok = float(parse_abs_int(vals.get("시가총액(억)") if "시가총액(억)" in vals else vals.get("311")))
        raw_q_time = vals.get("체결시간") if "체결시간" in vals else vals.get("20")
        q_time = format_hhmmss(raw_q_time)
        ex_raw = str(vals.get("거래소구분") or "").strip().upper()
        if "NXT" in ex_raw:
            exchange = "NXT"
        elif default_exchange == "NXT" and (is_nxt_window_timestamp(raw_q_time) or not raw_q_time):
            # 키움 0B 실시간 체결은 NXT 프리·애프터마켓 시간대 체결에도 거래소구분을 'KRX'로 내려주므로
            # 현재 세션이 NXT이고 체결시각이 NXT 운영 구간(08:00~08:50, 15:40~20:00)이면 'NXT'로 판별
            exchange = "NXT"
        else:
            exchange = "KRX"

        ticks.append(
            RealtimeTick(
                code=code,
                name="",
                current_price=cur_prc,
                change_rate=round(chg_rt, 2),
                open_price=open_px,
                high_price=max(high_px, cur_prc),
                low_price=low_px if low_px > 0 else cur_prc,
                prev_close=0,
                volume=vol,
                trading_value_eok=tv_eok,
                market_cap_eok=mac_eok,
                quote_time=q_time,
                exchange=exchange,
                source="ws",
                received_at=now_mono,
                received_ts=now_ts,
            )
        )

    return ("real", ticks) if ticks else ("ignore", [])


class RealtimeQuoteHub:
    """
    키움 실시간 WebSocket(0B 주식체결) 기반 공유 시세 허브.

    - `subscribe(codes, priority='high'|'normal')` / `unsubscribe(...)` / `set_subscriptions(...)`
    - 메모리 캐시(`get_latest`, `get_all_latest`) + 다중 콜백 브로드캐스트
    - 단절 시 지수 백오프 자동 재연결 + 연결 불가 시 REST API 자동 폴백
    """

    def __init__(
        self,
        *,
        profile: str = "실전계좌",
        mode: str = "real",
        nxt_enabled: bool = True,
        emit_interval_sec: float = 0.1,
        rest_fallback_enabled: bool = True,
        rest_interval_sec: float = 1.25,
        name_resolver: Callable[[str], str] | None = None,
    ) -> None:
        self._kiwoomcli = find_kiwoomcli()
        self._profile = profile if profile in ALLOWED_PROFILES else "실전계좌"
        self._mode = ALLOWED_PROFILES[self._profile]
        self._nxt_enabled = bool(nxt_enabled)
        self._emit_interval_sec = max(0.05, float(emit_interval_sec))
        self._rest_fallback_enabled = bool(rest_fallback_enabled)
        self._rest_interval_sec = max(1.0, float(rest_interval_sec))
        self._name_resolver = name_resolver

        self._lock = threading.RLock()
        self._high_codes: list[str] = []
        self._normal_codes: list[str] = []
        self._latest: dict[str, RealtimeTick] = {}
        self._last_emit_mono: dict[str, float] = {}
        self._combined_tv_baseline: dict[str, dict[str, Any]] = {}
        self._callbacks: list[Callable[[RealtimeTick], None]] = []
        self._connect_callbacks: list[Callable[[bool], None]] = []

        self._stop_event = threading.Event()
        self._resubscribe_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._proc: subprocess.Popen[str] | None = None

        # 연결 상태
        self._connected: bool = False
        self._has_connected_once: bool = False
        self._transport: str = "idle"  # "ws" | "rest_fallback" | "reconnecting" | "idle"
        self._reconnect_count: int = 0
        self._last_tick_at: str = ""
        self._last_error: str = ""
        self._last_rest_call_mono: float = 0.0
        self._subscribed_snapshot: tuple[str, ...] = ()

    # ==================== 공개 구독 및 조회 API ====================

    def _ordered_codes_locked(self) -> list[str]:
        ordered: list[str] = []
        seen: set[str] = set()
        for code in self._high_codes + self._normal_codes:
            if code and code not in seen:
                seen.add(code)
                ordered.append(code)
                if len(ordered) >= MAX_SUBSCRIBED_CODES:
                    break
        return ordered

    def _normalize_code_list(self, codes: Iterable[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in codes:
            c = normalize_stock_code(raw)
            if c and STOCK_CODE_RE.match(c) and c not in seen:
                seen.add(c)
                out.append(c)
        return out

    def subscribe(self, codes: Iterable[str], priority: str = "high") -> list[str]:
        """지정한 종목코드를 실시간 구독 목록에 추가합니다 (priority='high'|'normal')."""
        prio = "high" if priority == "high" else "normal"
        clean = self._normalize_code_list(codes)
        with self._lock:
            before = tuple(self._ordered_codes_locked())
            target = self._high_codes if prio == "high" else self._normal_codes
            other = self._normal_codes if prio == "high" else self._high_codes
            for c in clean:
                if prio == "high" and c in other:
                    other.remove(c)
                if c not in target and (prio == "high" or c not in other):
                    target.append(c)
            after = tuple(self._ordered_codes_locked())
        if set(after) != set(before):
            self._trigger_resubscribe()
        return list(after)

    def unsubscribe(self, codes: Iterable[str], priority: str | None = None) -> list[str]:
        """지정한 종목코드를 실시간 구독 목록에서 해제합니다."""
        clean_set = set(self._normalize_code_list(codes))
        with self._lock:
            before = tuple(self._ordered_codes_locked())
            if priority in (None, "high"):
                self._high_codes = [c for c in self._high_codes if c not in clean_set]
            if priority in (None, "normal"):
                self._normal_codes = [c for c in self._normal_codes if c not in clean_set]
            after = tuple(self._ordered_codes_locked())
        if set(after) != set(before):
            self._trigger_resubscribe()
        return list(after)

    def set_subscriptions(self, codes: Iterable[str], priority: str = "high") -> list[str]:
        """특정 우선순위 그룹('high' 또는 'normal')의 구독 종목 목록을 통째로 교체합니다."""
        prio = "high" if priority == "high" else "normal"
        clean = self._normalize_code_list(codes)
        with self._lock:
            before = tuple(self._ordered_codes_locked())
            if prio == "high":
                self._high_codes = clean
                high_set = set(clean)
                self._normal_codes = [c for c in self._normal_codes if c not in high_set]
            else:
                high_set = set(self._high_codes)
                self._normal_codes = [c for c in clean if c not in high_set]
            after = tuple(self._ordered_codes_locked())
        if set(after) != set(before):
            self._trigger_resubscribe()
        return list(after)

    def register_callback(self, callback: Callable[[RealtimeTick], None]) -> Callable[[], None]:
        """실시간 시세 수신 콜백을 등록하고 해제 함수를 반환합니다."""
        with self._lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

        def _unregister() -> None:
            with self._lock:
                if callback in self._callbacks:
                    self._callbacks.remove(callback)

        return _unregister

    def register_connect_callback(self, callback: Callable[[bool], None]) -> Callable[[], None]:
        """WebSocket 연결/재연결 완료 시 호출할 콜백(is_reconnect: bool)을 등록합니다."""
        with self._lock:
            if callback not in self._connect_callbacks:
                self._connect_callbacks.append(callback)

        def _unregister() -> None:
            with self._lock:
                if callback in self._connect_callbacks:
                    self._connect_callbacks.remove(callback)

        return _unregister

    def _fire_connect_callbacks(self, is_reconnect: bool) -> None:
        with self._lock:
            cbs = list(self._connect_callbacks)
        if not cbs:
            return

        def _runner() -> None:
            for cb in cbs:
                try:
                    cb(is_reconnect)
                except Exception as exc:
                    logger.warning("실시간 WebSocket 연결 콜백 오류: %s", exc)

        threading.Thread(target=_runner, name="RealtimeHubConnectCB", daemon=True).start()

    def get_latest(self, code: str) -> RealtimeTick | None:
        clean = normalize_stock_code(code)
        with self._lock:
            return self._latest.get(clean)

    def get_all_latest(self) -> dict[str, RealtimeTick]:
        with self._lock:
            return dict(self._latest)

    def update_combined_tv_baselines(self, combined_map: dict[str, float]) -> None:
        """
        ka10095(_AL 통합) 조회로 확보한 KRX+NXT 합산 누적 거래대금(억원)을 기준선으로 등록합니다.
        실시간 0B WebSocket 틱(KRX 단독 누적)이 들어와도 NXT 누적분을 보존·가산하여
        통합 거래대금이 KRX 단독으로 되돌아가지 않고 실시간으로 정확히 증가하도록 유지합니다.
        """
        today_str = now_kst().strftime("%Y-%m-%d")
        with self._lock:
            for raw_code, raw_eok in combined_map.items():
                code = normalize_stock_code(raw_code)
                al_eok = round(float(raw_eok or 0.0), 1)
                if not code or al_eok <= 0:
                    continue
                latest = self._latest.get(code)
                krx_now = (
                    float(latest.trading_value_eok)
                    if (latest is not None and latest.exchange == "KRX" and latest.trading_value_eok > 0)
                    else 0.0
                )
                nxt_offset = max(0.0, round(al_eok - krx_now, 1)) if krx_now > 0 else 0.0
                self._combined_tv_baseline[code] = {
                    "date": today_str,
                    "al_eok": al_eok,
                    "krx_base_eok": krx_now,
                    "nxt_offset_eok": nxt_offset,
                }
                if latest is not None:
                    latest.combined_trading_value_eok = max(
                        al_eok,
                        float(latest.combined_trading_value_eok or 0.0),
                        float(latest.trading_value_eok or 0.0),
                    )

    def get_combined_tv_eok(self, code: str, fallback_eok: float = 0.0) -> float:
        """해당 종목의 최신 KRX+NXT 통합 누적 거래대금(억원)을 반환합니다."""
        clean = normalize_stock_code(code)
        today_str = now_kst().strftime("%Y-%m-%d")
        with self._lock:
            base = self._combined_tv_baseline.get(clean)
            if base is not None and base.get("date") != today_str:
                self._combined_tv_baseline.pop(clean, None)
                base = None
            latest = self._latest.get(clean)
            live_tv = float(latest.trading_value_eok) if (latest is not None and latest.trading_value_eok > 0) else 0.0
            if base is None:
                return round(max(float(fallback_eok or 0.0), live_tv), 1)

            al_eok = float(base.get("al_eok") or 0.0)
            if latest is None or live_tv <= 0:
                return round(max(al_eok, float(fallback_eok or 0.0)), 1)

            if latest.exchange == "NXT":
                krx_base = float(base.get("krx_base_eok") or 0.0)
                nxt_off = max(float(base.get("nxt_offset_eok") or 0.0), live_tv)
                base["nxt_offset_eok"] = nxt_off
                return round(max(al_eok, krx_base + nxt_off, float(fallback_eok or 0.0)), 1)

            # KRX 틱: 기준 KRX 시점 대비 증가분(또는 보정된 NXT 오프셋 + 현재 KRX)을 합산
            krx_base = float(base.get("krx_base_eok") or 0.0)
            if krx_base <= 0:
                base["krx_base_eok"] = live_tv
                base["nxt_offset_eok"] = max(0.0, round(al_eok - live_tv, 1))
                return round(max(al_eok, live_tv, float(fallback_eok or 0.0)), 1)

            nxt_off = float(base.get("nxt_offset_eok") or 0.0)
            return round(max(al_eok, live_tv + nxt_off, float(fallback_eok or 0.0)), 1)

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            session = get_market_session(now_kst(), self._mode, nxt_enabled=self._nxt_enabled)
            return {
                "connected": self._connected,
                "transport": self._transport,
                "profile": self._profile,
                "mode": self._mode,
                "nxt_enabled": self._nxt_enabled,
                "session": session.session,
                "session_label": session.label,
                "exchange": session.exchange,
                "tradable": session.tradable,
                "is_nxt": session.is_nxt,
                "subscribed_high": len(self._high_codes),
                "subscribed_normal": len(self._normal_codes),
                "subscribed_total": len(self._ordered_codes_locked()),
                "last_tick_at": self._last_tick_at,
                "reconnect_count": self._reconnect_count,
                "last_error": self._last_error,
            }

    def reconfigure(
        self,
        *,
        profile: str,
        mode: str | None = None,
        nxt_enabled: bool | None = None,
    ) -> None:
        """계좌 프로필(모의/실전) 또는 NXT 사용 여부 변경 시 실시간 WebSocket 연결을 재시작합니다."""
        if profile not in ALLOWED_PROFILES:
            raise ValueError(f"허용되지 않은 프로필: {profile}")
        resolved_mode = ALLOWED_PROFILES[profile]
        with self._lock:
            new_nxt = self._nxt_enabled if nxt_enabled is None else bool(nxt_enabled)
            if self._profile == profile and self._mode == resolved_mode and self._nxt_enabled == new_nxt:
                return
            profile_changed = (self._profile != profile) or (self._mode != resolved_mode)
            self._profile = profile
            self._mode = resolved_mode
            self._nxt_enabled = new_nxt
            self._connected = False
            self._last_error = ""
            if profile_changed:
                self._latest.clear()
        self._trigger_resubscribe()

    def start(self) -> None:
        with self._lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            self._stop_event.clear()
            self._resubscribe_event.clear()
            self._worker_thread = threading.Thread(
                target=self._run_loop,
                name="RealtimeQuoteHub",
                daemon=True,
            )
            self._worker_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._resubscribe_event.set()
        self._terminate_proc()
        t = self._worker_thread
        if t is not None and t.is_alive():
            t.join(timeout=3.0)
        with self._lock:
            self._connected = False
            self._transport = "idle"
            self._worker_thread = None

    # ==================== 내부 WebSocket / REST 폴백 엔진 ====================

    def _trigger_resubscribe(self) -> None:
        self._resubscribe_event.set()
        self._terminate_proc()

    def _terminate_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except Exception:
                pass

    def _dispatch_tick(self, tick: RealtimeTick) -> None:
        """메모리 캐시 갱신 후 등록된 콜백으로 브로드캐스트합니다 (가격/고가 변동은 즉시, 동일가는 0.1초 스로틀)."""
        with self._lock:
            prev = self._latest.get(tick.code)
            if not tick.name:
                if prev and prev.name:
                    tick.name = prev.name
                elif self._name_resolver is not None:
                    try:
                        tick.name = self._name_resolver(tick.code) or ""
                    except Exception:
                        pass

            # 당일 고가 단조 유지(같은 날 스트림에서 고가가 누락될 경우 대비)
            if prev is not None and prev.high_price > tick.high_price and prev.received_ts[:2] <= tick.received_ts[:2]:
                tick.high_price = max(tick.high_price, prev.high_price)

            price_changed = (prev is None) or (prev.current_price != tick.current_price) or (prev.high_price != tick.high_price)
            last_emit = self._last_emit_mono.get(tick.code, 0.0)
            now_mono = tick.received_at

            self._latest[tick.code] = tick
            self._last_tick_at = tick.received_ts

            # 통합(KRX+NXT) 누적 거래대금 실시간 계산·동기화
            today_str = now_kst().strftime("%Y-%m-%d")
            base = self._combined_tv_baseline.get(tick.code)
            if base is not None and base.get("date") != today_str:
                self._combined_tv_baseline.pop(tick.code, None)
                base = None
            if base is not None:
                al_eok = float(base.get("al_eok") or 0.0)
                if tick.exchange == "NXT" and tick.trading_value_eok > 0:
                    nxt_off = max(float(base.get("nxt_offset_eok") or 0.0), float(tick.trading_value_eok))
                    base["nxt_offset_eok"] = nxt_off
                    tick.combined_trading_value_eok = round(max(al_eok, float(base.get("krx_base_eok") or 0.0) + nxt_off), 1)
                elif tick.trading_value_eok > 0:
                    krx_base = float(base.get("krx_base_eok") or 0.0)
                    if krx_base <= 0:
                        base["krx_base_eok"] = float(tick.trading_value_eok)
                        base["nxt_offset_eok"] = max(0.0, round(al_eok - float(tick.trading_value_eok), 1))
                        tick.combined_trading_value_eok = round(max(al_eok, float(tick.trading_value_eok)), 1)
                    else:
                        nxt_off = float(base.get("nxt_offset_eok") or 0.0)
                        tick.combined_trading_value_eok = round(max(al_eok, float(tick.trading_value_eok) + nxt_off), 1)
                else:
                    tick.combined_trading_value_eok = round(al_eok, 1)
            else:
                tick.combined_trading_value_eok = round(float(tick.trading_value_eok or 0.0), 1)

            if not price_changed and (now_mono - last_emit) < self._emit_interval_sec:
                return
            self._last_emit_mono[tick.code] = now_mono
            callbacks = list(self._callbacks)

        for cb in callbacks:
            try:
                cb(tick)
            except Exception as exc:
                logger.warning("실시간 시세 콜백 오류(%s): %s", tick.code, exc)

    def _run_watchlist_info_batch(self, formatted_codes: list[str], profile: str) -> list[dict[str, Any]]:
        """ka10095(watchlist-info) 배치 호출로 여러 종목의 실시간 KRX/NXT 시세를 1회 호출로 조회합니다."""
        if not formatted_codes:
            return []
        gap = time.monotonic() - self._last_rest_call_mono
        if gap < self._rest_interval_sec:
            if self._stop_event.wait(self._rest_interval_sec - gap):
                return []

        cmd = [
            self._kiwoomcli,
            "domestic",
            "stocks",
            "watchlist-info",
            "--codes",
            "|".join(formatted_codes),
            "--profile",
            profile,
            "--format",
            "json",
        ]
        try:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                env=build_safe_env(),
                check=False,
            )
        except Exception as exc:
            self._last_rest_call_mono = time.monotonic()
            with self._lock:
                self._last_error = f"REST 배치 폴백 오류: {exc}"
            return []

        self._last_rest_call_mono = time.monotonic()
        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        combined = f"{stderr}\n{stdout}".lower()
        if completed.returncode != 0:
            if "429" in combined or "유량" in combined:
                self._stop_event.wait(4.0)
            return []
        try:
            data = json.loads(stdout)
        except Exception:
            return []
        rows = data.get("atn_stk_infr") if isinstance(data, dict) else None
        return rows if isinstance(rows, list) else []

    def _poll_rest_fallback_once(self, codes: list[str], profile: str, default_exchange: str) -> None:
        """
        WebSocket 연결 불가/재연결 대기 중 high 우선순위 종목을 REST API로 안전 폴백 조회합니다.
        - NXT 시간대(프리마켓 08:00~08:50 / 애프터마켓 15:40~20:00, 실전 모드):
          ka10095 배치 조회(<CODE>_NX 우선 -> 미제공 종목만 <CODE>_AL)로 실제 NXT 현재가를 1~2회 호출로 즉시 수신합니다.
        - 정규장(KRX):
          ka10095 배치 조회로 전체 종목을 1회 호출로 수신(실패 시 기존 단건 quotes price 폴백)합니다.
        """
        if not self._rest_fallback_enabled or not codes:
            return
        with self._lock:
            self._transport = "rest_fallback"

        dispatched_codes: set[str] = set()

        def _dispatch_ka10095_row(row: dict[str, Any], resolved_ex: str) -> bool:
            raw_cd = str(row.get("stk_cd") or "").strip().upper()
            base_cd = normalize_stock_code(raw_cd.split("_")[0])
            if not base_cd:
                return False
            cur_prc = parse_abs_int(row.get("cur_prc"))
            if cur_prc <= 0:
                return False
            high_px = max(parse_abs_int(row.get("high_pric")), cur_prc)
            low_px = parse_abs_int(row.get("low_pric")) or cur_prc
            open_px = parse_abs_int(row.get("open_pric"))
            prev_close = parse_abs_int(row.get("base_pric"))
            chg_rt = parse_float(row.get("flu_rt"))
            tv_m = parse_abs_int(row.get("trde_prica"))
            vol = parse_abs_int(row.get("trde_qty"))
            name = str(row.get("stk_nm") or "").strip()
            raw_tm = row.get("cntr_tm")
            q_time = format_hhmmss(raw_tm)

            tick = RealtimeTick(
                code=base_cd,
                name=name,
                current_price=cur_prc,
                change_rate=round(chg_rt, 2),
                open_price=open_px,
                high_price=high_px,
                low_price=low_px,
                prev_close=prev_close,
                volume=vol,
                trading_value_eok=round(tv_m / 100.0, 2),
                market_cap_eok=0.0,
                quote_time=q_time,
                exchange=resolved_ex,
                source="rest_fallback",
                received_at=time.monotonic(),
                received_ts=now_kst().strftime("%H:%M:%S"),
            )
            self._dispatch_tick(tick)
            dispatched_codes.add(base_cd)
            return True

        # 1) 실전 모드 NXT 프리/애프터마켓: ka10095 <CODE>_NX 배치 우선 조회 -> 누락분만 <CODE>_AL 조회
        if self._mode == "real" and default_exchange == "NXT":
            for start in range(0, len(codes), 40):
                if self._stop_event.is_set() or self._resubscribe_event.is_set():
                    return
                chunk = codes[start : start + 40]
                nx_rows = self._run_watchlist_info_batch([f"{c}_NX" for c in chunk], profile)
                for row in nx_rows:
                    if isinstance(row, dict):
                        _dispatch_ka10095_row(row, "NXT")

                missing = [c for c in chunk if c not in dispatched_codes]
                if missing and not self._stop_event.is_set() and not self._resubscribe_event.is_set():
                    al_rows = self._run_watchlist_info_batch([f"{c}_AL" for c in missing], profile)
                    for row in al_rows:
                        if not isinstance(row, dict):
                            continue
                        raw_tm = row.get("cntr_tm")
                        ex_tag = "NXT" if is_nxt_trade_timestamp(raw_tm) else "KRX"
                        _dispatch_ka10095_row(row, ex_tag)
            if dispatched_codes:
                return
        elif self._mode == "real":
            # 2) 실전 정규장(KRX): ka10095 배치 1회 호출로 모든 감시 종목 즉시 수신
            for start in range(0, len(codes), 40):
                if self._stop_event.is_set() or self._resubscribe_event.is_set():
                    return
                chunk = codes[start : start + 40]
                krx_rows = self._run_watchlist_info_batch(chunk, profile)
                for row in krx_rows:
                    if isinstance(row, dict):
                        _dispatch_ka10095_row(row, "KRX")
            if dispatched_codes:
                return

        # 3) 최후 수단 단건 quotes price 폴백 (배치 미지원/모의계좌/실패 시)
        for code in codes:
            if code in dispatched_codes:
                continue
            if self._stop_event.is_set() or self._resubscribe_event.is_set():
                return
            gap = time.monotonic() - self._last_rest_call_mono
            if gap < self._rest_interval_sec:
                if self._stop_event.wait(self._rest_interval_sec - gap):
                    return

            cmd = [
                self._kiwoomcli,
                "domestic",
                "quotes",
                "price",
                "--code",
                code,
                "--profile",
                profile,
                "--format",
                "json",
            ]
            try:
                completed = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                    env=build_safe_env(),
                    check=False,
                )
            except Exception as exc:
                self._last_rest_call_mono = time.monotonic()
                with self._lock:
                    self._last_error = f"REST 폴백 오류({code}): {exc}"
                continue

            self._last_rest_call_mono = time.monotonic()
            stdout = (completed.stdout or "").strip()
            stderr = (completed.stderr or "").strip()
            combined = f"{stderr}\n{stdout}".lower()
            if completed.returncode != 0:
                if "429" in combined or "유량" in combined:
                    self._stop_event.wait(4.0)
                continue

            try:
                data = json.loads(stdout)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue

            cur_prc = parse_abs_int(data.get("cur_prc"))
            if cur_prc <= 0:
                continue
            high_px = max(parse_abs_int(data.get("high_pric")), cur_prc)
            low_px = parse_abs_int(data.get("low_pric")) or cur_prc
            open_px = parse_abs_int(data.get("open_pric"))
            prev_close = parse_abs_int(data.get("pred_close_pric"))
            chg_rt = parse_float(data.get("flu_rt"))
            tv_m = parse_abs_int(data.get("trde_prica"))
            vol = parse_abs_int(data.get("trde_qty"))
            name = str(data.get("stk_nm") or "").strip()
            raw_tm = data.get("tm")
            q_time = format_hhmmss(raw_tm)
            resolved_ex = (
                "NXT"
                if (default_exchange == "NXT" and is_nxt_trade_timestamp(raw_tm))
                else "KRX"
            )

            tick = RealtimeTick(
                code=code,
                name=name,
                current_price=cur_prc,
                change_rate=round(chg_rt, 2),
                open_price=open_px,
                high_price=high_px,
                low_price=low_px,
                prev_close=prev_close,
                volume=vol,
                trading_value_eok=round(tv_m / 100.0, 2),
                market_cap_eok=0.0,
                quote_time=q_time,
                exchange=resolved_ex,
                source="rest_fallback",
                received_at=time.monotonic(),
                received_ts=now_kst().strftime("%H:%M:%S"),
            )
            self._dispatch_tick(tick)

    def _run_loop(self) -> None:
        backoff_steps = [1.0, 2.0, 4.0, 8.0, 15.0, 30.0]
        backoff_idx = 0

        while not self._stop_event.is_set():
            self._resubscribe_event.clear()

            with self._lock:
                codes = self._ordered_codes_locked()
                high_codes = list(self._high_codes)
                profile = self._profile
                mode = self._mode
                nxt_on = self._nxt_enabled

            if not codes:
                with self._lock:
                    self._connected = False
                    self._transport = "idle"
                    self._subscribed_snapshot = ()
                self._resubscribe_event.wait(timeout=2.0)
                continue

            session = get_market_session(now_kst(), mode, nxt_enabled=nxt_on)
            if not session.tradable:
                with self._lock:
                    self._connected = False
                    self._transport = "idle"
                    self._last_error = ""
                # 장외 시간에는 WebSocket을 과도하게 재시도하지 않고 10초마다 장 시작 여부 점검
                self._resubscribe_event.wait(timeout=10.0)
                continue

            codes_csv = ",".join(codes)
            cmd = [
                self._kiwoomcli,
                "domestic",
                "streams",
                "trades",
                "--codes",
                codes_csv,
                "--watch",
                "--named",
                "--profile",
                profile,
                "--format",
                "jsonl",
            ]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=build_safe_env(),
                    creationflags=creationflags,
                )
            except Exception as exc:
                with self._lock:
                    self._connected = False
                    self._transport = "reconnecting"
                    self._last_error = f"WebSocket 실행 실패: {exc}"
                    self._reconnect_count += 1
                self._poll_rest_fallback_once(high_codes or codes[:10], profile, session.exchange)
                wait_sec = backoff_steps[min(backoff_idx, len(backoff_steps) - 1)]
                backoff_idx = min(backoff_idx + 1, len(backoff_steps) - 1)
                self._resubscribe_event.wait(timeout=wait_sec)
                continue

            with self._lock:
                self._proc = proc
                self._subscribed_snapshot = tuple(codes)

            received_reg_ok = False
            try:
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    if self._stop_event.is_set() or self._resubscribe_event.is_set():
                        break
                    cur_session = get_market_session(now_kst(), mode, nxt_enabled=nxt_on)
                    ev_kind, ticks = parse_ws_stream_line(raw_line, default_exchange=cur_session.exchange)
                    if ev_kind == "reg_ok":
                        is_reconn = False
                        fire_cb = False
                        if not received_reg_ok:
                            received_reg_ok = True
                            backoff_idx = 0
                            with self._lock:
                                is_reconn = self._has_connected_once
                                self._has_connected_once = True
                                self._connected = True
                                self._transport = "ws"
                                self._last_error = ""
                            fire_cb = True
                        if fire_cb:
                            self._fire_connect_callbacks(is_reconn)
                    elif ev_kind == "reg_err":
                        with self._lock:
                            self._connected = False
                            self._last_error = "실시간 종목 등록(REG) 실패"
                        break
                    elif ev_kind == "real":
                        if not received_reg_ok:
                            received_reg_ok = True
                            backoff_idx = 0
                            with self._lock:
                                is_reconn = self._has_connected_once
                                self._has_connected_once = True
                                self._connected = True
                                self._transport = "ws"
                                self._last_error = ""
                            self._fire_connect_callbacks(is_reconn)
                        for tick in ticks:
                            self._dispatch_tick(tick)
            except Exception as exc:
                with self._lock:
                    self._last_error = f"WebSocket 수신 오류: {exc}"
            finally:
                stderr_tail = ""
                try:
                    if proc.stderr is not None and proc.poll() is not None:
                        stderr_tail = (proc.stderr.read() or "").strip()[:240]
                except Exception:
                    pass
                self._terminate_proc()

            if self._stop_event.is_set():
                break

            # 구독 변경/프로필 변경으로 인한 정상 재구독이면 지체 없이 즉시 재연결 (0.4초 디바운스)
            if self._resubscribe_event.is_set():
                self._stop_event.wait(0.4)
                continue

            # 예기치 않은 단절: 지수 백오프 + REST 폴백 1회 수행 후 재연결
            with self._lock:
                self._connected = False
                self._transport = "reconnecting"
                self._reconnect_count += 1
                if stderr_tail:
                    self._last_error = stderr_tail
                elif not received_reg_ok:
                    self._last_error = "WebSocket 연결이 종료되어 재연결 중입니다."

            # 예기치 않은 단절: 지수 백오프 대기 중에도 2.5초마다 ka10095 배치 REST 폴백으로
            # NXT/KRX 실시간 현재가 감시(익절·본절·손절·매수)가 절대 끊기지 않도록 유지
            wait_sec = backoff_steps[min(backoff_idx, len(backoff_steps) - 1)]
            backoff_idx = min(backoff_idx + 1, len(backoff_steps) - 1)
            deadline = time.monotonic() + wait_sec
            while not self._stop_event.is_set() and not self._resubscribe_event.is_set():
                cur_sess = get_market_session(now_kst(), mode, nxt_enabled=nxt_on)
                if not cur_sess.tradable:
                    break
                self._poll_rest_fallback_once(high_codes or codes[:10], profile, cur_sess.exchange)
                remain = deadline - time.monotonic()
                if remain <= 0:
                    break
                if self._resubscribe_event.wait(timeout=min(2.5, remain)):
                    break
