"""
J존 자동매매 컨트롤러 — 로컬 웹 컨트롤 패널 서버 (http://localhost:8001).

안전 원칙:
- 반드시 `--profile 모의계좌` (demo / mockapi.kiwoom.com)만 사용합니다. 실전계좌 조회·실행은 원천 차단합니다.
- 기존 `fzone_auto_bot.py`의 매매 규칙 및 `fzone_watchlist.json`은 임의로 변경하지 않습니다.
- 서버 시작 시 자동매매 봇을 자동 실행하지 않으며, 사용자가 [▶ 봇 실행]을 누를 때만 시작합니다.
- 기존 `Market_Dashboard`(포트 8000)와 충돌하지 않도록 포트 8001에서 독립 실행됩니다.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from dashboard_module import (
    DashboardActiveRequest,
    DashboardAddFixedSectorRequest,
    DashboardAddStockRequest,
    DashboardAddToJzoneRequest,
    DashboardCreateCustomSectorRequest,
    DashboardDisplayLimitRequest,
    DashboardLockSectorsRequest,
    DashboardMinTradingValueRequest,
    DashboardPinThemeRequest,
    DashboardRenameThemeRequest,
    DashboardStockMemoRequest,
    MarketDashboardService,
    load_dashboard_config,
)
from market_extra_module import MarketExtraService
from realtime_hub import (
    ALLOWED_PROFILES,
    DEFAULT_MAX_BUY_SLOTS,
    MAX_MAX_BUY_SLOTS,
    MIN_MAX_BUY_SLOTS,
    RealtimeQuoteHub,
    RealtimeTick,
    get_krx_holiday_reason,
    get_market_session,
    is_krx_business_day,
    is_krx_holiday,
    is_nxt_trade_timestamp,
    load_trading_config,
    normalize_max_slots,
    save_trading_config,
)
from telegram_notifier import (
    format_mode_prefix,
    get_public_telegram_config,
    load_telegram_config,
    mark_daily_summary_sent,
    save_telegram_config,
    send_telegram_async,
    send_telegram_sync,
)
from updater import (
    apply_update,
    check_for_updates,
    get_local_version,
    schedule_server_restart,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("fzone_controller")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "control_static"
BOT_SCRIPT_PATH = BASE_DIR / "fzone_auto_bot.py"
WATCHLIST_PATH = BASE_DIR / "fzone_watchlist.json"
NZONE_WATCHLIST_PATH = BASE_DIR / "nzone_watchlist.json"
STATE_PATH = BASE_DIR / "fzone_state.json"
TEST_STATE_PATH = BASE_DIR / "fzone_state_test.json"
LOG_PATH = BASE_DIR / "fzone_log.txt"
HISTORY_PATH = BASE_DIR / "fzone_history.json"
DAILY_PNL_PATH = BASE_DIR / "fzone_daily_pnl.json"
SCANNER_CONFIG_PATH = BASE_DIR / "fzone_scanner_config.json"
NZONE_SCANNER_CONFIG_PATH = BASE_DIR / "nzone_scanner_config.json"
PID_FILE_PATH = BASE_DIR / ".fzone_bot.pid"
LOCK_FILE_PATH = BASE_DIR / ".fzone_bot.lock"
VENV_PYTHON_PATH = BASE_DIR / ".venv" / "Scripts" / "python.exe"

# 기본 계좌 프로필 상수 (실전계좌 중심 운영)
ALLOWED_PROFILE = "실전계좌"
EXCHANGE = "KRX"
KST = timezone(timedelta(hours=9))
WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]

USABLE_CASH_RATIO = 0.95
RESERVE_CASH_RATIO = 0.05
MAX_BUY_SLOTS = DEFAULT_MAX_BUY_SLOTS
TEST_VIRTUAL_CAPITAL_KRW = 10_000_000  # 연습 모드(TEST_MODE=True) 전용 가상 기준 자금 (1,000만 원)
BUY_WEIGHT_B1 = 0.45
BUY_WEIGHT_B2 = 0.45
B1_RATE = 0.91
B2_RATE = 0.89
B3_RATE = 0.87
N1_RATE = 0.97
N2_RATE = 0.94
N3_RATE = 0.91
N4_RATE = 0.88
REBOUND_TRIGGER_RATE = 1.04
MAX_WATCH_BUSINESS_DAYS = 3
ALLOCATION_STATE_KEY = "_daily_allocation"

# 키움 모의투자 429 유량 보호 설정
CLI_CALL_MIN_INTERVAL_SEC = 1.25
AUTO_REFRESH_MIN_INTERVAL_SEC = 12.0
BOT_STATE_FRESH_SEC = 25.0
ACCOUNT_CACHE_TTL_SEC = 15.0
CALENDAR_CACHE_TTL_SEC = 60.0
STOCK_MASTER_TTL_SEC = 3600.0
CLI_TIMEOUT_SEC = 20.0

STOCK_CODE_RE = re.compile(r"^[0-9A-Za-z]{6}$")
TEST_MODE_RE = re.compile(r"^(TEST_MODE\s*:\s*bool\s*=\s*)(True|False)(.*)$", re.MULTILINE)


class ToggleTestModeRequest(BaseModel):
    test_mode: bool


class AddWatchlistRequest(BaseModel):
    query: str
    confirmed_date: str | None = None
    zone: str = "J"  # "J" (J존) | "N" (N존)


class ScannerConfigRequest(BaseModel):
    min_market_cap_jo: float = 1.0
    min_change_rate: float = 5.0
    min_trading_value_eok: float = 1500.0
    require_20d_high: bool = False
    require_above_ma20: bool = True
    max_stocks: int = 5
    auto_scan_enabled: bool = True
    auto_scan_time: str = "15:35"


class NzoneScannerConfigRequest(BaseModel):
    min_market_cap_eok: float = 1500.0
    min_change_rate: float = 15.0
    min_trading_value_eok: float = 1000.0
    require_above_ma20: bool = True
    max_stocks: int = 5
    auto_scan_enabled: bool = True
    auto_scan_time: str = "15:35"


class ScannerScanRequest(BaseModel):
    auto_add: bool = False


class ScannerAddRequest(BaseModel):
    code: str | None = None
    codes: list[str] | None = None
    auto_fill: bool = False


class TradingConfigRequest(BaseModel):
    profile: str
    real_max_per_stock_krw: int | None = 0
    max_slots: int | None = None
    nxt_enabled: bool = True
    nxt_premarket_ref_high_enabled: bool = False
    pyramid_mode_enabled: bool | None = None
    jzone_enabled: bool | None = None
    nzone_enabled: bool | None = None
    confirmed_real: bool = False


class RealtimeSubscribeRequest(BaseModel):
    codes: list[str]
    priority: str = "normal"


class TelegramConfigRequest(BaseModel):
    enabled: bool = False
    bot_token: str | None = None
    chat_id: str = ""


class TelegramTestRequest(BaseModel):
    bot_token: str | None = None
    chat_id: str | None = None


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


KIWOOMCLI_BIN = find_kiwoomcli()


def build_safe_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("KIWOOM_MODE", None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def normalize_name(text: str) -> str:
    return re.sub(r"[\s/_-]+", "", str(text or "")).lower()


def normalize_stock_code(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if "_" in text:
        text = text.split("_", 1)[0]
    if len(text) == 7 and text.startswith("A"):
        text = text[1:]
    return text


def parse_signed_int(value: Any) -> int:
    if value is None:
        return 0
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    try:
        return int(text)
    except ValueError:
        try:
            return int(round(float(text)))
        except ValueError:
            return 0


def parse_abs_int(value: Any) -> int:
    """키움 API 시세 문자열의 부호('+', '-') 및 콤마를 제거하고 반드시 절댓값(abs(int))으로 변환합니다."""
    if value is None:
        return 0
    text = str(value).strip().replace(",", "").replace("+", "").replace("-", "").replace(" ", "")
    if not text:
        return 0
    try:
        return abs(int(text))
    except ValueError:
        try:
            return abs(int(round(float(text))))
        except ValueError:
            return 0


def parse_float(value: Any) -> float:
    if value is None:
        return 0.0
    text = str(value).strip().replace(",", "").replace("%", "")
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def get_krx_tick_size(price: int | float | Decimal) -> int:
    """현행 KRX 주식 호가 단위(2023-01-25 개정 기준)를 반환합니다."""
    p = Decimal(str(price))
    if p < Decimal("2000"):
        return 1
    if p < Decimal("5000"):
        return 5
    if p < Decimal("20000"):
        return 10
    if p < Decimal("50000"):
        return 50
    if p < Decimal("200000"):
        return 100
    if p < Decimal("500000"):
        return 500
    return 1000


def adjust_to_krx_tick(raw_price: float | Decimal) -> int:
    """계산된 가격을 가장 가까운 유효 KRX 호가 단위로 보정합니다."""
    dec_price = Decimal(str(raw_price))
    if dec_price <= 0:
        return 0
    tick = Decimal(get_krx_tick_size(dec_price))
    rounded = (dec_price / tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * tick
    new_tick = Decimal(get_krx_tick_size(rounded))
    if new_tick != tick:
        rounded = (rounded / new_tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * new_tick
    return int(rounded)


def calculate_jzone_levels(ref_high: int) -> tuple[int, int, int]:
    """기준 고점(ref_high)으로부터 KRX 호가 보정된 (J1 -9%, J2 -11%, J3 -13%) 가격을 계산합니다."""
    if ref_high <= 0:
        return 0, 0, 0
    ref_dec = Decimal(ref_high)
    b1 = adjust_to_krx_tick(ref_dec * Decimal(str(B1_RATE)))
    b2 = adjust_to_krx_tick(ref_dec * Decimal(str(B2_RATE)))
    b3 = adjust_to_krx_tick(ref_dec * Decimal(str(B3_RATE)))
    return b1, b2, b3


def calculate_nzone_levels(ref_high: int) -> tuple[int, int, int, int]:
    """포착일 고정 고점(ref_high)으로부터 KRX 호가 보정된 (N1 -3%, N2 -6%, N3 -9%, N4 -12%) 가격을 계산합니다."""
    if ref_high <= 0:
        return 0, 0, 0, 0
    ref_dec = Decimal(ref_high)
    n1 = adjust_to_krx_tick(ref_dec * Decimal(str(N1_RATE)))
    n2 = adjust_to_krx_tick(ref_dec * Decimal(str(N2_RATE)))
    n3 = adjust_to_krx_tick(ref_dec * Decimal(str(N3_RATE)))
    n4 = adjust_to_krx_tick(ref_dec * Decimal(str(N4_RATE)))
    return n1, n2, n3, n4


def make_zone_state_key(code: str, zone: str = "J") -> str:
    clean = normalize_stock_code(code)
    return f"N:{clean}" if str(zone or "J").upper() == "N" else clean


def apply_jzone_quote_update(
    existing_state: dict[str, Any] | None,
    *,
    code: str,
    name: str,
    confirmed_date: str,
    current_price: int,
    intraday_high: int,
    today_str: str,
) -> tuple[dict[str, Any], list[str]]:
    """
    fzone_auto_bot.py의 update_fzone_state()와 동일한 규칙으로 단일 종목의
    기준고점(ref_high), J1(-9%), J2(-11%), J3(-13%)을 갱신합니다.
    - 보유 중(holding_qty > 0): entry_b3 손절선 고정, ref_high 및 J1/J2/J3 변경 금지.
    - 미보유(holding_qty == 0): 당일 고가 갱신 시 ref_high 즉시 갱신 및 KRX 호가 J1/J2/J3 재계산
      (기존 +4% 반등 재설정 로직과 충돌하지 않도록 rebound_reset_active 유지).
    """
    st: dict[str, Any] = {
        "code": code,
        "name": name,
        "confirmed_date": confirmed_date,
        "active": True,
        "closed_reason": "",
        "last_trade_date": "",
        "day_high_seen": 0,
        "ref_high": 0,
        "pullback_low": 0,
        "in_rebound": False,
        "rebound_high": 0,
        "rebound_reset_active": False,
        "b1_price": 0,
        "b2_price": 0,
        "b3_price": 0,
        "last_price": 0,
        "b1_armed": False,
        "b1_done": False,
        "b2_done": False,
        "last_buy_price": 0,
        "last_buy_at": "",
        "entry_b3": 0,
        "total_bought_qty": 0,
        "holding_qty": 0,
        "invested_amount": 0.0,
        "avg_price": 0.0,
        "tp_stage": 0,
        "tp1_done": False,
        "tp2_done": False,
        "tp3_done": False,
        "ma20_checked_date": "",
        "expired_hold_only": False,
    }
    if isinstance(existing_state, dict):
        st.update(existing_state)
    st["code"] = code
    if name:
        st["name"] = name
    if confirmed_date:
        st["confirmed_date"] = confirmed_date

    events: list[str] = []
    effective_day_high = max(intraday_high, current_price)
    holding_qty = parse_signed_int(st.get("holding_qty"))
    b1_done = bool(st.get("b1_done", False))
    day_high_seen = parse_signed_int(st.get("day_high_seen"))
    ref_high = parse_signed_int(st.get("ref_high"))
    pullback_low = parse_signed_int(st.get("pullback_low"))
    in_rebound = bool(st.get("in_rebound", False))
    rebound_high = parse_signed_int(st.get("rebound_high"))
    rebound_reset_active = bool(st.get("rebound_reset_active", False))
    entry_b3 = parse_signed_int(st.get("entry_b3"))

    def _sync_b1_arm() -> None:
        if holding_qty == 0 and not b1_done:
            st["b1_armed"] = parse_signed_int(st.get("b1_price")) > 0 and current_price > parse_signed_int(st.get("b1_price"))

    # 보유 중(holding_qty > 0): entry_b3 손절선 및 ref_high 고정 유지
    if holding_qty > 0:
        st["last_trade_date"] = today_str
        if effective_day_high > day_high_seen:
            st["day_high_seen"] = effective_day_high
        if ref_high <= 0:
            st["ref_high"] = effective_day_high
            b1, b2, b3 = calculate_jzone_levels(effective_day_high)
            st["b1_price"], st["b2_price"], st["b3_price"] = b1, b2, b3
        if entry_b3 <= 0 and parse_signed_int(st.get("b3_price")) > 0:
            st["entry_b3"] = parse_signed_int(st.get("b3_price"))
        st["in_rebound"] = False
        st["rebound_high"] = 0
        st["last_price"] = current_price
        return st, events

    if str(st.get("last_trade_date") or "") != today_str or ref_high <= 0:
        old_high = ref_high
        st["last_trade_date"] = today_str
        st["day_high_seen"] = effective_day_high
        st["ref_high"] = effective_day_high
        st["pullback_low"] = current_price
        st["in_rebound"] = False
        st["rebound_high"] = 0
        st["rebound_reset_active"] = False
        b1, b2, b3 = calculate_jzone_levels(effective_day_high)
        st["b1_price"], st["b2_price"], st["b3_price"] = b1, b2, b3
        _sync_b1_arm()
        st["last_price"] = current_price
        if old_high <= 0:
            events.append(
                f"[J존 초기 설정] {st['name']}({code}) 기준 고점 {effective_day_high:,}원 / "
                f"J1(-9%): {b1:,}원 · J2(-11%): {b2:,}원 · J3(-13% 손절): {b3:,}원"
            )
        else:
            events.append(
                f"[J존 재설정] {st['name']}({code}) 새 거래일 시작 {old_high:,}원 → {effective_day_high:,}원 / "
                f"새 J1(-9%): {b1:,}원 · J2(-11%): {b2:,}원 · J3(-13% 손절): {b3:,}원"
            )
        return st, events

    has_rebound_reset = rebound_reset_active or (
        day_high_seen > 0 and ref_high > 0 and ref_high < day_high_seen
    )
    is_new_day_high = effective_day_high > day_high_seen
    if is_new_day_high:
        day_high_seen = effective_day_high
        st["day_high_seen"] = day_high_seen

    candidate_new_high = (
        effective_day_high
        if (is_new_day_high or not has_rebound_reset)
        else current_price
    )
    if candidate_new_high > ref_high:
        old_high = ref_high
        st["ref_high"] = candidate_new_high
        st["pullback_low"] = current_price
        st["in_rebound"] = False
        st["rebound_high"] = 0
        st["rebound_reset_active"] = candidate_new_high < day_high_seen
        b1, b2, b3 = calculate_jzone_levels(candidate_new_high)
        st["b1_price"], st["b2_price"], st["b3_price"] = b1, b2, b3
        _sync_b1_arm()
        st["last_price"] = current_price
        events.append(
            f"[고점갱신] {st['name']}({code}): {old_high:,}원 -> {candidate_new_high:,}원 "
            f"(J1(-9%): {b1:,}원 / J2(-11%): {b2:,}원 / J3(-13% 손절): {b3:,}원 재계산)"
        )
        return st, events

    if in_rebound:
        if current_price > rebound_high:
            st["rebound_high"] = current_price
        elif current_price < rebound_high:
            old_high = ref_high
            st["ref_high"] = rebound_high
            st["pullback_low"] = current_price
            st["in_rebound"] = False
            st["rebound_high"] = 0
            st["rebound_reset_active"] = True
            b1, b2, b3 = calculate_jzone_levels(rebound_high)
            st["b1_price"], st["b2_price"], st["b3_price"] = b1, b2, b3
            _sync_b1_arm()
            events.append(
                f"[J존 재설정] {st['name']}({code}) +4% 반등 후 하락전환 {old_high:,}원 → {rebound_high:,}원 / "
                f"새 J1(-9%): {b1:,}원 · J2(-11%): {b2:,}원 · J3(-13% 손절): {b3:,}원"
            )
        st["last_price"] = current_price
        return st, events

    if pullback_low <= 0 or current_price < pullback_low:
        st["pullback_low"] = current_price
    elif pullback_low < ref_high:
        rebound_threshold = Decimal(pullback_low) * Decimal(str(REBOUND_TRIGGER_RATE))
        if Decimal(current_price) >= rebound_threshold:
            st["in_rebound"] = True
            st["rebound_high"] = current_price

    b1, b2, b3 = calculate_jzone_levels(ref_high)
    st["b1_price"], st["b2_price"], st["b3_price"] = b1, b2, b3
    if not b1_done and b1 > 0 and current_price > b1:
        st["b1_armed"] = True
    st["last_price"] = current_price
    return st, events


def sync_watchlist_entry_prices(watchlist: list[dict[str, Any]], code: str, st: dict[str, Any]) -> bool:
    """fzone_watchlist.json 항목에 최신 ref_high/J1/J2/J3/last_price를 반영합니다."""
    ref_high = parse_signed_int(st.get("ref_high"))
    if ref_high <= 0:
        return False
    updates = {
        "ref_high": ref_high,
        "b1_price": parse_signed_int(st.get("b1_price")),
        "b2_price": parse_signed_int(st.get("b2_price")),
        "b3_price": parse_signed_int(st.get("b3_price")),
        "last_price": parse_signed_int(st.get("last_price")),
    }
    changed = False
    for entry in watchlist:
        if isinstance(entry, dict) and normalize_stock_code(entry.get("code")) == code:
            for k, v in updates.items():
                if entry.get(k) != v:
                    entry[k] = v
                    changed = True
    return changed


def format_date_kr(target_date: date) -> str:
    return f"{target_date.strftime('%Y-%m-%d')}({WEEKDAY_KR[target_date.weekday()]})"


def add_business_days(base_date: date, business_days: int) -> date:
    current = base_date
    remaining = business_days
    while remaining > 0:
        current += timedelta(days=1)
        if is_krx_business_day(current):
            remaining -= 1
    return current


def get_watch_schedule(confirmed_date_str: str) -> tuple[date, date, date]:
    confirmed_dt = date.fromisoformat(confirmed_date_str)
    start_dt = add_business_days(confirmed_dt, 1)
    last_dt = add_business_days(confirmed_dt, MAX_WATCH_BUSINESS_DAYS)
    expire_dt = add_business_days(confirmed_dt, MAX_WATCH_BUSINESS_DAYS + 1)
    return start_dt, last_dt, expire_dt


def count_elapsed_business_days(confirmed_date_str: str, today_date: date) -> int:
    confirmed_dt = date.fromisoformat(confirmed_date_str)
    if today_date <= confirmed_dt:
        return 0
    count = 0
    cursor = confirmed_dt + timedelta(days=1)
    while cursor <= today_date:
        if is_krx_business_day(cursor):
            count += 1
        cursor += timedelta(days=1)
    return count


def atomic_write_json(path: Path, data: Any) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def read_test_mode_flag() -> bool:
    if not BOT_SCRIPT_PATH.exists():
        return True
    text = BOT_SCRIPT_PATH.read_text(encoding="utf-8")
    match = TEST_MODE_RE.search(text)
    if not match:
        return True
    return match.group(2) == "True"


def write_test_mode_flag(enabled: bool) -> bool:
    if not BOT_SCRIPT_PATH.exists():
        raise FileNotFoundError(f"{BOT_SCRIPT_PATH} 파일을 찾을 수 없습니다.")
    text = BOT_SCRIPT_PATH.read_text(encoding="utf-8")
    if not TEST_MODE_RE.search(text):
        raise RuntimeError("fzone_auto_bot.py에서 TEST_MODE 설정 줄을 찾을 수 없습니다.")
    target_val = "True" if enabled else "False"

    def _repl(m: re.Match[str]) -> str:
        prefix = m.group(1)
        suffix = m.group(3)
        # 기존 주석 정렬 간격 유지
        return f"{prefix}{target_val}{suffix}"

    updated = TEST_MODE_RE.sub(_repl, text, count=1)
    tmp_path = BOT_SCRIPT_PATH.with_suffix(".py.tmp")
    tmp_path.write_text(updated, encoding="utf-8")
    tmp_path.replace(BOT_SCRIPT_PATH)
    return enabled


def append_controller_log(message: str, level: str = "INFO") -> None:
    ts = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] [컨트롤러] {message}"
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fp:
            fp.write(line + "\n")
    except OSError as exc:
        logger.warning("로그 파일 기록 실패: %s", exc)


def is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
            )
            return f'"{pid}"' in (res.stdout or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill_pid_tree(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def find_running_bot_pids() -> list[int]:
    """시스템에서 현재 실행 중인 모든 fzone_auto_bot.py 프로세스 PID 목록을 조회합니다."""
    pids: set[int] = set()
    my_pid = os.getpid()

    if PID_FILE_PATH.exists():
        try:
            info = json.loads(PID_FILE_PATH.read_text(encoding="utf-8"))
            saved_pid = int(info.get("pid") or 0)
            if saved_pid > 0 and saved_pid != my_pid and is_pid_alive(saved_pid):
                pids.add(saved_pid)
        except Exception:
            pass

    if os.name == "nt":
        try:
            ps_cmd = (
                "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" "
                "| Where-Object { $_.CommandLine -like '*fzone_auto_bot.py*' } "
                "| Select-Object -ExpandProperty ProcessId"
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=creationflags,
                check=False,
            )
            for line in (res.stdout or "").splitlines():
                tok = line.strip()
                if tok.isdigit():
                    pid = int(tok)
                    if pid > 0 and pid != my_pid:
                        pids.add(pid)
        except Exception as exc:
            logger.debug("봇 프로세스 목록 조회 보조 오류(무시): %s", exc)
    else:
        try:
            res = subprocess.run(
                ["pgrep", "-f", "fzone_auto_bot.py"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            for line in (res.stdout or "").splitlines():
                tok = line.strip()
                if tok.isdigit():
                    pid = int(tok)
                    if pid > 0 and pid != my_pid:
                        pids.add(pid)
        except Exception:
            pass

    return sorted(pids)


def cleanup_all_bot_processes(*, exclude_pid: int | None = None) -> list[int]:
    """실행 중인 모든 fzone_auto_bot.py 중복/잔여 프로세스를 확실하게 종료하고 PID 목록을 반환합니다."""
    killed: list[int] = []
    for pid in find_running_bot_pids():
        if exclude_pid is not None and pid == exclude_pid:
            continue
        kill_pid_tree(pid)
        killed.append(pid)
    if exclude_pid is None:
        PID_FILE_PATH.unlink(missing_ok=True)
    return killed


def get_active_state_path(test_mode: bool | None = None) -> Path:
    """연습 모드(TEST_MODE=True)와 실제 주문 모드(TEST_MODE=False)의 상태 파일을 완전 분리합니다."""
    is_test = read_test_mode_flag() if test_mode is None else bool(test_mode)
    return TEST_STATE_PATH if is_test else STATE_PATH


def load_watchlist_raw() -> list[dict[str, Any]]:
    if not WATCHLIST_PATH.exists():
        return []
    try:
        raw = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, list) else []
    except Exception as exc:
        logger.warning("fzone_watchlist.json 읽기 오류: %s", exc)
        return []


def load_nzone_watchlist_raw() -> list[dict[str, Any]]:
    if not NZONE_WATCHLIST_PATH.exists():
        return []
    try:
        raw = json.loads(NZONE_WATCHLIST_PATH.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, list) else []
    except Exception as exc:
        logger.warning("nzone_watchlist.json 읽기 오류: %s", exc)
        return []


def load_state_raw(test_mode: bool | None = None) -> dict[str, Any]:
    path = get_active_state_path(test_mode)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        logger.warning("%s 읽기 오류: %s", path.name, exc)
        return {}


def load_history_file() -> dict[str, Any]:
    if not HISTORY_PATH.exists():
        return {"records": [], "last_synced_at": ""}
    try:
        raw = json.loads(HISTORY_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("records"), list):
            return raw
    except Exception as exc:
        logger.warning("fzone_history.json 읽기 오류: %s", exc)
    return {"records": [], "last_synced_at": ""}


DEFAULT_SCANNER_CONFIG: dict[str, Any] = {
    "min_market_cap_jo": 1.0,
    "min_change_rate": 5.0,
    "min_trading_value_eok": 1500.0,
    "require_20d_high": False,
    "require_above_ma20": True,
    "max_stocks": 5,
    "auto_scan_enabled": True,
    "auto_scan_time": "15:35",
    "last_scan_at": "",
    "last_auto_scan_date": "",
    "last_scan_summary": "",
    "last_scan_results": [],
}


def compute_intraday_trading_value_threshold(
    base_min_eok: float,
    now_dt: datetime,
    *,
    trigger: str = "manual",
) -> dict[str, Any]:
    """
    정규장(09:00~15:30, 390분) 경과 시간 비율에 따라 장중 비례 최소 거래대금 기준을 계산합니다.
    - 15:30 이후 또는 예약 자동 스캔(scheduled) 또는 주말: 100% 확정 기준(base_min_eok) 적용
    - 장중(09:00~15:30): 경과 분 ÷ 390분 (최소 하한선 20% 적용)
    - 장전(09:00 이전): 최소 하한선 20% 적용
    """
    base = max(0.0, float(base_min_eok))
    if trigger == "scheduled" or is_krx_holiday(now_dt.date()) or now_dt.time() >= dt_time(15, 30):
        eff = round(base, 1)
        return {
            "base_min_eok": round(base, 1),
            "effective_min_eok": eff,
            "ratio": 1.0,
            "ratio_pct": 100,
            "is_proportional": False,
            "label": f"확정 기준: {eff:,.0f}억 이상 적용 (100%)",
        }

    if dt_time(9, 0) <= now_dt.time() < dt_time(15, 30):
        elapsed_min = (now_dt.hour * 60 + now_dt.minute) - (9 * 60)
        ratio = max(0.20, min(1.0, elapsed_min / 390.0))
        eff = round(base * ratio, 1)
        pct = int(round(ratio * 100))
        return {
            "base_min_eok": round(base, 1),
            "effective_min_eok": eff,
            "ratio": round(ratio, 4),
            "ratio_pct": pct,
            "is_proportional": True,
            "label": f"장중 비례 기준: {eff:,.0f}억 이상 적용 (경과 {pct}% · 확정 {base:,.0f}억)",
        }

    # 장 시작 전 (09:00 이전)
    ratio = 0.20
    eff = round(base * ratio, 1)
    return {
        "base_min_eok": round(base, 1),
        "effective_min_eok": eff,
        "ratio": ratio,
        "ratio_pct": 20,
        "is_proportional": True,
        "label": f"장전 비례 기준: {eff:,.0f}억 이상 적용 (최소 20% · 확정 {base:,.0f}억)",
    }

COMPLETED_LOG_CODE_RE = re.compile(
    r"^\[(?P<dt>\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}\] \[TRADE\] "
    r"(?:\[매매 완료 자동 삭제\]|\[본절청산\]|\[.+? 완료\]) .+?[(](?P<code>[0-9A-Za-z]{6})[)]"
)
TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


DEFAULT_NZONE_SCANNER_CONFIG: dict[str, Any] = {
    "min_market_cap_eok": 1500.0,
    "min_change_rate": 15.0,
    "min_trading_value_eok": 1000.0,
    "require_above_ma20": True,
    "max_stocks": 5,
    "auto_scan_enabled": True,
    "auto_scan_time": "15:35",
    "last_scan_at": "",
    "last_auto_scan_date": "",
    "last_scan_summary": "",
    "last_scan_results": [],
}


def load_nzone_scanner_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_NZONE_SCANNER_CONFIG)
    if not NZONE_SCANNER_CONFIG_PATH.exists():
        try:
            atomic_write_json(NZONE_SCANNER_CONFIG_PATH, cfg)
        except OSError:
            pass
        return cfg
    try:
        raw = json.loads(NZONE_SCANNER_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            cfg.update(raw)
    except Exception as exc:
        logger.warning("nzone_scanner_config.json 읽기 오류: %s", exc)
    cfg["min_market_cap_eok"] = max(0.0, float(cfg.get("min_market_cap_eok", 1500.0)))
    cfg["min_change_rate"] = max(0.0, float(cfg.get("min_change_rate", 15.0)))
    cfg["min_trading_value_eok"] = max(0.0, float(cfg.get("min_trading_value_eok", 1000.0)))
    cfg["require_above_ma20"] = bool(cfg.get("require_above_ma20", True))
    cfg["max_stocks"] = max(1, min(30, int(cfg.get("max_stocks", 5))))
    cfg["auto_scan_enabled"] = bool(cfg.get("auto_scan_enabled", True))
    raw_tm = str(cfg.get("auto_scan_time") or "15:35").strip()
    cfg["auto_scan_time"] = raw_tm if TIME_HHMM_RE.match(raw_tm) else "15:35"
    n_last_dt = str(cfg.get("last_nzone_auto_scan_date") or cfg.get("last_auto_scan_date") or "").strip()
    cfg["last_nzone_auto_scan_date"] = n_last_dt
    cfg["last_auto_scan_date"] = n_last_dt
    if not isinstance(cfg.get("last_scan_results"), list):
        cfg["last_scan_results"] = []
    return cfg


def load_scanner_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_SCANNER_CONFIG)
    if not SCANNER_CONFIG_PATH.exists():
        try:
            atomic_write_json(SCANNER_CONFIG_PATH, cfg)
        except OSError:
            pass
        return cfg
    try:
        raw = json.loads(SCANNER_CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            cfg.update(raw)
    except Exception as exc:
        logger.warning("fzone_scanner_config.json 읽기 오류: %s", exc)
    cfg["min_market_cap_jo"] = max(0.0, float(cfg.get("min_market_cap_jo", 1.0)))
    cfg["min_change_rate"] = max(0.0, float(cfg.get("min_change_rate", 5.0)))
    cfg["min_trading_value_eok"] = max(0.0, float(cfg.get("min_trading_value_eok", 1500.0)))
    cfg["require_20d_high"] = bool(cfg.get("require_20d_high", False))
    cfg["require_above_ma20"] = bool(cfg.get("require_above_ma20", True))
    cfg["max_stocks"] = max(1, min(30, int(cfg.get("max_stocks", 5))))
    cfg["auto_scan_enabled"] = bool(cfg.get("auto_scan_enabled", True))
    raw_tm = str(cfg.get("auto_scan_time") or "15:35").strip()
    cfg["auto_scan_time"] = raw_tm if TIME_HHMM_RE.match(raw_tm) else "15:35"
    j_last_dt = str(cfg.get("last_jzone_auto_scan_date") or cfg.get("last_auto_scan_date") or "").strip()
    cfg["last_jzone_auto_scan_date"] = j_last_dt
    cfg["last_auto_scan_date"] = j_last_dt
    if not isinstance(cfg.get("last_scan_results"), list):
        cfg["last_scan_results"] = []
    return cfg


TEST_SELL_PNL_RE = re.compile(
    r"^\[(?P<dt>\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}\] \[TRADE\] \[TEST 텔레그램 신호 알림\] "
    r".+?[(](?P<code>[0-9A-Za-z]{6})[)].+?추정손익 (?P<pnl>[+-]?[\d,]+)원"
)


def compute_today_virtual_realized_pnl(today_str: str) -> tuple[int, int]:
    """당일 fzone_log.txt의 TEST_MODE 가상 익절/본절/손절 추정손익 합계와 건수를 집계합니다."""
    if not LOG_PATH.exists():
        return 0, 0
    total_pnl = 0
    sell_count = 0
    prefix = f"[{today_str} "
    try:
        for line in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.startswith(prefix) or "추정손익 " not in line:
                continue
            m = TEST_SELL_PNL_RE.match(line)
            if m:
                total_pnl += parse_signed_int(m.group("pnl"))
                sell_count += 1
    except OSError:
        pass
    return total_pnl, sell_count


def compute_today_stock_realized_pnl_map(today_str: str, *, is_test_mode: bool) -> dict[str, int]:
    """레거시 상태(필드 저장 전 당일 청산 완료 종목) 보강용 종목별 당일 누적 실현손익(원)을 집계합니다."""
    by_code: dict[str, int] = {}
    if is_test_mode:
        if LOG_PATH.exists():
            prefix = f"[{today_str} "
            try:
                for line in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.startswith(prefix) or "추정손익 " not in line:
                        continue
                    m = TEST_SELL_PNL_RE.match(line)
                    if m:
                        c = normalize_stock_code(m.group("code"))
                        by_code[c] = by_code.get(c, 0) + parse_signed_int(m.group("pnl"))
            except OSError:
                pass
    else:
        try:
            hist = load_history_file()
            for rec in hist.get("records") or []:
                if isinstance(rec, dict) and rec.get("date") == today_str and rec.get("side") == "sell":
                    c = normalize_stock_code(rec.get("code"))
                    if c:
                        by_code[c] = by_code.get(c, 0) + parse_signed_int(rec.get("realized_pl"))
        except Exception:
            pass
    return by_code


def format_short_close_reason(st: dict[str, Any], entry: dict[str, Any] | None = None) -> str:
    explicit = str(st.get("close_reason") or (entry or {}).get("close_reason") or "").strip()
    if explicit:
        return explicit
    raw = str(st.get("closed_reason") or "").strip()
    if "본절" in raw:
        return "본절종료"
    if "손절" in raw or "J3" in raw:
        return "J3손절"
    if "20선" in raw:
        return "20선이탈"
    if "익절" in raw:
        return "익절완료"
    return "매매완료"


def get_today_completed_codes(today_str: str) -> set[str]:
    """당일 이미 익절·손절·본절청산·20선이탈 등으로 청산 완료(삭제 포함)된 종목코드 집합을 반환합니다."""
    completed: set[str] = set()

    # 1) fzone_history.json (매도 체결 기록)
    try:
        hist = sync_history_from_log()
        for rec in hist.get("records") or []:
            if isinstance(rec, dict) and rec.get("date") == today_str and rec.get("side") == "sell":
                code = normalize_stock_code(rec.get("code"))
                if code:
                    completed.add(code)
    except Exception:
        pass

    # 2) fzone_log.txt (당일 매매 완료 자동 삭제 / 본절청산 / 매도 완료 기록)
    if LOG_PATH.exists():
        try:
            for line in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.startswith(f"[{today_str} ") or "[TEST_MODE" in line or "[TEST]" in line:
                    continue
                if "매수 완료" in line:
                    continue
                m = COMPLETED_LOG_CODE_RE.match(line)
                if m and m.group("dt") == today_str:
                    code = normalize_stock_code(m.group("code"))
                    if code:
                        completed.add(code)
        except OSError:
            pass

    # 3) fzone_state.json (당일 비활성화/종료 기록)
    state_raw = load_state_raw()
    for code, st in state_raw.items():
        if code.startswith("_") or not isinstance(st, dict):
            continue
        if (
            not bool(st.get("active", True))
            and str(st.get("last_trade_date") or "") == today_str
            and str(st.get("closed_reason") or "").strip()
        ):
            completed.add(normalize_stock_code(code))

    return completed


def is_scannable_common_stock(meta: dict[str, Any] | None, name: str) -> bool:
    """ETF/ETN/스팩/리츠/관리종목 등을 제외하고 일반 상장 보통주 여부를 판별합니다."""
    if not meta:
        return False
    market_name = str(meta.get("market_name") or "").upper()
    if market_name in ("ETF", "ETN"):
        return False
    audit_info = str(meta.get("audit_info") or "")
    state_txt = str(meta.get("state") or "")
    if "관리종목" in audit_info or "관리종목" in state_txt or "거래정지" in state_txt:
        return False
    upper_nm = str(name or meta.get("name") or "").upper()
    for kw in ("스팩", "SPAC", "ETN", "ETF", "리츠", "REIT", "인버스", "레버리지"):
        if kw in upper_nm:
            return False
    return int(meta.get("list_count") or 0) > 0


def evaluate_20bar_closing_high(
    candle_rows: list[dict[str, Any]],
    today_yyyymmdd: str,
    fallback_price: int,
) -> dict[str, Any]:
    """일봉 차트(ka10081)로부터 당일 시가·고가·종가(현재가), 양봉 여부, 최근 20봉 신고종가 달성 여부를 판별합니다."""
    valid_rows = [
        r for r in (candle_rows or [])
        if isinstance(r, dict) and str(r.get("dt") or "").strip().isdigit()
    ]
    valid_rows.sort(key=lambda r: str(r.get("dt") or "").strip(), reverse=True)

    today_bar = None
    prev_rows = valid_rows
    if valid_rows and str(valid_rows[0].get("dt") or "").strip() == today_yyyymmdd:
        today_bar = valid_rows[0]
        prev_rows = valid_rows[1:]

    open_price = parse_abs_int(today_bar.get("open_pric")) if today_bar else 0
    high_from_bar = parse_abs_int(today_bar.get("high_pric")) if today_bar else 0
    close_from_bar = parse_abs_int(today_bar.get("cur_prc")) if today_bar else 0

    close_price = close_from_bar if close_from_bar > 0 else fallback_price
    high_price = max(high_from_bar, close_price, fallback_price)
    is_bullish = (open_price <= 0) or (close_price >= open_price)

    prev_19_closes = [
        parse_abs_int(r.get("cur_prc"))
        for r in prev_rows[:19]
        if parse_abs_int(r.get("cur_prc")) > 0
    ]
    prev_19_max = max(prev_19_closes) if prev_19_closes else 0
    is_20d_high = (close_price >= prev_19_max) if prev_19_max > 0 else True

    # 추가 API 호출 없이 이미 조회한 일봉 데이터로 20일 이동평균선(20MA) 동시 산출
    # - 20거래일 모두 확보 시: 최근 20거래일 종가 평균(20MA) 산출 후 (현재가 > 20MA) 판정
    # - 20봉 미만 또는 계산 불가 시: 무조건 통과시키지 않고 ma20_valid=False로 표시하여 20선 필터 ON 시 제외 + 로그 기록
    ma20_closes = ([close_price] if close_price > 0 else []) + prev_19_closes
    ma20_bar_count = len(ma20_closes)
    ma20_valid = ma20_bar_count >= 20 and close_price > 0
    ma20_price = int(round(sum(ma20_closes) / ma20_bar_count)) if ma20_bar_count > 0 else 0
    if ma20_valid and ma20_price > 0:
        is_above_ma20 = close_price > ma20_price
    else:
        is_above_ma20 = False

    return {
        "open_price": open_price,
        "high_price": high_price,
        "close_price": close_price,
        "is_bullish": is_bullish,
        "is_20d_high": is_20d_high,
        "prev_19_max_close": prev_19_max,
        "prev_bar_count": len(prev_19_closes),
        "ma20_price": ma20_price,
        "ma20_bar_count": ma20_bar_count,
        "ma20_valid": ma20_valid,
        "is_above_ma20": is_above_ma20,
    }


def load_daily_pnl_file() -> dict[str, Any]:
    if not DAILY_PNL_PATH.exists():
        return {
            "initial_capital": 0,
            "backfilled_from_api": False,
            "last_backfilled_at": "",
            "records": [],
        }
    try:
        raw = json.loads(DAILY_PNL_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("records"), list):
            raw.setdefault("initial_capital", 0)
            raw.setdefault("backfilled_from_api", False)
            raw.setdefault("last_backfilled_at", "")
            return raw
    except Exception as exc:
        logger.warning("fzone_daily_pnl.json 읽기 오류: %s", exc)
    return {
        "initial_capital": 0,
        "backfilled_from_api": False,
        "last_backfilled_at": "",
        "records": [],
    }


def recompute_daily_pnl_series(data: dict[str, Any]) -> dict[str, Any]:
    """날짜순 정렬 및 기준자산 대비 누적 수익률(%)을 일관되게 재계산합니다."""
    records_map: dict[str, dict[str, Any]] = {}
    for rec in data.get("records") or []:
        if not isinstance(rec, dict):
            continue
        dt = str(rec.get("date") or "").strip()
        if len(dt) != 10:
            continue
        records_map[dt] = dict(rec)

    sorted_dates = sorted(records_map.keys())
    initial_capital = parse_signed_int(data.get("initial_capital"))
    if initial_capital <= 0 and sorted_dates:
        first = records_map[sorted_dates[0]]
        first_assets = parse_signed_int(first.get("total_assets"))
        first_pnl = parse_signed_int(first.get("daily_pnl"))
        inferred = first_assets - first_pnl
        initial_capital = inferred if inferred > 0 else first_assets

    out_records: list[dict[str, Any]] = []
    prev_assets = initial_capital
    for dt in sorted_dates:
        rec = records_map[dt]
        total_assets = parse_signed_int(rec.get("total_assets"))
        daily_pnl = parse_signed_int(rec.get("daily_pnl"))
        daily_ret = parse_float(rec.get("daily_return_pct"))
        if total_assets > 0 and prev_assets > 0:
            # 일별 손익이 기록돼 있지 않거나 일간 자산 변화 기준 재계산이 필요한 경우 보정
            if rec.get("source") == "account_live":
                daily_pnl = total_assets - prev_assets
                daily_ret = round((daily_pnl / prev_assets) * 100.0, 2)
            elif daily_ret == 0.0 and daily_pnl != 0:
                daily_ret = round((daily_pnl / prev_assets) * 100.0, 2)

        cum_ret = (
            round(((total_assets - initial_capital) / initial_capital) * 100.0, 2)
            if (initial_capital > 0 and total_assets > 0)
            else 0.0
        )
        normalized = {
            "date": dt,
            "total_assets": total_assets,
            "daily_pnl": daily_pnl,
            "daily_return_pct": round(daily_ret, 2),
            "cum_return_pct": cum_ret,
            "realized_pnl": parse_signed_int(rec.get("realized_pnl")),
            "unrealized_pnl": parse_signed_int(rec.get("unrealized_pnl")),
            "source": str(rec.get("source") or "account_live"),
            "updated_at": str(rec.get("updated_at") or now_kst().strftime("%Y-%m-%d %H:%M:%S")),
        }
        out_records.append(normalized)
        if total_assets > 0:
            prev_assets = total_assets

    data["initial_capital"] = initial_capital
    data["records"] = out_records
    return data


# 로그 파싱 정규식 (실제 체결 완료 기록만 수집, TEST_MODE 제외)
BUY_DONE_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[TRADE\] "
    r"\[(?P<stage>[BJ][123](?:불타기)?) 매수 완료\] (?P<name>.+?)\((?P<code>[0-9A-Za-z]{6})\)(?: 슬롯 \d+/\d+ \|)? "
    r"주문번호=(?P<ord_no>\S+) \| 매수=(?P<qty>\d+)주 \| 보유=(?P<hold>\d+)주 \| "
    r"평단가=(?P<avg>[\d,]+)원"
)
SELL_TRY_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[TRADE\] "
    r"\[모의주문 실제전송\] \[(?P<label>.+?)\] (?P<name>.+?)\((?P<code>[0-9A-Za-z]{6})\) "
    r"현재가 (?P<price>[\d,]+)원 \(평단가 (?P<avg>[\d,]+)원 대비 (?P<pct>[+-]?[\d.]+)%\) -> 시장가 (?P<qty>\d+)주"
)
SELL_DONE_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[TRADE\] "
    r"\[(?P<label>.+?) 완료\] (?P<name>.+?)\((?P<code>[0-9A-Za-z]{6})\) "
    r"주문번호=(?P<ord_no>\S+) \| 매도=(?P<qty>\d+)주 \| 추정수익률=(?P<pct>[+-]?[\d.]+)%"
)


def sync_history_from_log() -> dict[str, Any]:
    """fzone_log.txt의 실제 체결 기록을 파싱해 fzone_history.json에 누적 저장합니다."""
    history = load_history_file()
    existing_records: list[dict[str, Any]] = list(history.get("records") or [])
    seen_keys: set[str] = {
        str(r.get("uid") or "") for r in existing_records if isinstance(r, dict)
    }

    if not LOG_PATH.exists():
        if not HISTORY_PATH.exists():
            atomic_write_json(HISTORY_PATH, history)
        return history

    try:
        lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return history

    last_sell_try: dict[tuple[str, str], dict[str, Any]] = {}
    added_any = False

    for line in lines:
        if "[TEST_MODE" in line or "[TEST]" in line:
            continue

        m_buy = BUY_DONE_RE.match(line)
        if m_buy:
            ts = m_buy.group("ts")
            dt = ts[:10]
            code = m_buy.group("code").upper()
            ord_no = m_buy.group("ord_no")
            stage = m_buy.group("stage")
            qty = int(m_buy.group("qty"))
            avg_price = parse_signed_int(m_buy.group("avg"))
            uid = f"{dt}|buy|{code}|{ord_no}|{stage}"
            if uid not in seen_keys:
                seen_keys.add(uid)
                existing_records.append(
                    {
                        "uid": uid,
                        "date": dt,
                        "timestamp": ts,
                        "code": code,
                        "name": m_buy.group("name").strip(),
                        "side": "buy",
                        "label": f"{stage} 매수",
                        "order_no": ord_no,
                        "qty": qty,
                        "avg_price": avg_price,
                        "exec_price": avg_price,
                        "realized_pl": 0,
                        "return_rate": None,
                        "source": "bot_log",
                    }
                )
                added_any = True
            continue

        m_stry = SELL_TRY_RE.match(line)
        if m_stry:
            code = m_stry.group("code").upper()
            label = m_stry.group("label").strip()
            last_sell_try[(code, label)] = {
                "price": parse_signed_int(m_stry.group("price")),
                "avg": parse_signed_int(m_stry.group("avg")),
                "pct": parse_float(m_stry.group("pct")),
            }
            continue

        m_sell = SELL_DONE_RE.match(line)
        if m_sell:
            ts = m_sell.group("ts")
            dt = ts[:10]
            code = m_sell.group("code").upper()
            label = m_sell.group("label").strip()
            ord_no = m_sell.group("ord_no")
            qty = int(m_sell.group("qty"))
            pct = parse_float(m_sell.group("pct"))
            try_meta = last_sell_try.get((code, label), {})
            exec_price = int(try_meta.get("price") or 0)
            avg_price = int(try_meta.get("avg") or 0)
            est_pl = (exec_price - avg_price) * qty if exec_price > 0 and avg_price > 0 else 0
            uid = f"{dt}|sell|{code}|{ord_no}|{qty}"
            if uid not in seen_keys:
                seen_keys.add(uid)
                existing_records.append(
                    {
                        "uid": uid,
                        "date": dt,
                        "timestamp": ts,
                        "code": code,
                        "name": m_sell.group("name").strip(),
                        "side": "sell",
                        "label": label,
                        "order_no": ord_no,
                        "qty": qty,
                        "avg_price": avg_price,
                        "exec_price": exec_price,
                        "realized_pl": est_pl,
                        "return_rate": round(pct, 2),
                        "source": "bot_log",
                    }
                )
                added_any = True

    if added_any or not HISTORY_PATH.exists():
        existing_records.sort(key=lambda r: (str(r.get("timestamp") or ""), str(r.get("uid") or "")))
        history = {
            "records": existing_records,
            "last_synced_at": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
        }
        atomic_write_json(HISTORY_PATH, history)
    return history


class ControllerService:
    """모의계좌 조회, 봇 프로세스 제어, 관심종목 관리, 매매 달력 집계를 담당합니다."""

    def __init__(self) -> None:
        self._cli_lock = asyncio.Lock()
        self._file_lock = asyncio.Lock()
        self._bot_lock = asyncio.Lock()
        self._watchlist_refresh_lock = asyncio.Lock()
        self._watchlist_refreshing: bool = False
        self._last_watchlist_refresh_mono: float = 0.0
        self._last_watchlist_refresh_at: str | None = None
        self._last_cli_monotonic: float = 0.0

        # 봇 프로세스 상태 (서버 시작 시 자동 실행 금지!)
        self._bot_proc: subprocess.Popen[Any] | None = None
        self._bot_started_at: str | None = None
        self._bot_started_mono: float | None = None
        self._last_pid_scan_mono: float = 0.0
        self._cached_ext_bot_pids: list[int] = []
        self._bg_sync_task: asyncio.Task[Any] | None = None

        # 계좌 캐시 (15초 TTL)
        self._account_cache: dict[str, Any] | None = None
        self._account_cache_mono: float = 0.0

        # 달력 캐시 (월별 60초 TTL)
        self._calendar_cache: dict[str, tuple[float, dict[str, Any]]] = {}

        # 일별 수익률 백필 락
        self._daily_pnl_backfill_lock = asyncio.Lock()
        self._daily_pnl_backfill_attempted: bool = False

        # F존+ / N존 자동 스캐너 락/상태
        self._scanner_lock = asyncio.Lock()
        self._scanning: bool = False
        self._nzone_scanning: bool = False

        # 종목 마스터 캐시 (종목명 -> 종목코드 및 상장주식수/시장 메타데이터)
        self._stock_master_loaded_mono: float = 0.0
        self._name_to_code: dict[str, tuple[str, str]] = {}
        self._code_to_name: dict[str, str] = {}
        self._stock_meta: dict[str, dict[str, Any]] = {}

        # 공유 계좌 프로필 (기본: 실전계좌(real) 고정 / 최대 매수 슬롯 1~10 기본 4 / 실전 1종목 한도 0=제한 없음 / NXT · 불타기 옵션)
        tcfg = load_trading_config()
        if str(tcfg.get("profile") or "") != "실전계좌":
            tcfg = save_trading_config(
                profile="실전계좌",
                real_max_per_stock_krw=int(tcfg.get("real_max_per_stock_krw") if tcfg.get("real_max_per_stock_krw") is not None else 0),
                max_slots=normalize_max_slots(tcfg.get("max_slots"), DEFAULT_MAX_BUY_SLOTS),
                nxt_enabled=bool(tcfg.get("nxt_enabled", True)),
                nxt_premarket_ref_high_enabled=bool(tcfg.get("nxt_premarket_ref_high_enabled", False)),
                pyramid_mode_enabled=bool(tcfg.get("pyramid_mode_enabled", False)),
            )
        self._active_profile: str = "실전계좌"
        self._active_mode: str = "real"
        self._real_max_per_stock_krw: int = int(tcfg["real_max_per_stock_krw"])
        self._max_slots: int = normalize_max_slots(tcfg.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
        self._nxt_enabled: bool = bool(tcfg.get("nxt_enabled", True))
        self._nxt_premarket_ref_high_enabled: bool = bool(tcfg.get("nxt_premarket_ref_high_enabled", False))
        self._pyramid_mode_enabled: bool = bool(tcfg.get("pyramid_mode_enabled", False))
        self._jzone_enabled: bool = bool(tcfg.get("jzone_enabled", True))
        self._nzone_enabled: bool = bool(tcfg.get("nzone_enabled", True))
        self._verified_profiles: set[str] = set()

        # 공유 실시간 WebSocket 시세 허브 + 브라우저 SSE 푸시 클라이언트
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sse_clients: set[asyncio.Queue[str]] = set()
        self._last_ws_persist_mono: dict[str, float] = {}
        self._realtime_hub = RealtimeQuoteHub(
            profile=self._active_profile,
            mode=self._active_mode,
            nxt_enabled=self._nxt_enabled,
            emit_interval_sec=0.1,
            rest_fallback_enabled=False,
            name_resolver=lambda c: self._code_to_name.get(c, ""),
        )
        self._realtime_hub.register_callback(self._on_realtime_tick)
        self._realtime_hub.register_connect_callback(self._on_controller_hub_connected)
        self._startup_sync_watch_task: asyncio.Task[Any] | None = None

        # 마켓 대시보드 통합 모듈 (독립 try-except 격리: 대시보드 오류가 J존/N존 매매에 절대 영향 불가)
        self.dashboard: MarketDashboardService | None = None
        try:
            self.dashboard = MarketDashboardService(
                run_cli_fn=lambda args: self._run_kiwoomcli(args, expect_json=True),
                get_profile_fn=lambda: self._active_profile,
                get_mode_fn=lambda: self._active_mode,
                get_nxt_enabled_fn=lambda: self._nxt_enabled,
                realtime_hub=self._realtime_hub,
                get_jzone_codes_fn=lambda: self._count_active_and_held_codes()[1],
                get_zone_codes_map_fn=self._get_zone_codes_map,
            )
        except Exception as exc:
            logger.warning("마켓 대시보드 모듈 초기화 실패(J존 컨트롤러 정상 유지): %s", exc)
            self.dashboard = None

        # 잔나비마켓 확장 모듈 ([🏆 실시간 순위] & [📈 시장 종합] & 종목 차트 모달, 독립 격리)
        self.market_extra: MarketExtraService | None = None
        try:
            self.market_extra = MarketExtraService(
                run_cli_fn=lambda args: self._run_kiwoomcli(args, expect_json=True),
                get_profile_fn=lambda: self._active_profile,
                get_mode_fn=lambda: self._active_mode,
                get_stock_meta_fn=lambda: self._stock_meta,
                ensure_stock_master_fn=self._ensure_stock_master,
                get_jzone_codes_fn=lambda: self._count_active_and_held_codes()[1],
                get_stock_jzone_fn=self.get_stock_jzone_info,
                get_stock_nzone_fn=self.get_stock_nzone_info,
                realtime_hub=self._realtime_hub,
            )
        except Exception as exc:
            logger.warning("잔나비마켓 확장 모듈 초기화 실패(J존 컨트롤러 정상 유지): %s", exc)
            self.market_extra = None
        self._last_jzone_autoscan_attempt_mono: float = 0.0
        self._last_nzone_autoscan_attempt_mono: float = 0.0
        self._last_ipo_sync_attempt_mono: float = 0.0

    def startup(self) -> None:
        sync_history_from_log()
        load_scanner_config()
        load_nzone_scanner_config()
        load_trading_config()
        load_telegram_config()
        # 이전 실행에서 남아있던 PID 파일 정리 (죽은 PID면 삭제)
        if PID_FILE_PATH.exists():
            try:
                info = json.loads(PID_FILE_PATH.read_text(encoding="utf-8"))
                pid = int(info.get("pid") or 0)
                if not is_pid_alive(pid):
                    PID_FILE_PATH.unlink(missing_ok=True)
            except Exception:
                PID_FILE_PATH.unlink(missing_ok=True)
        # 이전 모의계좌에서 기록된 _daily_allocation이 남아 있으면 실전계좌 잔액과 혼동되지 않도록 정리
        try:
            st_raw = load_state_raw(test_mode=False)
            alloc = st_raw.get(ALLOCATION_STATE_KEY)
            if isinstance(alloc, dict) and str(alloc.get("profile") or "") != self._active_profile:
                st_raw.pop(ALLOCATION_STATE_KEY, None)
                atomic_write_json(STATE_PATH, st_raw)
                logger.info("이전 비실전(모의계좌) _daily_allocation 캐시를 정리했습니다.")
        except Exception as exc:
            logger.warning("_daily_allocation 정리 중 오류(무시): %s", exc)

    def get_stock_jzone_info(self, stock_code: str) -> dict[str, Any] | None:
        """종목 차트 모달 오버레이용 J존 타점선(기준고점·J1·J2·J3·보유 평단가)을 조회합니다."""
        code = normalize_stock_code(stock_code)
        if not code:
            return None
        wl_raw = load_watchlist_raw()
        state_raw = load_state_raw()
        wl_entry = next(
            (e for e in wl_raw if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
            None,
        )
        st = state_raw.get(code) if isinstance(state_raw.get(code), dict) else {}
        in_watchlist = bool(wl_entry is not None and wl_entry.get("active", True))

        ref_high = parse_signed_int(st.get("ref_high") or (wl_entry or {}).get("ref_high"))
        b1_price = parse_signed_int(st.get("b1_price") or (wl_entry or {}).get("b1_price"))
        b2_price = parse_signed_int(st.get("b2_price") or (wl_entry or {}).get("b2_price"))
        b3_price = parse_signed_int(st.get("b3_price") or (wl_entry or {}).get("b3_price"))
        if ref_high > 0 and (b1_price <= 0 or b2_price <= 0 or b3_price <= 0):
            b1_price, b2_price, b3_price = calculate_jzone_levels(ref_high)

        entry_b3 = parse_signed_int(st.get("entry_b3"))
        holding_qty = parse_signed_int(st.get("holding_qty"))
        avg_price = round(parse_float(st.get("avg_price")))

        # 실전 모드(TEST_MODE=False)에서 계좌 보유 종목이지만 state에 평단이 없는 경우 계좌 캐시 보강
        if not read_test_mode_flag() and holding_qty <= 0 and self._account_cache:
            for h in (self._account_cache.get("holdings") or []):
                if normalize_stock_code(h.get("code")) == code and int(h.get("qty") or 0) > 0:
                    holding_qty = int(h["qty"])
                    avg_price = int(h.get("avg_price") or 0)
                    break

        if not in_watchlist and holding_qty <= 0 and ref_high <= 0:
            return None

        effective_sl = (entry_b3 if entry_b3 > 0 else b3_price) if holding_qty > 0 else b3_price
        sl_locked = holding_qty > 0 and entry_b3 > 0
        last_price = parse_signed_int(st.get("last_price") or (wl_entry or {}).get("last_price"))
        name = str((wl_entry or {}).get("name") or st.get("name") or self._code_to_name.get(code) or code).strip()

        return {
            "code": code,
            "name": name,
            "in_watchlist": in_watchlist,
            "ref_high": ref_high,
            "b1_price": b1_price,
            "b2_price": b2_price,
            "b3_price": b3_price,
            "effective_stop_loss": effective_sl,
            "sl_locked": sl_locked,
            "holding_qty": holding_qty,
            "avg_price": avg_price,
            "last_price": last_price,
            "change_rate": st.get("last_change_rate"),
            "exchange": str(st.get("last_exchange") or "KRX"),
        }

    def get_stock_nzone_info(self, stock_code: str) -> dict[str, Any] | None:
        """종목 차트 모달 오버레이용 N존 고정 타점선(고정고점·N1·N2·N3·N4·보유 평단가)을 조회합니다."""
        code = normalize_stock_code(stock_code)
        if not code:
            return None
        nwl_raw = load_nzone_watchlist_raw()
        state_raw = load_state_raw()
        wl_entry = next(
            (e for e in nwl_raw if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
            None,
        )
        skey = make_zone_state_key(code, "N")
        st = state_raw.get(skey) if isinstance(state_raw.get(skey), dict) else {}
        in_watchlist = bool(wl_entry is not None and wl_entry.get("active", True))

        ref_high = parse_signed_int(st.get("ref_high") or (wl_entry or {}).get("ref_high"))
        n1_price = parse_signed_int(st.get("n1_price") or (wl_entry or {}).get("n1_price"))
        n2_price = parse_signed_int(st.get("n2_price") or (wl_entry or {}).get("n2_price"))
        n3_price = parse_signed_int(st.get("n3_price") or (wl_entry or {}).get("n3_price"))
        n4_price = parse_signed_int(st.get("n4_price") or (wl_entry or {}).get("n4_price"))
        if ref_high > 0 and (n1_price <= 0 or n4_price <= 0):
            n1_price, n2_price, n3_price, n4_price = calculate_nzone_levels(ref_high)

        holding_qty = parse_signed_int(st.get("holding_qty"))
        avg_price = round(parse_float(st.get("avg_price")))
        if not in_watchlist and holding_qty <= 0 and ref_high <= 0:
            return None

        last_price = parse_signed_int(st.get("last_price") or (wl_entry or {}).get("last_price"))
        name = str((wl_entry or {}).get("name") or st.get("name") or self._code_to_name.get(code) or code).strip()
        return {
            "code": code,
            "name": name,
            "in_watchlist": in_watchlist,
            "ref_high": ref_high,
            "ref_high_locked": bool(st.get("ref_high_locked", (wl_entry or {}).get("ref_high_locked", False))),
            "n1_price": n1_price,
            "n2_price": n2_price,
            "n3_price": n3_price,
            "n4_price": n4_price,
            "holding_qty": holding_qty,
            "avg_price": avg_price,
            "last_price": last_price,
            "change_rate": st.get("last_change_rate"),
            "exchange": str(st.get("last_exchange") or "KRX"),
        }

    def _count_nzone_active_and_held_codes(self) -> tuple[set[str], set[str]]:
        nwl = load_nzone_watchlist_raw()
        state_raw = load_state_raw()
        active_codes = {
            normalize_stock_code(e.get("code"))
            for e in nwl
            if isinstance(e, dict) and e.get("active", True) and normalize_stock_code(e.get("code"))
        }
        held_codes: set[str] = set()
        for k, st in state_raw.items():
            if not str(k).upper().startswith("N:") or not isinstance(st, dict):
                continue
            if parse_signed_int(st.get("holding_qty")) > 0:
                held_codes.add(normalize_stock_code(str(k).split(":", 1)[1]))
        return active_codes, (active_codes | held_codes)

    def _get_zone_codes_map(self) -> dict[str, set[str]]:
        _, j_occ = self._count_active_and_held_codes()
        _, n_occ = self._count_nzone_active_and_held_codes()
        return {"J": j_occ, "N": n_occ}

    def sync_hub_subscriptions(self) -> list[str]:
        """J존 + N존 관심 종목 및 보유 종목 전체를 realtime_hub 최우선('high') 구독으로 동기화합니다."""
        zmap = self._get_zone_codes_map()
        high_codes = sorted(zmap["J"] | zmap["N"])
        high_res = self._realtime_hub.set_subscriptions(high_codes, priority="high")
        if self.dashboard is not None:
            try:
                self.dashboard.sync_realtime_subscriptions()
            except Exception as exc:
                logger.debug("대시보드 normal 구독 동기화 예외(격리됨): %s", exc)
        return high_res

    def _broadcast_sse(self, event_name: str, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or not self._sse_clients:
            return
        msg = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

        def _push() -> None:
            dead: list[asyncio.Queue[str]] = []
            for q in list(self._sse_clients):
                try:
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    q.put_nowait(msg)
                except Exception:
                    dead.append(q)
            for dq in dead:
                self._sse_clients.discard(dq)

        try:
            loop.call_soon_threadsafe(_push)
        except RuntimeError:
            pass

    def _broadcast_watchlist_snapshot_sse(self, reason: str = "sync") -> None:
        """최신 fzone_watchlist.json / fzone_state.json의 기준고점 및 J1·J2·J3 가격을 연결된 모든 브라우저에 즉시 푸시합니다."""
        try:
            wl_raw = load_watchlist_raw()
            state_raw = load_state_raw()
            latest_ticks = self._realtime_hub.get_all_latest()
            ts_str = now_kst().strftime("%H:%M:%S")

            for entry in wl_raw:
                if not isinstance(entry, dict) or not entry.get("active", True):
                    continue
                code = normalize_stock_code(entry.get("code"))
                if not code:
                    continue
                st = state_raw.get(code) if isinstance(state_raw.get(code), dict) else {}
                lt = latest_ticks.get(code)
                ref_high = parse_signed_int(st.get("ref_high") or entry.get("ref_high"))
                b1_price = parse_signed_int(st.get("b1_price") or entry.get("b1_price"))
                b2_price = parse_signed_int(st.get("b2_price") or entry.get("b2_price"))
                b3_price = parse_signed_int(st.get("b3_price") or entry.get("b3_price"))
                last_price = parse_signed_int(st.get("last_price") or entry.get("last_price"))
                if last_price <= 0 and lt is not None:
                    last_price = int(lt.current_price)
                entry_b3 = parse_signed_int(st.get("entry_b3"))
                holding_qty = parse_signed_int(st.get("holding_qty"))
                avg_price = parse_float(st.get("avg_price"))
                effective_sl = (entry_b3 if entry_b3 > 0 else b3_price) if holding_qty > 0 else b3_price
                eval_pl = (
                    int(round((last_price - avg_price) * holding_qty))
                    if holding_qty > 0 and avg_price > 0 and last_price > 0
                    else None
                )
                eval_return_pct = (
                    round(((last_price - avg_price) / avg_price) * 100.0, 2)
                    if holding_qty > 0 and avg_price > 0 and last_price > 0
                    else None
                )
                self._broadcast_sse(
                    "tick",
                    {
                        "code": code,
                        "name": str(entry.get("name") or (lt.name if lt else code)),
                        "current_price": last_price,
                        "change_rate": (
                            lt.change_rate
                            if lt is not None
                            else (parse_float(st.get("last_change_rate")) if st.get("last_change_rate") is not None else None)
                        ),
                        "high_price": max(ref_high, lt.high_price if lt is not None else 0),
                        "trading_value_eok": lt.trading_value_eok if lt is not None else 0.0,
                        "quote_time": lt.quote_time if lt is not None else str(st.get("last_quote_time") or ts_str),
                        "exchange": str(st.get("last_exchange") or (lt.exchange if lt else "KRX")),
                        "source": reason,
                        "ref_high": ref_high,
                        "b1_price": b1_price,
                        "b2_price": b2_price,
                        "b3_price": b3_price,
                        "effective_stop_loss": effective_sl,
                        "sl_locked": holding_qty > 0 and entry_b3 > 0,
                        "holding_qty": holding_qty,
                        "avg_price": round(avg_price),
                        "eval_pl": eval_pl,
                        "eval_return_pct": eval_return_pct,
                        "received_ts": ts_str,
                    },
                )

            self._broadcast_sse("watchlist_sync", {"reason": reason, "ts": ts_str})
        except Exception as exc:
            logger.warning("관심종목 스냅샷 SSE 브로드캐스트 오류: %s", exc)

    def _on_controller_hub_connected(self, is_reconnect: bool) -> None:
        """컨트롤러 WebSocket 재연결 시(봇 정지 상태일 때) 미보유 종목 기준고점을 REST로 1회 동기화합니다."""
        if not is_reconnect:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if self.get_bot_status().get("running"):
            return

        def _schedule() -> None:
            asyncio.create_task(self.refresh_watchlist_prices(auto=True))

        try:
            loop.call_soon_threadsafe(_schedule)
        except RuntimeError:
            pass

    async def _watch_bot_startup_sync_and_push(self, prev_wl_mtime: float, prev_st_mtime: float) -> None:
        """봇 시작 직후 봇이 기준고점(ref_high)을 동기화해 파일에 저장하는 즉시 브라우저 화면에 SSE로 푸시합니다."""
        last_wl = prev_wl_mtime
        last_st = prev_st_mtime
        try:
            for _ in range(35):  # 최대 약 25초간 감지 (추가 키움 API 호출 없음 -> 429 무영향)
                await asyncio.sleep(0.7)
                if not self.get_bot_status().get("running"):
                    return
                cur_wl = WATCHLIST_PATH.stat().st_mtime if WATCHLIST_PATH.exists() else 0.0
                active_st = get_active_state_path()
                cur_st = active_st.stat().st_mtime if active_st.exists() else 0.0
                if cur_wl > last_wl or cur_st > last_st:
                    last_wl = max(last_wl, cur_wl)
                    last_st = max(last_st, cur_st)
                    self._last_watchlist_refresh_at = now_kst().strftime("%H:%M:%S")
                    self._broadcast_watchlist_snapshot_sse(reason="bot_startup_sync")
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("봇 시작 고점동기화 감시 태스크 오류(무시): %s", exc)

    def _on_realtime_tick(self, tick: RealtimeTick) -> None:
        """실시간 WebSocket(0B) 시세 수신 시 J존 상태 즉시 반영 + 브라우저 SSE 푸시."""
        code = tick.code
        today_str = now_kst().date().strftime("%Y-%m-%d")
        state_raw = load_state_raw()
        wl_raw = load_watchlist_raw()
        wl_entry = next(
            (e for e in wl_raw if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
            None,
        )
        existing_st = state_raw.get(code) if isinstance(state_raw.get(code), dict) else None

        ref_high = parse_signed_int((existing_st or {}).get("ref_high") or (wl_entry or {}).get("ref_high"))
        b1_price = parse_signed_int((existing_st or {}).get("b1_price") or (wl_entry or {}).get("b1_price"))
        b2_price = parse_signed_int((existing_st or {}).get("b2_price") or (wl_entry or {}).get("b2_price"))
        b3_price = parse_signed_int((existing_st or {}).get("b3_price") or (wl_entry or {}).get("b3_price"))
        entry_b3 = parse_signed_int((existing_st or {}).get("entry_b3"))
        holding_qty = parse_signed_int((existing_st or {}).get("holding_qty"))
        avg_price = parse_float((existing_st or {}).get("avg_price"))

        # 봇이 정지 중일 때도 컨트롤러에서 미보유 당일 고점 돌파 -> ref_high/J1/J2/J3 즉시 계산·저장
        # (단, NXT 프리마켓 08:00~08:50에서 프리마켓 고점갱신 옵션이 OFF이면 ref_high는 유지하고 현재가만 반영)
        bot_running = bool(self.get_bot_status().get("running"))
        sess_now = get_market_session(now_kst(), self._active_mode, nxt_enabled=self._nxt_enabled)
        if wl_entry is not None and wl_entry.get("active", True) and not bot_running:
            skip_pre_ref = (
                sess_now.session == "NXT_PRE"
                and not self._nxt_premarket_ref_high_enabled
                and holding_qty == 0
            )
            if skip_pre_ref:
                new_st = dict(existing_st) if isinstance(existing_st, dict) else {
                    "code": code,
                    "name": str(wl_entry.get("name") or tick.name or code),
                    "confirmed_date": str(wl_entry.get("confirmed_date") or ""),
                    "active": True,
                }
                new_st["last_price"] = tick.current_price
                new_st["last_exchange"] = tick.exchange
                events = []
            else:
                new_st, events = apply_jzone_quote_update(
                    existing_st,
                    code=code,
                    name=str(wl_entry.get("name") or tick.name or code),
                    confirmed_date=str(wl_entry.get("confirmed_date") or ""),
                    current_price=tick.current_price,
                    intraday_high=tick.high_price,
                    today_str=today_str,
                )
                new_st["last_exchange"] = tick.exchange
                ref_high = parse_signed_int(new_st.get("ref_high"))
                b1_price = parse_signed_int(new_st.get("b1_price"))
                b2_price = parse_signed_int(new_st.get("b2_price"))
                b3_price = parse_signed_int(new_st.get("b3_price"))
                entry_b3 = parse_signed_int(new_st.get("entry_b3"))
                holding_qty = parse_signed_int(new_st.get("holding_qty"))
                avg_price = parse_float(new_st.get("avg_price"))

            now_m = time.monotonic()
            last_p = self._last_ws_persist_mono.get(code, 0.0)
            if events or (now_m - last_p) >= 5.0:
                self._last_ws_persist_mono[code] = now_m
                try:
                    state_raw[code] = new_st
                    atomic_write_json(get_active_state_path(), state_raw)
                    if sync_watchlist_entry_prices(wl_raw, code, new_st):
                        atomic_write_json(WATCHLIST_PATH, wl_raw)
                    self._last_watchlist_refresh_at = tick.received_ts
                except Exception as exc:
                    logger.warning("실시간 틱 상태 저장 오류(%s): %s", code, exc)
                for ev in events:
                    append_controller_log(ev, level="JZONE")

        effective_sl = (entry_b3 if entry_b3 > 0 else b3_price) if holding_qty > 0 else b3_price
        eval_pl = (
            int(round((tick.current_price - avg_price) * holding_qty))
            if holding_qty > 0 and avg_price > 0 and tick.current_price > 0
            else None
        )
        eval_return_pct = (
            round(((tick.current_price - avg_price) / avg_price) * 100.0, 2)
            if holding_qty > 0 and avg_price > 0
            else None
        )
        self._broadcast_sse(
            "tick",
            {
                "code": code,
                "name": tick.name or str((wl_entry or {}).get("name") or ""),
                "active": bool((existing_st or {}).get("active", True)) and bool((wl_entry or {}).get("active", True)),
                "current_price": tick.current_price,
                "change_rate": tick.change_rate,
                "high_price": tick.high_price,
                "trading_value_eok": tick.trading_value_eok,
                "quote_time": tick.quote_time,
                "exchange": tick.exchange,
                "source": tick.source,
                "ref_high": ref_high,
                "b1_price": b1_price,
                "b2_price": b2_price,
                "b3_price": b3_price,
                "effective_stop_loss": effective_sl,
                "sl_locked": holding_qty > 0 and entry_b3 > 0,
                "holding_qty": holding_qty,
                "avg_price": round(avg_price),
                "eval_pl": eval_pl,
                "eval_return_pct": eval_return_pct,
                "received_ts": tick.received_ts,
            },
        )

        # 마켓 대시보드 종목 실시간 반영 및 활성 탭 SSE 푸시 (독립 try-except 격리)
        if self.dashboard is not None:
            try:
                dash_patch = self.dashboard.apply_realtime_tick(tick)
                if dash_patch:
                    self._broadcast_sse("dashboard_tick", dash_patch)
            except Exception as exc:
                logger.debug("대시보드 실시간 틱 브로드캐스트 예외(격리됨): %s", exc)

    async def _background_watchlist_sync_loop(self) -> None:
        """실시간 WebSocket 구독 동기화 + 비연결 시 15초 REST 폴백 + 장 마감 15:35 자동 스캔."""
        try:
            self._loop = asyncio.get_running_loop()
            self.sync_hub_subscriptions()
            self._realtime_hub.start()

            await asyncio.sleep(1.5)
            try:
                await self.get_account_summary(force=True)
            except Exception as exc:
                logger.warning("초기 실전계좌 잔액 동기화 실패: %s", exc)
            try:
                if is_krx_business_day(now_kst().date()):
                    await self.refresh_watchlist_prices(auto=True)
            except Exception as exc:
                logger.warning("초기 관심종목 자동 동기화 실패: %s", exc)

            # 09:00 이후 컨트롤러를 늦게 켠 경우에도 당일 신규상장주 자동 등록 이력이 없으면 서버 시작 시 1회 보완 실행
            try:
                boot_dt = now_kst()
                if is_krx_business_day(boot_dt.date()) and (boot_dt.hour, boot_dt.minute) >= (9, 0) and self.dashboard is not None:
                    dcfg = load_dashboard_config()
                    ipo_sync = dcfg.get("ipo_auto_sync") or {}
                    boot_today = boot_dt.date().strftime("%Y-%m-%d")
                    if ipo_sync.get("last_final_check_date") != boot_today:
                        self._last_ipo_sync_attempt_mono = time.monotonic()
                        await self.check_and_register_today_ipos(stage="final")
            except Exception as ipo_boot_exc:
                logger.warning("서버 시작 시 신규상장주 보완 확인 오류(격리됨): %s", ipo_boot_exc)

            # 15:35~16:00 사이 컨트롤러가 재시작된 경우 당일 미실행된 존(J존/N존)이 있으면 즉시 1회 보완 실행
            try:
                await self._run_pending_scheduled_scans(now_kst(), startup_catchup=True)
            except Exception as boot_scan_exc:
                logger.warning("서버 시작 시 자동 스캔 보완 확인 오류: %s", boot_scan_exc)

            while True:
                await asyncio.sleep(15.0)
                self.sync_hub_subscriptions()
                self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})

                now_dt = now_kst()
                if is_krx_holiday(now_dt.date()):
                    continue
                hm = (now_dt.hour, now_dt.minute)
                hub_status = self._realtime_hub.get_status()
                sess_now = get_market_session(now_dt, self._active_mode, nxt_enabled=self._nxt_enabled)

                # 매일 장 시작 당일 신규상장주 자동 등록 스케줄러 (08:55 1차 확인 -> 09:00 장 시작 최종 확인, 하루 1회 중복 방지)
                if self.dashboard is not None:
                    try:
                        dcfg = load_dashboard_config()
                        ipo_sync = dcfg.get("ipo_auto_sync") or {}
                        today_str_ipo = now_dt.date().strftime("%Y-%m-%d")
                        now_m_ipo = time.monotonic()
                        if (now_m_ipo - self._last_ipo_sync_attempt_mono) >= 60.0:
                            if (8, 55) <= hm < (9, 0) and ipo_sync.get("last_pre_check_date") != today_str_ipo:
                                self._last_ipo_sync_attempt_mono = now_m_ipo
                                await self.check_and_register_today_ipos(stage="pre")
                            elif (9, 0) <= hm <= (20, 0) and ipo_sync.get("last_final_check_date") != today_str_ipo:
                                self._last_ipo_sync_attempt_mono = now_m_ipo
                                await self.check_and_register_today_ipos(stage="final")
                    except Exception as ipo_exc:
                        logger.warning("당일 신규상장주 자동 등록 스케줄러 오류(격리됨): %s", ipo_exc)
                # WebSocket이 정상 연결되지 않았을 때만 장중/NXT 시간대 15초 REST 자동 폴백 실행 (429 유량 보호)
                if (sess_now.tradable or ((8, 50) <= hm <= (15, 40))) and not hub_status.get("connected"):
                    try:
                        await self.refresh_watchlist_prices(auto=True)
                    except Exception as exc:
                        logger.warning("장중 관심종목 자동 동기화 오류: %s", exc)

                # J존(last_jzone_auto_scan_date) · N존(last_nzone_auto_scan_date) 각각 독립 스케줄 실행
                await self._run_pending_scheduled_scans(now_dt, startup_catchup=False)

                # 장 마감 일일 요약 텔레그램 알림 (평일 15:35 이후 1일 1회)
                try:
                    today_str = now_dt.date().strftime("%Y-%m-%d")
                    if (15, 35) <= hm <= (20, 0):
                        tg_cfg = load_telegram_config()
                        if tg_cfg.get("enabled") and tg_cfg.get("last_daily_summary_date") != today_str:
                            if mark_daily_summary_sent(today_str):
                                await self.send_daily_summary_telegram(today_str)
                except Exception as tg_exc:
                    logger.warning("장 마감 일일 요약 텔레그램 발송 오류: %s", tg_exc)
        except asyncio.CancelledError:
            return

    async def _run_pending_scheduled_scans(self, now_dt: datetime, *, startup_catchup: bool = False) -> None:
        """
        J존(last_jzone_auto_scan_date)과 N존(last_nzone_auto_scan_date)의 예약 자동 스캔을
        완전히 분리된 실행 이력으로 각각 독립 실행합니다.
        - 15:35 이후 컨트롤러가 켜져 있거나 16:00 전까지 재시작된 경우 미실행 존만 1회 보완 실행합니다.
        """
        if is_krx_holiday(now_dt.date()):
            return
        hm = (now_dt.hour, now_dt.minute)
        today_str = now_dt.date().strftime("%Y-%m-%d")
        end_hm = (16, 0) if startup_catchup else (20, 0)

        # 1) J존 독립 예약 자동 스캔
        ran_jzone = False
        try:
            cfg = load_scanner_config()
            last_j_dt = str(cfg.get("last_jzone_auto_scan_date") or cfg.get("last_auto_scan_date") or "").strip()
            if cfg.get("auto_scan_enabled") and last_j_dt != today_str:
                tm_parts = str(cfg.get("auto_scan_time") or "15:35").split(":")
                target_hm = (int(tm_parts[0]), int(tm_parts[1]))
                now_m = time.monotonic()
                if (
                    target_hm <= hm <= end_hm
                    and not self._scanning
                    and not self._nzone_scanning
                    and (startup_catchup or (now_m - self._last_jzone_autoscan_attempt_mono) >= 60.0)
                ):
                    self._last_jzone_autoscan_attempt_mono = now_m
                    reason_tag = "재시작 보완" if startup_catchup else "예약"
                    append_controller_log(
                        f"[J존 스캐너] 장 마감 후 {reason_tag} 자동 스캔({cfg.get('auto_scan_time', '15:35')})을 시작합니다."
                    )
                    await self.run_fzone_plus_scan(auto_add=True, trigger="scheduled")
                    ran_jzone = True
        except Exception as scan_exc:
            logger.warning("J존 예약 자동 스캔 처리 오류(60초 후 재시도): %s", scan_exc)
            append_controller_log(f"[J존 스캐너] 예약 자동 스캔 오류(60초 후 재시도): {scan_exc}", level="WARN")

        if ran_jzone:
            await asyncio.sleep(2.0)
            now_dt = now_kst()
            hm = (now_dt.hour, now_dt.minute)

        # 2) N존 독립 예약 자동 스캔 (J존 성공/실패 여부와 무관하게 독립 실행)
        try:
            ncfg = load_nzone_scanner_config()
            last_n_dt = str(ncfg.get("last_nzone_auto_scan_date") or ncfg.get("last_auto_scan_date") or "").strip()
            if ncfg.get("auto_scan_enabled") and last_n_dt != today_str:
                tm_parts = str(ncfg.get("auto_scan_time") or "15:35").split(":")
                target_hm = (int(tm_parts[0]), int(tm_parts[1]))
                now_m = time.monotonic()
                if (
                    target_hm <= hm <= end_hm
                    and not self._nzone_scanning
                    and not self._scanning
                    and (startup_catchup or (now_m - self._last_nzone_autoscan_attempt_mono) >= 60.0)
                ):
                    self._last_nzone_autoscan_attempt_mono = now_m
                    reason_tag = "재시작 보완" if startup_catchup else "예약"
                    append_controller_log(
                        f"[N존 스캐너] 장 마감 후 {reason_tag} 자동 스캔({ncfg.get('auto_scan_time', '15:35')})을 시작합니다."
                    )
                    await self.run_nzone_scan(auto_add=True, trigger="scheduled")
        except Exception as nscan_exc:
            logger.warning("N존 예약 자동 스캔 처리 오류(60초 후 재시도): %s", nscan_exc)
            append_controller_log(f"[N존 스캐너] 예약 자동 스캔 오류(60초 후 재시도): {nscan_exc}", level="WARN")

    async def check_and_register_today_ipos(
        self,
        *,
        stage: str = "manual",
        target_date_str: str | None = None,
    ) -> dict[str, Any]:
        """당일 신규상장주를 조회해 잔나비마켓 '신규주' 카드에 자동 등록하고 로그·텔레그램 알림을 남깁니다."""
        if self.dashboard is None:
            raise RuntimeError("잔나비마켓 모듈이 초기화되지 않았습니다.")
        res = await self.dashboard.sync_daily_ipo_listings(
            target_date_str=target_date_str,
            stage=stage,
        )
        added = res.get("added") or []
        tdate = res.get("target_date") or now_kst().date().strftime("%Y-%m-%d")
        src = res.get("source") or "none"
        err = res.get("error") or ""

        if err:
            append_controller_log(f"[신규주 자동등록] 조회 실패({tdate}, {stage}): {err}", level="WARN")
        elif added:
            names_txt = ", ".join(f"{a['name']}({a['code']})" for a in added)
            append_controller_log(
                f"[신규주 자동등록] 오늘 신규상장주 추가: {names_txt} (소스: {src})",
                level="INFO",
            )
            send_telegram_async(
                f"🆕 [🐵 잔나비] [신규주 자동등록] 오늘 상장: {names_txt}\n"
                f"• 잔나비마켓 '신규주' 카드 맨 위에 자동 등록 및 실시간 시세 구독 완료",
                mode=self._active_mode,
                test_mode=read_test_mode_flag(),
                respect_enabled=True,
            )
        elif stage in ("final", "manual"):
            append_controller_log(
                f"[신규주 자동등록] 오늘({tdate}) 신규상장 일반주 없음 (소스: {src}, 단계: {stage})",
                level="INFO",
            )
        return res

    def start_background_sync(self) -> None:
        if self._bg_sync_task is None or self._bg_sync_task.done():
            self._bg_sync_task = asyncio.create_task(self._background_watchlist_sync_loop())
        if self.dashboard is not None:
            try:
                self.dashboard.start()
            except Exception as exc:
                logger.warning("대시보드 백그라운드 시작 오류(격리됨): %s", exc)

    async def shutdown(self) -> None:
        if self.dashboard is not None:
            try:
                await self.dashboard.stop()
            except Exception:
                pass
        self._realtime_hub.stop()
        if self._bg_sync_task is not None and not self._bg_sync_task.done():
            self._bg_sync_task.cancel()
            try:
                await self._bg_sync_task
            except asyncio.CancelledError:
                pass
            self._bg_sync_task = None
        # 컨트롤러가 직접 띄운 봇 프로세스가 있으면 안전하게 종료
        if self._bot_proc is not None and self._bot_proc.poll() is None:
            try:
                self._bot_proc.terminate()
                try:
                    self._bot_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    kill_pid_tree(self._bot_proc.pid)
            except Exception:
                pass
            self._bot_proc = None
            PID_FILE_PATH.unlink(missing_ok=True)

    async def _run_kiwoomcli(self, args: list[str], *, expect_json: bool = True) -> Any:
        """활성 계좌 프로필(모의계좌/실전계좌) 전용 직렬화·유량보호 CLI 호출."""
        if "--mode" in args:
            raise RuntimeError("안전장치 차단: --mode 직접 지정은 금지됩니다.")
        if "--profile" not in args:
            raise RuntimeError(f"안전장치 차단: --profile 없이 실행할 수 없습니다.")
        pidx = args.index("--profile")
        if pidx + 1 >= len(args) or args[pidx + 1] not in ALLOWED_PROFILES:
            raise RuntimeError(f"안전장치 차단: 허용되지 않은 계좌 프로필입니다.")
        if "orders" in args:
            raise RuntimeError("안전장치 차단: 컨트롤러에서 직접 주문 명령을 실행할 수 없습니다.")

        async with self._cli_lock:
            now_mono = time.monotonic()
            if self._last_cli_monotonic > 0:
                gap = now_mono - self._last_cli_monotonic
                if gap < CLI_CALL_MIN_INTERVAL_SEC:
                    await asyncio.sleep(CLI_CALL_MIN_INTERVAL_SEC - gap)

            cmd = [KIWOOMCLI_BIN, *args]

            def _exec() -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=CLI_TIMEOUT_SEC,
                    env=build_safe_env(),
                    check=False,
                )

            try:
                completed = await asyncio.to_thread(_exec)
            finally:
                self._last_cli_monotonic = time.monotonic()

        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        combined = "\n".join(p for p in (stderr, stdout) if p)

        if completed.returncode != 0:
            lowered = combined.lower()
            if "429" in lowered or "유량" in combined or "초당" in combined:
                raise RuntimeError("키움 API 유량 제한(429) — 잠시 후 자동 재시도합니다.")
            raise RuntimeError(f"kiwoomcli 오류: {combined[:300] or f'종료코드 {completed.returncode}'}")

        if not expect_json:
            return stdout

        if not stdout:
            raise RuntimeError("kiwoomcli가 빈 응답을 반환했습니다.")

        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as exc:
            match = re.search(r"(\{.*\})", stdout, flags=re.DOTALL)
            if not match:
                raise RuntimeError(f"JSON 응답 파싱 실패: {stdout[:200]}") from exc
            data = json.loads(match.group(1))

        if isinstance(data, dict) and "return_code" in data:
            rc = data.get("return_code")
            if rc not in (0, "0", None):
                msg = str(data.get("return_msg") or "API 오류")
                if "429" in msg or "유량" in msg or "초당" in msg:
                    raise RuntimeError(f"키움 API 유량 제한(429): {msg}")
                raise RuntimeError(f"키움 API 오류({rc}): {msg}")
        return data

    async def verify_active_profile(self, profile: str | None = None) -> bool:
        target = profile or self._active_profile
        if target not in ALLOWED_PROFILES:
            raise RuntimeError(f"안전장치 차단: 허용되지 않은 계좌 프로필({target})입니다.")
        if target in self._verified_profiles:
            return True
        expected_mode = ALLOWED_PROFILES[target]
        status_text = await self._run_kiwoomcli(
            ["auth", "status", "--profile", target],
            expect_json=False,
        )
        is_demo = "모드: demo" in status_text and "mockapi.kiwoom.com" in status_text
        is_real = "모드: real" in status_text and "https://api.kiwoom.com" in status_text
        if expected_mode == "demo" and (not is_demo or is_real):
            raise RuntimeError(f"안전장치 차단: '--profile {target}'가 모의투자(demo)로 확인되지 않았습니다.")
        if expected_mode == "real" and (not is_real or is_demo):
            raise RuntimeError(f"안전장치 차단: '--profile {target}'가 실전투자(real)로 확인되지 않았습니다.")
        self._verified_profiles.add(target)
        return True

    async def verify_demo_profile(self) -> bool:
        return await self.verify_active_profile(self._active_profile)

    async def send_daily_summary_telegram(self, today_str: str) -> None:
        """장 마감 후(15:35) 당일 매매 건수·실현손익·일별 수익률·보유 현황 요약을 텔레그램으로 비동기 발송합니다."""
        today_dt = date.fromisoformat(today_str)
        acc = await self.get_account_summary(force=True)
        cal = await self.get_monthly_calendar(today_dt.year, today_dt.month, force=True)
        pnl_data = await self.get_daily_pnl_chart_data(range_key="1w", force=False)

        day_info = (cal.get("days") or {}).get(today_str) or {}
        trade_cnt = int(day_info.get("trade_count") or 0)
        rlzt_pl = int(day_info.get("realized_pl") or 0)

        pnl_summary = pnl_data.get("summary") or {}
        daily_ret = float(pnl_summary.get("today_return_pct") or day_info.get("return_rate") or 0.0)
        total_assets = int(acc.get("total_assets") or pnl_summary.get("today_assets") or 0)

        holdings = acc.get("holdings") or []
        if holdings:
            h_lines = [
                f"  - {h['name']}({h['code']}): {h['qty']:,}주 | {h['eval_pl']:+,}원 ({h['return_rate']:+.2f}%)"
                for h in holdings
            ]
            hold_txt = "\n".join(h_lines)
        else:
            hold_txt = "  - 현재 보유 종목 없음"

        msg = (
            f"📊 [🐵 잔나비 · 장 마감 일일 요약] ({today_str})\n"
            f"• 당일 총 매매 건수: {trade_cnt}건\n"
            f"• 당일 실현손익: {rlzt_pl:+,}원\n"
            f"• 일별 수익률: {daily_ret:+.2f}% (총 평가자산 {total_assets:,}원)\n"
            f"• 현재 보유 현황:\n{hold_txt}"
        )
        send_telegram_async(
            msg,
            mode=self._active_mode,
            test_mode=read_test_mode_flag(),
            respect_enabled=True,
        )
        append_controller_log(f"[텔레그램] 장 마감 일일 요약({today_str}) 발송 요청 완료")

    async def test_telegram_notification(self, body: TelegramTestRequest | None = None) -> dict[str, Any]:
        req = body or TelegramTestRequest()
        prefix = format_mode_prefix(mode=self._active_mode, test_mode=read_test_mode_flag())
        test_msg = f"{prefix} ✅ 🐵 잔나비 텔레그램 연동 테스트 성공!"
        ok, detail = await asyncio.to_thread(
            send_telegram_sync,
            test_msg,
            bot_token=req.bot_token,
            chat_id=req.chat_id,
            timeout_sec=10.0,
        )
        if not ok:
            raise RuntimeError(detail)
        append_controller_log(f"[텔레그램] 테스트 알림 발송 성공 ({prefix})")
        return {"ok": True, "message": detail, "sent_text": test_msg}

    def get_trading_config(self) -> dict[str, Any]:
        return {
            "profile": self._active_profile,
            "mode": self._active_mode,
            "real_max_per_stock_krw": self._real_max_per_stock_krw,
            "max_slots": self._max_slots,
            "nxt_enabled": self._nxt_enabled,
            "nxt_premarket_ref_high_enabled": self._nxt_premarket_ref_high_enabled,
            "pyramid_mode_enabled": self._pyramid_mode_enabled,
            "jzone_enabled": self._jzone_enabled,
            "nzone_enabled": self._nzone_enabled,
            "available_profiles": [
                {"profile": "실전계좌", "mode": "real", "label": "실전계좌(real)"},
            ],
            "realtime": self._realtime_hub.get_status(),
        }

    async def update_trading_config(self, body: TradingConfigRequest) -> dict[str, Any]:
        target_profile = str(body.profile or "실전계좌").strip()
        if target_profile not in ALLOWED_PROFILES:
            raise ValueError(f"허용되지 않은 계좌 프로필입니다: {target_profile}")
        target_mode = ALLOWED_PROFILES[target_profile]
        cap = int(body.real_max_per_stock_krw or 0)
        if cap < 0:
            raise ValueError("실전 1종목 최대 매수 한도는 0원(제한 없음) 또는 양의 금액이어야 합니다.")

        if body.max_slots is None:
            eff_max_slots = self._max_slots
        else:
            try:
                eff_max_slots = int(body.max_slots)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"최대 매수 슬롯 수는 {MIN_MAX_BUY_SLOTS}~{MAX_MAX_BUY_SLOTS} 사이의 정수여야 합니다.") from exc
            if eff_max_slots < MIN_MAX_BUY_SLOTS or eff_max_slots > MAX_MAX_BUY_SLOTS:
                raise ValueError(f"최대 매수 슬롯 수는 {MIN_MAX_BUY_SLOTS}~{MAX_MAX_BUY_SLOTS} 사이의 정수여야 합니다.")

        profile_changed = target_profile != self._active_profile
        if profile_changed and self.get_bot_status().get("running"):
            raise RuntimeError("계좌 프로필을 전환하려면 먼저 [⏹ 봇 중지]를 눌러 실행 중인 봇을 중지해 주세요.")
        if target_mode == "real" and profile_changed and not body.confirmed_real:
            raise ValueError("실전(real) 모드 전환에는 2차 안전 확인이 필요합니다.")

        if profile_changed:
            await self.verify_active_profile(target_profile)

        eff_pyramid = (
            self._pyramid_mode_enabled
            if body.pyramid_mode_enabled is None
            else bool(body.pyramid_mode_enabled)
        )
        eff_jzone = self._jzone_enabled if body.jzone_enabled is None else bool(body.jzone_enabled)
        eff_nzone = self._nzone_enabled if body.nzone_enabled is None else bool(body.nzone_enabled)

        async with self._file_lock:
            saved = save_trading_config(
                profile=target_profile,
                real_max_per_stock_krw=cap,
                max_slots=eff_max_slots,
                nxt_enabled=bool(body.nxt_enabled),
                nxt_premarket_ref_high_enabled=bool(body.nxt_premarket_ref_high_enabled),
                pyramid_mode_enabled=eff_pyramid,
                jzone_enabled=eff_jzone,
                nzone_enabled=eff_nzone,
            )

        nxt_changed = (self._nxt_enabled != bool(saved["nxt_enabled"]))
        self._active_profile = str(saved["profile"])
        self._active_mode = str(saved["mode"])
        self._real_max_per_stock_krw = int(saved["real_max_per_stock_krw"])
        self._max_slots = normalize_max_slots(saved.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
        self._nxt_enabled = bool(saved["nxt_enabled"])
        self._nxt_premarket_ref_high_enabled = bool(saved["nxt_premarket_ref_high_enabled"])
        self._pyramid_mode_enabled = bool(saved.get("pyramid_mode_enabled", False))
        self._jzone_enabled = bool(saved.get("jzone_enabled", True))
        self._nzone_enabled = bool(saved.get("nzone_enabled", True))

        if profile_changed or nxt_changed:
            if profile_changed:
                self._account_cache = None
                self._account_cache_mono = 0.0
                self._calendar_cache.clear()
            self._realtime_hub.reconfigure(
                profile=self._active_profile,
                mode=self._active_mode,
                nxt_enabled=self._nxt_enabled,
            )
            self.sync_hub_subscriptions()
            self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})

        mode_kr = "🔴 실전(real)" if self._active_mode == "real" else "모의(demo)"
        cap_desc = f"{self._real_max_per_stock_krw:,}원" if self._real_max_per_stock_krw > 0 else "한도 제한 없음 (균등 배분)"
        slot_pct = (USABLE_CASH_RATIO * 100.0) / self._max_slots
        pyramid_desc = (
            "ON (익절 +3.5%/+4.5%/+5.5%)"
            if self._pyramid_mode_enabled
            else "OFF (익절 +4%/+5%/+6%)"
        )
        append_controller_log(
            f"계좌/슬롯/전략 설정 변경 -> {self._active_profile} [{mode_kr}] · "
            f"최대 슬롯 {self._max_slots}슬롯(종목당 {slot_pct:.2f}%) · "
            f"J존={'ON' if self._jzone_enabled else 'OFF'} · N존={'ON' if self._nzone_enabled else 'OFF'} · "
            f"실전 한도 {cap_desc} · NXT={'ON' if self._nxt_enabled else 'OFF'} · "
            f"프리마켓 고점갱신={'ON' if self._nxt_premarket_ref_high_enabled else 'OFF'} · "
            f"불타기(+2%)={pyramid_desc}",
            level="WARN" if self._active_mode == "real" else "INFO",
        )
        return self.get_trading_config()

    # ==================== 봇 프로세스 제어 ====================

    def get_bot_status(self) -> dict[str, Any]:
        running = False
        pid: int | None = None
        started_at = self._bot_started_at
        uptime_sec: int | None = None

        if self._bot_proc is not None:
            if self._bot_proc.poll() is None:
                running = True
                pid = self._bot_proc.pid
                if self._bot_started_mono is not None:
                    uptime_sec = max(0, int(time.monotonic() - self._bot_started_mono))
            else:
                self._bot_proc = None
                self._bot_started_at = None
                self._bot_started_mono = None
                PID_FILE_PATH.unlink(missing_ok=True)
        elif PID_FILE_PATH.exists():
            try:
                info = json.loads(PID_FILE_PATH.read_text(encoding="utf-8"))
                saved_pid = int(info.get("pid") or 0)
                if is_pid_alive(saved_pid):
                    running = True
                    pid = saved_pid
                    started_at = info.get("started_at")
                else:
                    PID_FILE_PATH.unlink(missing_ok=True)
            except Exception:
                PID_FILE_PATH.unlink(missing_ok=True)

        # PID 파일이 없더라도 외부/이전 실행으로 남아 있는 fzone_auto_bot.py 프로세스를 주기적으로 감지(5초 캐시)
        if not running:
            now_m = time.monotonic()
            if (now_m - self._last_pid_scan_mono) >= 5.0:
                self._last_pid_scan_mono = now_m
                self._cached_ext_bot_pids = find_running_bot_pids()
            alive_ext = [p for p in self._cached_ext_bot_pids if is_pid_alive(p)]
            self._cached_ext_bot_pids = alive_ext
            if alive_ext:
                running = True
                pid = alive_ext[0]

        return {
            "running": running,
            "pid": pid,
            "started_at": started_at,
            "uptime_sec": uptime_sec,
            "test_mode": read_test_mode_flag(),
            "profile": self._active_profile,
            "mode": self._active_mode,
        }

    async def start_bot(self) -> dict[str, Any]:
        async with self._bot_lock:
            # 기존에 실행 중인(또는 중복/잔여) fzone_auto_bot.py 프로세스가 있으면 먼저 확실히 정리해 1개만 실행
            existing_pids = await asyncio.to_thread(find_running_bot_pids)
            if self._bot_proc is not None and self._bot_proc.poll() is None:
                if self._bot_proc.pid not in existing_pids:
                    existing_pids.append(self._bot_proc.pid)

            if existing_pids:
                if len(existing_pids) == 1 and self._bot_proc is not None and self._bot_proc.poll() is None and self._bot_proc.pid == existing_pids[0]:
                    return {"action": "already_running", "status": self.get_bot_status()}
                cleaned = await asyncio.to_thread(cleanup_all_bot_processes)
                self._bot_proc = None
                self._bot_started_at = None
                self._bot_started_mono = None
                self._cached_ext_bot_pids = []
                self._last_pid_scan_mono = 0.0
                if cleaned:
                    append_controller_log(
                        f"[중복 실행 방지] 기존 실행 중이던 봇 프로세스({', '.join(f'PID {p}' for p in cleaned)})를 정리한 뒤 단일 봇으로 새로 시작합니다.",
                        level="WARN",
                    )
                    await asyncio.sleep(0.6)

            python_exe = str(VENV_PYTHON_PATH) if VENV_PYTHON_PATH.exists() else sys.executable
            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            test_mode = read_test_mode_flag()
            mode_label = (
                f"연습 모드(TEST_MODE=True · 가상 기준자금 {TEST_VIRTUAL_CAPITAL_KRW:,}원)"
                if test_mode
                else "실제 실전주문 모드(TEST_MODE=False)"
            )
            append_controller_log(f"잔나비 봇 실행 요청 ({mode_label})")

            active_st = get_active_state_path(test_mode)
            prev_wl_mtime = WATCHLIST_PATH.stat().st_mtime if WATCHLIST_PATH.exists() else 0.0
            prev_st_mtime = active_st.stat().st_mtime if active_st.exists() else 0.0

            proc = subprocess.Popen(
                [python_exe, str(BOT_SCRIPT_PATH)],
                cwd=str(BASE_DIR),
                env=build_safe_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            self._bot_proc = proc
            self._bot_started_at = now_kst().strftime("%Y-%m-%d %H:%M:%S")
            self._bot_started_mono = time.monotonic()
            self._cached_ext_bot_pids = [proc.pid]
            atomic_write_json(
                PID_FILE_PATH,
                {"pid": proc.pid, "started_at": self._bot_started_at, "test_mode": test_mode},
            )

            # 1.2초 대기 후 즉시 종료 여부 확인
            await asyncio.sleep(1.2)
            rc = proc.poll()
            if rc is not None:
                self._bot_proc = None
                self._bot_started_at = None
                self._bot_started_mono = None
                self._cached_ext_bot_pids = []
                PID_FILE_PATH.unlink(missing_ok=True)
                recent = self.read_recent_logs(10).get("lines", [])
                err_hint = recent[-1] if recent else f"종료코드 {rc}"
                raise RuntimeError(f"봇이 시작 직후 종료되었습니다 (코드 {rc}): {err_hint}")

            # 봇 시작 직후 REST 기준고점 동기화가 완료되는 즉시 웹 컨트롤러 표에 실시간 푸시
            if self._startup_sync_watch_task is not None and not self._startup_sync_watch_task.done():
                self._startup_sync_watch_task.cancel()
            self._startup_sync_watch_task = asyncio.create_task(
                self._watch_bot_startup_sync_and_push(prev_wl_mtime, prev_st_mtime)
            )
            self._broadcast_watchlist_snapshot_sse(reason="bot_started")

            return {"action": "started", "status": self.get_bot_status()}

    async def stop_bot(self) -> dict[str, Any]:
        async with self._bot_lock:
            stopped_pids: list[int] = []
            if self._bot_proc is not None and self._bot_proc.poll() is None:
                pid = self._bot_proc.pid
                try:
                    self._bot_proc.terminate()
                    await asyncio.to_thread(self._bot_proc.wait, 3)
                except subprocess.TimeoutExpired:
                    await asyncio.to_thread(kill_pid_tree, pid)
                except Exception:
                    await asyncio.to_thread(kill_pid_tree, pid)
                stopped_pids.append(pid)
                self._bot_proc = None

            # 잔여/중복 fzone_auto_bot.py 프로세스까지 전수 정리
            extra_killed = await asyncio.to_thread(cleanup_all_bot_processes)
            for p in extra_killed:
                if p not in stopped_pids:
                    stopped_pids.append(p)

            self._bot_started_at = None
            self._bot_started_mono = None
            self._cached_ext_bot_pids = []
            self._last_pid_scan_mono = time.monotonic()
            PID_FILE_PATH.unlink(missing_ok=True)

            if not stopped_pids:
                return {"action": "already_stopped", "status": self.get_bot_status()}

            pid_desc = ", ".join(f"PID {p}" for p in stopped_pids)
            append_controller_log(f"사용자 요청으로 잔나비 봇({pid_desc})을 모두 중지했습니다.")
            return {"action": "stopped", "stopped_pids": stopped_pids, "status": self.get_bot_status()}

    async def set_test_mode(self, enabled: bool) -> dict[str, Any]:
        async with self._file_lock:
            write_test_mode_flag(enabled)
        mode_text = (
            f"ON (연습 모드 · 가상 기준자금 {TEST_VIRTUAL_CAPITAL_KRW:,}원 · 상태 완전 분리)"
            if enabled
            else "OFF (실제 실전주문 전송 모드 · 실전계좌 예수금 연동)"
        )
        append_controller_log(f"TEST_MODE 설정 변경 -> {mode_text}")
        self._broadcast_watchlist_snapshot_sse(reason="test_mode_changed")
        status = self.get_bot_status()
        restart_needed = bool(status["running"])
        return {
            "test_mode": enabled,
            "restart_needed": restart_needed,
            "status": status,
        }

    # ==================== 종목 검색 및 관심종목 관리 ====================

    async def _ensure_stock_master(self) -> None:
        now_mono = time.monotonic()
        if self._name_to_code and self._stock_meta and (now_mono - self._stock_master_loaded_mono) < STOCK_MASTER_TTL_SEC:
            return
        await self.verify_demo_profile()
        name_map: dict[str, tuple[str, str]] = {}
        code_map: dict[str, str] = {}
        meta_map: dict[str, dict[str, Any]] = {}
        for mtype in ("kospi", "kosdaq"):
            try:
                data = await self._run_kiwoomcli(
                    [
                        "domestic",
                        "stocks",
                        "info-list",
                        "--market-type",
                        mtype,
                        "--pages",
                        "0",
                        "--profile",
                        self._active_profile,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                rows = data.get("list") or []
                if isinstance(rows, list):
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        code = normalize_stock_code(row.get("code"))
                        name = str(row.get("name") or "").strip()
                        if code and name:
                            code_map[code] = name
                            name_map[normalize_name(name)] = (code, name)
                            meta_map[code] = {
                                "code": code,
                                "name": name,
                                "list_count": parse_abs_int(row.get("listCount")),
                                "last_price": parse_abs_int(row.get("lastPrice")),
                                "market_name": str(row.get("marketName") or mtype.upper()).strip(),
                                "audit_info": str(row.get("auditInfo") or "").strip(),
                                "state": str(row.get("state") or "").strip(),
                                "up_name": str(row.get("upName") or "").strip(),
                                "nxt_enable": str(row.get("nxtEnable") or "").strip().upper() == "Y",
                            }
            except Exception as exc:
                logger.warning("종목 마스터(%s) 조회 실패: %s", mtype, exc)
        if code_map:
            self._name_to_code = name_map
            self._code_to_name = code_map
            self._stock_meta = meta_map
            self._stock_master_loaded_mono = time.monotonic()

    async def search_stocks_fast(self, query: str, limit: int = 10) -> dict[str, Any]:
        """서버 메모리 종목 마스터(코스피/코스닥)에서 즉시 자동완성 검색 결과를 반환합니다."""
        raw_q = str(query or "").strip()
        lim = max(1, min(int(limit or 10), 20))
        if not raw_q:
            return {"query": "", "items": [], "count": 0}

        # 메모리에 마스터가 아직 없으면 최초 1회만 로드 (이후 키 입력마다 Kiwoom API 추가 호출 0회)
        if not self._code_to_name:
            await self._ensure_stock_master()

        code_to_name = dict(self._code_to_name)
        if self.dashboard is not None and self.dashboard._stock_master_by_code:
            for c, nm in self.dashboard._stock_master_by_code.items():
                if c not in code_to_name:
                    code_to_name[c] = nm

        # 현재 대시보드 섹터 소속 맵 (code -> [섹터명, ...]) — 메모리 스냅샷 + dashboard_config.json 병합
        code_to_sectors: dict[str, list[str]] = {}
        if self.dashboard is not None:
            try:
                snap = self.dashboard.get_snapshot(sort_by="change")
                for sec in (snap.get("sectors") or []):
                    sec_nm = str(sec.get("name") or "").strip()
                    if not sec_nm:
                        continue
                    for st in (sec.get("stocks") or []):
                        sc = normalize_stock_code(st.get("code"))
                        if sc:
                            lst = code_to_sectors.setdefault(sc, [])
                            if sec_nm not in lst:
                                lst.append(sec_nm)
            except Exception:
                pass
        try:
            dcfg = load_dashboard_config()
            renamed = dcfg.get("renamed_themes") or {}
            hidden = set((dcfg.get("hidden_themes") or {}).keys())
            for sid, sobj in (dcfg.get("custom_sectors") or {}).items():
                if sid in hidden or not isinstance(sobj, dict):
                    continue
                snm = str(renamed.get(sid) or sobj.get("name") or sid).strip()
                for st in (sobj.get("stocks") or []):
                    sc = normalize_stock_code(st.get("code"))
                    if sc and snm:
                        lst = code_to_sectors.setdefault(sc, [])
                        if snm not in lst:
                            lst.append(snm)
            fixed_names = {
                str(f.get("code") or ""): str(f.get("name") or "")
                for f in (dcfg.get("fixed_sectors") or [])
                if isinstance(f, dict)
            }
            for sid, st_list in (dcfg.get("added_stocks") or {}).items():
                if sid in hidden or not isinstance(st_list, list):
                    continue
                snm = str(renamed.get(sid) or fixed_names.get(sid) or sid).strip()
                for st in st_list:
                    sc = normalize_stock_code(st.get("code"))
                    if sc and snm:
                        lst = code_to_sectors.setdefault(sc, [])
                        if snm not in lst:
                            lst.append(snm)
        except Exception:
            pass

        zmap = self._get_zone_codes_map()
        j_set = zmap.get("J") or set()
        n_set = zmap.get("N") or set()

        q_upper = raw_q.upper()
        q_norm = normalize_name(raw_q)
        scored: list[tuple[int, int, str, str]] = []

        for code, name in code_to_name.items():
            c_up = code.upper()
            n_norm = normalize_name(name)
            rank = 99
            if c_up == q_upper:
                rank = 0
            elif q_norm and n_norm == q_norm:
                rank = 1
            elif c_up.startswith(q_upper):
                rank = 2
            elif q_norm and n_norm.startswith(q_norm):
                rank = 3
            elif q_upper in c_up:
                rank = 4
            elif q_norm and q_norm in n_norm:
                rank = 5
            else:
                continue
            # 대시보드 등록 종목이나 짧은 일반 종목명 우선
            in_dash_bonus = 0 if code in code_to_sectors else 1
            scored.append((rank, in_dash_bonus, len(name), code))

        scored.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
        items: list[dict[str, Any]] = []
        for _, _, _, code in scored[:lim]:
            name = code_to_name.get(code, code)
            meta = self._stock_meta.get(code) or {}
            items.append(
                {
                    "code": code,
                    "name": name,
                    "market_name": str(meta.get("market_name") or "").strip(),
                    "sectors": code_to_sectors.get(code, [])[:3],
                    "in_jzone": code in j_set,
                    "in_nzone": code in n_set,
                }
            )
        return {"query": raw_q, "items": items, "count": len(items)}

    async def resolve_stock(self, query: str) -> tuple[str, str]:
        token = str(query or "").strip()
        if not token:
            raise ValueError("종목명 또는 6자리 종목코드를 입력해 주세요.")

        # 1) 6자리 종목코드 직접 입력 (숫자 포함)
        clean_code = normalize_stock_code(token)
        if STOCK_CODE_RE.match(clean_code) and any(ch.isdigit() for ch in clean_code):
            if clean_code in self._code_to_name:
                return clean_code, self._code_to_name[clean_code]
            await self.verify_demo_profile()
            data = await self._run_kiwoomcli(
                [
                    "domestic",
                    "quotes",
                    "price",
                    "--code",
                    clean_code,
                    "--profile",
                    self._active_profile,
                    "--format",
                    "json",
                ],
                expect_json=True,
            )
            stk_nm = str(data.get("stk_nm") or "").strip()
            if not stk_nm:
                raise LookupError(f"종목코드 '{clean_code}'에 해당하는 종목을 찾을 수 없습니다.")
            self._code_to_name[clean_code] = stk_nm
            self._name_to_code[normalize_name(stk_nm)] = (clean_code, stk_nm)
            return clean_code, stk_nm

        # 2) 종목명 검색 (로컬 마스터 캐시 활용)
        await self._ensure_stock_master()
        norm_q = normalize_name(token)
        if norm_q in self._name_to_code:
            return self._name_to_code[norm_q]

        # 부분 일치 후보 검색
        starts_matches = [
            pair for k, pair in self._name_to_code.items() if k.startswith(norm_q)
        ]
        if len(starts_matches) == 1:
            return starts_matches[0]
        contains_matches = [
            pair for k, pair in self._name_to_code.items() if norm_q in k
        ]
        if len(contains_matches) == 1:
            return contains_matches[0]
        if contains_matches:
            sample = ", ".join(f"{nm}({cd})" for cd, nm in contains_matches[:5])
            raise LookupError(f"'{token}'과 일치하는 종목이 여러 개입니다. 정확히 입력해 주세요: {sample}")

        raise LookupError(f"'{token}' 종목을 찾을 수 없습니다. 정확한 종목명 또는 6자리 종목코드를 입력해 주세요.")

    async def add_watchlist_stock(
        self,
        query: str,
        confirmed_date_str: str | None = None,
        *,
        zone: str = "J",
    ) -> dict[str, Any]:
        eff_zone = "N" if str(zone or "J").strip().upper() == "N" else "J"
        cdate = (confirmed_date_str or "").strip() or now_kst().date().strftime("%Y-%m-%d")
        try:
            date.fromisoformat(cdate)
        except ValueError as exc:
            raise ValueError("확정일 형식이 올바르지 않습니다. (YYYY-MM-DD)") from exc

        code, name = await self.resolve_stock(query)

        if eff_zone == "N":
            # N존: 포착일 당일 고가(ref_high) 조회 후 N1(-3%)/N2(-6%)/N3(-9%)/N4(-12%) 즉시 계산
            cur_price = 0
            intraday_high = 0
            lt = self._realtime_hub.get_latest(code)
            if lt is not None and lt.current_price > 0:
                cur_price = int(lt.current_price)
                intraday_high = max(int(lt.high_price), cur_price)
            if intraday_high <= 0:
                try:
                    await self.verify_demo_profile()
                    qdata = await self._run_kiwoomcli(
                        ["domestic", "quotes", "price", "--code", code, "--profile", self._active_profile, "--format", "json"],
                        expect_json=True,
                    )
                    if isinstance(qdata, dict):
                        cur_price = max(cur_price, parse_abs_int(qdata.get("cur_prc")))
                        intraday_high = max(intraday_high, parse_abs_int(qdata.get("high_pric")), cur_price)
                except Exception:
                    pass
            ref_high = max(intraday_high, cur_price)
            n1, n2, n3, n4 = calculate_nzone_levels(ref_high)
            today_dt = now_kst()
            elapsed = count_elapsed_business_days(cdate, today_dt.date())
            locked = (elapsed >= 1) or (today_dt.time() >= dt_time(15, 30, 0))

            async with self._file_lock:
                nwl = load_nzone_watchlist_raw()
                state_raw = load_state_raw()
                existing_idx = next(
                    (i for i, e in enumerate(nwl) if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
                    None,
                )
                if existing_idx is not None and nwl[existing_idx].get("active", True):
                    raise ValueError(f"'{name}({code})' 종목은 이미 N존 관심목록에 등록되어 있습니다.")
                entry_payload: dict[str, Any] = {
                    "code": code,
                    "name": name,
                    "confirmed_date": cdate,
                    "active": True,
                    "zone": "N",
                    "ref_high": ref_high,
                    "ref_high_locked": locked,
                    "n1_price": n1,
                    "n2_price": n2,
                    "n3_price": n3,
                    "n4_price": n4,
                    "last_price": cur_price if cur_price > 0 else ref_high,
                }
                if existing_idx is not None:
                    nwl[existing_idx] = entry_payload
                else:
                    nwl.append(entry_payload)
                atomic_write_json(NZONE_WATCHLIST_PATH, nwl)
                skey = make_zone_state_key(code, "N")
                state_raw.pop(skey, None)
                atomic_write_json(get_active_state_path(), state_raw)

            start_dt, last_dt, expire_dt = get_watch_schedule(cdate)
            self.sync_hub_subscriptions()
            self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})
            append_controller_log(
                f"[N존] 관심종목 추가: {name}({code}) | 확정일 {cdate} | 고정고점 {ref_high:,}원 "
                f"(N1 {n1:,} / N2 {n2:,} / N3 {n3:,} / N4 {n4:,}) | 감시 {format_date_kr(start_dt)}~{format_date_kr(last_dt)}"
            )
            return {
                "zone": "N",
                "code": code,
                "name": name,
                "confirmed_date": cdate,
                "ref_high": ref_high,
                "n1_price": n1,
                "n2_price": n2,
                "n3_price": n3,
                "n4_price": n4,
                "watch_start": format_date_kr(start_dt),
                "expire_date": format_date_kr(expire_dt),
            }

        async with self._file_lock:
            watchlist = load_watchlist_raw()
            state_raw = load_state_raw()
            existing_idx = next(
                (i for i, e in enumerate(watchlist) if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
                None,
            )
            if existing_idx is not None:
                entry = watchlist[existing_idx]
                if entry.get("active", True):
                    raise ValueError(f"'{name}({code})' 종목은 이미 활성 관심목록에 등록되어 있습니다.")
                # 비활성 상태였던 종목 재활성화
                entry["name"] = name
                entry["confirmed_date"] = cdate
                entry["active"] = True
                state_raw.pop(code, None)
                atomic_write_json(get_active_state_path(), state_raw)
            else:
                watchlist.append(
                    {
                        "code": code,
                        "name": name,
                        "confirmed_date": cdate,
                        "active": True,
                    }
                )
            atomic_write_json(WATCHLIST_PATH, watchlist)

        start_dt, last_dt, expire_dt = get_watch_schedule(cdate)
        self.sync_hub_subscriptions()
        self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})
        append_controller_log(
            f"[J존] 관심종목 추가: {name}({code}) | 확정일 {cdate} | 감시 {format_date_kr(start_dt)}~{format_date_kr(last_dt)} | 삭제예정 {format_date_kr(expire_dt)}"
        )
        return {
            "zone": "J",
            "code": code,
            "name": name,
            "confirmed_date": cdate,
            "watch_start": format_date_kr(start_dt),
            "expire_date": format_date_kr(expire_dt),
        }

    async def add_to_jzone_from_dashboard(self, stock_code: str, stock_name: str = "", *, zone: str = "J") -> dict[str, Any]:
        """
        잔나비마켓 / 차트 팝업 [+ J존 추가] · [+ N존 추가] 원클릭 추가:
        오늘 날짜(확정일) + 당일 고가(ref_high) 기준으로 J존(J1~J3) 또는 N존(N1~N4 고정)에 즉시 추가하고
        high 우선순위 실시간 구독으로 승격합니다.
        """
        eff_zone = "N" if str(zone or "J").strip().upper() == "N" else "J"
        code = normalize_stock_code(stock_code)
        if not code or not STOCK_CODE_RE.match(code):
            raise ValueError("유효한 6자리 종목코드가 필요합니다.")

        today_dt = now_kst()
        today_str = today_dt.date().strftime("%Y-%m-%d")
        name = str(stock_name or self._code_to_name.get(code) or "").strip()

        # 중복 등록 사전 차단
        wl_check = load_nzone_watchlist_raw() if eff_zone == "N" else load_watchlist_raw()
        for entry in wl_check:
            if isinstance(entry, dict) and normalize_stock_code(entry.get("code")) == code and entry.get("active", True):
                disp = str(entry.get("name") or name or code)
                raise RuntimeError(f"'{disp}({code})' 종목은 이미 {eff_zone}존 감시 목록에 등록되어 있습니다.")

        # 1) realtime_hub 캐시 확인 -> 당일 고가/현재가 확보 (부족하면 키움 단건 시세 조회)
        cur_price = 0
        intraday_high = 0
        live_tick = self._realtime_hub.get_latest(code)
        if live_tick is not None and live_tick.current_price > 0:
            cur_price = int(live_tick.current_price)
            intraday_high = max(int(live_tick.high_price), cur_price)
            if not name and live_tick.name:
                name = live_tick.name

        if intraday_high <= 0 or cur_price <= 0 or not name:
            try:
                await self.verify_demo_profile()
                qdata = await self._run_kiwoomcli(
                    [
                        "domestic",
                        "quotes",
                        "price",
                        "--code",
                        code,
                        "--profile",
                        self._active_profile,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                if isinstance(qdata, dict):
                    q_cur = parse_abs_int(qdata.get("cur_prc"))
                    q_high = parse_abs_int(qdata.get("high_pric"))
                    q_nm = str(qdata.get("stk_nm") or "").strip()
                    if q_cur > 0:
                        cur_price = max(cur_price, q_cur)
                    if q_high > 0:
                        intraday_high = max(intraday_high, q_high, cur_price)
                    if q_nm:
                        name = q_nm
            except Exception as exc:
                logger.warning("대시보드 [+ %s존] 시세 조회 보조 오류(%s): %s", eff_zone, code, exc)

        # 대시보드 캐시에서도 종목명/가격 보강
        if (cur_price <= 0 or intraday_high <= 0 or not name) and self.dashboard is not None:
            try:
                with self.dashboard._data_lock:
                    for sec in self.dashboard._sectors:
                        for st in sec.get("stocks") or []:
                            if normalize_stock_code(st.get("code")) == code:
                                if not name:
                                    name = str(st.get("name") or code)
                                if cur_price <= 0:
                                    cur_price = abs(parse_signed_int(st.get("price")))
                                if intraday_high <= 0:
                                    intraday_high = max(abs(parse_signed_int(st.get("high_price"))), cur_price)
                                break
            except Exception:
                pass

        if not name:
            name = code
        ref_high = max(intraday_high, cur_price)

        if eff_zone == "N":
            n1, n2, n3, n4 = calculate_nzone_levels(ref_high)
            locked = today_dt.time() >= dt_time(15, 30, 0)
            async with self._file_lock:
                nwl = load_nzone_watchlist_raw()
                state_raw = load_state_raw()
                existing_idx = next(
                    (i for i, e in enumerate(nwl) if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
                    None,
                )
                if existing_idx is not None and nwl[existing_idx].get("active", True):
                    raise RuntimeError(f"'{name}({code})' 종목은 이미 N존 감시 목록에 등록되어 있습니다.")
                entry_payload = {
                    "code": code,
                    "name": name,
                    "confirmed_date": today_str,
                    "active": True,
                    "zone": "N",
                    "ref_high": ref_high,
                    "ref_high_locked": locked,
                    "n1_price": n1,
                    "n2_price": n2,
                    "n3_price": n3,
                    "n4_price": n4,
                    "last_price": cur_price if cur_price > 0 else ref_high,
                }
                if existing_idx is not None:
                    nwl[existing_idx] = entry_payload
                else:
                    nwl.append(entry_payload)
                atomic_write_json(NZONE_WATCHLIST_PATH, nwl)
                skey = make_zone_state_key(code, "N")
                state_raw.pop(skey, None)
                atomic_write_json(get_active_state_path(), state_raw)

            start_dt, last_dt, expire_dt = get_watch_schedule(today_str)
            self.sync_hub_subscriptions()
            append_controller_log(
                f"[잔나비마켓 → N존 추가] {name}({code}) | 확정일 {today_str} | "
                f"고정고점 {ref_high:,}원 (N1 {n1:,} / N2 {n2:,} / N3 {n3:,} / N4 {n4:,}) | 감시 {format_date_kr(start_dt)}~{format_date_kr(last_dt)}",
                level="JZONE",
            )
            zmap = self._get_zone_codes_map()
            return {
                "zone": "N",
                "code": code,
                "name": name,
                "confirmed_date": today_str,
                "ref_high": ref_high,
                "n1_price": n1,
                "n2_price": n2,
                "n3_price": n3,
                "n4_price": n4,
                "watch_start": format_date_kr(start_dt),
                "expire_date": format_date_kr(expire_dt),
                "jzone_codes": sorted(zmap["J"]),
                "nzone_codes": sorted(zmap["N"]),
            }

        b1, b2, b3 = calculate_jzone_levels(ref_high)

        async with self._file_lock:
            watchlist = load_watchlist_raw()
            state_raw = load_state_raw()
            existing_idx = next(
                (i for i, e in enumerate(watchlist) if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
                None,
            )
            if existing_idx is not None and watchlist[existing_idx].get("active", True):
                raise RuntimeError(f"'{name}({code})' 종목은 이미 J존 감시 목록에 등록되어 있습니다.")

            entry_payload = {
                "code": code,
                "name": name,
                "confirmed_date": today_str,
                "active": True,
            }
            if ref_high > 0:
                entry_payload.update(
                    {
                        "ref_high": ref_high,
                        "b1_price": b1,
                        "b2_price": b2,
                        "b3_price": b3,
                        "last_price": cur_price if cur_price > 0 else ref_high,
                    }
                )
            if existing_idx is not None:
                watchlist[existing_idx] = entry_payload
            else:
                watchlist.append(entry_payload)
            atomic_write_json(WATCHLIST_PATH, watchlist)

            if ref_high > 0:
                new_st, _ = apply_jzone_quote_update(
                    None,
                    code=code,
                    name=name,
                    confirmed_date=today_str,
                    current_price=cur_price if cur_price > 0 else ref_high,
                    intraday_high=ref_high,
                    today_str=today_str,
                )
                state_raw[code] = new_st
                atomic_write_json(get_active_state_path(), state_raw)
            elif code in state_raw:
                state_raw.pop(code, None)
                atomic_write_json(get_active_state_path(), state_raw)

        start_dt, last_dt, expire_dt = get_watch_schedule(today_str)
        self.sync_hub_subscriptions()
        append_controller_log(
            f"[잔나비마켓 → J존 추가] {name}({code}) | 확정일 {today_str} | "
            f"기준고점 {ref_high:,}원 (J1 {b1:,} / J2 {b2:,} / J3 {b3:,}) | 감시 {format_date_kr(start_dt)}~{format_date_kr(last_dt)}",
            level="JZONE",
        )
        zmap = self._get_zone_codes_map()
        return {
            "zone": "J",
            "code": code,
            "name": name,
            "confirmed_date": today_str,
            "ref_high": ref_high,
            "b1_price": b1,
            "b2_price": b2,
            "b3_price": b3,
            "watch_start": format_date_kr(start_dt),
            "expire_date": format_date_kr(expire_dt),
            "jzone_codes": sorted(zmap["J"]),
            "nzone_codes": sorted(zmap["N"]),
        }

    async def remove_watchlist_stock(self, stock_code: str, *, zone: str = "J") -> dict[str, Any]:
        eff_zone = "N" if str(zone or "J").strip().upper() == "N" else "J"
        code = normalize_stock_code(stock_code)
        if not code:
            raise ValueError("유효한 종목코드가 필요합니다.")

        target_wl_path = NZONE_WATCHLIST_PATH if eff_zone == "N" else WATCHLIST_PATH
        skey = make_zone_state_key(code, eff_zone)

        async with self._file_lock:
            watchlist = load_nzone_watchlist_raw() if eff_zone == "N" else load_watchlist_raw()
            removed_name = code
            new_watchlist: list[dict[str, Any]] = []
            found = False
            for entry in watchlist:
                if isinstance(entry, dict) and normalize_stock_code(entry.get("code")) == code:
                    removed_name = str(entry.get("name") or code)
                    found = True
                    continue
                new_watchlist.append(entry)

            if not found:
                raise LookupError(f"{eff_zone}존 관심목록에서 종목({code})을 찾을 수 없습니다.")

            atomic_write_json(target_wl_path, new_watchlist)

            for st_path in (STATE_PATH, TEST_STATE_PATH):
                if st_path.exists():
                    try:
                        st_obj = json.loads(st_path.read_text(encoding="utf-8-sig"))
                        if isinstance(st_obj, dict) and skey in st_obj:
                            st_obj.pop(skey, None)
                            atomic_write_json(st_path, st_obj)
                    except Exception:
                        pass

        self.sync_hub_subscriptions()
        self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})
        append_controller_log(f"[{eff_zone}존] 관심종목 삭제: {removed_name}({code}) -> watchlist 및 state 정리 완료")
        return {"zone": eff_zone, "code": code, "name": removed_name, "deleted": True}

    async def refresh_watchlist_prices(self, *, auto: bool = False) -> dict[str, Any]:
        """활성 관심 종목들의 최신 현재가·당일 고가·ref_high·J1/J2/J3를 키움 API(모의계좌)로 갱신합니다."""
        if self._watchlist_refreshing:
            if auto:
                return {
                    "mode": "busy",
                    "skipped": True,
                    "updated_count": 0,
                    "failed_count": 0,
                    "ref_high_changed_count": 0,
                    "updated_stocks": [],
                    "errors": [],
                    "updated_at": self._last_watchlist_refresh_at,
                }
            raise RuntimeError("이미 관심 종목 가격을 새로고침 중입니다.")

        # 자동 폴링 시 봇이 정상 실행 중이며 최근 25초 내 상태 파일을 갱신 중이면
        # 키움 API 중복 호출(429)을 방지하고 봇의 최신 동기화 데이터를 그대로 사용합니다.
        if auto:
            bot_running = bool(self.get_bot_status().get("running"))
            active_st_path = get_active_state_path()
            if bot_running and active_st_path.exists():
                try:
                    age_sec = time.time() - active_st_path.stat().st_mtime
                    if age_sec < BOT_STATE_FRESH_SEC:
                        ts = datetime.fromtimestamp(active_st_path.stat().st_mtime, tz=KST).strftime("%H:%M:%S")
                        self._last_watchlist_refresh_at = ts
                        return {
                            "mode": "bot_sync",
                            "skipped": True,
                            "updated_count": 0,
                            "failed_count": 0,
                            "ref_high_changed_count": 0,
                            "updated_stocks": [],
                            "errors": [],
                            "updated_at": ts,
                        }
                except OSError:
                    pass

            # 다중 브라우저 탭 등에서 짧은 간격 중복 자동 호출 방지
            if (
                self._last_watchlist_refresh_mono > 0
                and (time.monotonic() - self._last_watchlist_refresh_mono) < AUTO_REFRESH_MIN_INTERVAL_SEC
            ):
                return {
                    "mode": "cooldown",
                    "skipped": True,
                    "updated_count": 0,
                    "failed_count": 0,
                    "ref_high_changed_count": 0,
                    "updated_stocks": [],
                    "errors": [],
                    "updated_at": self._last_watchlist_refresh_at,
                }

        async with self._watchlist_refresh_lock:
            self._watchlist_refreshing = True
            try:
                await self.verify_demo_profile()
                watchlist_snapshot = load_watchlist_raw()
                nzone_snapshot = load_nzone_watchlist_raw()
                targets = [
                    entry
                    for entry in watchlist_snapshot
                    if isinstance(entry, dict)
                    and entry.get("active", True)
                    and normalize_stock_code(entry.get("code"))
                ]
                nzone_targets = [
                    entry
                    for entry in nzone_snapshot
                    if isinstance(entry, dict)
                    and entry.get("active", True)
                    and normalize_stock_code(entry.get("code"))
                ]
                if not targets and not nzone_targets:
                    ts_now = now_kst().strftime("%H:%M:%S")
                    self._last_watchlist_refresh_mono = time.monotonic()
                    self._last_watchlist_refresh_at = ts_now
                    return {
                        "mode": "auto" if auto else "manual",
                        "skipped": False,
                        "updated_count": 0,
                        "failed_count": 0,
                        "ref_high_changed_count": 0,
                        "updated_stocks": [],
                        "errors": [],
                        "updated_at": ts_now,
                    }

                today_str = now_kst().date().strftime("%Y-%m-%d")
                updated_stocks: list[dict[str, Any]] = []
                errors: list[str] = []
                sess_now = get_market_session(now_kst(), self._active_mode, nxt_enabled=self._nxt_enabled)

                # 실전 NXT 시간대(프리마켓 08:00~08:50 / 애프터마켓 15:40~20:00)에는
                # 검증된 키움 ka10095(watchlist-info) 배치 조회로 <CODE>_NX 시세를 1회 일괄 선조회해
                # NXT 거래 종목은 실제 NXT 시세 + 'NXT' 배지를, NXT 제외 종목은 KRX 폴백 + 'KRX' 배지를 정확히 판별합니다.
                nxt_batch_map: dict[str, dict[str, Any]] = {}
                al_batch_map: dict[str, dict[str, Any]] = {}
                if sess_now.is_nxt and self._active_mode == "real":
                    all_codes = list(
                        dict.fromkeys(
                            [normalize_stock_code(e.get("code")) for e in targets]
                            + [normalize_stock_code(e.get("code")) for e in nzone_targets]
                        )
                    )
                    for chunk_start in range(0, len(all_codes), 40):
                        chunk = all_codes[chunk_start : chunk_start + 40]
                        nx_arg = "|".join(f"{c}_NX" for c in chunk)
                        try:
                            nx_res = await self._run_kiwoomcli_with_retry(
                                [
                                    "domestic",
                                    "stocks",
                                    "watchlist-info",
                                    "--codes",
                                    nx_arg,
                                    "--profile",
                                    self._active_profile,
                                    "--format",
                                    "json",
                                ],
                                max_retries=2,
                            )
                            for row in (nx_res.get("atn_stk_infr") or []):
                                if not isinstance(row, dict):
                                    continue
                                raw_cd = str(row.get("stk_cd") or "").strip().upper()
                                base_cd = normalize_stock_code(raw_cd.split("_")[0])
                                if base_cd and parse_abs_int(row.get("cur_prc")) > 0:
                                    nxt_batch_map[base_cd] = row
                        except Exception as exc:
                            logger.warning("NXT 배치 시세(_NX) 조회 오류(폴백 진행): %s", exc)

                        missing_nx = [c for c in chunk if c not in nxt_batch_map]
                        if missing_nx:
                            al_arg = "|".join(f"{c}_AL" for c in missing_nx)
                            try:
                                al_res = await self._run_kiwoomcli_with_retry(
                                    [
                                        "domestic",
                                        "stocks",
                                        "watchlist-info",
                                        "--codes",
                                        al_arg,
                                        "--profile",
                                        self._active_profile,
                                        "--format",
                                        "json",
                                    ],
                                    max_retries=2,
                                )
                                for row in (al_res.get("atn_stk_infr") or []):
                                    if not isinstance(row, dict):
                                        continue
                                    raw_cd = str(row.get("stk_cd") or "").strip().upper()
                                    base_cd = normalize_stock_code(raw_cd.split("_")[0])
                                    if base_cd and parse_abs_int(row.get("cur_prc")) > 0:
                                        al_batch_map[base_cd] = row
                            except Exception as exc:
                                logger.warning("통합 배치 시세(_AL) 조회 오류(개별 폴백 진행): %s", exc)

                for entry in targets:
                    code = normalize_stock_code(entry.get("code"))
                    name = str(entry.get("name") or code).strip()
                    cdate = str(entry.get("confirmed_date") or "").strip()

                    cur_prc = 0
                    high_pric = 0
                    flu_rt: float | None = None
                    stk_nm = name
                    quote_tm = ""
                    quote_exchange = "KRX"

                    if sess_now.is_nxt and self._active_mode == "real":
                        nx_row = nxt_batch_map.get(code)
                        al_row = al_batch_map.get(code)
                        live_tick = self._realtime_hub.get_latest(code)

                        if nx_row is not None:
                            cur_prc = parse_abs_int(nx_row.get("cur_prc"))
                            high_pric = max(parse_abs_int(nx_row.get("high_pric")), cur_prc)
                            flu_rt = round(parse_float(nx_row.get("flu_rt")), 2)
                            stk_nm = str(nx_row.get("stk_nm") or name).strip()
                            raw_tm = str(nx_row.get("cntr_tm") or "").strip()
                            quote_tm = f"{raw_tm[0:2]}:{raw_tm[2:4]}:{raw_tm[4:6]}" if len(raw_tm) == 6 else raw_tm
                            quote_exchange = "NXT"
                        elif al_row is not None:
                            cur_prc = parse_abs_int(al_row.get("cur_prc"))
                            high_pric = max(parse_abs_int(al_row.get("high_pric")), cur_prc)
                            flu_rt = round(parse_float(al_row.get("flu_rt")), 2)
                            stk_nm = str(al_row.get("stk_nm") or name).strip()
                            raw_tm = str(al_row.get("cntr_tm") or "").strip()
                            quote_tm = f"{raw_tm[0:2]}:{raw_tm[2:4]}:{raw_tm[4:6]}" if len(raw_tm) == 6 else raw_tm
                            # _NX가 비어있더라도 실제 체결시각이 NXT 시간대(08:00~08:50, 16:00:01~20:00)이면 NXT 거래 중으로 판정
                            if is_nxt_trade_timestamp(raw_tm):
                                quote_exchange = "NXT"
                            else:
                                quote_exchange = "KRX"

                        # 실시간 WebSocket에서 더 최신 NXT 틱을 이미 수신했다면 최신가/배지 보강
                        if live_tick is not None and live_tick.exchange == "NXT" and live_tick.current_price > 0:
                            cur_prc = live_tick.current_price
                            high_pric = max(high_pric, live_tick.high_price, cur_prc)
                            flu_rt = live_tick.change_rate
                            quote_tm = live_tick.quote_time or quote_tm
                            quote_exchange = "NXT"

                    # NXT 배치에서 조회되지 않았거나 정규장/장외 시간대에는 기존 KRX 단건 시세 조회로 안전 폴백
                    if cur_prc <= 0:
                        quote_data: dict[str, Any] | None = None
                        last_exc: Exception | None = None
                        for attempt in range(3):
                            try:
                                quote_data = await self._run_kiwoomcli(
                                    [
                                        "domestic",
                                        "quotes",
                                        "price",
                                        "--code",
                                        code,
                                        "--profile",
                                        self._active_profile,
                                        "--format",
                                        "json",
                                    ],
                                    expect_json=True,
                                )
                                break
                            except Exception as exc:
                                last_exc = exc
                                msg = str(exc)
                                if ("429" in msg or "유량" in msg or "초당" in msg) and attempt < 2:
                                    await asyncio.sleep(3.0 * (attempt + 1))
                                    continue
                                break

                        if not isinstance(quote_data, dict):
                            errors.append(f"{name}({code}): {last_exc or '시세 조회 실패'}")
                            continue

                        cur_prc = parse_abs_int(
                            quote_data.get("cur_prc") if quote_data.get("cur_prc") is not None else quote_data.get("price")
                        )
                        high_pric = parse_abs_int(
                            quote_data.get("high_pric") if quote_data.get("high_pric") is not None else quote_data.get("high")
                        )
                        flu_rt = round(parse_float(quote_data.get("flu_rt")), 2)
                        stk_nm = str(quote_data.get("stk_nm") or name).strip()
                        raw_tm = str(quote_data.get("tm") or "").strip()
                        quote_tm = f"{raw_tm[0:2]}:{raw_tm[2:4]}:{raw_tm[4:6]}" if len(raw_tm) == 6 else raw_tm
                        quote_exchange = (
                            "NXT"
                            if (sess_now.is_nxt and self._active_mode == "real" and is_nxt_trade_timestamp(raw_tm))
                            else "KRX"
                        )

                    if cur_prc <= 0:
                        errors.append(f"{name}({code}): 현재가 응답이 유효하지 않음")
                        continue

                    async with self._file_lock:
                        state_raw = load_state_raw()
                        wl_fresh = load_watchlist_raw()
                        existing_st = state_raw.get(code) if isinstance(state_raw.get(code), dict) else None
                        prev_ref_high = parse_signed_int(existing_st.get("ref_high")) if existing_st else 0
                        hold_now = parse_signed_int(existing_st.get("holding_qty")) if existing_st else 0

                        skip_pre_ref = (
                            (sess_now.session == "NXT_PRE" or now_kst().time() < dt_time(9, 0, 0))
                            and not self._nxt_premarket_ref_high_enabled
                            and hold_now == 0
                        )
                        if skip_pre_ref and isinstance(existing_st, dict) and prev_ref_high > 0:
                            new_st = dict(existing_st)
                            new_st["last_price"] = cur_prc
                            new_st["last_exchange"] = quote_exchange
                            if flu_rt is not None:
                                new_st["last_change_rate"] = flu_rt
                            if quote_tm:
                                new_st["last_quote_time"] = quote_tm
                            events = []
                        else:
                            new_st, events = apply_jzone_quote_update(
                                existing_st,
                                code=code,
                                name=stk_nm,
                                confirmed_date=cdate,
                                current_price=cur_prc,
                                intraday_high=high_pric,
                                today_str=today_str,
                            )
                            new_st["last_exchange"] = quote_exchange
                            if flu_rt is not None:
                                new_st["last_change_rate"] = flu_rt
                            if quote_tm:
                                new_st["last_quote_time"] = quote_tm
                        state_raw[code] = new_st
                        atomic_write_json(get_active_state_path(), state_raw)

                        if sync_watchlist_entry_prices(wl_fresh, code, new_st):
                            atomic_write_json(WATCHLIST_PATH, wl_fresh)

                    for ev in events:
                        append_controller_log(ev, level="JZONE")

                    updated_stocks.append(
                        {
                            "code": code,
                            "name": stk_nm,
                            "current_price": cur_prc,
                            "intraday_high": max(high_pric, cur_prc),
                            "ref_high": parse_signed_int(new_st.get("ref_high")),
                            "b1_price": parse_signed_int(new_st.get("b1_price")),
                            "b2_price": parse_signed_int(new_st.get("b2_price")),
                            "b3_price": parse_signed_int(new_st.get("b3_price")),
                            "holding_qty": parse_signed_int(new_st.get("holding_qty")),
                            "ref_high_changed": parse_signed_int(new_st.get("ref_high")) != prev_ref_high,
                        }
                    )

                # N존 활성 종목 현재가 갱신 (D+1 이후 또는 잠금 완료된 종목은 고정 기준고점/N1~N4 절대 변경 금지)
                today_dt_now = now_kst()
                for n_entry in nzone_targets:
                    ncode = normalize_stock_code(n_entry.get("code"))
                    nname = str(n_entry.get("name") or ncode).strip()
                    ncdate = str(n_entry.get("confirmed_date") or "").strip()
                    ncur = 0
                    nhigh = 0
                    nflu: float | None = None
                    nex = "KRX"
                    if ncode in nxt_batch_map:
                        nr = nxt_batch_map[ncode]
                        ncur = parse_abs_int(nr.get("cur_prc"))
                        nhigh = parse_abs_int(nr.get("high_pric"))
                        nflu = parse_float(nr.get("flu_rt"))
                        nex = "NXT"
                    elif ncode in al_batch_map:
                        nr = al_batch_map[ncode]
                        ncur = parse_abs_int(nr.get("cur_prc"))
                        nhigh = parse_abs_int(nr.get("high_pric"))
                        nflu = parse_float(nr.get("flu_rt"))
                        nex = "KRX"
                    else:
                        lt_n = self._realtime_hub.get_latest(ncode)
                        if lt_n is not None and lt_n.current_price > 0:
                            ncur = int(lt_n.current_price)
                            nhigh = int(lt_n.high_price)
                            nflu = lt_n.change_rate
                            nex = lt_n.exchange or "KRX"
                        else:
                            try:
                                qn = await self._run_kiwoomcli_with_retry(
                                    ["domestic", "quotes", "price", "--code", ncode, "--profile", self._active_profile, "--format", "json"],
                                    max_retries=1,
                                )
                                ncur = parse_abs_int(qn.get("cur_prc"))
                                nhigh = parse_abs_int(qn.get("high_pric"))
                                nflu = parse_float(qn.get("flu_rt"))
                            except Exception:
                                continue
                    if ncur <= 0:
                        continue
                    async with self._file_lock:
                        nwl_fresh = load_nzone_watchlist_raw()
                        state_raw = load_state_raw()
                        skey = make_zone_state_key(ncode, "N")
                        nst = dict(state_raw.get(skey)) if isinstance(state_raw.get(skey), dict) else {}
                        n_item = next(
                            (e for e in nwl_fresh if isinstance(e, dict) and normalize_stock_code(e.get("code")) == ncode),
                            None,
                        )
                        if n_item is not None:
                            n_item["last_price"] = ncur
                            n_item["last_exchange"] = nex
                            if nflu is not None:
                                n_item["last_change_rate"] = nflu
                            elapsed_n = count_elapsed_business_days(ncdate, today_dt_now.date()) if ncdate else 1
                            is_locked_n = bool(n_item.get("ref_high_locked", False)) or bool(nst.get("ref_high_locked", False)) or (elapsed_n >= 1)
                            # 포착 당일(D일) 15:30 이전 미잠금 상태일 때만 당일 고가 반영, 15:30 이후 즉시 잠금
                            if not is_locked_n and elapsed_n == 0:
                                prev_rh = parse_abs_int(n_item.get("ref_high"))
                                cand_rh = max(prev_rh, nhigh, ncur)
                                if cand_rh > prev_rh:
                                    n1, n2, n3, n4 = calculate_nzone_levels(cand_rh)
                                    n_item["ref_high"] = cand_rh
                                    n_item["n1_price"] = n1
                                    n_item["n2_price"] = n2
                                    n_item["n3_price"] = n3
                                    n_item["n4_price"] = n4
                                if today_dt_now.time() >= dt_time(15, 30, 0):
                                    n_item["ref_high_locked"] = True
                            atomic_write_json(NZONE_WATCHLIST_PATH, nwl_fresh)
                            if skey in state_raw and isinstance(state_raw[skey], dict):
                                state_raw[skey]["last_price"] = ncur
                                state_raw[skey]["last_exchange"] = nex
                                if nflu is not None:
                                    state_raw[skey]["last_change_rate"] = nflu
                                atomic_write_json(get_active_state_path(), state_raw)
                    updated_stocks.append(
                        {
                            "code": ncode,
                            "name": nname,
                            "zone": "N",
                            "current_price": ncur,
                            "ref_high_changed": False,
                        }
                    )

                changed_cnt = sum(1 for item in updated_stocks if item["ref_high_changed"])
                ts_now = now_kst().strftime("%H:%M:%S")
                self._last_watchlist_refresh_mono = time.monotonic()
                self._last_watchlist_refresh_at = ts_now

                if (not auto) or changed_cnt > 0 or errors:
                    prefix = "관심종목 자동 가격 갱신" if auto else "관심종목 수동 가격 새로고침"
                    append_controller_log(
                        f"{prefix} 완료: {len(updated_stocks)}/{len(targets)}종목 갱신"
                        + (f" (기준고점 변경 {changed_cnt}종목)" if changed_cnt else "")
                        + (f" · 오류 {len(errors)}건" if errors else "")
                    )
                if updated_stocks:
                    self._broadcast_watchlist_snapshot_sse(reason="watchlist_refresh")
                return {
                    "mode": "auto" if auto else "manual",
                    "skipped": False,
                    "updated_count": len(updated_stocks),
                    "failed_count": len(errors),
                    "ref_high_changed_count": changed_cnt,
                    "updated_stocks": updated_stocks,
                    "errors": errors,
                    "updated_at": ts_now,
                }
            finally:
                self._watchlist_refreshing = False

    # ==================== F존+ 자동 종목 추가 스캐너 (2단계 스캔 + 429 보호) ====================

    def _count_active_and_held_codes(self) -> tuple[set[str], set[str]]:
        """현재 활성 관심종목(대기+감시) 및 보유 중인 종목코드 집합을 반환합니다."""
        watchlist = load_watchlist_raw()
        state_raw = load_state_raw()
        active_codes = {
            normalize_stock_code(e.get("code"))
            for e in watchlist
            if isinstance(e, dict) and e.get("active", True) and normalize_stock_code(e.get("code"))
        }
        held_codes = {
            normalize_stock_code(k)
            for k, st in state_raw.items()
            if not str(k).startswith("_")
            and not str(k).upper().startswith("N:")
            and isinstance(st, dict)
            and parse_signed_int(st.get("holding_qty")) > 0
        }
        return active_codes, (active_codes | held_codes)

    def get_scanner_state(self) -> dict[str, Any]:
        cfg = load_scanner_config()
        today_str = now_kst().date().strftime("%Y-%m-%d")
        active_codes, occupied_codes = self._count_active_and_held_codes()
        completed_today = get_today_completed_codes(today_str)
        max_stocks = int(cfg.get("max_stocks", 5))
        used_slots = len(occupied_codes)
        remaining_slots = max(0, max_stocks - used_slots)

        # 저장된 최근 포착 결과에도 현재 관심목록/당일청산 상태를 실시간 반영
        enriched_results: list[dict[str, Any]] = []
        for item in cfg.get("last_scan_results") or []:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            code = normalize_stock_code(row.get("code"))
            row["in_watchlist"] = code in active_codes
            row["completed_today"] = code in completed_today
            if row["in_watchlist"]:
                row["add_status"] = "already_added"
            elif row["completed_today"]:
                row["add_status"] = "blocked_completed_today"
            elif not row.get("passed_all", False):
                row["add_status"] = "filtered_out"
            elif remaining_slots <= 0:
                row["add_status"] = "limit_reached"
            else:
                row["add_status"] = "can_add"
            enriched_results.append(row)

        return {
            "config": {
                "min_market_cap_jo": cfg["min_market_cap_jo"],
                "min_change_rate": cfg["min_change_rate"],
                "min_trading_value_eok": cfg["min_trading_value_eok"],
                "require_20d_high": cfg["require_20d_high"],
                "require_above_ma20": cfg["require_above_ma20"],
                "max_stocks": max_stocks,
                "auto_scan_enabled": cfg["auto_scan_enabled"],
                "auto_scan_time": cfg["auto_scan_time"],
            },
            "live_threshold": compute_intraday_trading_value_threshold(
                cfg["min_trading_value_eok"],
                now_kst(),
                trigger="manual",
            ),
            "used_slots": used_slots,
            "remaining_slots": remaining_slots,
            "scanning": self._scanning,
            "last_scan_at": cfg.get("last_scan_at") or "",
            "last_auto_scan_date": cfg.get("last_auto_scan_date") or "",
            "last_scan_summary": cfg.get("last_scan_summary") or "",
            "results": enriched_results,
            "today": today_str,
        }

    async def update_scanner_config(self, body: ScannerConfigRequest) -> dict[str, Any]:
        if body.min_market_cap_jo < 0 or body.min_change_rate < 0 or body.min_trading_value_eok < 0:
            raise ValueError("스캐너 수치 조건은 0 이상이어야 합니다.")
        if not (1 <= body.max_stocks <= 30):
            raise ValueError("최대 감시 종목 수(N)는 1~30 사이로 입력해 주세요.")
        tm = str(body.auto_scan_time or "15:35").strip()
        if not TIME_HHMM_RE.match(tm):
            raise ValueError("자동 스캔 시각 형식이 올바르지 않습니다. (예: 15:35)")

        async with self._file_lock:
            cfg = load_scanner_config()
            cfg["min_market_cap_jo"] = round(float(body.min_market_cap_jo), 2)
            cfg["min_change_rate"] = round(float(body.min_change_rate), 2)
            cfg["min_trading_value_eok"] = round(float(body.min_trading_value_eok), 1)
            cfg["require_20d_high"] = bool(body.require_20d_high)
            cfg["require_above_ma20"] = bool(body.require_above_ma20)
            cfg["max_stocks"] = int(body.max_stocks)
            cfg["auto_scan_enabled"] = bool(body.auto_scan_enabled)
            cfg["auto_scan_time"] = tm
            atomic_write_json(SCANNER_CONFIG_PATH, cfg)

        append_controller_log(
            f"[F존+ 스캐너] 설정 저장: 시총>={cfg['min_market_cap_jo']}조 · 등락률>=+{cfg['min_change_rate']}% · "
            f"거래대금>={cfg['min_trading_value_eok']:,.0f}억 · 20선위필터={'ON' if cfg['require_above_ma20'] else 'OFF'} · "
            f"20봉신고종가={'ON' if cfg['require_20d_high'] else 'OFF'} · "
            f"최대 {cfg['max_stocks']}종목 · 자동스캔({'ON ' + tm if cfg['auto_scan_enabled'] else 'OFF'})"
        )
        return self.get_scanner_state()

    async def _run_kiwoomcli_with_retry(
        self,
        args: list[str],
        *,
        max_retries: int = 3,
        extra_gap_sec: float = 0.0,
    ) -> Any:
        """429 유량 제한 발생 시 안전 백오프(3s -> 6s -> 10s)로 자동 재시도합니다."""
        backoffs = [3.0, 6.0, 10.0]
        last_exc: Exception | None = None
        for attempt in range(max_retries):
            if extra_gap_sec > 0 and attempt == 0:
                await asyncio.sleep(extra_gap_sec)
            try:
                return await self._run_kiwoomcli(args, expect_json=True)
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if ("429" in msg or "유량" in msg or "초당" in msg) and attempt < max_retries - 1:
                    wait_sec = backoffs[min(attempt, len(backoffs) - 1)]
                    logger.warning("스캐너 API 429 백오프 대기 %.1f초 (시도 %d/%d)", wait_sec, attempt + 1, max_retries)
                    await asyncio.sleep(wait_sec)
                    continue
                raise
        raise RuntimeError(str(last_exc or "키움 API 호출 실패"))

    async def _register_scanned_candidates(
        self,
        candidates: list[dict[str, Any]],
        max_stocks: int,
        today_str: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """조건 충족 스캔 종목을 최대 종목 수(N) 및 당일 청산 차단 규칙에 맞춰 fzone_watchlist.json에 추가합니다."""
        added: list[dict[str, Any]] = []
        skipped_reasons: list[str] = []
        completed_today = get_today_completed_codes(today_str)

        async with self._file_lock:
            watchlist = load_watchlist_raw()
            state_raw = load_state_raw()

            active_codes = {
                normalize_stock_code(e.get("code"))
                for e in watchlist
                if isinstance(e, dict) and e.get("active", True) and normalize_stock_code(e.get("code"))
            }
            held_codes = {
                normalize_stock_code(k)
                for k, st in state_raw.items()
                if not str(k).startswith("_")
                and isinstance(st, dict)
                and parse_signed_int(st.get("holding_qty")) > 0
            }
            occupied = active_codes | held_codes
            changed_wl = False
            changed_st = False

            for item in candidates:
                code = normalize_stock_code(item.get("code"))
                name = str(item.get("name") or code).strip()
                if not code:
                    continue
                if code in active_codes:
                    skipped_reasons.append(f"{name}({code}): 이미 관심목록에 등록됨")
                    continue
                if code in completed_today:
                    skipped_reasons.append(f"{name}({code}): 당일 청산 완료 종목(재등록 차단)")
                    continue
                if len(occupied) >= max_stocks:
                    skipped_reasons.append(f"최대 감시 종목 수({max_stocks}개) 한도 도달로 추가 중단")
                    break

                ref_high = parse_abs_int(item.get("ref_high") or item.get("high_price") or item.get("current_price"))
                cur_price = parse_abs_int(item.get("current_price"))
                if ref_high <= 0:
                    ref_high = cur_price
                b1, b2, b3 = calculate_jzone_levels(ref_high)

                existing_idx = next(
                    (
                        i
                        for i, e in enumerate(watchlist)
                        if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code
                    ),
                    None,
                )
                entry_payload = {
                    "code": code,
                    "name": name,
                    "confirmed_date": today_str,
                    "active": True,
                    "is_20_high": bool(item.get("is_20d_high", False)),
                    "ref_high": ref_high,
                    "b1_price": b1,
                    "b2_price": b2,
                    "b3_price": b3,
                    "last_price": cur_price,
                }
                if existing_idx is not None:
                    watchlist[existing_idx] = entry_payload
                else:
                    watchlist.append(entry_payload)
                changed_wl = True

                # 상태 파일도 신규 대기 상태로 초기화 (다음 영업일 감시 시작)
                new_st, _ = apply_jzone_quote_update(
                    None,
                    code=code,
                    name=name,
                    confirmed_date=today_str,
                    current_price=cur_price if cur_price > 0 else ref_high,
                    intraday_high=ref_high,
                    today_str=today_str,
                )
                state_raw[code] = new_st
                changed_st = True

                active_codes.add(code)
                occupied.add(code)
                added.append(entry_payload)

            if changed_wl:
                atomic_write_json(WATCHLIST_PATH, watchlist)
            if changed_st:
                atomic_write_json(get_active_state_path(), state_raw)

        if added:
            self.sync_hub_subscriptions()
            self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})
            self._broadcast_watchlist_snapshot_sse(reason="nzone_scanner_added")
        return added, skipped_reasons

    async def run_fzone_plus_scan(self, *, auto_add: bool = False, trigger: str = "manual") -> dict[str, Any]:
        """
        티마 F존+ 동일 방식 2단계 스캔:
        - [1단계] 코스피·코스닥 각각 거래대금 상위(200종목씩) + 전일대비 등락률 상위(연속조회)를
          KRX+NXT 통합(--exchange ALL)으로 폭넓게 수집·병합하여 누락 방지.
          장중(09:00~15:30)에는 경과 시간 비례 거래대금(하한 20%)을 자동 적용하고,
          15:30 이후/예약 스캔 시 100% 확정 기준을 적용.
        - [2단계] 1단계 통과 후보에 대해서만 일봉 차트 순차 조회(429 보호)로 양봉 및 20봉 신고종가 판별.
          20봉 신고종가는 기본 제외 필터가 아니라 노란색 테두리 강조 표시용으로 사용(선택 필터 ON 시만 제외).
        """
        if self._scanning:
            raise RuntimeError("이미 F존+ 종목 스캔이 진행 중입니다. 잠시 후 다시 시도해 주세요.")

        async with self._scanner_lock:
            self._scanning = True
            try:
                await self.verify_demo_profile()
                cfg = load_scanner_config()
                now_dt = now_kst()
                today_str = now_dt.date().strftime("%Y-%m-%d")
                today_ymd = now_dt.date().strftime("%Y%m%d")

                bot_running = bool(self.get_bot_status().get("running"))
                extra_gap = 0.8 if bot_running else 0.0

                # 장중 시간 비례 최소 거래대금 기준 산출 (15:30 확정 100% / 장중 경과율, 최소 20%)
                base_min_tv_eok = float(cfg["min_trading_value_eok"])
                tv_rule = compute_intraday_trading_value_threshold(
                    base_min_tv_eok,
                    now_dt,
                    trigger=trigger,
                )
                effective_min_tv_eok = float(tv_rule["effective_min_eok"])

                # [1단계] 종목 마스터 + 코스피/코스닥 각각 거래대금 상위 + 등락률 상위 (KRX+NXT 통합: --exchange ALL)
                await self._ensure_stock_master()
                exchange_used = "ALL" if self._active_mode == "real" else "KRX"
                merged_raw: dict[str, dict[str, Any]] = {}

                async def _fetch_ranking_safe(args_builder, list_key: str) -> list[dict[str, Any]]:
                    nonlocal exchange_used
                    try:
                        res = await self._run_kiwoomcli_with_retry(
                            args_builder(exchange_used),
                            max_retries=3,
                            extra_gap_sec=extra_gap,
                        )
                        return res.get(list_key) or []
                    except Exception as exc:
                        if exchange_used == "ALL":
                            logger.warning("스캐너 통합(ALL) 조회 실패로 KRX 폴백(%s): %s", list_key, exc)
                            exchange_used = "KRX"
                            res = await self._run_kiwoomcli_with_retry(
                                args_builder("KRX"),
                                max_retries=3,
                                extra_gap_sec=extra_gap,
                            )
                            return res.get(list_key) or []
                        logger.warning("스캐너 1단계 랭킹 조회 오류(%s): %s", list_key, exc)
                        return []

                # 1-A) 코스피·코스닥 각각 거래대금 상위 (각 2페이지 = 약 200종목씩, 총 최대 400종목)
                for mkt in ("kospi", "kosdaq"):
                    rows_amt = await _fetch_ranking_safe(
                        lambda ex, _m=mkt: [
                            "domestic",
                            "rankings",
                            "amount",
                            "--market",
                            _m,
                            "--include-managed",
                            "no",
                            "--exchange",
                            ex,
                            "--pages",
                            "2",
                            "--profile",
                            self._active_profile,
                            "--format",
                            "json",
                        ],
                        "trde_prica_upper",
                    )
                    for row in rows_amt:
                        if not isinstance(row, dict):
                            continue
                        code = normalize_stock_code(row.get("stk_cd"))
                        if not code:
                            continue
                        cur_prc = parse_abs_int(row.get("cur_prc"))
                        chg_rt = parse_float(row.get("flu_rt"))
                        # 키움 ka10032 trde_prica 단위 = 백만원 (1억 = 100백만원)
                        tv_eok = round(parse_abs_int(row.get("trde_prica")) / 100.0, 1)
                        prev = merged_raw.get(code)
                        if prev is None or tv_eok > prev["trading_value_eok"]:
                            merged_raw[code] = {
                                "code": code,
                                "name": str(row.get("stk_nm") or self._code_to_name.get(code) or code).strip(),
                                "current_price": cur_prc,
                                "change_rate": round(chg_rt, 2),
                                "trading_value_eok": tv_eok,
                                "tv_source": "amount_exact",
                            }

                # 1-B) 코스피·코스닥 각각 등락률 상위 (거래대금 10억↑, 각 2페이지 연속조회로 누락 방지)
                for mkt in ("kospi", "kosdaq"):
                    rows_chg = await _fetch_ranking_safe(
                        lambda ex, _m=mkt: [
                            "domestic",
                            "rankings",
                            "previous-change-rate",
                            "--market",
                            _m,
                            "--sort",
                            "rise-rate",
                            "--volume",
                            "all",
                            "--stock-condition",
                            "exclude-managed",
                            "--credit-condition",
                            "all",
                            "--include-limit",
                            "yes",
                            "--price-condition",
                            "all",
                            "--amount-condition",
                            "10b",
                            "--exchange",
                            ex,
                            "--pages",
                            "2",
                            "--profile",
                            self._active_profile,
                            "--format",
                            "json",
                        ],
                        "pred_pre_flu_rt_upper",
                    )
                    for row in rows_chg:
                        if not isinstance(row, dict):
                            continue
                        code = normalize_stock_code(row.get("stk_cd"))
                        if not code:
                            continue
                        cur_prc = parse_abs_int(row.get("cur_prc"))
                        chg_rt = parse_float(row.get("flu_rt"))
                        qty = parse_abs_int(row.get("now_trde_qty"))
                        est_tv_eok = round((cur_prc * qty) / 100_000_000.0, 1) if cur_prc > 0 and qty > 0 else 0.0
                        prev = merged_raw.get(code)
                        if prev is None:
                            merged_raw[code] = {
                                "code": code,
                                "name": str(row.get("stk_nm") or self._code_to_name.get(code) or code).strip(),
                                "current_price": cur_prc,
                                "change_rate": round(chg_rt, 2),
                                "trading_value_eok": est_tv_eok,
                                "tv_source": "chg_est",
                            }
                        else:
                            # 최신 현재가·등락률 보강 (정확한 amount 거래대금은 유지하되 누락 시 추정치 보강)
                            if cur_prc > 0:
                                prev["current_price"] = cur_prc
                            if chg_rt != 0:
                                prev["change_rate"] = round(chg_rt, 2)
                            if prev.get("tv_source") != "amount_exact" and est_tv_eok > prev["trading_value_eok"]:
                                prev["trading_value_eok"] = est_tv_eok

                min_cap_eok = float(cfg["min_market_cap_jo"]) * 10000.0
                min_chg = float(cfg["min_change_rate"])
                require_20d = bool(cfg.get("require_20d_high", False))
                require_above_ma20 = bool(cfg.get("require_above_ma20", True))
                max_stocks = int(cfg["max_stocks"])

                stage1_candidates: list[dict[str, Any]] = []
                for code, item in merged_raw.items():
                    name = item["name"]
                    meta = self._stock_meta.get(code)
                    if not is_scannable_common_stock(meta, name):
                        continue

                    cur_prc = int(item["current_price"])
                    change_rate = float(item["change_rate"])
                    trading_value_eok = float(item["trading_value_eok"])

                    if trading_value_eok < effective_min_tv_eok:
                        continue
                    if change_rate < min_chg:
                        continue

                    list_count = int((meta or {}).get("list_count") or 0)
                    market_cap_eok = round((cur_prc * list_count) / 100_000_000.0, 1)
                    if market_cap_eok < min_cap_eok:
                        continue

                    stage1_candidates.append(
                        {
                            "code": code,
                            "name": name,
                            "market_name": str((meta or {}).get("market_name") or ""),
                            "current_price": cur_prc,
                            "change_rate": round(change_rate, 2),
                            "trading_value_eok": trading_value_eok,
                            "exchange_scope": "KRX+NXT" if exchange_used == "ALL" else "KRX",
                            "market_cap_eok": market_cap_eok,
                            "market_cap_jo": round(market_cap_eok / 10000.0, 2),
                        }
                    )

                # 거래대금 큰 순 -> 등락률 높은 순 정렬 후 상위 40개까지 2단계 일봉 검증
                stage1_candidates.sort(
                    key=lambda x: (x["trading_value_eok"], x["change_rate"]),
                    reverse=True,
                )
                stage1_candidates = stage1_candidates[:40]

                # [2단계] 1단계 통과 소수 후보에 대해서만 일봉 차트 순차 조회 -> 양봉 + 20봉 신고종가 판별
                verified_results: list[dict[str, Any]] = []
                scan_errors: list[str] = []

                for cand in stage1_candidates:
                    code = cand["code"]
                    try:
                        candle_data = await self._run_kiwoomcli_with_retry(
                            [
                                "domestic",
                                "candles",
                                "daily",
                                "--code",
                                code,
                                "--date",
                                today_ymd,
                                "--adjusted",
                                "1",
                                "--pages",
                                "1",
                                "--profile",
                                self._active_profile,
                                "--format",
                                "json",
                            ],
                            max_retries=3,
                            extra_gap_sec=extra_gap,
                        )
                        candle_rows = candle_data.get("stk_dt_pole_chart_qry") or []
                        eval_info = evaluate_20bar_closing_high(
                            candle_rows,
                            today_ymd,
                            cand["current_price"],
                        )
                    except Exception as exc:
                        err_msg = f"{cand['name']}({code}): {exc}"
                        scan_errors.append(err_msg)
                        append_controller_log(
                            f"[F존+ 스캐너] 일봉 20개 조회 실패로 제외: {err_msg}",
                            level="WARN",
                        )
                        continue

                    ref_high = eval_info["high_price"]
                    cur_px = eval_info["close_price"]
                    b1, b2, b3 = calculate_jzone_levels(ref_high)
                    is_bullish = bool(eval_info["is_bullish"])
                    is_20d_high = bool(eval_info["is_20d_high"])
                    ma20_valid = bool(eval_info.get("ma20_valid", False))
                    is_above_ma20 = bool(eval_info["is_above_ma20"])
                    ma20_price = int(eval_info.get("ma20_price") or 0)
                    ma20_bar_count = int(eval_info.get("ma20_bar_count") or 0)
                    passed_all = (
                        is_bullish
                        and ((ma20_valid and is_above_ma20) or not require_above_ma20)
                        and (is_20d_high or not require_20d)
                    )

                    filter_reason = ""
                    if not is_bullish:
                        filter_reason = "음봉(종가<시가)"
                    elif require_above_ma20 and not ma20_valid:
                        filter_reason = f"20선 계산불가(일봉 {ma20_bar_count}개)"
                        append_controller_log(
                            f"[F존+ 스캐너] 20선 필터 제외(데이터 부족): {cand['name']}({code}) "
                            f"조회 일봉 {ma20_bar_count}개(<20봉) -> 무조건 통과 차단",
                            level="WARN",
                        )
                    elif require_above_ma20 and not is_above_ma20:
                        filter_reason = f"20선 아래({ma20_price:,}원)" if ma20_price > 0 else "20선 아래"
                    elif require_20d and not is_20d_high:
                        filter_reason = "20봉 신고종가 미달"

                    verified_results.append(
                        {
                            **cand,
                            "current_price": cur_px,
                            "open_price": eval_info["open_price"],
                            "high_price": ref_high,
                            "ref_high": ref_high,
                            "b1_price": b1,
                            "b2_price": b2,
                            "b3_price": b3,
                            "is_bullish": is_bullish,
                            "is_20d_high": is_20d_high,
                            "ma20_valid": ma20_valid,
                            "is_above_ma20": is_above_ma20,
                            "ma20_price": ma20_price,
                            "ma20_bar_count": ma20_bar_count,
                            "prev_19_max_close": eval_info["prev_19_max_close"],
                            "passed_all": passed_all,
                            "filter_reason": filter_reason,
                        }
                    )

                # 통과 종목 우선, 거래대금 큰 순 정렬
                verified_results.sort(
                    key=lambda x: (1 if x["passed_all"] else 0, x["trading_value_eok"], x["change_rate"]),
                    reverse=True,
                )
                passed_items = [r for r in verified_results if r["passed_all"]]
                high20_count = sum(1 for r in passed_items if r.get("is_20d_high"))

                added_items: list[dict[str, Any]] = []
                skipped_reasons: list[str] = []
                if auto_add and passed_items:
                    added_items, skipped_reasons = await self._register_scanned_candidates(
                        passed_items,
                        max_stocks,
                        today_str,
                    )

                ts_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                trigger_label = "예약 자동 스캔" if trigger == "scheduled" else "수동 스캔"
                ex_tag = "KRX+NXT 통합" if exchange_used == "ALL" else "KRX"
                ma20_tag = "20선 위 필터 ON" if require_above_ma20 else "20선 위 필터 OFF"
                summary_txt = (
                    f"{trigger_label} 완료 | {tv_rule['label']} · {ma20_tag} ({ex_tag} · 탐색 {len(merged_raw)}종목) | "
                    f"1단계 후보 {len(stage1_candidates)}종목 → 포착 {len(passed_items)}종목 (★20봉 신고종가 {high20_count}종목)"
                )
                if auto_add:
                    summary_txt += f" → 자동 등록 {len(added_items)}종목"
                if scan_errors:
                    summary_txt += f" (조회오류 {len(scan_errors)}건)"

                async with self._file_lock:
                    fresh_cfg = load_scanner_config()
                    fresh_cfg["last_scan_at"] = ts_str
                    fresh_cfg["last_scan_summary"] = summary_txt
                    fresh_cfg["last_scan_results"] = verified_results
                    if trigger == "scheduled":
                        fresh_cfg["last_jzone_auto_scan_date"] = today_str
                        fresh_cfg["last_auto_scan_date"] = today_str
                    atomic_write_json(SCANNER_CONFIG_PATH, fresh_cfg)

                added_names = ", ".join(f"{a['name']}({a['code']})" for a in added_items)
                passed_names = ", ".join(f"{p['name']}({p['code']})" for p in passed_items[:8])
                log_detail = f"[J존 스캐너] {summary_txt}"
                if added_names:
                    log_detail += f" | 등록: {added_names}"
                elif passed_names:
                    log_detail += f" | 포착: {passed_names}"
                if skipped_reasons and auto_add:
                    log_detail += f" | 안내: {skipped_reasons[0]}"
                append_controller_log(log_detail, level="JZONE")

                if added_items:
                    self._broadcast_watchlist_snapshot_sse(reason="jzone_scanner_added")
                if trigger == "scheduled" or (auto_add and added_items):
                    start_dt, last_dt, expire_dt = get_watch_schedule(today_str)
                    added_label = added_names if added_names else "없음"
                    j_lines = [
                        f"🔍 [🐵 잔나비] [J존 자동스캔 완료] 포착 {len(passed_items)}종목 (★20봉신고가 {high20_count}종목) / 신규 추가: {added_label}",
                        f"• 기준: 시총 {min_cap_jo:g}조↑ · 등락률 +{min_chg}%↑ · {tv_rule['label']} · {ma20_tag}",
                    ]
                    if added_items:
                        j_lines.append(
                            f"• 감시 일정: {format_date_kr(start_dt)} ~ {format_date_kr(last_dt)} (3영업일 · 만료 {format_date_kr(expire_dt)})"
                        )
                    send_telegram_async(
                        "\n".join(j_lines),
                        mode=self._active_mode,
                        test_mode=read_test_mode_flag(),
                        respect_enabled=True,
                    )

                return {
                    "trigger": trigger,
                    "auto_add": auto_add,
                    "stage1_count": len(stage1_candidates),
                    "passed_count": len(passed_items),
                    "added_count": len(added_items),
                    "added": added_items,
                    "skipped_reasons": skipped_reasons,
                    "errors": scan_errors,
                    "summary": summary_txt,
                    "scanned_at": ts_str,
                }
            finally:
                self._scanning = False

    async def add_scanned_stocks(self, body: ScannerAddRequest) -> dict[str, Any]:
        """스캔 미리보기 결과에서 지정 종목(또는 조건 충족 전체)을 관심목록에 등록합니다."""
        cfg = load_scanner_config()
        today_str = now_kst().date().strftime("%Y-%m-%d")
        max_stocks = int(cfg.get("max_stocks", 5))
        cached_results = [r for r in (cfg.get("last_scan_results") or []) if isinstance(r, dict)]

        if body.auto_fill:
            targets = [r for r in cached_results if r.get("passed_all")]
        else:
            req_codes: list[str] = []
            if body.code:
                req_codes.append(normalize_stock_code(body.code))
            if body.codes:
                req_codes.extend(normalize_stock_code(c) for c in body.codes if c)
            req_set = set(req_codes)
            if not req_set:
                raise ValueError("추가할 종목코드가 지정되지 않았습니다.")
            targets = [r for r in cached_results if normalize_stock_code(r.get("code")) in req_set]

        if not targets:
            raise LookupError("추가할 조건 충족 스캔 결과가 없습니다. 먼저 [🔍 지금 스캔]을 실행해 주세요.")

        added, skipped_reasons = await self._register_scanned_candidates(targets, max_stocks, today_str)
        if added:
            names = ", ".join(f"{a['name']}({a['code']})" for a in added)
            append_controller_log(
                f"[F존+ 스캐너] 관심종목 추가 완료 ({len(added)}종목): {names} | 확정일 {today_str} (다음 영업일 감시 시작)",
                level="JZONE",
            )
        elif skipped_reasons:
            raise ValueError(skipped_reasons[0])

        return {
            "added_count": len(added),
            "added": added,
            "skipped_reasons": skipped_reasons,
        }

    # ==================== N존 전용 자동 스캐너 ====================

    def get_nzone_scanner_state(self) -> dict[str, Any]:
        cfg = load_nzone_scanner_config()
        today_str = now_kst().date().strftime("%Y-%m-%d")
        active_codes, occupied_codes = self._count_nzone_active_and_held_codes()
        completed_today = get_today_completed_codes(today_str)
        max_stocks = int(cfg.get("max_stocks", 5))
        used_slots = len(occupied_codes)
        remaining_slots = max(0, max_stocks - used_slots)

        enriched_results: list[dict[str, Any]] = []
        for item in cfg.get("last_scan_results") or []:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            code = normalize_stock_code(row.get("code"))
            row["in_watchlist"] = code in active_codes
            row["completed_today"] = code in completed_today
            if row["in_watchlist"]:
                row["add_status"] = "already_added"
            elif row["completed_today"]:
                row["add_status"] = "blocked_completed_today"
            elif not row.get("passed_all", False):
                row["add_status"] = "filtered_out"
            elif remaining_slots <= 0:
                row["add_status"] = "limit_reached"
            else:
                row["add_status"] = "can_add"
            enriched_results.append(row)

        return {
            "config": {
                "min_market_cap_eok": cfg["min_market_cap_eok"],
                "min_change_rate": cfg["min_change_rate"],
                "min_trading_value_eok": cfg["min_trading_value_eok"],
                "require_above_ma20": cfg["require_above_ma20"],
                "max_stocks": max_stocks,
                "auto_scan_enabled": cfg["auto_scan_enabled"],
                "auto_scan_time": cfg["auto_scan_time"],
            },
            "live_threshold": compute_intraday_trading_value_threshold(
                cfg["min_trading_value_eok"],
                now_kst(),
                trigger="manual",
            ),
            "used_slots": used_slots,
            "remaining_slots": remaining_slots,
            "scanning": self._nzone_scanning,
            "last_scan_at": cfg.get("last_scan_at") or "",
            "last_auto_scan_date": cfg.get("last_auto_scan_date") or "",
            "last_scan_summary": cfg.get("last_scan_summary") or "",
            "results": enriched_results,
            "today": today_str,
        }

    async def update_nzone_scanner_config(self, body: NzoneScannerConfigRequest) -> dict[str, Any]:
        if body.min_market_cap_eok < 0 or body.min_change_rate < 0 or body.min_trading_value_eok < 0:
            raise ValueError("N존 스캐너 수치 조건은 0 이상이어야 합니다.")
        if not (1 <= body.max_stocks <= 30):
            raise ValueError("최대 N존 감시 종목 수는 1~30 사이로 입력해 주세요.")
        tm = str(body.auto_scan_time or "15:35").strip()
        if not TIME_HHMM_RE.match(tm):
            raise ValueError("자동 스캔 시각 형식이 올바르지 않습니다. (예: 15:35)")

        async with self._file_lock:
            cfg = load_nzone_scanner_config()
            cfg["min_market_cap_eok"] = round(float(body.min_market_cap_eok), 1)
            cfg["min_change_rate"] = round(float(body.min_change_rate), 2)
            cfg["min_trading_value_eok"] = round(float(body.min_trading_value_eok), 1)
            cfg["require_above_ma20"] = bool(body.require_above_ma20)
            cfg["max_stocks"] = int(body.max_stocks)
            cfg["auto_scan_enabled"] = bool(body.auto_scan_enabled)
            cfg["auto_scan_time"] = tm
            atomic_write_json(NZONE_SCANNER_CONFIG_PATH, cfg)

        append_controller_log(
            f"[N존 스캐너] 설정 저장: 시총>={cfg['min_market_cap_eok']:,.0f}억 · 등락률>=+{cfg['min_change_rate']}% · "
            f"거래대금>={cfg['min_trading_value_eok']:,.0f}억 · 20선위필터={'ON' if cfg['require_above_ma20'] else 'OFF'} · "
            f"최대 {cfg['max_stocks']}종목 · 자동스캔({'ON ' + tm if cfg['auto_scan_enabled'] else 'OFF'})"
        )
        return self.get_nzone_scanner_state()

    async def _register_nzone_candidates(
        self,
        candidates: list[dict[str, Any]],
        max_stocks: int,
        today_str: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        added: list[dict[str, Any]] = []
        skipped_reasons: list[str] = []
        completed_today = get_today_completed_codes(today_str)
        locked = now_kst().time() >= dt_time(15, 30, 0)

        async with self._file_lock:
            nwl = load_nzone_watchlist_raw()
            state_raw = load_state_raw()
            active_codes, occupied = self._count_nzone_active_and_held_codes()
            changed_wl = False
            changed_st = False

            for item in candidates:
                code = normalize_stock_code(item.get("code"))
                name = str(item.get("name") or code).strip()
                if not code:
                    continue
                if code in active_codes:
                    skipped_reasons.append(f"{name}({code}): 이미 N존 관심목록에 등록됨")
                    continue
                if code in completed_today:
                    skipped_reasons.append(f"{name}({code}): 당일 청산 완료 종목(재등록 차단)")
                    continue
                if len(occupied) >= max_stocks:
                    skipped_reasons.append(f"최대 N존 감시 종목 수({max_stocks}개) 한도 도달로 추가 중단")
                    break

                ref_high = parse_abs_int(item.get("ref_high") or item.get("high_price") or item.get("current_price"))
                cur_price = parse_abs_int(item.get("current_price"))
                if ref_high <= 0:
                    ref_high = cur_price
                n1, n2, n3, n4 = calculate_nzone_levels(ref_high)

                existing_idx = next(
                    (i for i, e in enumerate(nwl) if isinstance(e, dict) and normalize_stock_code(e.get("code")) == code),
                    None,
                )
                entry_payload = {
                    "code": code,
                    "name": name,
                    "confirmed_date": today_str,
                    "active": True,
                    "zone": "N",
                    "ref_high": ref_high,
                    "ref_high_locked": locked,
                    "n1_price": n1,
                    "n2_price": n2,
                    "n3_price": n3,
                    "n4_price": n4,
                    "last_price": cur_price,
                }
                if existing_idx is not None:
                    nwl[existing_idx] = entry_payload
                else:
                    nwl.append(entry_payload)
                changed_wl = True

                skey = make_zone_state_key(code, "N")
                state_raw[skey] = {
                    "code": code,
                    "name": name,
                    "confirmed_date": today_str,
                    "active": True,
                    "zone": "N",
                    "ref_high": ref_high,
                    "ref_high_locked": locked,
                    "n1_price": n1,
                    "n2_price": n2,
                    "n3_price": n3,
                    "n4_price": n4,
                    "entry_b3": n4,
                    "last_price": cur_price,
                    "holding_qty": 0,
                    "avg_price": 0.0,
                    "tp_stage": 0,
                }
                changed_st = True
                active_codes.add(code)
                occupied.add(code)
                added.append(entry_payload)

            if changed_wl:
                atomic_write_json(NZONE_WATCHLIST_PATH, nwl)
            if changed_st:
                atomic_write_json(get_active_state_path(), state_raw)

        if added:
            self.sync_hub_subscriptions()
            self._broadcast_sse("status", {"realtime": self._realtime_hub.get_status()})
            self._broadcast_watchlist_snapshot_sse(reason="nzone_scanner_added")
        return added, skipped_reasons

    async def run_nzone_scan(self, *, auto_add: bool = False, trigger: str = "manual") -> dict[str, Any]:
        """
        N존 전용 2단계 스캐너:
        - 시가총액 1,500억 이상 + 당일 등락률 +15% 이상(양봉) + 거래대금 1,000억 이상(KRX+NXT 통합, 장중 시간 비례)
        - 2단계: 일봉 차트 조회로 양봉 및 20일 이동평균선 위 여부 판별
        - 포착 종목은 당일 '감시대기(익일 D+1 시작)'로 등록, 15:30 이후 당일 고가로 N1~N4 확정
        """
        if self._nzone_scanning or self._scanning:
            raise RuntimeError("이미 종목 스캔이 진행 중입니다. 잠시 후 다시 시도해 주세요.")

        async with self._scanner_lock:
            self._nzone_scanning = True
            try:
                await self.verify_demo_profile()
                cfg = load_nzone_scanner_config()
                now_dt = now_kst()
                today_str = now_dt.date().strftime("%Y-%m-%d")
                today_ymd = now_dt.date().strftime("%Y%m%d")

                bot_running = bool(self.get_bot_status().get("running"))
                extra_gap = 0.8 if bot_running else 0.0

                base_min_tv_eok = float(cfg["min_trading_value_eok"])
                tv_rule = compute_intraday_trading_value_threshold(base_min_tv_eok, now_dt, trigger=trigger)
                effective_min_tv_eok = float(tv_rule["effective_min_eok"])

                await self._ensure_stock_master()
                exchange_used = "ALL" if self._active_mode == "real" else "KRX"
                merged_raw: dict[str, dict[str, Any]] = {}

                async def _fetch_ranking_safe(args_builder, list_key: str) -> list[dict[str, Any]]:
                    nonlocal exchange_used
                    try:
                        res = await self._run_kiwoomcli_with_retry(
                            args_builder(exchange_used),
                            max_retries=3,
                            extra_gap_sec=extra_gap,
                        )
                        return res.get(list_key) or []
                    except Exception as exc:
                        if exchange_used == "ALL":
                            exchange_used = "KRX"
                            res = await self._run_kiwoomcli_with_retry(
                                args_builder("KRX"),
                                max_retries=3,
                                extra_gap_sec=extra_gap,
                            )
                            return res.get(list_key) or []
                        logger.warning("N존 스캐너 1단계 랭킹 조회 오류(%s): %s", list_key, exc)
                        return []

                # 1-A) 코스피·코스닥 거래대금 상위 + 등락률 상위 (통합 ALL)
                for mkt in ("kospi", "kosdaq"):
                    rows_amt = await _fetch_ranking_safe(
                        lambda ex, _m=mkt: [
                            "domestic", "rankings", "amount",
                            "--market", _m, "--include-managed", "no",
                            "--exchange", ex, "--pages", "2",
                            "--profile", self._active_profile, "--format", "json",
                        ],
                        "trde_prica_upper",
                    )
                    for row in rows_amt:
                        if not isinstance(row, dict):
                            continue
                        code = normalize_stock_code(row.get("stk_cd"))
                        if not code:
                            continue
                        cur_prc = parse_abs_int(row.get("cur_prc"))
                        chg_rt = parse_float(row.get("flu_rt"))
                        tv_eok = round(parse_abs_int(row.get("trde_prica")) / 100.0, 1)
                        prev = merged_raw.get(code)
                        if prev is None or tv_eok > prev["trading_value_eok"]:
                            merged_raw[code] = {
                                "code": code,
                                "name": str(row.get("stk_nm") or self._code_to_name.get(code) or code).strip(),
                                "current_price": cur_prc,
                                "change_rate": round(chg_rt, 2),
                                "trading_value_eok": tv_eok,
                                "tv_source": "amount_exact",
                            }

                for mkt in ("kospi", "kosdaq"):
                    rows_chg = await _fetch_ranking_safe(
                        lambda ex, _m=mkt: [
                            "domestic", "rankings", "previous-change-rate",
                            "--market", _m, "--sort", "rise-rate",
                            "--volume", "all", "--stock-condition", "exclude-managed",
                            "--credit-condition", "all", "--include-limit", "yes",
                            "--price-condition", "all", "--amount-condition", "10b",
                            "--exchange", ex, "--pages", "2",
                            "--profile", self._active_profile, "--format", "json",
                        ],
                        "pred_pre_flu_rt_upper",
                    )
                    for row in rows_chg:
                        if not isinstance(row, dict):
                            continue
                        code = normalize_stock_code(row.get("stk_cd"))
                        if not code:
                            continue
                        cur_prc = parse_abs_int(row.get("cur_prc"))
                        chg_rt = parse_float(row.get("flu_rt"))
                        qty = parse_abs_int(row.get("now_trde_qty"))
                        est_tv_eok = round((cur_prc * qty) / 100_000_000.0, 1) if cur_prc > 0 and qty > 0 else 0.0
                        prev = merged_raw.get(code)
                        if prev is None:
                            merged_raw[code] = {
                                "code": code,
                                "name": str(row.get("stk_nm") or self._code_to_name.get(code) or code).strip(),
                                "current_price": cur_prc,
                                "change_rate": round(chg_rt, 2),
                                "trading_value_eok": est_tv_eok,
                                "tv_source": "chg_est",
                            }
                        else:
                            if cur_prc > 0:
                                prev["current_price"] = cur_prc
                            if chg_rt != 0:
                                prev["change_rate"] = round(chg_rt, 2)
                            if prev.get("tv_source") != "amount_exact" and est_tv_eok > prev["trading_value_eok"]:
                                prev["trading_value_eok"] = est_tv_eok

                min_cap_eok = float(cfg["min_market_cap_eok"])
                min_chg = float(cfg["min_change_rate"])
                require_above_ma20 = bool(cfg.get("require_above_ma20", True))
                max_stocks = int(cfg["max_stocks"])

                stage1_candidates: list[dict[str, Any]] = []
                for code, item in merged_raw.items():
                    name = item["name"]
                    meta = self._stock_meta.get(code)
                    if not is_scannable_common_stock(meta, name):
                        continue
                    cur_prc = int(item["current_price"])
                    change_rate = float(item["change_rate"])
                    tv_eok = float(item["trading_value_eok"])
                    if tv_eok < effective_min_tv_eok:
                        continue
                    if change_rate < min_chg:
                        continue
                    list_cnt = int(meta.get("list_count") or 0)
                    cap_eok = round((list_cnt * cur_prc) / 100_000_000.0, 1) if (list_cnt > 0 and cur_prc > 0) else 0.0
                    if cap_eok < min_cap_eok:
                        continue
                    stage1_candidates.append(
                        {
                            "code": code,
                            "name": name,
                            "market_name": str(meta.get("market_name") or ""),
                            "current_price": cur_prc,
                            "change_rate": round(change_rate, 2),
                            "trading_value_eok": round(tv_eok, 1),
                            "market_cap_eok": cap_eok,
                            "market_cap_jo": round(cap_eok / 10000.0, 2),
                        }
                    )

                stage1_candidates.sort(key=lambda x: (x["trading_value_eok"], x["change_rate"]), reverse=True)
                stage1_candidates = stage1_candidates[:30]

                verified_results: list[dict[str, Any]] = []
                scan_errors: list[str] = []
                for cand in stage1_candidates:
                    code = cand["code"]
                    name = cand["name"]
                    try:
                        candle_raw = await self._run_kiwoomcli_with_retry(
                            [
                                "domestic", "candles", "daily",
                                "--code", code, "--date", today_ymd,
                                "--adjusted", "1", "--pages", "1",
                                "--profile", self._active_profile, "--format", "json",
                            ],
                            max_retries=3,
                            extra_gap_sec=extra_gap,
                        )
                        rows = candle_raw.get("stk_dt_pole_chart_qry") or []
                        eval_info = evaluate_20bar_closing_high(rows, today_ymd, cand["current_price"])
                    except Exception as exc:
                        scan_errors.append(f"{name}({code}): {exc}")
                        continue

                    cur_px = max(cand["current_price"], int(eval_info.get("close_price") or 0))
                    ref_high = max(int(eval_info.get("high_price") or 0), cur_px)
                    n1, n2, n3, n4 = calculate_nzone_levels(ref_high)
                    is_bullish = bool(eval_info["is_bullish"])
                    ma20_valid = bool(eval_info.get("ma20_valid", False))
                    is_above_ma20 = bool(eval_info.get("is_above_ma20", False))
                    ma20_price = int(eval_info.get("ma20_price") or 0)
                    ma20_bars = int(eval_info.get("ma20_bar_count") or 0)

                    passed_all = is_bullish and ((not require_above_ma20) or (ma20_valid and is_above_ma20))
                    reason = ""
                    if not is_bullish:
                        reason = "음봉 제외"
                    elif require_above_ma20 and not ma20_valid:
                        reason = f"일봉 20개 부족({ma20_bars}봉)"
                    elif require_above_ma20 and not is_above_ma20:
                        reason = f"20선 아래({ma20_price:,}원)"

                    verified_results.append(
                        {
                            **cand,
                            "current_price": cur_px,
                            "ref_high": ref_high,
                            "n1_price": n1,
                            "n2_price": n2,
                            "n3_price": n3,
                            "n4_price": n4,
                            "is_bullish": is_bullish,
                            "ma20_valid": ma20_valid,
                            "is_above_ma20": is_above_ma20,
                            "ma20_price": ma20_price,
                            "ma20_bar_count": ma20_bars,
                            "passed_all": passed_all,
                            "filter_reason": reason,
                            "exchange_scope": "KRX+NXT" if exchange_used == "ALL" else "KRX",
                        }
                    )

                verified_results.sort(
                    key=lambda x: (1 if x["passed_all"] else 0, x["trading_value_eok"], x["change_rate"]),
                    reverse=True,
                )
                passed_items = [r for r in verified_results if r["passed_all"]]

                added_items: list[dict[str, Any]] = []
                skipped_reasons: list[str] = []
                if auto_add and passed_items:
                    added_items, skipped_reasons = await self._register_nzone_candidates(
                        passed_items,
                        max_stocks,
                        today_str,
                    )

                ts_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                trigger_label = "예약 자동 스캔" if trigger == "scheduled" else "수동 스캔"
                ex_tag = "KRX+NXT 통합" if exchange_used == "ALL" else "KRX"
                ma20_tag = "20선 위 필터 ON" if require_above_ma20 else "20선 위 필터 OFF"
                summary_txt = (
                    f"[N존] {trigger_label} 완료 | {tv_rule['label']} · {ma20_tag} ({ex_tag}) | "
                    f"1단계 후보 {len(stage1_candidates)}종목 → 포착 {len(passed_items)}종목"
                )
                if auto_add:
                    summary_txt += f" → N존 자동 등록 {len(added_items)}종목"

                async with self._file_lock:
                    fresh_cfg = load_nzone_scanner_config()
                    fresh_cfg["last_scan_at"] = ts_str
                    fresh_cfg["last_scan_summary"] = summary_txt
                    fresh_cfg["last_scan_results"] = verified_results
                    if trigger == "scheduled":
                        fresh_cfg["last_nzone_auto_scan_date"] = today_str
                        fresh_cfg["last_auto_scan_date"] = today_str
                    atomic_write_json(NZONE_SCANNER_CONFIG_PATH, fresh_cfg)

                append_controller_log(f"[N존 스캐너] {summary_txt}", level="JZONE")
                if trigger == "scheduled" or (auto_add and added_items):
                    start_dt, last_dt, expire_dt = get_watch_schedule(today_str)
                    added_names = (
                        ", ".join(f"{a['name']}({a['code']})" for a in added_items)
                        if added_items
                        else "없음"
                    )
                    detail_lines = [
                        f"🔍 [🐵 잔나비] [N존 자동스캔 완료] 포착 {len(passed_items)}종목 / 신규 추가: {added_names}",
                        f"• 기준: 시총 {min_cap_eok:,.0f}억↑ · 등락률 +{min_chg}%↑ · {tv_rule['label']} · {ma20_tag}",
                    ]
                    if added_items:
                        detail_lines.append(
                            f"• 감시 일정: {format_date_kr(start_dt)} ~ {format_date_kr(last_dt)} (3영업일 · 만료 {format_date_kr(expire_dt)})"
                        )
                        for a in added_items[:5]:
                            detail_lines.append(
                                f"  - {a['name']}({a['code']}): 고정고점 {a['ref_high']:,}원 | "
                                f"N1 {a['n1_price']:,} / N2 {a['n2_price']:,} / N3 {a['n3_price']:,} / N4손절 {a['n4_price']:,}"
                            )
                    send_telegram_async(
                        "\n".join(detail_lines),
                        mode=self._active_mode,
                        test_mode=read_test_mode_flag(),
                        respect_enabled=True,
                    )

                return {
                    "trigger": trigger,
                    "auto_add": auto_add,
                    "stage1_count": len(stage1_candidates),
                    "passed_count": len(passed_items),
                    "added_count": len(added_items),
                    "added": added_items,
                    "skipped_reasons": skipped_reasons,
                    "errors": scan_errors,
                    "summary": summary_txt,
                    "scanned_at": ts_str,
                }
            finally:
                self._nzone_scanning = False

    async def add_nzone_scanned_stocks(self, body: ScannerAddRequest) -> dict[str, Any]:
        cfg = load_nzone_scanner_config()
        today_str = now_kst().date().strftime("%Y-%m-%d")
        max_stocks = int(cfg.get("max_stocks", 5))
        cached_results = [r for r in (cfg.get("last_scan_results") or []) if isinstance(r, dict)]

        if body.auto_fill:
            targets = [r for r in cached_results if r.get("passed_all")]
        else:
            req_codes: list[str] = []
            if body.code:
                req_codes.append(normalize_stock_code(body.code))
            if body.codes:
                req_codes.extend(normalize_stock_code(c) for c in body.codes if c)
            req_set = set(req_codes)
            if not req_set:
                raise ValueError("추가할 종목코드가 지정되지 않았습니다.")
            targets = [r for r in cached_results if normalize_stock_code(r.get("code")) in req_set]

        if not targets:
            raise LookupError("추가할 N존 조건 충족 스캔 결과가 없습니다. 먼저 [🔍 N존 지금 스캔]을 실행해 주세요.")

        added, skipped_reasons = await self._register_nzone_candidates(targets, max_stocks, today_str)
        if added:
            names = ", ".join(f"{a['name']}({a['code']})" for a in added)
            append_controller_log(
                f"[N존 스캐너] N존 관심종목 추가 완료 ({len(added)}종목): {names} | 확정일 {today_str} (익일 D+1 감시 시작)",
                level="JZONE",
            )
        elif skipped_reasons:
            raise ValueError(skipped_reasons[0])

        return {
            "added_count": len(added),
            "added": added,
            "skipped_reasons": skipped_reasons,
        }

    # ==================== 모의계좌 현황 (15초 캐시) ====================

    async def get_account_summary(self, *, force: bool = False) -> dict[str, Any]:
        now_mono = time.monotonic()
        if (
            not force
            and self._account_cache is not None
            and (now_mono - self._account_cache_mono) < ACCOUNT_CACHE_TTL_SEC
        ):
            return self._account_cache

        try:
            await self.verify_demo_profile()
            holdings_raw = await self._run_kiwoomcli(
                [
                    "domestic",
                    "accounts",
                    "holdings",
                    "--basis",
                    "total",
                    "--exchange",
                    EXCHANGE,
                    "--pages",
                    "0",
                    "--profile",
                    self._active_profile,
                    "--format",
                    "json",
                ],
                expect_json=True,
            )
            cash_raw = await self._run_kiwoomcli(
                [
                    "domestic",
                    "accounts",
                    "cash",
                    "--cash-basis",
                    "estimated",
                    "--profile",
                    self._active_profile,
                    "--format",
                    "json",
                ],
                expect_json=True,
            )

            tot_pur_amt = parse_signed_int(holdings_raw.get("tot_pur_amt"))
            tot_evlt_amt = parse_signed_int(holdings_raw.get("tot_evlt_amt"))
            tot_evlt_pl = parse_signed_int(holdings_raw.get("tot_evlt_pl"))
            tot_prft_rt = parse_float(holdings_raw.get("tot_prft_rt"))
            prsm_aset_amt = parse_signed_int(holdings_raw.get("prsm_dpst_aset_amt"))

            ord_alow_amt = parse_signed_int(cash_raw.get("ord_alow_amt"))
            entr_amt = parse_signed_int(cash_raw.get("entr"))
            d2_entra = parse_signed_int(cash_raw.get("d2_entra"))
            deposit_display = ord_alow_amt if ord_alow_amt > 0 else (d2_entra if d2_entra > 0 else entr_amt)
            total_assets = prsm_aset_amt if prsm_aset_amt > 0 else (deposit_display + tot_evlt_amt)

            holdings_list: list[dict[str, Any]] = []
            raw_items = holdings_raw.get("acnt_evlt_remn_indv_tot") or []
            if isinstance(raw_items, list):
                for row in raw_items:
                    if not isinstance(row, dict):
                        continue
                    qty = parse_signed_int(row.get("rmnd_qty"))
                    if qty <= 0:
                        continue
                    code = normalize_stock_code(row.get("stk_cd"))
                    name = str(row.get("stk_nm") or code).strip()
                    avg_px = parse_float(row.get("pur_pric"))
                    cur_px = parse_abs_int(row.get("cur_prc"))
                    eval_amt = parse_signed_int(row.get("evlt_amt"))
                    eval_pl = parse_signed_int(row.get("evltv_prft"))
                    prft_rt = parse_float(row.get("prft_rt"))
                    holdings_list.append(
                        {
                            "code": code,
                            "name": name,
                            "qty": qty,
                            "avg_price": round(avg_px),
                            "current_price": cur_px,
                            "eval_amount": eval_amt,
                            "eval_pl": eval_pl,
                            "return_rate": round(prft_rt, 2),
                        }
                    )

            payload = {
                "profile": self._active_profile,
                "mode": self._active_mode,
                "total_assets": total_assets,
                "deposit": deposit_display,
                "ord_alow_amt": ord_alow_amt,
                "entr": entr_amt,
                "d2_entra": d2_entra,
                "total_buy_amount": tot_pur_amt,
                "total_eval_amount": tot_evlt_amt,
                "total_eval_pl": tot_evlt_pl,
                "total_return_rate": round(tot_prft_rt, 2),
                "holdings": holdings_list,
                "holdings_count": len(holdings_list),
                "updated_at": now_kst().strftime("%H:%M:%S"),
                "error": None,
                "stale": False,
            }
            self._account_cache = payload
            self._account_cache_mono = time.monotonic()
            # 계좌 현황 갱신 시 오늘 날짜 일별 수익률/손익 자동 누적 기록
            try:
                await self.record_today_daily_pnl(payload)
            except Exception as rec_exc:
                logger.warning("일별 수익률(fzone_daily_pnl.json) 자동 기록 오류: %s", rec_exc)
            return payload
        except Exception as exc:
            logger.warning("실전계좌 현황 조회 오류: %s", exc)
            if self._account_cache is not None:
                fallback = dict(self._account_cache)
                fallback["stale"] = True
                fallback["error"] = str(exc)
                return fallback
            return {
                "profile": self._active_profile,
                "mode": self._active_mode,
                "total_assets": 0,
                "deposit": 0,
                "ord_alow_amt": 0,
                "entr": 0,
                "d2_entra": 0,
                "total_buy_amount": 0,
                "total_eval_amount": 0,
                "total_eval_pl": 0,
                "total_return_rate": 0.0,
                "holdings": [],
                "holdings_count": 0,
                "updated_at": None,
                "error": str(exc),
                "stale": True,
            }

    # ==================== 일별 수익률 기록 (fzone_daily_pnl.json) ====================

    async def backfill_daily_pnl_from_api(self, account_payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """키움 모의계좌 API(ka10074)에서 과거 일별 실현손익을 조회해 fzone_daily_pnl.json 초기 데이터를 구성합니다."""
        async with self._daily_pnl_backfill_lock:
            self._daily_pnl_backfill_attempted = True
            acc = account_payload or self._account_cache
            if not acc or parse_signed_int(acc.get("total_assets")) <= 0:
                acc = await self.get_account_summary(force=False)

            today_dt = now_kst().date()
            today_str = today_dt.strftime("%Y-%m-%d")
            from_ymd = (today_dt - timedelta(days=90)).strftime("%Y%m%d")
            to_ymd = today_dt.strftime("%Y%m%d")

            api_rows: list[dict[str, Any]] = []
            api_ok = False
            try:
                await self.verify_demo_profile()
                daily_raw = await self._run_kiwoomcli(
                    [
                        "domestic",
                        "accounts",
                        "realized-profit-daily",
                        "--from",
                        from_ymd,
                        "--to",
                        to_ymd,
                        "--pages",
                        "0",
                        "--profile",
                        self._active_profile,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                api_ok = True
                for row in (daily_raw.get("dt_rlzt_pl") or []):
                    if not isinstance(row, dict):
                        continue
                    raw_dt = str(row.get("dt") or "").strip()
                    if len(raw_dt) != 8 or not raw_dt.isdigit():
                        continue
                    iso_dt = f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                    buy_amt = parse_signed_int(row.get("buy_amt"))
                    sell_amt = parse_signed_int(row.get("sell_amt"))
                    rlzt_pl = parse_signed_int(row.get("tdy_sel_pl"))
                    cmsn = parse_signed_int(row.get("tdy_trde_cmsn"))
                    tax = parse_signed_int(row.get("tdy_trde_tax"))
                    if buy_amt == 0 and sell_amt == 0 and rlzt_pl == 0:
                        continue
                    # 키움 ka10074의 tdy_sel_pl은 제비용이 이미 반영된 당일 실현손익 기준 (매매 달력과 동일)
                    net_pl = rlzt_pl
                    api_rows.append(
                        {
                            "date": iso_dt,
                            "buy_amt": buy_amt,
                            "sell_amt": sell_amt,
                            "realized_pl": rlzt_pl,
                            "net_pl": net_pl,
                        }
                    )
            except Exception as exc:
                logger.warning("과거 일별 실현손익 초기 백필 조회 실패(오늘부터 기록): %s", exc)

            async with self._file_lock:
                data = load_daily_pnl_file()
                existing_map: dict[str, dict[str, Any]] = {
                    str(r.get("date")): dict(r)
                    for r in (data.get("records") or [])
                    if isinstance(r, dict) and r.get("date")
                }

                total_assets_today = parse_signed_int(acc.get("total_assets")) if isinstance(acc, dict) else 0
                today_unrealized = parse_signed_int(acc.get("total_eval_pl")) if isinstance(acc, dict) else 0

                api_by_date = {r["date"]: r for r in api_rows}
                today_api_net = api_by_date[today_str]["net_pl"] if today_str in api_by_date else 0
                past_api_dates = sorted(d for d in api_by_date.keys() if d < today_str)

                now_ts = now_kst().strftime("%Y-%m-%d %H:%M:%S")

                # 과거 일별 실현손익이 존재하면 현재 평가자산에서 역산해 과거 일별 자산 및 수익률 복원
                if past_api_dates and total_assets_today > 0:
                    running_assets = total_assets_today - today_unrealized - today_api_net
                    reconstructed: list[dict[str, Any]] = []
                    for dt in reversed(past_api_dates):
                        row = api_by_date[dt]
                        net_pl = row["net_pl"]
                        end_assets = running_assets
                        start_assets = running_assets - net_pl
                        day_ret = (
                            round((net_pl / start_assets) * 100.0, 2)
                            if start_assets > 0
                            else (round((net_pl / row["buy_amt"]) * 100.0, 2) if row["buy_amt"] > 0 else 0.0)
                        )
                        reconstructed.append(
                            {
                                "date": dt,
                                "total_assets": end_assets,
                                "daily_pnl": net_pl,
                                "daily_return_pct": day_ret,
                                "cum_return_pct": 0.0,
                                "realized_pnl": row["realized_pl"],
                                "unrealized_pnl": 0,
                                "source": "kiwoom_api",
                                "updated_at": now_ts,
                            }
                        )
                        running_assets = start_assets

                    if running_assets > 0:
                        data["initial_capital"] = running_assets
                    for rec in reconstructed:
                        # 이미 수동/라이브로 기록된 과거 날짜가 없으면 API 백필 데이터 삽입
                        if rec["date"] not in existing_map or existing_map[rec["date"]].get("source") == "kiwoom_api":
                            existing_map[rec["date"]] = rec

                # 오늘 날짜 레코드 반영
                if total_assets_today > 0:
                    prev_dates = sorted(d for d in existing_map.keys() if d < today_str)
                    if prev_dates:
                        prev_assets = parse_signed_int(existing_map[prev_dates[-1]].get("total_assets"))
                    else:
                        prev_assets = parse_signed_int(data.get("initial_capital"))
                        if prev_assets <= 0:
                            base_inferred = total_assets_today - today_unrealized - today_api_net
                            prev_assets = base_inferred if base_inferred > 0 else total_assets_today
                            data["initial_capital"] = prev_assets

                    today_pnl = total_assets_today - prev_assets
                    today_ret = round((today_pnl / prev_assets) * 100.0, 2) if prev_assets > 0 else 0.0
                    existing_map[today_str] = {
                        "date": today_str,
                        "total_assets": total_assets_today,
                        "daily_pnl": today_pnl,
                        "daily_return_pct": today_ret,
                        "cum_return_pct": 0.0,
                        "realized_pnl": api_by_date[today_str]["realized_pl"] if today_str in api_by_date else 0,
                        "unrealized_pnl": today_unrealized,
                        "source": "account_live",
                        "updated_at": now_ts,
                    }

                data["records"] = list(existing_map.values())
                if api_ok:
                    data["backfilled_from_api"] = True
                    data["last_backfilled_at"] = now_ts
                data = recompute_daily_pnl_series(data)
                atomic_write_json(DAILY_PNL_PATH, data)
                return data

    async def record_today_daily_pnl(self, account_payload: dict[str, Any]) -> None:
        """계좌 현황 갱신 시 오늘 날짜(YYYY-MM-DD)의 평가자산·당일 손익·수익률을 fzone_daily_pnl.json에 자동 업데이트합니다."""
        total_assets = parse_signed_int(account_payload.get("total_assets"))
        if total_assets <= 0:
            return
        unrealized_pl = parse_signed_int(account_payload.get("total_eval_pl"))
        today_str = now_kst().date().strftime("%Y-%m-%d")
        now_ts = now_kst().strftime("%Y-%m-%d %H:%M:%S")

        async with self._file_lock:
            data = load_daily_pnl_file()
            records = [r for r in (data.get("records") or []) if isinstance(r, dict) and r.get("date")]
            by_date = {str(r["date"]): dict(r) for r in records}

            prev_dates = sorted(d for d in by_date.keys() if d < today_str)
            initial_capital = parse_signed_int(data.get("initial_capital"))
            if prev_dates:
                prev_assets = parse_signed_int(by_date[prev_dates[-1]].get("total_assets"))
            else:
                if initial_capital <= 0:
                    inferred_base = total_assets - unrealized_pl
                    initial_capital = inferred_base if inferred_base > 0 else total_assets
                    data["initial_capital"] = initial_capital
                prev_assets = initial_capital

            daily_pnl = total_assets - prev_assets if prev_assets > 0 else unrealized_pl
            daily_ret = round((daily_pnl / prev_assets) * 100.0, 2) if prev_assets > 0 else 0.0
            prev_today = by_date.get(today_str)

            # 변경 사항이 전혀 없고 파일이 이미 존재하면 불필요한 디스크 쓰기 생략
            if (
                DAILY_PNL_PATH.exists()
                and prev_today is not None
                and parse_signed_int(prev_today.get("total_assets")) == total_assets
                and parse_signed_int(prev_today.get("daily_pnl")) == daily_pnl
                and parse_signed_int(prev_today.get("unrealized_pnl")) == unrealized_pl
            ):
                return

            by_date[today_str] = {
                "date": today_str,
                "total_assets": total_assets,
                "daily_pnl": daily_pnl,
                "daily_return_pct": daily_ret,
                "cum_return_pct": 0.0,
                "realized_pnl": parse_signed_int(prev_today.get("realized_pnl")) if prev_today else 0,
                "unrealized_pnl": unrealized_pl,
                "source": "account_live",
                "updated_at": now_ts,
            }
            data["records"] = list(by_date.values())
            data = recompute_daily_pnl_series(data)
            atomic_write_json(DAILY_PNL_PATH, data)

    async def get_daily_pnl_chart_data(self, *, range_key: str = "1m", force: bool = False) -> dict[str, Any]:
        """일별 수익률 그래프용 기간 필터링 및 요약 지표를 반환합니다."""
        rk = range_key if range_key in ("1w", "1m", "all") else "1m"
        data = load_daily_pnl_file()

        # 최초 1회 또는 강제 새로고침 시 키움 모의계좌 API 과거 실현손익 백필 시도
        if force or (not data.get("backfilled_from_api") and not self._daily_pnl_backfill_attempted):
            data = await self.backfill_daily_pnl_from_api()
        elif not data.get("records") and self._account_cache and parse_signed_int(self._account_cache.get("total_assets")) > 0:
            await self.record_today_daily_pnl(self._account_cache)
            data = load_daily_pnl_file()

        all_records: list[dict[str, Any]] = list(data.get("records") or [])
        today_dt = now_kst().date()
        today_str = today_dt.strftime("%Y-%m-%d")

        if rk == "1w":
            cutoff = (today_dt - timedelta(days=6)).strftime("%Y-%m-%d")
            filtered = [r for r in all_records if str(r.get("date") or "") >= cutoff]
        elif rk == "1m":
            cutoff = (today_dt - timedelta(days=29)).strftime("%Y-%m-%d")
            filtered = [r for r in all_records if str(r.get("date") or "") >= cutoff]
        else:
            filtered = list(all_records)

        latest = all_records[-1] if all_records else None
        today_rec = next((r for r in reversed(all_records) if r.get("date") == today_str), latest)

        win_days = sum(1 for r in filtered if parse_signed_int(r.get("daily_pnl")) > 0)
        loss_days = sum(1 for r in filtered if parse_signed_int(r.get("daily_pnl")) < 0)
        flat_days = sum(1 for r in filtered if parse_signed_int(r.get("daily_pnl")) == 0)
        decided = win_days + loss_days
        win_rate = round((win_days / decided) * 100.0, 1) if decided > 0 else 0.0

        notice: str | None = None
        if not all_records:
            notice = "실전계좌 현황이 처음 조회되면 오늘 날짜부터 일별 수익률이 자동 누적 기록됩니다."
        elif len(all_records) == 1 and all_records[0].get("date") == today_str:
            notice = "이전 실현손익 이력이 없어 오늘 날짜부터 일별 수익률이 자동 누적 기록되고 있습니다."

        return {
            "range": rk,
            "today": today_str,
            "initial_capital": parse_signed_int(data.get("initial_capital")),
            "records": filtered,
            "total_record_count": len(all_records),
            "backfilled_from_api": bool(data.get("backfilled_from_api", False)),
            "notice": notice,
            "summary": {
                "cum_return_pct": parse_float(latest.get("cum_return_pct")) if latest else 0.0,
                "today_return_pct": parse_float(today_rec.get("daily_return_pct")) if today_rec else 0.0,
                "today_pnl": parse_signed_int(today_rec.get("daily_pnl")) if today_rec else 0,
                "today_assets": parse_signed_int(today_rec.get("total_assets")) if today_rec else 0,
                "win_days": win_days,
                "loss_days": loss_days,
                "flat_days": flat_days,
                "win_rate": win_rate,
            },
            "updated_at": now_kst().strftime("%H:%M:%S"),
        }

    # ==================== 대시보드 통합 현황 (로컬 파일 기반, 3초 폴링 무부하) ====================

    def get_overview(self) -> dict[str, Any]:
        today_date = now_kst().date()
        today_str = today_date.strftime("%Y-%m-%d")
        watchlist = load_watchlist_raw()
        state_raw = load_state_raw()
        alloc_raw = state_raw.get(ALLOCATION_STATE_KEY) if isinstance(state_raw.get(ALLOCATION_STATE_KEY), dict) else None

        is_test_mode_now = read_test_mode_flag()
        today_rpnl_fallback = compute_today_stock_realized_pnl_map(today_str, is_test_mode=is_test_mode_now)

        rows: list[dict[str, Any]] = []
        eligible_active_count = 0
        scheduled_active_count = 0

        for entry in watchlist:
            if not isinstance(entry, dict):
                continue
            code = normalize_stock_code(entry.get("code"))
            if not code:
                continue
            name = str(entry.get("name") or code).strip()
            cdate = str(entry.get("confirmed_date") or "").strip()
            wl_active = bool(entry.get("active", True))
            st = state_raw.get(code) if isinstance(state_raw.get(code), dict) else {}

            try:
                start_dt, last_dt, expire_dt = get_watch_schedule(cdate)
                elapsed_bdays = count_elapsed_business_days(cdate, today_date)
                watch_start_str = format_date_kr(start_dt)
                watch_end_str = format_date_kr(last_dt)
                expire_str = format_date_kr(expire_dt)
            except ValueError:
                elapsed_bdays = 0
                watch_start_str = "-"
                watch_end_str = "-"
                expire_str = "-"

            st_active = bool(st.get("active", wl_active)) if st else wl_active
            effective_active = wl_active and st_active
            holding_qty = parse_signed_int(st.get("holding_qty"))
            avg_price = parse_float(st.get("avg_price"))
            ref_high = parse_signed_int(st.get("ref_high") if st.get("ref_high") else entry.get("ref_high"))
            b1_price = parse_signed_int(st.get("b1_price") if st.get("b1_price") else entry.get("b1_price"))
            b2_price = parse_signed_int(st.get("b2_price") if st.get("b2_price") else entry.get("b2_price"))
            b3_price = parse_signed_int(st.get("b3_price") if st.get("b3_price") else entry.get("b3_price"))
            entry_b3 = parse_signed_int(st.get("entry_b3"))
            last_price = parse_signed_int(st.get("last_price") if st.get("last_price") else entry.get("last_price"))
            b1_done = bool(st.get("b1_done", False))
            b2_done = bool(st.get("b2_done", False))
            tp1_done = bool(st.get("tp1_done", False))
            tp2_done = bool(st.get("tp2_done", False))
            tp3_done = bool(st.get("tp3_done", False))
            inferred_tp_stage = 3 if tp3_done else (2 if tp2_done else (1 if tp1_done else 0))
            tp_stage = max(parse_signed_int(st.get("tp_stage")), inferred_tp_stage)
            in_rebound = bool(st.get("in_rebound", False))
            expired_hold_only = bool(st.get("expired_hold_only", False))
            b1_armed = bool(st.get("b1_armed", False))
            closed_reason = str(st.get("closed_reason") or "").strip()

            effective_sl = (entry_b3 if entry_b3 > 0 else b3_price) if holding_qty > 0 else b3_price
            sl_locked = holding_qty > 0 and entry_b3 > 0

            if not effective_active:
                watch_status = "종료"
                watch_status_type = "closed"
            elif elapsed_bdays <= 0:
                watch_status = "감시 대기"
                watch_status_type = "scheduled"
                scheduled_active_count += 1
            elif elapsed_bdays > MAX_WATCH_BUSINESS_DAYS:
                if holding_qty > 0:
                    watch_status = f"만료·보유유지 ({elapsed_bdays}영업일차)"
                    watch_status_type = "hold_only"
                else:
                    watch_status = "만료 삭제 예정"
                    watch_status_type = "expired"
            else:
                watch_status = f"감시 중 ({elapsed_bdays}/{MAX_WATCH_BUSINESS_DAYS}영업일)"
                watch_status_type = "active"
                eligible_active_count += 1

            # 단계 배지
            if not effective_active:
                stage_badge = "종료"
                stage_type = "muted"
            elif expired_hold_only or (elapsed_bdays > MAX_WATCH_BUSINESS_DAYS and holding_qty > 0):
                stage_badge = "만료·보유청산대기"
                stage_type = "warn"
            elif tp3_done or tp_stage >= 3:
                stage_badge = "TP3완료"
                stage_type = "up"
            elif tp2_done or tp_stage >= 2:
                stage_badge = "TP2완료 · 본절감시" if holding_qty > 0 else "TP2완료"
                stage_type = "up"
            elif tp1_done or tp_stage >= 1:
                stage_badge = "TP1완료 · 본절감시" if holding_qty > 0 else "TP1완료"
                stage_type = "up"
            elif b2_done:
                if str(st.get("b2_type") or "") == "pyramid":
                    stage_badge = "J2불타기 체결"
                    stage_type = "pyramid"
                else:
                    stage_badge = "J2체결"
                    stage_type = "buy"
            elif b1_done:
                stage_badge = "J1체결 · J2대기"
                stage_type = "buy"
            elif elapsed_bdays <= 0:
                stage_badge = "익일시작"
                stage_type = "info"
            elif in_rebound:
                stage_badge = "반등추적"
                stage_type = "warn"
            elif ref_high > 0 and not b1_armed and last_price > 0 and last_price <= b1_price:
                stage_badge = "지각차단"
                stage_type = "warn"
            else:
                stage_badge = "J1대기"
                stage_type = "info"

            live_tick = self._realtime_hub.get_latest(code)
            if live_tick is not None and live_tick.current_price > 0:
                last_price = live_tick.current_price
            live_change_rate = (
                live_tick.change_rate
                if live_tick is not None
                else (parse_float(st.get("last_change_rate")) if st.get("last_change_rate") is not None else None)
            )
            live_exchange = (
                live_tick.exchange
                if (live_tick is not None and live_tick.exchange)
                else str(st.get("last_exchange") or "KRX")
            )
            live_quote_time = live_tick.quote_time if live_tick is not None else str(st.get("last_quote_time") or "")
            eval_pl = (
                int(round((last_price - avg_price) * holding_qty))
                if holding_qty > 0 and avg_price > 0 and last_price > 0
                else None
            )
            eval_return_pct = (
                round(((last_price - avg_price) / avg_price) * 100.0, 2)
                if holding_qty > 0 and avg_price > 0 and last_price > 0
                else None
            )

            # 당일 누적 실현손익(원 / %) 및 종료 사유 산출 (영구 저장값 우선 + 당일 로그 폴백)
            has_st_rpnl = "realized_pnl" in st and st.get("realized_pnl") is not None
            has_wl_rpnl = (not is_test_mode_now) and ("realized_pnl" in entry and entry.get("realized_pnl") is not None)
            if has_st_rpnl:
                realized_pnl = parse_signed_int(st.get("realized_pnl"))
                realized_pnl_pct = round(parse_float(st.get("realized_pnl_pct")), 2)
            elif has_wl_rpnl:
                realized_pnl = parse_signed_int(entry.get("realized_pnl"))
                realized_pnl_pct = round(parse_float(entry.get("realized_pnl_pct")), 2)
            elif (not effective_active) or tp_stage >= 1:
                realized_pnl = today_rpnl_fallback.get(code, 0)
                cost_base = parse_float(st.get("invested_amount"))
                if cost_base <= 0:
                    tb_qty = parse_signed_int(st.get("total_bought_qty"))
                    cost_base = avg_price * tb_qty if (avg_price > 0 and tb_qty > 0) else 0.0
                realized_pnl_pct = round((realized_pnl / cost_base) * 100.0, 2) if cost_base > 0 else 0.0
            else:
                realized_pnl = 0
                realized_pnl_pct = 0.0

            close_reason_short = format_short_close_reason(st, entry if not is_test_mode_now else None) if not effective_active else ""

            rows.append(
                {
                    "code": code,
                    "name": name,
                    "confirmed_date": cdate,
                    "active": effective_active,
                    "is_20_high": bool(entry.get("is_20_high", False)),
                    "watch_start": watch_start_str,
                    "watch_end": watch_end_str,
                    "expire_date": expire_str,
                    "elapsed_bdays": elapsed_bdays,
                    "watch_status": watch_status,
                    "watch_status_type": watch_status_type,
                    "ref_high": ref_high,
                    "b1_price": b1_price,
                    "b2_price": b2_price,
                    "b3_price": b3_price,
                    "entry_b3": entry_b3,
                    "effective_stop_loss": effective_sl,
                    "sl_locked": sl_locked,
                    "last_price": last_price,
                    "change_rate": live_change_rate,
                    "exchange": live_exchange,
                    "quote_time": live_quote_time,
                    "holding_qty": holding_qty,
                    "avg_price": round(avg_price),
                    "eval_pl": eval_pl,
                    "eval_return_pct": eval_return_pct,
                    "realized_pnl": realized_pnl,
                    "realized_pnl_pct": realized_pnl_pct,
                    "close_reason": close_reason_short,
                    "tp_stage": tp_stage,
                    "stage_badge": stage_badge,
                    "stage_type": stage_type,
                    "closed_reason": closed_reason,
                }
            )

        # N존 관심종목 테이블 조립 (고정 기준고점 · N1 -3% / N2 -6% / N3 -9% / N4 -12% 손절)
        nzone_watchlist_raw = load_nzone_watchlist_raw()
        nzone_rows: list[dict[str, Any]] = []
        n_eligible_active = 0
        n_scheduled_active = 0

        for entry in nzone_watchlist_raw:
            if not isinstance(entry, dict):
                continue
            code = normalize_stock_code(entry.get("code"))
            if not code:
                continue
            name = str(entry.get("name") or code).strip()
            cdate = str(entry.get("confirmed_date") or "").strip()
            wl_active = bool(entry.get("active", True))
            skey = make_zone_state_key(code, "N")
            st = state_raw.get(skey) if isinstance(state_raw.get(skey), dict) else {}
            st_active = bool(st.get("active", True)) if st else True
            effective_active = wl_active and st_active

            elapsed_bdays = 0
            watch_start_str = "-"
            watch_end_str = "-"
            expire_str = "-"
            try:
                elapsed_bdays = count_elapsed_business_days(cdate, today_dt)
                start_dt, last_dt, expire_dt = get_watch_schedule(cdate)
                watch_start_str = format_date_kr(start_dt)
                watch_end_str = format_date_kr(last_dt)
                expire_str = format_date_kr(expire_dt)
            except Exception:
                pass

            ref_high = parse_signed_int(st.get("ref_high") or entry.get("ref_high"))
            n1_price = parse_signed_int(st.get("n1_price") or entry.get("n1_price"))
            n2_price = parse_signed_int(st.get("n2_price") or entry.get("n2_price"))
            n3_price = parse_signed_int(st.get("n3_price") or entry.get("n3_price"))
            n4_price = parse_signed_int(st.get("n4_price") or entry.get("n4_price"))
            if ref_high > 0 and (n1_price <= 0 or n4_price <= 0):
                n1_price, n2_price, n3_price, n4_price = calculate_nzone_levels(ref_high)
            ref_high_locked = bool(st.get("ref_high_locked", entry.get("ref_high_locked", elapsed_bdays >= 1)))

            holding_qty = parse_signed_int(st.get("holding_qty"))
            avg_price = parse_float(st.get("avg_price"))
            last_price = parse_signed_int(st.get("last_price") or entry.get("last_price"))
            b1_done = bool(st.get("b1_done", False))
            b2_done = bool(st.get("b2_done", False))
            b3_done = bool(st.get("b3_done", False))
            tp1_done = bool(st.get("tp1_done", False))
            tp2_done = bool(st.get("tp2_done", False))
            tp3_done = bool(st.get("tp3_done", False))
            tp_stage = max(
                parse_signed_int(st.get("tp_stage")),
                3 if tp3_done else (2 if tp2_done else (1 if tp1_done else 0)),
            )
            expired_hold_only = bool(st.get("expired_hold_only", False))
            closed_reason = str(st.get("closed_reason") or "").strip()

            if not effective_active:
                watch_status = "종료"
                watch_status_type = "closed"
            elif elapsed_bdays <= 0:
                watch_status = "감시대기 (D+1 시작)"
                watch_status_type = "scheduled"
                n_scheduled_active += 1
            elif elapsed_bdays > MAX_WATCH_BUSINESS_DAYS:
                if holding_qty > 0:
                    watch_status = f"만료·보유유지 ({elapsed_bdays}영업일차)"
                    watch_status_type = "hold_only"
                else:
                    watch_status = "만료 삭제 예정"
                    watch_status_type = "expired"
            else:
                watch_status = f"감시 중 ({elapsed_bdays}/{MAX_WATCH_BUSINESS_DAYS}영업일)"
                watch_status_type = "active"
                n_eligible_active += 1

            if not effective_active:
                stage_badge = "종료"
                stage_type = "muted"
            elif expired_hold_only or (elapsed_bdays > MAX_WATCH_BUSINESS_DAYS and holding_qty > 0):
                stage_badge = "만료·보유청산대기"
                stage_type = "warn"
            elif tp3_done or tp_stage >= 3:
                stage_badge = "TP3완료"
                stage_type = "up"
            elif tp2_done or tp_stage >= 2:
                stage_badge = "TP2완료 · 본절감시" if holding_qty > 0 else "TP2완료"
                stage_type = "up"
            elif tp1_done or tp_stage >= 1:
                stage_badge = "TP1완료 · 본절감시" if holding_qty > 0 else "TP1완료"
                stage_type = "up"
            elif b3_done:
                stage_badge = "N3체결"
                stage_type = "buy"
            elif b2_done:
                stage_badge = "N2체결 · N3대기"
                stage_type = "buy"
            elif b1_done:
                stage_badge = "N1체결 · N2대기"
                stage_type = "buy"
            elif elapsed_bdays <= 0:
                stage_badge = "익일시작"
                stage_type = "info"
            else:
                stage_badge = "N1대기"
                stage_type = "info"

            live_tick = self._realtime_hub.get_latest(code)
            if live_tick is not None and live_tick.current_price > 0:
                last_price = live_tick.current_price
            live_change_rate = (
                live_tick.change_rate
                if live_tick is not None
                else (parse_float(st.get("last_change_rate")) if st.get("last_change_rate") is not None else None)
            )
            live_exchange = (
                live_tick.exchange
                if (live_tick is not None and live_tick.exchange)
                else str(st.get("last_exchange") or "KRX")
            )
            eval_pl = (
                int(round((last_price - avg_price) * holding_qty))
                if holding_qty > 0 and avg_price > 0 and last_price > 0
                else None
            )
            eval_return_pct = (
                round(((last_price - avg_price) / avg_price) * 100.0, 2)
                if holding_qty > 0 and avg_price > 0 and last_price > 0
                else None
            )
            realized_pnl = parse_signed_int(st.get("realized_pnl") if st.get("realized_pnl") is not None else entry.get("realized_pnl"))
            realized_pnl_pct = round(parse_float(st.get("realized_pnl_pct") if st.get("realized_pnl_pct") is not None else entry.get("realized_pnl_pct")), 2)
            close_reason_short = format_short_close_reason(st, entry if not is_test_mode_now else None) if not effective_active else ""

            nzone_rows.append(
                {
                    "zone": "N",
                    "code": code,
                    "name": name,
                    "confirmed_date": cdate,
                    "active": effective_active,
                    "watch_start": watch_start_str,
                    "watch_end": watch_end_str,
                    "expire_date": expire_str,
                    "elapsed_bdays": elapsed_bdays,
                    "watch_status": watch_status,
                    "watch_status_type": watch_status_type,
                    "ref_high": ref_high,
                    "ref_high_locked": ref_high_locked,
                    "n1_price": n1_price,
                    "n2_price": n2_price,
                    "n3_price": n3_price,
                    "n4_price": n4_price,
                    "last_price": last_price,
                    "change_rate": live_change_rate,
                    "exchange": live_exchange,
                    "holding_qty": holding_qty,
                    "avg_price": round(avg_price),
                    "eval_pl": eval_pl,
                    "eval_return_pct": eval_return_pct,
                    "realized_pnl": realized_pnl,
                    "realized_pnl_pct": realized_pnl_pct,
                    "close_reason": close_reason_short,
                    "tp_stage": tp_stage,
                    "stage_badge": stage_badge,
                    "stage_type": stage_type,
                    "closed_reason": closed_reason,
                }
            )

        # 예산 배분 요약 계산: 예비비 5% 제외 + 95% ÷ 사용자 설정 max_slots(1~10, 기본 4) 선착순 통합 슬롯 (J존 + N존 공유)
        cur_max_slots = normalize_max_slots(self._max_slots, DEFAULT_MAX_BUY_SLOTS)
        is_test_mode = read_test_mode_flag()
        live_deposit = int(self._account_cache.get("deposit") or 0) if self._account_cache else 0
        bot_held_slots: set[str] = set()
        bot_held_buy_amount = 0
        for st_key, st_val in state_raw.items():
            if str(st_key).startswith("_") or not isinstance(st_val, dict):
                continue
            h_qty = parse_signed_int(st_val.get("holding_qty"))
            if h_qty > 0:
                bot_held_slots.add(str(st_key).upper())
                avg_p = parse_float(st_val.get("avg_price"))
                inv_a = parse_float(st_val.get("invested_amount"))
                if avg_p > 0:
                    bot_held_buy_amount += int(round(avg_p * h_qty))
                elif inv_a > 0:
                    bot_held_buy_amount += int(round(inv_a))

        used_slots = len(bot_held_slots)
        slots_full = used_slots >= cur_max_slots
        total_eligible_active = eligible_active_count + n_eligible_active
        total_scheduled_active = scheduled_active_count + n_scheduled_active
        target_n = total_eligible_active if total_eligible_active > 0 else total_scheduled_active

        if is_test_mode:
            base_capital = TEST_VIRTUAL_CAPITAL_KRW
            orderable_display = max(0, TEST_VIRTUAL_CAPITAL_KRW - bot_held_buy_amount)
            usable_total = int(Decimal(base_capital) * Decimal(str(USABLE_CASH_RATIO)))
            reserve_cash_amount = max(0, base_capital - usable_total)
            raw_slot_budget = int(Decimal(usable_total) // Decimal(cur_max_slots))
            stock_budget = raw_slot_budget
            real_cap_applied = False
            budget_locked = bool(
                isinstance(alloc_raw, dict)
                and alloc_raw.get("date") == today_str
                and int(alloc_raw.get("max_slots") or 0) == cur_max_slots
            )
        else:
            alloc_matches_policy = (
                isinstance(alloc_raw, dict)
                and alloc_raw.get("date") == today_str
                and str(alloc_raw.get("profile") or "") == self._active_profile
                and int(alloc_raw.get("max_slots") or 0) == cur_max_slots
                and abs(float(alloc_raw.get("usable_cash_ratio") or 0.0) - USABLE_CASH_RATIO) < 0.001
                and parse_signed_int(alloc_raw.get("total_deposit")) > 0
            )

            if alloc_matches_policy:
                base_capital = parse_signed_int(alloc_raw.get("total_deposit"))
                usable_total = int(Decimal(base_capital) * Decimal(str(USABLE_CASH_RATIO)))
                reserve_cash_amount = max(0, base_capital - usable_total)
                raw_slot_budget = int(Decimal(usable_total) // Decimal(cur_max_slots))
                budget_locked = True
            else:
                fallback_dep = (
                    parse_signed_int(alloc_raw.get("total_deposit"))
                    if isinstance(alloc_raw, dict) and alloc_raw.get("date") == today_str
                    else 0
                )
                base_capital = (live_deposit + bot_held_buy_amount) if (live_deposit > 0 or bot_held_buy_amount > 0) else fallback_dep
                usable_total = int(Decimal(base_capital) * Decimal(str(USABLE_CASH_RATIO))) if base_capital > 0 else 0
                reserve_cash_amount = max(0, base_capital - usable_total)
                raw_slot_budget = int(Decimal(usable_total) // Decimal(cur_max_slots)) if usable_total > 0 else 0
                budget_locked = False

            orderable_display = live_deposit
            stock_budget = raw_slot_budget
            real_cap_applied = False
            if self._active_mode == "real" and self._real_max_per_stock_krw > 0 and stock_budget > self._real_max_per_stock_krw:
                stock_budget = self._real_max_per_stock_krw
                real_cap_applied = True

        b1_budget = int(Decimal(stock_budget) * Decimal(str(BUY_WEIGHT_B1)))
        b2_budget = int(Decimal(stock_budget) * Decimal(str(BUY_WEIGHT_B2)))
        n1_budget = int(Decimal(stock_budget) * Decimal("0.33"))
        n2_budget = int(Decimal(stock_budget) * Decimal("0.33"))
        n3_budget = int(Decimal(stock_budget) * Decimal("0.34"))
        reserve_budget = max(0, stock_budget - b1_budget - b2_budget)
        slot_pct = round((USABLE_CASH_RATIO * 100.0) / cur_max_slots, 2)

        refreshed_at = self._last_watchlist_refresh_at
        active_st_path = get_active_state_path(is_test_mode)
        if active_st_path.exists():
            try:
                state_ts = datetime.fromtimestamp(active_st_path.stat().st_mtime, tz=KST).strftime("%H:%M:%S")
                if not refreshed_at or state_ts > refreshed_at:
                    refreshed_at = state_ts
            except OSError:
                pass

        # 연습 모드(TEST_MODE ON) 가상 보유 현황 및 합계 요약 계산 (J존 + N존 통합)
        virtual_portfolio: dict[str, Any] | None = None
        if is_test_mode:
            v_holdings: list[dict[str, Any]] = []
            v_total_buy = 0
            v_total_eval = 0
            v_total_pl = 0
            for zone_tag, src_rows in (("J", rows), ("N", nzone_rows)):
                for r in src_rows:
                    hq = int(r.get("holding_qty") or 0)
                    if hq <= 0:
                        continue
                    ap = int(r.get("avg_price") or 0)
                    cp = int(r.get("last_price") or ap)
                    buy_amt = ap * hq
                    eval_amt = cp * hq
                    epl = eval_amt - buy_amt if ap > 0 and cp > 0 else 0
                    ret_rt = round((epl / buy_amt) * 100.0, 2) if buy_amt > 0 else 0.0
                    v_total_buy += buy_amt
                    v_total_eval += eval_amt
                    v_total_pl += epl
                    v_holdings.append(
                        {
                            "zone": zone_tag,
                            "code": r["code"],
                            "name": r["name"],
                            "qty": hq,
                            "avg_price": ap,
                            "current_price": cp,
                            "buy_amount": buy_amt,
                            "eval_amount": eval_amt,
                            "eval_pl": epl,
                            "return_rate": ret_rt,
                            "stage_badge": f"[{zone_tag}존] {r['stage_badge']}",
                            "stage_type": r["stage_type"],
                        }
                    )
            today_realized_pnl, today_sell_count = compute_today_virtual_realized_pnl(today_str)
            v_total_ret = round((v_total_pl / v_total_buy) * 100.0, 2) if v_total_buy > 0 else 0.0
            v_cash = max(0, TEST_VIRTUAL_CAPITAL_KRW + today_realized_pnl - v_total_buy)
            virtual_portfolio = {
                "virtual_capital_krw": TEST_VIRTUAL_CAPITAL_KRW,
                "virtual_cash": v_cash,
                "total_assets": v_cash + v_total_eval,
                "total_buy_amount": v_total_buy,
                "total_eval_amount": v_total_eval,
                "total_eval_pl": v_total_pl,
                "total_return_rate": v_total_ret,
                "today_realized_pnl": today_realized_pnl,
                "today_sell_count": today_sell_count,
                "holdings": v_holdings,
                "holdings_count": len(v_holdings),
                "updated_at": now_kst().strftime("%H:%M:%S"),
            }

        return {
            "bot": self.get_bot_status(),
            "trading": {
                "profile": self._active_profile,
                "mode": self._active_mode,
                "real_max_per_stock_krw": self._real_max_per_stock_krw,
                "max_slots": cur_max_slots,
                "nxt_enabled": self._nxt_enabled,
                "nxt_premarket_ref_high_enabled": self._nxt_premarket_ref_high_enabled,
                "pyramid_mode_enabled": self._pyramid_mode_enabled,
                "jzone_enabled": self._jzone_enabled,
                "nzone_enabled": self._nzone_enabled,
            },
            "realtime": self._realtime_hub.get_status(),
            "today": today_str,
            "server_time": now_kst().strftime("%H:%M:%S"),
            "virtual_portfolio": virtual_portfolio,
            "budget": {
                "virtual_mode": is_test_mode,
                "virtual_capital_krw": TEST_VIRTUAL_CAPITAL_KRW if is_test_mode else 0,
                "total_deposit": orderable_display if orderable_display > 0 else base_capital,
                "orderable_deposit": orderable_display,
                "held_buy_amount": bot_held_buy_amount,
                "base_capital": base_capital,
                "reserve_cash_amount": reserve_cash_amount,
                "reserve_ratio_pct": int(round(RESERVE_CASH_RATIO * 100)),
                "usable_total": usable_total,
                "usable_ratio_pct": int(round(USABLE_CASH_RATIO * 100)),
                "max_slots": cur_max_slots,
                "slot_pct": slot_pct,
                "used_slots": used_slots,
                "slots_full": slots_full,
                "active_count": target_n,
                "jzone_count": len(rows),
                "nzone_count": len(nzone_rows),
                "eligible_today_count": total_eligible_active,
                "scheduled_next_count": total_scheduled_active,
                "raw_slot_budget": raw_slot_budget,
                "stock_budget": stock_budget,
                "b1_budget": b1_budget,
                "b2_budget": b2_budget,
                "n1_budget": n1_budget,
                "n2_budget": n2_budget,
                "n3_budget": n3_budget,
                "reserve_budget": reserve_budget,
                "locked_today": budget_locked,
                "real_cap_applied": real_cap_applied,
                "real_max_per_stock_krw": self._real_max_per_stock_krw,
            },
            "watchlist": rows,
            "nzone_watchlist": nzone_rows,
            "watchlist_refreshing": self._watchlist_refreshing,
            "watchlist_refreshed_at": refreshed_at,
            "rules": {
                "b1_pct": -9,
                "b2_pct": -11,
                "b3_pct": -13,
                "b1_weight": 45,
                "b2_weight": 45,
                "reserve_weight": 10,
                "tp_steps": (
                    "+3.5%(50%) / +4.5%(25%) / +5.5%(전량)"
                    if self._pyramid_mode_enabled
                    else "+4%(50%) / +5%(25%) / +6%(전량)"
                ),
                "watch_days": MAX_WATCH_BUSINESS_DAYS,
                "cycle": "종목별 1.2초 / 전체 4~5초",
            },
        }

    # ==================== 로그 뷰어 ====================

    def read_recent_logs(self, lines_count: int = 100) -> dict[str, Any]:
        limit = max(10, min(lines_count, 500))
        if not LOG_PATH.exists():
            return {"lines": [], "total_lines": 0, "updated_at": now_kst().strftime("%H:%M:%S")}
        try:
            all_lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = all_lines[-limit:]
            return {
                "lines": tail,
                "total_lines": len(all_lines),
                "updated_at": now_kst().strftime("%H:%M:%S"),
            }
        except OSError as exc:
            return {"lines": [f"로그 읽기 오류: {exc}"], "total_lines": 0, "updated_at": None}

    async def clear_logs(self) -> dict[str, Any]:
        # 로그를 비우기 전에 과거 매매 내역을 fzone_history.json에 먼저 백업 동기화
        sync_history_from_log()
        async with self._file_lock:
            LOG_PATH.write_text("", encoding="utf-8")
        append_controller_log("실행 로그가 초기화되었습니다. (매매 이력은 fzone_history.json에 보존됨)")
        return {"cleared": True}

    # ==================== 매매 달력 (키움 실현손익 API + fzone_history.json 병합) ====================

    async def get_monthly_calendar(
        self,
        year: int,
        month: int,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        if not (2020 <= year <= 2035 and 1 <= month <= 12):
            raise ValueError("유효한 연도/월을 입력해 주세요.")

        month_key = f"{year:04d}-{month:02d}"
        now_mono = time.monotonic()
        if not force and month_key in self._calendar_cache:
            cached_mono, cached_payload = self._calendar_cache[month_key]
            if (now_mono - cached_mono) < CALENDAR_CACHE_TTL_SEC:
                return cached_payload

        # 1) 로컬 봇 체결 로그 -> fzone_history.json 동기화
        history = sync_history_from_log()
        history_records: list[dict[str, Any]] = [
            r for r in (history.get("records") or [])
            if isinstance(r, dict) and str(r.get("date") or "").startswith(month_key)
        ]

        last_day = calendar.monthrange(year, month)[1]
        start_dt = date(year, month, 1)
        end_dt = date(year, month, last_day)
        today_dt = now_kst().date()

        api_daily_map: dict[str, dict[str, Any]] = {}
        api_stock_map: dict[str, list[dict[str, Any]]] = {}
        api_error: str | None = None
        data_source = "kiwoom_api"

        # 미래 월이 아닌 경우에만 키움 API 조회
        if start_dt <= today_dt:
            query_to = min(end_dt, today_dt)
            from_ymd = start_dt.strftime("%Y%m%d")
            to_ymd = query_to.strftime("%Y%m%d")
            try:
                await self.verify_demo_profile()
                daily_raw = await self._run_kiwoomcli(
                    [
                        "domestic",
                        "accounts",
                        "realized-profit-daily",
                        "--from",
                        from_ymd,
                        "--to",
                        to_ymd,
                        "--pages",
                        "0",
                        "--profile",
                        self._active_profile,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                stock_raw = await self._run_kiwoomcli(
                    [
                        "domestic",
                        "accounts",
                        "realized-profit-period-stock",
                        "--from",
                        from_ymd,
                        "--to",
                        to_ymd,
                        "--pages",
                        "0",
                        "--profile",
                        self._active_profile,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )

                for row in (daily_raw.get("dt_rlzt_pl") or []):
                    if not isinstance(row, dict):
                        continue
                    raw_dt = str(row.get("dt") or "").strip()
                    if len(raw_dt) == 8 and raw_dt.isdigit():
                        iso_dt = f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                        buy_amt = parse_signed_int(row.get("buy_amt"))
                        sell_amt = parse_signed_int(row.get("sell_amt"))
                        rlzt_pl = parse_signed_int(row.get("tdy_sel_pl"))
                        cmsn = parse_signed_int(row.get("tdy_trde_cmsn"))
                        tax = parse_signed_int(row.get("tdy_trde_tax"))
                        if buy_amt == 0 and sell_amt == 0 and rlzt_pl == 0:
                            continue
                        ret_rt = round((rlzt_pl / buy_amt) * 100, 2) if buy_amt > 0 else 0.0
                        api_daily_map[iso_dt] = {
                            "date": iso_dt,
                            "buy_amt": buy_amt,
                            "sell_amt": sell_amt,
                            "realized_pl": rlzt_pl,
                            "commission": cmsn,
                            "tax": tax,
                            "return_rate": ret_rt,
                        }

                # 종목별 실현손익(ka10073)은 부분체결을 날짜+종목 단위로 깔끔하게 합산
                grouped_stocks: dict[tuple[str, str], dict[str, Any]] = {}
                for row in (stock_raw.get("dt_stk_rlzt_pl") or []):
                    if not isinstance(row, dict):
                        continue
                    raw_dt = str(row.get("dt") or "").strip()
                    if len(raw_dt) != 8 or not raw_dt.isdigit():
                        continue
                    iso_dt = f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                    code = normalize_stock_code(row.get("stk_cd"))
                    name = str(row.get("stk_nm") or code).strip()
                    qty = parse_signed_int(row.get("cntr_qty"))
                    buy_uv = parse_float(row.get("buy_uv"))
                    sell_px = parse_float(row.get("cntr_pric"))
                    pl = parse_float(row.get("tdy_sel_pl"))
                    cmsn = parse_signed_int(row.get("tdy_trde_cmsn"))
                    tax = parse_signed_int(row.get("tdy_trde_tax"))
                    if qty <= 0:
                        continue

                    gkey = (iso_dt, code)
                    if gkey not in grouped_stocks:
                        grouped_stocks[gkey] = {
                            "date": iso_dt,
                            "code": code,
                            "name": name,
                            "side": "realized",
                            "label": "실현손익(매도청산)",
                            "qty": 0,
                            "buy_cost_sum": 0.0,
                            "sell_amt_sum": 0.0,
                            "realized_pl_sum": 0.0,
                            "commission": 0,
                            "tax": 0,
                            "fill_count": 0,
                            "source": "kiwoom_api",
                        }
                    agg = grouped_stocks[gkey]
                    agg["qty"] += qty
                    agg["buy_cost_sum"] += buy_uv * qty
                    agg["sell_amt_sum"] += sell_px * qty
                    agg["realized_pl_sum"] += pl
                    agg["commission"] += cmsn
                    agg["tax"] += tax
                    agg["fill_count"] += 1

                for (iso_dt, _code), agg in grouped_stocks.items():
                    qty = agg["qty"]
                    avg_buy = round(agg["buy_cost_sum"] / qty) if qty > 0 else 0
                    avg_sell = round(agg["sell_amt_sum"] / qty) if qty > 0 else 0
                    pl_int = int(round(agg["realized_pl_sum"]))
                    ret_rt = round((agg["realized_pl_sum"] / agg["buy_cost_sum"]) * 100, 2) if agg["buy_cost_sum"] > 0 else 0.0
                    api_stock_map.setdefault(iso_dt, []).append(
                        {
                            "date": iso_dt,
                            "code": agg["code"],
                            "name": agg["name"],
                            "side": "realized",
                            "label": f"실현손익 ({agg['fill_count']}건 체결)" if agg["fill_count"] > 1 else "실현손익(매도청산)",
                            "qty": qty,
                            "avg_price": avg_buy,
                            "exec_price": avg_sell,
                            "realized_pl": pl_int,
                            "return_rate": ret_rt,
                            "commission": agg["commission"],
                            "tax": agg["tax"],
                            "source": "kiwoom_api",
                        }
                    )
            except Exception as exc:
                api_error = str(exc)
                data_source = "history_fallback"
                logger.warning("키움 실현손익 조회 실패(fzone_history.json 대체): %s", exc)
        else:
            data_source = "future_month"

        # 2) 로컬 fzone_history.json 기록을 날짜별로 묶기
        history_by_date: dict[str, list[dict[str, Any]]] = {}
        for rec in history_records:
            history_by_date.setdefault(str(rec["date"]), []).append(rec)

        # 3) 날짜별 병합 (API 우선 + 누락 날짜는 fzone_history.json 보완 + 상세 체결 로그 첨부)
        days_map: dict[str, dict[str, Any]] = {}
        all_dates = sorted(set(api_daily_map.keys()) | set(api_stock_map.keys()) | set(history_by_date.keys()))

        month_realized_pl = 0
        month_buy_amt = 0
        month_sell_amt = 0
        month_commission_tax = 0
        win_days = 0
        loss_days = 0
        even_days = 0
        total_trades = 0
        daily_return_rates: list[float] = []

        for iso_dt in all_dates:
            api_day = api_daily_map.get(iso_dt)
            api_stocks = api_stock_map.get(iso_dt, [])
            bot_logs = history_by_date.get(iso_dt, [])

            if api_day is not None:
                day_pl = api_day["realized_pl"]
                day_buy = api_day["buy_amt"]
                day_sell = api_day["sell_amt"]
                day_fee = api_day["commission"] + api_day["tax"]
                day_ret = api_day["return_rate"]
                trade_count = len(api_stocks) if api_stocks else max(1, len(bot_logs))
                day_source = "kiwoom_api"
            else:
                sell_logs = [r for r in bot_logs if r.get("side") == "sell"]
                day_pl = sum(parse_signed_int(r.get("realized_pl")) for r in sell_logs)
                day_buy = sum(parse_signed_int(r.get("avg_price")) * parse_signed_int(r.get("qty")) for r in sell_logs)
                day_sell = sum(parse_signed_int(r.get("exec_price")) * parse_signed_int(r.get("qty")) for r in sell_logs)
                day_fee = 0
                day_ret = round((day_pl / day_buy) * 100, 2) if day_buy > 0 else 0.0
                trade_count = len(bot_logs)
                day_source = "bot_history"

            # 매매가 있었던 날 집계
            has_realized = (api_day is not None and (day_sell > 0 or day_pl != 0)) or any(
                r.get("side") == "sell" for r in bot_logs
            )
            if has_realized:
                month_realized_pl += day_pl
                month_buy_amt += day_buy
                month_sell_amt += day_sell
                month_commission_tax += day_fee
                daily_return_rates.append(day_ret)
                if day_pl > 0:
                    win_days += 1
                elif day_pl < 0:
                    loss_days += 1
                else:
                    even_days += 1

            total_trades += trade_count

            days_map[iso_dt] = {
                "date": iso_dt,
                "realized_pl": day_pl,
                "return_rate": day_ret,
                "buy_amt": day_buy,
                "sell_amt": day_sell,
                "commission_tax": day_fee,
                "trade_count": trade_count,
                "has_realized": has_realized,
                "source": day_source,
                "realized_stocks": api_stocks,
                "bot_executions": bot_logs,
            }

        traded_days_total = win_days + loss_days
        win_rate = round((win_days / traded_days_total) * 100, 1) if traded_days_total > 0 else 0.0
        cum_return_rate = round((month_realized_pl / month_buy_amt) * 100, 2) if month_buy_amt > 0 else 0.0
        avg_daily_return_rate = (
            round(sum(daily_return_rates) / len(daily_return_rates), 2) if daily_return_rates else 0.0
        )

        payload = {
            "year": year,
            "month": month,
            "month_key": month_key,
            "today": today_dt.strftime("%Y-%m-%d"),
            "data_source": data_source,
            "api_error": api_error,
            "summary": {
                "realized_pl": month_realized_pl,
                "cum_return_rate": cum_return_rate,
                "avg_daily_return_rate": avg_daily_return_rate,
                "buy_amt": month_buy_amt,
                "sell_amt": month_sell_amt,
                "commission_tax": month_commission_tax,
                "win_days": win_days,
                "loss_days": loss_days,
                "even_days": even_days,
                "win_rate": win_rate,
                "total_trades": total_trades,
            },
            "days": days_map,
            "updated_at": now_kst().strftime("%H:%M:%S"),
        }
        self._calendar_cache[month_key] = (time.monotonic(), payload)
        return payload


controller = ControllerService()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    controller.startup()
    controller.start_background_sync()
    try:
        yield
    finally:
        await controller.shutdown()


app = FastAPI(
    title="🐵 잔나비",
    description="잔나비 · 실전계좌 현황 · 매매 달력 · 잔나비마켓",
    lifespan=lifespan,
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/overview")
async def get_overview_endpoint() -> JSONResponse:
    return JSONResponse(content=controller.get_overview())


@app.post("/api/bot/start")
async def start_bot_endpoint() -> JSONResponse:
    try:
        result = await controller.start_bot()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.post("/api/bot/stop")
async def stop_bot_endpoint() -> JSONResponse:
    result = await controller.stop_bot()
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.put("/api/bot/test-mode")
async def set_test_mode_endpoint(body: ToggleTestModeRequest) -> JSONResponse:
    try:
        result = await controller.set_test_mode(body.test_mode)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.post("/api/watchlist")
async def add_watchlist_endpoint(body: AddWatchlistRequest) -> JSONResponse:
    try:
        result = await controller.add_watchlist_stock(body.query, body.confirmed_date, zone=body.zone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.post("/api/watchlist/refresh")
async def refresh_watchlist_endpoint(auto: bool = Query(default=False)) -> JSONResponse:
    try:
        result = await controller.refresh_watchlist_prices(auto=auto)
    except RuntimeError as exc:
        msg = str(exc)
        status_code = 409 if "이미 관심 종목 가격을 새로고침 중" in msg else 502
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.delete("/api/watchlist/{stock_code}")
async def remove_watchlist_endpoint(
    stock_code: str,
    zone: str = Query(default="J"),
) -> JSONResponse:
    try:
        result = await controller.remove_watchlist_stock(stock_code, zone=zone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


@app.get("/api/account")
async def get_account_endpoint(force: bool = Query(default=False)) -> JSONResponse:
    data = await controller.get_account_summary(force=force)
    return JSONResponse(content=data)


@app.get("/api/daily-pnl")
async def get_daily_pnl_endpoint(
    range: str = Query(default="1m"),
    force: bool = Query(default=False),
) -> JSONResponse:
    data = await controller.get_daily_pnl_chart_data(range_key=range, force=force)
    return JSONResponse(content=data)


@app.get("/api/scanner/config")
async def get_scanner_config_endpoint() -> JSONResponse:
    return JSONResponse(content=controller.get_scanner_state())


@app.put("/api/scanner/config")
async def update_scanner_config_endpoint(body: ScannerConfigRequest) -> JSONResponse:
    try:
        state = await controller.update_scanner_config(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"scanner": state})


@app.post("/api/scanner/scan")
async def run_scanner_endpoint(body: ScannerScanRequest | None = None) -> JSONResponse:
    req = body or ScannerScanRequest(auto_add=False)
    try:
        result = await controller.run_fzone_plus_scan(auto_add=req.auto_add, trigger="manual")
    except RuntimeError as exc:
        msg = str(exc)
        status_code = 409 if "이미 F존+ 종목 스캔" in msg else 502
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(
        content={
            "result": result,
            "scanner": controller.get_scanner_state(),
            "overview": controller.get_overview(),
        }
    )


@app.post("/api/scanner/add")
async def add_scanned_stocks_endpoint(body: ScannerAddRequest) -> JSONResponse:
    try:
        result = await controller.add_scanned_stocks(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(
        content={
            "result": result,
            "scanner": controller.get_scanner_state(),
            "overview": controller.get_overview(),
        }
    )


@app.get("/api/nzone/scanner/config")
async def get_nzone_scanner_config_endpoint() -> JSONResponse:
    return JSONResponse(content=controller.get_nzone_scanner_state())


@app.put("/api/nzone/scanner/config")
async def update_nzone_scanner_config_endpoint(body: NzoneScannerConfigRequest) -> JSONResponse:
    try:
        state = await controller.update_nzone_scanner_config(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"scanner": state})


@app.post("/api/nzone/scanner/scan")
async def run_nzone_scanner_endpoint(body: ScannerScanRequest | None = None) -> JSONResponse:
    req = body or ScannerScanRequest(auto_add=False)
    try:
        result = await controller.run_nzone_scan(auto_add=req.auto_add, trigger="manual")
    except RuntimeError as exc:
        msg = str(exc)
        status_code = 409 if "이미" in msg else 502
        raise HTTPException(status_code=status_code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(
        content={
            "result": result,
            "scanner": controller.get_nzone_scanner_state(),
            "overview": controller.get_overview(),
        }
    )


@app.post("/api/nzone/scanner/add")
async def add_nzone_scanned_stocks_endpoint(body: ScannerAddRequest) -> JSONResponse:
    try:
        result = await controller.add_nzone_scanned_stocks(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(
        content={
            "result": result,
            "scanner": controller.get_nzone_scanner_state(),
            "overview": controller.get_overview(),
        }
    )


@app.get("/api/logs")
async def get_logs_endpoint(lines: int = Query(default=100, ge=10, le=500)) -> JSONResponse:
    return JSONResponse(content=controller.read_recent_logs(lines_count=lines))


@app.delete("/api/logs")
async def clear_logs_endpoint() -> JSONResponse:
    result = await controller.clear_logs()
    return JSONResponse(content={"result": result, "logs": controller.read_recent_logs(100)})


@app.get("/api/calendar")
async def get_calendar_endpoint(
    year: int = Query(default=0),
    month: int = Query(default=0),
    force: bool = Query(default=False),
) -> JSONResponse:
    today = now_kst().date()
    y = year if year > 0 else today.year
    m = month if month > 0 else today.month
    try:
        data = await controller.get_monthly_calendar(y, m, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=data)


@app.get("/api/trading-config")
async def get_trading_config_endpoint() -> JSONResponse:
    return JSONResponse(content=controller.get_trading_config())


@app.put("/api/trading-config")
async def update_trading_config_endpoint(body: TradingConfigRequest) -> JSONResponse:
    try:
        cfg = await controller.update_trading_config(body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"trading": cfg, "overview": controller.get_overview()})


@app.post("/api/realtime/subscribe")
async def realtime_subscribe_endpoint(body: RealtimeSubscribeRequest) -> JSONResponse:
    """추후 트레이딩 대시보드 합병 시 normal 우선순위 종목을 공유 실시간 엔진에 동적 등록하는 API."""
    prio = "high" if body.priority == "high" else "normal"
    codes = controller._realtime_hub.subscribe(body.codes, priority=prio)
    return JSONResponse(
        content={
            "subscribed": codes,
            "realtime": controller._realtime_hub.get_status(),
        }
    )


@app.get("/api/stream")
async def sse_stream_endpoint() -> StreamingResponse:
    """실시간 시세(0B) 및 연결 상태를 브라우저로 즉각 푸시하는 SSE(Server-Sent Events) 스트림."""
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
    controller._sse_clients.add(queue)

    async def event_generator():
        try:
            init_payload = {
                "realtime": controller._realtime_hub.get_status(),
                "ticks": {
                    code: t.to_dict() for code, t in controller._realtime_hub.get_all_latest().items()
                },
            }
            yield f"event: status\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=10.0)
                    yield msg
                except asyncio.TimeoutError:
                    hb = {"realtime": controller._realtime_hub.get_status()}
                    yield f"event: status\ndata: {json.dumps(hb, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            return
        finally:
            controller._sse_clients.discard(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/telegram/config")
async def get_telegram_config_endpoint() -> JSONResponse:
    return JSONResponse(content=get_public_telegram_config())


@app.put("/api/telegram/config")
async def update_telegram_config_endpoint(body: TelegramConfigRequest) -> JSONResponse:
    saved = save_telegram_config(
        enabled=body.enabled,
        bot_token=body.bot_token,
        chat_id=body.chat_id,
    )
    append_controller_log(
        f"[텔레그램] 알림 설정 저장 -> {'ON' if saved['enabled'] else 'OFF'} "
        f"(Chat ID: {saved['chat_id'] or '미입력'} / Token: {'등록됨' if saved['has_bot_token'] else '미입력'})"
    )
    return JSONResponse(content={"telegram": saved})


@app.post("/api/telegram/test")
async def test_telegram_endpoint(body: TelegramTestRequest | None = None) -> JSONResponse:
    try:
        result = await controller.test_telegram_notification(body)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=result)


# ==================== 마켓 대시보드 통합 엔드포인트 (독립 격리) ====================

def _require_dashboard() -> MarketDashboardService:
    if controller.dashboard is None:
        raise HTTPException(status_code=503, detail="마켓 대시보드 모듈이 초기화되지 않았습니다.")
    return controller.dashboard


@app.get("/api/dashboard/themes")
async def dashboard_get_themes(
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        dash.mark_tab_active()
        return JSONResponse(content=dash.get_snapshot(sort_by=sort))
    except Exception as exc:
        logger.warning("대시보드 스냅샷 오류(격리됨): %s", exc)
        raise HTTPException(status_code=500, detail=f"대시보드 조회 오류: {exc}") from exc


@app.get("/api/search_stock")
@app.get("/api/dashboard/search_stock")
async def api_search_stock(
    q: str = Query(default=""),
    limit: int = Query(default=10, ge=1, le=20),
) -> JSONResponse:
    try:
        res = await controller.search_stocks_fast(q, limit=limit)
    except Exception as exc:
        logger.warning("종목 통합 검색 오류: %s", exc)
        raise HTTPException(status_code=500, detail=f"종목 검색 오류: {exc}") from exc
    return JSONResponse(content=res)


@app.post("/api/dashboard/refresh")
async def dashboard_request_refresh(
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    dash.trigger_refresh()
    return JSONResponse(content=dash.get_snapshot(sort_by=sort))


@app.post("/api/dashboard/ipo/check")
async def dashboard_check_today_ipos(
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await controller.check_and_register_today_ipos(stage="manual")
    except Exception as exc:
        logger.warning("신규주 수동 체크 오류(격리됨): %s", exc)
        raise HTTPException(status_code=500, detail=f"신규주 조회 오류: {exc}") from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/active")
async def dashboard_set_active(body: DashboardActiveRequest) -> JSONResponse:
    dash = _require_dashboard()
    return JSONResponse(content=dash.set_tab_active(body.active))


@app.put("/api/dashboard/settings/display-limit")
async def dashboard_set_display_limit(
    body: DashboardDisplayLimitRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.set_display_limit(body.display_limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.put("/api/dashboard/settings/min-trading-value")
async def dashboard_set_min_trading_value(
    body: DashboardMinTradingValueRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.set_min_trading_value(body.min_trading_value_eok)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.put("/api/dashboard/settings/lock-sectors")
async def dashboard_set_lock_sectors(
    body: DashboardLockSectorsRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    result = await dash.set_lock_sectors(body.lock_sectors)
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.get("/api/dashboard/kiwoom-themes")
async def dashboard_list_kiwoom_themes(
    q: str = Query(default=""),
    remote: bool = Query(default=False),
) -> JSONResponse:
    dash = _require_dashboard()
    dash.mark_tab_active()
    items = await dash.list_kiwoom_themes(query=q, remote=remote)
    return JSONResponse(content={"themes": items, "count": len(items)})


@app.post("/api/dashboard/fixed-sectors")
async def dashboard_add_fixed_sector(
    body: DashboardAddFixedSectorRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.add_kiwoom_theme_to_fixed(body.code, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/custom-sectors")
async def dashboard_create_custom_sector(
    body: DashboardCreateCustomSectorRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.create_custom_sector(body.name, body.stocks, pinned=body.pinned)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/custom-sectors/{sector_code}")
async def dashboard_delete_custom_sector(
    sector_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.delete_custom_sector(sector_code)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/themes/{theme_code}/pin")
async def dashboard_toggle_pin(
    theme_code: str,
    body: DashboardPinThemeRequest | None = None,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    pinned_val = body.pinned if body is not None else None
    result = await dash.toggle_pin_theme(theme_code, pinned=pinned_val)
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.put("/api/dashboard/themes/{theme_code}/rename")
async def dashboard_rename_theme(
    theme_code: str,
    body: DashboardRenameThemeRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.rename_theme(theme_code, body.custom_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/themes/{theme_code}/rename")
async def dashboard_reset_theme_name(
    theme_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    result = await dash.reset_theme_name(theme_code)
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/themes/hidden/all")
async def dashboard_unhide_all_themes(
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    result = await dash.unhide_all_themes()
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/themes/{theme_code}/hide")
async def dashboard_hide_theme(
    theme_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    result = await dash.hide_theme(theme_code)
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/themes/{theme_code}/hide")
async def dashboard_unhide_theme(
    theme_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    result = await dash.unhide_theme(theme_code)
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/themes/{theme_code}/stocks")
async def dashboard_add_theme_stock(
    theme_code: str,
    body: DashboardAddStockRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.add_custom_stock(theme_code, body.query)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/themes/{theme_code}/stocks/{stock_code}")
async def dashboard_remove_theme_stock(
    theme_code: str,
    stock_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.remove_custom_stock(theme_code, stock_code)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/themes/{theme_code}/stocks/{stock_code}/restore")
async def dashboard_restore_excluded_stock(
    theme_code: str,
    stock_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.restore_excluded_stock(theme_code, stock_code)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.put("/api/dashboard/stocks/{stock_code}/memo")
async def dashboard_save_stock_memo(
    stock_code: str,
    body: DashboardStockMemoRequest,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.save_stock_memo(stock_code, body.memo, stock_name=body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.delete("/api/dashboard/stocks/{stock_code}/memo")
async def dashboard_delete_stock_memo(
    stock_code: str,
    sort: str = Query(default="change", pattern="^(change|amount)$"),
) -> JSONResponse:
    dash = _require_dashboard()
    try:
        result = await dash.delete_stock_memo(stock_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "snapshot": dash.get_snapshot(sort_by=sort)})


@app.post("/api/dashboard/add-to-jzone")
async def dashboard_add_to_jzone(body: DashboardAddToJzoneRequest) -> JSONResponse:
    """대시보드/차트 팝업 [+ J존 추가] · [+ N존 추가] 버튼 클릭 시 해당 존 관심목록에 즉시 추가합니다."""
    try:
        result = await controller.add_to_jzone_from_dashboard(body.code, body.name, zone=body.zone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content={"result": result, "overview": controller.get_overview()})


# ==================== 잔나비마켓 확장 엔드포인트 (실시간 순위 / 시장 종합) ====================

def _require_market_extra() -> MarketExtraService:
    if controller.market_extra is None:
        raise HTTPException(status_code=503, detail="잔나비마켓 확장 모듈이 초기화되지 않았습니다.")
    return controller.market_extra


@app.get("/api/market/rankings")
async def market_rankings_endpoint(
    tab: str = Query(default="amount", pattern="^(amount|rise|fall)$"),
    market: str = Query(default="all", pattern="^(all|kospi|kosdaq)$"),
    force: bool = Query(default=False),
) -> JSONResponse:
    svc = _require_market_extra()
    try:
        data = await svc.get_rankings(tab=tab, market=market, force=force)
        return JSONResponse(content=data)
    except Exception as exc:
        logger.warning("실시간 순위 엔드포인트 오류(격리됨): %s", exc)
        raise HTTPException(status_code=500, detail=f"실시간 순위 조회 오류: {exc}") from exc


@app.get("/api/market/summary")
async def market_summary_endpoint(
    force: bool = Query(default=False),
) -> JSONResponse:
    svc = _require_market_extra()
    try:
        data = await svc.get_market_summary(force=force)
        return JSONResponse(content=data)
    except Exception as exc:
        logger.warning("시장 종합 요약 엔드포인트 오류(격리됨): %s", exc)
        raise HTTPException(status_code=500, detail=f"시장 종합 조회 오류: {exc}") from exc


@app.get("/api/market/chart")
async def market_chart_endpoint(
    index: str = Query(default="kospi", pattern="^(kospi|kosdaq)$"),
    period: str = Query(default="15m", pattern="^(5m|15m|30m|day|week|month)$"),
    force: bool = Query(default=False),
) -> JSONResponse:
    svc = _require_market_extra()
    try:
        data = await svc.get_market_chart(index=index, period=period, force=force)
        return JSONResponse(content=data)
    except Exception as exc:
        logger.warning("시장 종합 차트 엔드포인트 오류(격리됨): %s", exc)
        raise HTTPException(status_code=500, detail=f"시장 차트 조회 오류: {exc}") from exc


@app.get("/api/stock_chart")
async def stock_chart_endpoint(
    code: str = Query(..., min_length=6, max_length=12),
    interval: str = Query(default="day", pattern="^(day|15m|5m)$"),
    zone: str = Query(default="auto", pattern="^(auto|J|N|j|n)$"),
    force: bool = Query(default=False),
) -> JSONResponse:
    """종목명 클릭 시 일봉/15분/5분 캔들 및 J존/N존 타점선(기준고점·타점·손절·평단가)을 반환합니다 (30초 캐시)."""
    svc = _require_market_extra()
    try:
        data = await svc.get_stock_chart(code=code, interval=interval, zone=zone, force=force)
        return JSONResponse(content=data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("종목 차트 엔드포인트 오류(%s/%s, 격리됨): %s", code, interval, exc)
        return JSONResponse(
            content={
                "code": normalize_stock_code(code),
                "interval": interval,
                "is_intraday": interval != "day",
                "candles": [],
                "count": 0,
                "error": f"차트 데이터 조회 실패: {exc}",
            }
        )


@app.get("/api/update/check")
async def api_update_check() -> JSONResponse:
    """GitHub 최신 version.json과 로컬 version.json을 안전하게 비교합니다 (네트워크 오류·404 격리)."""
    try:
        res = await asyncio.to_thread(check_for_updates)
    except Exception as exc:
        local_v = get_local_version()
        res = {
            "ok": False,
            "current_version": local_v["version"],
            "current_updated_at": local_v["updated_at"],
            "current_notes": local_v["notes"],
            "latest_version": local_v["version"],
            "latest_updated_at": local_v["updated_at"],
            "latest_notes": "",
            "update_available": False,
            "error": f"업데이트 확인 오류: {exc}",
        }
    return JSONResponse(content=res)


@app.post("/api/update/apply")
async def api_update_apply() -> JSONResponse:
    """실행 중인 봇을 안전하게 중지하고 GitHub 최신 코드 파일만 덮어쓴 뒤 서버를 자동 재시작합니다."""
    was_running = bool(controller.get_bot_status().get("running"))
    if was_running:
        try:
            await controller.stop_bot()
        except Exception as stop_exc:
            logger.warning("업데이트 전 봇 중지 경고: %s", stop_exc)

    try:
        result = await asyncio.to_thread(apply_update)
    except Exception as exc:
        append_controller_log(f"[자동 업데이트 실패] {exc}", level="ERROR")
        raise HTTPException(status_code=500, detail=f"업데이트 적용 실패: {exc}") from exc

    append_controller_log(
        f"[자동 업데이트 완료] v{result.get('previous_version')} -> v{result.get('new_version')} "
        f"({result.get('updated_count', 0)}개 코드 파일 갱신 · 개인 설정/기록 보호 완료) -> 서버 자동 재시작",
        level="INFO",
    )
    schedule_server_restart(delay_sec=1.8, host="127.0.0.1", port=8001)
    return JSONResponse(
        content={
            "result": result,
            "restart_scheduled": True,
            "message": f"v{result.get('new_version')} 업데이트 완료! 서버를 재시작하고 있습니다...",
        }
    )


@app.get("/api/health")
async def health_endpoint() -> dict[str, Any]:
    dash_info: dict[str, Any] = {"enabled": False}
    if controller.dashboard is not None:
        try:
            with controller.dashboard._data_lock:
                dash_info = {
                    "enabled": True,
                    "sectors_count": len(controller.dashboard._sectors),
                    "ws_subscribed_count": len(controller.dashboard._ws_subscribed_codes),
                    "overflow_rest_count": len(controller.dashboard._overflow_codes),
                    "tab_active": controller.dashboard.is_tab_active(),
                    "updated_at": controller.dashboard._updated_at,
                }
        except Exception:
            dash_info = {"enabled": True}
    return {
        "status": "ok",
        "port": 8001,
        "profile": controller._active_profile,
        "mode": controller._active_mode,
        "real_max_per_stock_krw": controller._real_max_per_stock_krw,
        "bot_running": controller.get_bot_status()["running"],
        "test_mode": read_test_mode_flag(),
        "realtime": controller._realtime_hub.get_status(),
        "dashboard": dash_info,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("fzone_control_app:app", host="127.0.0.1", port=8001, reload=False)
