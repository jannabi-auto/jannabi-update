"""
키움 REST API CLI(kiwoomcli) 기반 'J존 자동 계산 + 4% 반등 재설정 + 3단계 분할 익절
+ 활성 종목 수별 예수금 자동 균등 배분' 모의투자 전용 자동매매 프로그램 (fzone_auto_bot.py).

주요 기능:
1. 계좌/안전장치:
   - 반드시 `--profile 모의계좌`(demo / mockapi.kiwoom.com)만 허용 (실전계좌 실행 원천 차단)
   - 기본값 `TEST_MODE = True` (--confirm 미사용, 주문 미리보기 및 로그만 출력)
   - `fzone_state.json`에 당일 배분 예산 및 종목별 매수/매도 상태 영속 저장 (중복 매수/매도 방지)
2. 활성 종목 수별 예수금 자동 균등 배분:
   - `kiwoomcli domestic accounts cash --cash-basis estimated` (`kt00001`)로 주문가능금액/예수금 조회
   - `usable_total = total_deposit * USABLE_CASH_RATIO(0.95)`
   - 매매 대상 활성 종목(`active == true`, 감시 3영업일 이내) 수 `N`으로 균등 배분
   - `stock_budget = usable_total / N` -> J1(45%) / J2(45%) / 현금 여유분(10%)
   - 당일 최초 계산된 배분액을 `fzone_state.json`에 잠금 유지 (`--rebalance` 또는 날짜 변경 시 재계산)
   - 예수금 조회 실패 시 `FALLBACK_TOTAL_CASH`(기본 `None`) 미설정이면 신규 매수 안전 중단
3. J존 동적 계산 (KRX 호가 단위 보정) + 미보유 시 +4% 반등 재설정:
   - 장중 최고가를 기준 고점(`ref_high`)으로 추적, 미보유 상태에서 당일 신고가 시 갱신
   - 미보유 상태에서 `ref_high` 이후 하락 저점(`pullback_low`) 대비 +4% 이상 반등 시 반등 모드 전환,
     반등 고점(`rebound_high`) 형성 후 하락 전환 시 `ref_high`를 `rebound_high`로 재설정
   - J1(-9%, 1차 매수 45%), J2(-11%, 2차 매수 45%), J3(-13%, 전량 손절선)를 현행 KRX 호가 단위로 보정
   - 보유 중에는 매수 시점 `entry_b3`(J3)를 고정 저장해 손절선이 절대 아래로 내려가지 않도록 보호
4. 매수 / 3단계 분할 익절 / J3 손절 / 20일선 이탈 / 3영업일 만료 자동 삭제:
   - 확정일 다음 영업일부터 영업일 기준 3일(주말 토·일 제외) 감시
   - 4번째 영업일 만료 시:
     * 미보유(holding_qty == 0): fzone_watchlist.json 및 fzone_state.json에서 자동 삭제
     * 보유 중(holding_qty > 0): 신규 매수만 차단하고 익절·손절·20선 청산 감시 유지 후 0주 도달 시 자동 삭제
   - 평단가 대비 +4%(50%), +5%(25%), +6%(잔여 전량) 3단계 분할 익절 (매수 직후 즉시 감시)
   - 고정된 `entry_b3`(-13%) 이하 도달 시 전량 시장가 손절 후 종료
   - 15:15~15:20 일봉 20일 이동평균선 이탈 시 전량 청산 후 종료
   - 익절·손절·20선이탈로 전량 청산(보유 0주) 완료 시 3영업일 만료 전이라도 관심목록·상태에서 즉시 자동 삭제 (TEST_MODE=True 시 삭제 예정 로그만 출력)

실행 예시:
    uv run --no-project python fzone_auto_bot.py --once        # 1회 점검 실행
    uv run --no-project python fzone_auto_bot.py --rebalance   # 당일 예산 강제 재계산 후 감시
    uv run --no-project python fzone_auto_bot.py               # 종목별 1.2초 / 전체 4~5초 순환 자동 감시
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from realtime_hub import (
    ALLOWED_PROFILES,
    DEFAULT_MAX_BUY_SLOTS,
    TRADING_CONFIG_PATH,
    MarketSessionInfo,
    RealtimeQuoteHub,
    RealtimeTick,
    get_krx_holiday_reason,
    get_market_session,
    is_krx_business_day,
    is_krx_holiday,
    is_nxt_trade_timestamp,
    load_trading_config,
    normalize_max_slots,
)
from telegram_notifier import (
    load_telegram_config,
    mark_daily_summary_sent,
    send_telegram_async,
)


# ==============================================================================
# [사용자 설정 영역] 아래 값을 수정하여 매매 조건을 쉽게 변경할 수 있습니다.
# ==============================================================================
TEST_MODE: bool = True                    # True: 주문 미리보기만 출력(--confirm 미사용)
                                          # False: 실제 모의주문 전송(--confirm 사용)

PROFILE: str = "실전계좌"                 # 공유 설정(fzone_trading_config.json) 연동 기본 프로필
EXCHANGE: str = "KRX"                     # 국내 거래소 구분 ("KRX")

USABLE_CASH_RATIO: float = 0.95           # 기준 자금 중 사용 가능 비율 (95%, 예비비 5% 유보)
RESERVE_CASH_RATIO: float = 0.05          # 계좌 예비비 유보 비율 (5%, 매매 미사용)
MAX_BUY_SLOTS: int = DEFAULT_MAX_BUY_SLOTS  # 선착순 통합 최대 동시 보유(매수) 슬롯 수 (사용자 설정 1~10, 기본 4)
TEST_VIRTUAL_CAPITAL_KRW: int = 10_000_000  # 연습 모드(TEST_MODE=True) 전용 가상 기준 자금 (1,000만 원)
FALLBACK_TOTAL_CASH: int | None = None    # 예수금 조회 실패 시 대체 금액(원). None이면 신규 매수 안전 중단
BUY_WEIGHTS: dict[str, float] = {         # 슬롯 예산 내 분할 매수 비중 (합계 0.90, 슬롯 여유분 10% 유지)
    "B1": 0.45,                           # 1차 매수: 슬롯 예산의 45%
    "B2": 0.45,                           # 2차 매수: 슬롯 예산의 45% (B3는 손절 전용)
}
CASH_RESERVE_RATIO: float = 0.10          # 슬롯 예산 내 현금 여유분 비중 (10%)

B1_RATE: float = 0.91                     # B1 = ref_high * 0.91 (-9%, 1차 매수)
B2_RATE: float = 0.89                     # B2 = ref_high * 0.89 (-11%, 2차 매수)
B3_RATE: float = 0.87                     # B3 = ref_high * 0.87 (-13%, 전량 손절선)

# N존 고정 타점 비율 및 3단계 분할 매수 / 익절 비율
N1_RATE: float = 0.97                     # N1 = ref_high * 0.97 (-3%, 1차 매수 33%)
N2_RATE: float = 0.94                     # N2 = ref_high * 0.94 (-6%, 2차 매수 33%)
N3_RATE: float = 0.91                     # N3 = ref_high * 0.91 (-9%, 3차 매수 34%)
N4_RATE: float = 0.88                     # N4 = ref_high * 0.88 (-12%, 전량 손절선)
NZONE_BUY_WEIGHTS: dict[str, float] = {
    "N1": 0.33,
    "N2": 0.33,
    "N3": 0.34,
}
NZONE_TP1_RATE: float = 1.05              # N존 1차 익절: 합산 평단가 대비 +5.0% (50%)
NZONE_TP2_RATE: float = 1.06              # N존 2차 익절: 합산 평단가 대비 +6.0% (25%)
NZONE_TP3_RATE: float = 1.07              # N존 3차 익절: 합산 평단가 대비 +7.0% (잔여 전량)

REBOUND_TRIGGER_RATE: float = 1.04        # 미보유 시 하락 저점 대비 +4% 이상 반등 시 반등 모드 전환
TP1_RATE: float = 1.04                    # 기본 1차 익절: 평단가 대비 +4% (최초 누적 매수량의 50%)
TP2_RATE: float = 1.05                    # 기본 2차 익절: 평단가 대비 +5% (최초 누적 매수량의 25%)
TP3_RATE: float = 1.06                    # 기본 3차 익절: 평단가 대비 +6% (잔여 전량)
PYRAMID_TRIGGER_RATE: float = 1.02        # 불타기 모드 ON 시: 1차 매수가 대비 +2.0% 상승 도달 시 2차 불타기(45%)
PYRAMID_TP1_RATE: float = 1.035           # 불타기 모드 ON 1차 익절: 합산 평단가 대비 +3.5% (50%)
PYRAMID_TP2_RATE: float = 1.045           # 불타기 모드 ON 2차 익절: 합산 평단가 대비 +4.5% (25%)
PYRAMID_TP3_RATE: float = 1.055           # 불타기 모드 ON 3차 익절: 합산 평단가 대비 +5.5% (잔여 전량)
BUY_STAGE_COOLDOWN_SECONDS: int = 60      # 같은 종목 단계별 매수(B1→B2) 사이 최소 쿨다운 (초)

MAX_WATCH_BUSINESS_DAYS: int = 3          # 확정일 다음 영업일부터 감시할 영업일 수 (주말 토·일 제외, 4번째 영업일 만료)
MA20_PERIOD: int = 20                     # 일봉 이동평균선 기간 (20일)
MA20_CHECK_START = dt_time(15, 15, 0)     # 일봉 20선 이탈 점검 시작 시각
MA20_CHECK_END = dt_time(15, 20, 0)       # 일봉 20선 이탈 점검 종료 시각

STOCK_CALL_INTERVAL_SECONDS: float = 1.2  # 종목별 시세 호출 간격 (초, 모의투자 초당 1건 제한 보호)
CHECK_INTERVAL_SECONDS: float = 4.5       # 전체 순환 목표 주기 (4~5초)
RATE_LIMIT_WAIT_SECONDS: float = 5.0      # 429 유량 제한 1차 백오프 대기 시간 (초, 연속 발생 시 지수 증가)
RATE_LIMIT_MAX_WAIT_SECONDS: float = 30.0 # 429 연속 발생 시 최대 백오프 대기 시간 (초)
CLI_TIMEOUT_SECONDS: int = 20             # kiwoomcli 호출 제한 시간 (초)

WATCHLIST_FILE_NAME: str = "fzone_watchlist.json"
NZONE_WATCHLIST_FILE_NAME: str = "nzone_watchlist.json"
STATE_FILE_NAME: str = "fzone_state.json"
TEST_STATE_FILE_NAME: str = "fzone_state_test.json"
LOG_FILE_NAME: str = "fzone_log.txt"
LOCK_FILE_NAME: str = ".fzone_bot.lock"
PID_FILE_NAME: str = ".fzone_bot.pid"
# ==============================================================================


# 공유 계좌 프로필 및 최대 슬롯(1~10)·실전 1종목 최대 매수 한도·NXT 옵션 로드
_INITIAL_TRADING_CFG = load_trading_config()
ALLOWED_PROFILE: str = str(_INITIAL_TRADING_CFG["profile"])
ACTIVE_MODE: str = str(_INITIAL_TRADING_CFG["mode"])
REAL_MAX_PER_STOCK_KRW: int = int(_INITIAL_TRADING_CFG["real_max_per_stock_krw"])
MAX_BUY_SLOTS = normalize_max_slots(_INITIAL_TRADING_CFG.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
NXT_ENABLED: bool = bool(_INITIAL_TRADING_CFG.get("nxt_enabled", True))
NXT_PREMARKET_REF_HIGH_ENABLED: bool = bool(_INITIAL_TRADING_CFG.get("nxt_premarket_ref_high_enabled", False))
PYRAMID_MODE_ENABLED: bool = bool(_INITIAL_TRADING_CFG.get("pyramid_mode_enabled", False))
JZONE_ENABLED: bool = bool(_INITIAL_TRADING_CFG.get("jzone_enabled", True))
NZONE_ENABLED: bool = bool(_INITIAL_TRADING_CFG.get("nzone_enabled", True))
_TRADING_CFG_MTIME: float = (
    TRADING_CONFIG_PATH.stat().st_mtime if TRADING_CONFIG_PATH.exists() else 0.0
)
NXT_LIMIT_BUFFER_RATE: float = 0.015      # NXT 프리/애프터마켓 여유 지정가 버퍼 (±1.5%, KRX/NXT 호가 단위 보정)
MIN_STOCK_CALL_INTERVAL_SECONDS: float = 1.0
MIN_CHECK_INTERVAL_SECONDS: float = 4.0
ALLOCATION_STATE_KEY: str = "_daily_allocation"
KST = timezone(timedelta(hours=9))
MARKET_OPEN_TIME = dt_time(9, 0, 0)
MARKET_CLOSE_TIME = dt_time(15, 30, 0)

BASE_DIR = Path(__file__).resolve().parent
WATCHLIST_PATH = BASE_DIR / WATCHLIST_FILE_NAME
NZONE_WATCHLIST_PATH = BASE_DIR / NZONE_WATCHLIST_FILE_NAME
STATE_PATH = BASE_DIR / STATE_FILE_NAME
TEST_STATE_PATH = BASE_DIR / TEST_STATE_FILE_NAME
LOG_PATH = BASE_DIR / LOG_FILE_NAME
LOCK_PATH = BASE_DIR / LOCK_FILE_NAME
PID_PATH = BASE_DIR / PID_FILE_NAME


def get_active_state_path() -> Path:
    """연습 모드(TEST_MODE=True)와 실전 모드(TEST_MODE=False)의 상태 파일을 완전히 분리합니다."""
    return TEST_STATE_PATH if TEST_MODE else STATE_PATH


def get_active_tp_rates() -> tuple[float, float, float, str, str, str]:
    """불타기(+2%) 모드 ON/OFF에 따른 활성 분할 익절 비율과 표시 라벨을 반환합니다."""
    if PYRAMID_MODE_ENABLED:
        return (
            PYRAMID_TP1_RATE,
            PYRAMID_TP2_RATE,
            PYRAMID_TP3_RATE,
            "+3.5%",
            "+4.5%",
            "+5.5%",
        )
    return (TP1_RATE, TP2_RATE, TP3_RATE, "+4%", "+5%", "+6%")


def reload_trading_config_if_changed() -> None:
    """fzone_trading_config.json 변경 시 최대 슬롯(1~10), J존/N존 ON·OFF, 불타기 모드, NXT, 실전 한도를 즉시 반영합니다."""
    global REAL_MAX_PER_STOCK_KRW, MAX_BUY_SLOTS, NXT_ENABLED, NXT_PREMARKET_REF_HIGH_ENABLED
    global PYRAMID_MODE_ENABLED, JZONE_ENABLED, NZONE_ENABLED, _TRADING_CFG_MTIME
    if not TRADING_CONFIG_PATH.exists():
        return
    try:
        cur_mtime = TRADING_CONFIG_PATH.stat().st_mtime
    except OSError:
        return
    if cur_mtime == _TRADING_CFG_MTIME:
        return
    _TRADING_CFG_MTIME = cur_mtime
    cfg = load_trading_config()
    prev_pyramid = PYRAMID_MODE_ENABLED
    prev_nxt = NXT_ENABLED
    prev_pre_ref = NXT_PREMARKET_REF_HIGH_ENABLED
    prev_cap = REAL_MAX_PER_STOCK_KRW
    prev_slots = MAX_BUY_SLOTS
    prev_jzone = JZONE_ENABLED
    prev_nzone = NZONE_ENABLED

    REAL_MAX_PER_STOCK_KRW = int(cfg.get("real_max_per_stock_krw") or 0)
    MAX_BUY_SLOTS = normalize_max_slots(cfg.get("max_slots"), DEFAULT_MAX_BUY_SLOTS)
    NXT_ENABLED = bool(cfg.get("nxt_enabled", True))
    NXT_PREMARKET_REF_HIGH_ENABLED = bool(cfg.get("nxt_premarket_ref_high_enabled", False))
    PYRAMID_MODE_ENABLED = bool(cfg.get("pyramid_mode_enabled", False))
    JZONE_ENABLED = bool(cfg.get("jzone_enabled", True))
    NZONE_ENABLED = bool(cfg.get("nzone_enabled", True))

    if (
        prev_pyramid != PYRAMID_MODE_ENABLED
        or prev_nxt != NXT_ENABLED
        or prev_pre_ref != NXT_PREMARKET_REF_HIGH_ENABLED
        or prev_cap != REAL_MAX_PER_STOCK_KRW
        or prev_slots != MAX_BUY_SLOTS
        or prev_jzone != JZONE_ENABLED
        or prev_nzone != NZONE_ENABLED
    ):
        _, _, _, tp1_lbl, tp2_lbl, tp3_lbl = get_active_tp_rates()
        slot_pct = (USABLE_CASH_RATIO * 100.0) / MAX_BUY_SLOTS
        log(
            f"[실시간 설정 동기화] 최대슬롯={MAX_BUY_SLOTS}슬롯(종목당 {slot_pct:.2f}%) · "
            f"J존={'ON' if JZONE_ENABLED else 'OFF'} · N존={'ON' if NZONE_ENABLED else 'OFF'} · "
            f"불타기(+2%)={'ON' if PYRAMID_MODE_ENABLED else 'OFF'} (J익절 {tp1_lbl}/{tp2_lbl}/{tp3_lbl}) · "
            f"NXT={'ON' if NXT_ENABLED else 'OFF'} · 프리마켓고점갱신={'ON' if NXT_PREMARKET_REF_HIGH_ENABLED else 'OFF'} · "
            f"실전한도={f'{REAL_MAX_PER_STOCK_KRW:,}원' if REAL_MAX_PER_STOCK_KRW > 0 else '제한없음'}",
            level="INFO",
        )


def _is_pid_alive(pid: int) -> bool:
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


class SingleInstanceLock:
    """OS 파일 잠금(.fzone_bot.lock) + PID 파일(.fzone_bot.pid)로 fzone_auto_bot.py 중복 실행을 완전 차단합니다."""

    def __init__(self, lock_path: Path = LOCK_PATH, pid_path: Path = PID_PATH) -> None:
        self.lock_path = lock_path
        self.pid_path = pid_path
        self._fp: Any = None
        self._acquired: bool = False

    def read_existing_pid(self) -> int:
        for candidate in (self.lock_path, self.pid_path):
            if not candidate.exists():
                continue
            try:
                raw = candidate.read_text(encoding="utf-8", errors="replace").strip()
                if raw.startswith("{"):
                    info = json.loads(raw)
                    pid = int(info.get("pid") or 0)
                    if pid > 0 and pid != os.getpid():
                        return pid
                elif raw.isdigit():
                    pid = int(raw)
                    if pid > 0 and pid != os.getpid():
                        return pid
            except Exception:
                continue
        return 0

    def acquire(self) -> tuple[bool, int]:
        """단일 인스턴스 잠금을 획득합니다. 이미 실행 중인 경우 (False, existing_pid)를 반환합니다."""
        try:
            fp = open(self.lock_path, "a+b")
        except OSError:
            return False, self.read_existing_pid()

        try:
            fp.seek(0)
            if os.name == "nt":
                # 최소 1바이트 영역을 비차단(non-blocking) 배타 잠금
                fp.seek(0, os.SEEK_END)
                if fp.tell() == 0:
                    fp.write(b" ")
                    fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                fp.close()
            except Exception:
                pass
            return False, self.read_existing_pid()

        # 잠금 획득 성공: 현재 PID 기록
        self._fp = fp
        self._acquired = True
        try:
            fp.seek(0)
            fp.truncate(0)
            fp.write(f"{os.getpid()}\n".encode("ascii"))
            fp.flush()
        except OSError:
            pass

        try:
            pid_payload = {
                "pid": os.getpid(),
                "started_at": now_kst().strftime("%Y-%m-%d %H:%M:%S"),
                "test_mode": bool(TEST_MODE),
            }
            tmp_pid = self.pid_path.with_suffix(".pid.tmp")
            tmp_pid.write_text(json.dumps(pid_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp_pid.replace(self.pid_path)
        except OSError:
            pass

        atexit.register(self.release)
        return True, os.getpid()

    def release(self) -> None:
        if not self._acquired:
            return
        self._acquired = False
        # PID 파일이 본인 PID인 경우에만 정리
        try:
            if self.pid_path.exists():
                info = json.loads(self.pid_path.read_text(encoding="utf-8"))
                if int(info.get("pid") or 0) == os.getpid():
                    self.pid_path.unlink(missing_ok=True)
        except Exception:
            pass

        fp = self._fp
        self._fp = None
        if fp is not None:
            try:
                fp.seek(0)
                if os.name == "nt":
                    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fp.close()
            except Exception:
                pass


class KiwoomCLIError(Exception):
    """kiwoomcli 호출 또는 응답 파싱 중 발생한 오류."""

    def __init__(
        self,
        korean_message: str,
        *,
        is_rate_limit: bool = False,
        is_ambiguous: bool = False,
        raw_detail: str = "",
    ) -> None:
        super().__init__(korean_message)
        self.korean_message = korean_message
        self.is_rate_limit = is_rate_limit
        self.is_ambiguous = is_ambiguous
        self.raw_detail = raw_detail


@dataclass
class WatchItem:
    code: str
    name: str
    confirmed_date: str  # YYYY-MM-DD
    active: bool = True
    zone: str = "J"      # "J" (J존) | "N" (N존)
    ref_high: int = 0
    ref_high_locked: bool = False


@dataclass
class QuoteInfo:
    code: str
    name: str
    current_price: int
    high_price: int
    low_price: int
    prev_close: int | None
    change_rate: str
    quote_time: str
    exchange: str = "KRX"


@dataclass
class DailyAllocation:
    """하루 시작 시 확정해 당일 동안 고정(잠금) 유지하는 선착순 통합 4슬롯(95% ÷ 4 · 종목당 23.75%) 예산 배분 정보."""

    date: str
    total_deposit: int
    usable_cash_ratio: float
    usable_total: int
    active_count: int
    active_codes: list[str] = field(default_factory=list)
    stock_budget: int = 0
    b1_budget: int = 0
    b2_budget: int = 0
    reserve_budget: int = 0
    source: str = ""
    buy_executed_today: bool = False
    profile: str = ""
    max_slots: int = MAX_BUY_SLOTS
    orderable_deposit: int = 0
    held_buy_amount: int = 0
    reserve_cash_amount: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DailyAllocation":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class StockState:
    code: str
    name: str
    confirmed_date: str
    active: bool = True
    closed_reason: str = ""
    zone: str = "J"  # "J" (J존) | "N" (N존)

    # J존 / N존 타점 상태
    last_trade_date: str = ""
    day_high_seen: int = 0
    ref_high: int = 0
    ref_high_locked: bool = False
    pullback_low: int = 0
    in_rebound: bool = False
    rebound_high: int = 0
    rebound_reset_active: bool = False
    b1_price: int = 0
    b2_price: int = 0
    b3_price: int = 0
    n1_price: int = 0
    n2_price: int = 0
    n3_price: int = 0
    n4_price: int = 0
    last_price: int = 0
    b1_armed: bool = False

    # 분할 매수 / 포지션 상태
    b1_done: bool = False
    b2_done: bool = False
    b3_done: bool = False
    b1_fill_price: float = 0.0
    b2_type: str = ""  # "" | "dip" (J2 -11% 물타기) | "pyramid" (J2 +2% 불타기)
    last_buy_price: int = 0
    last_buy_at: str = ""
    entry_b3: int = 0
    total_bought_qty: int = 0
    holding_qty: int = 0
    invested_amount: float = 0.0
    avg_price: float = 0.0

    # 3단계 분할 익절 / 손절 / 20일선 / 만료 / 누적 실현손익 상태
    tp_stage: int = 0  # 0: 미익절, 1: 1차 익절 완료, 2: 2차 익절 완료, 3: 3차 익절 완료
    tp1_done: bool = False
    tp2_done: bool = False
    tp3_done: bool = False
    realized_pnl: int = 0
    realized_pnl_pct: float = 0.0
    close_reason: str = ""
    ma20_checked_date: str = ""
    expired_hold_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StockState":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        obj = cls(**filtered)
        inferred_stage = 3 if obj.tp3_done else (2 if obj.tp2_done else (1 if obj.tp1_done else 0))
        obj.tp_stage = max(int(obj.tp_stage or 0), inferred_stage)
        if obj.tp_stage >= 1:
            obj.tp1_done = True
        if obj.tp_stage >= 2:
            obj.tp2_done = True
        if obj.tp_stage >= 3:
            obj.tp3_done = True
        return obj


def now_kst() -> datetime:
    return datetime.now(KST)


def configure_console_encoding() -> None:
    """Windows 콘솔 한글 출력 깨짐 방지."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_LAST_AUTH_ALERT_MONO: float = 0.0


def notify_telegram(message: str) -> None:
    """현재 활성 모드([모의]/[실전]/[연습(TEST)])와 잔나비 서명을 붙여 비동기 텔레그램 알림을 발송합니다."""
    signed = message if "잔나비" in message else f"[🐵 잔나비] {message}"
    send_telegram_async(signed, mode=ACTIVE_MODE, test_mode=TEST_MODE, respect_enabled=True)


def notify_auth_error_throttled(reason: str) -> None:
    global _LAST_AUTH_ALERT_MONO
    now_m = time.monotonic()
    if (now_m - _LAST_AUTH_ALERT_MONO) >= 300.0:
        _LAST_AUTH_ALERT_MONO = now_m
        notify_telegram(f"🚨 [시스템 오류: 인증 만료]\n• 계좌: {ALLOWED_PROFILE}\n• 사유: {reason}")


def log(message: str, level: str = "INFO") -> None:
    """시각과 함께 콘솔 화면과 fzone_log.txt에 동시 기록합니다."""
    timestamp = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] [{level}] {message}"
    print(line, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fp:
            fp.write(line + "\n")
    except OSError as exc:
        print(f"[{timestamp}] [WARN] 로그 파일({LOG_PATH}) 쓰기 실패: {exc}", flush=True)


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


def calculate_fzone_levels(ref_high: int) -> tuple[int, int, int]:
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


def make_state_key(code: str, zone: str = "J") -> str:
    """동일 종목이 J존과 N존에 동시 감시되더라도 충돌하지 않도록 상태 키를 분리합니다."""
    clean = normalize_stock_code(code)
    z = str(zone or "J").strip().upper()
    return f"N:{clean}" if z == "N" else clean


def compute_daily_allocation(
    *,
    allocation_date: str,
    total_deposit: int,
    active_codes: list[str],
    source: str,
    mode: str | None = None,
    real_max_per_stock_krw: int | None = None,
    orderable_deposit: int | None = None,
    held_buy_amount: int = 0,
    profile: str | None = None,
    max_slots: int | None = None,
) -> DailyAllocation:
    """
    예비비 5% 제외 + 95% ÷ 사용자 설정 max_slots(1~10, 기본 4) 선착순 통합 슬롯 예산 배분을 계산합니다.
    - 전체 기준 자금(total_deposit) = 주문가능 예수금 + 현재 봇 보유 종목 총 매입금액 (장 시작 시 고정)
    - 총 사용 가능 금액 = 전체 기준 자금 × 95% (예비비 5% 유보)
    - 1슬롯 배정 예산 = 총 사용 가능 금액 ÷ max_slots (관심종목 수 N 및 존 구분과 무관하게 동적 균등 배분)
    - 실전 한도(real_max_per_stock_krw) > 0 이면 min(1슬롯 예산, 실전 한도) 적용, 0이면 1슬롯 예산 그대로 적용
    """
    slots = normalize_max_slots(MAX_BUY_SLOTS if max_slots is None else max_slots, DEFAULT_MAX_BUY_SLOTS)
    count = len(active_codes)
    base_capital = max(0, int(total_deposit))
    ord_dep = base_capital if orderable_deposit is None else max(0, int(orderable_deposit))
    held_amt = max(0, int(held_buy_amount))
    eff_profile = profile if profile is not None else ALLOWED_PROFILE

    usable_total = int(Decimal(base_capital) * Decimal(str(USABLE_CASH_RATIO)))
    reserve_cash_amount = max(0, base_capital - usable_total)
    if usable_total <= 0:
        return DailyAllocation(
            date=allocation_date,
            total_deposit=base_capital,
            usable_cash_ratio=USABLE_CASH_RATIO,
            usable_total=0,
            active_count=count,
            active_codes=list(active_codes),
            stock_budget=0,
            b1_budget=0,
            b2_budget=0,
            reserve_budget=0,
            source=source,
            profile=eff_profile,
            max_slots=slots,
            orderable_deposit=ord_dep,
            held_buy_amount=held_amt,
            reserve_cash_amount=reserve_cash_amount,
        )

    stock_budget = int(Decimal(usable_total) // Decimal(slots))
    eff_mode = mode if mode is not None else ACTIVE_MODE
    eff_real_cap = real_max_per_stock_krw if real_max_per_stock_krw is not None else REAL_MAX_PER_STOCK_KRW
    if eff_mode == "real" and (not TEST_MODE) and eff_real_cap > 0:
        stock_budget = min(stock_budget, int(eff_real_cap))

    b1_budget = int(Decimal(stock_budget) * Decimal(str(BUY_WEIGHTS["B1"])))
    b2_budget = int(Decimal(stock_budget) * Decimal(str(BUY_WEIGHTS["B2"])))
    reserve_budget = max(0, stock_budget - b1_budget - b2_budget)

    return DailyAllocation(
        date=allocation_date,
        total_deposit=base_capital,
        usable_cash_ratio=USABLE_CASH_RATIO,
        usable_total=usable_total,
        active_count=count,
        active_codes=list(active_codes),
        stock_budget=stock_budget,
        b1_budget=b1_budget,
        b2_budget=b2_budget,
        reserve_budget=reserve_budget,
        source=source,
        profile=eff_profile,
        max_slots=slots,
        orderable_deposit=ord_dep,
        held_buy_amount=held_amt,
        reserve_cash_amount=reserve_cash_amount,
    )


def format_allocation_log(alloc: DailyAllocation, *, prefix: str = "[예산 배분]") -> str:
    ratio_pct = int(round(alloc.usable_cash_ratio * 100))
    reserve_cash_pct = max(0, 100 - ratio_pct)
    slots = normalize_max_slots(alloc.max_slots, MAX_BUY_SLOTS)
    slot_pct = (alloc.usable_cash_ratio * 100.0) / slots
    b1_pct = int(round(BUY_WEIGHTS["B1"] * 100))
    b2_pct = int(round(BUY_WEIGHTS["B2"] * 100))
    reserve_pct = max(0, 100 - b1_pct - b2_pct)
    reserve_amt = (
        alloc.reserve_budget
        if alloc.reserve_budget > 0
        else max(0, alloc.stock_budget - alloc.b1_budget - alloc.b2_budget)
    )
    reserve_cash = (
        alloc.reserve_cash_amount
        if alloc.reserve_cash_amount > 0
        else max(0, alloc.total_deposit - alloc.usable_total)
    )
    return (
        f"{prefix} 기준 자금: {alloc.total_deposit:,}원"
        f"(예수금 {alloc.orderable_deposit or alloc.total_deposit:,}원 + 보유매입 {alloc.held_buy_amount:,}원) | "
        f"예비비({reserve_cash_pct}%): {reserve_cash:,}원 유보 | "
        f"사용 가능({ratio_pct}%): {alloc.usable_total:,}원 | "
        f"선착순 {slots}슬롯(감시 {alloc.active_count}종목) | "
        f"1슬롯 예산({slot_pct:.2f}%): {alloc.stock_budget:,}원 "
        f"(J1 {b1_pct}%: {alloc.b1_budget:,}원 / J2 {b2_pct}%: {alloc.b2_budget:,}원 / "
        f"슬롯여유 {reserve_pct}%: {reserve_amt:,}원)"
    )


def parse_kiwoom_price(raw_value: Any) -> int:
    """키움 API 시세 문자열의 부호('+', '-') 및 콤마를 제거하고 반드시 절댓값(abs(int))으로 변환합니다."""
    text = str(raw_value or "").strip()
    if not text:
        return 0
    cleaned = text.replace(",", "").replace("+", "").replace("-", "").replace(" ", "").strip()
    if not cleaned:
        return 0
    return abs(int(round(float(cleaned))))


def parse_kiwoom_float(raw_value: Any) -> float:
    text = str(raw_value or "").strip().replace(",", "").replace("+", "").replace("-", "").replace(" ", "")
    if not text:
        return 0.0
    return abs(float(text))


def parse_kiwoom_int(raw_value: Any) -> int:
    text = str(raw_value or "").strip().replace(",", "")
    if not text:
        return 0
    return int(round(float(text)))


def normalize_stock_code(raw_code: Any) -> str:
    text = str(raw_code or "").strip().upper()
    if len(text) == 7 and text.startswith("A"):
        text = text[1:]
    return text


def check_market_hours(
    current_dt: datetime | None = None,
    *,
    mode: str | None = None,
    nxt_enabled: bool | None = None,
) -> tuple[bool, str]:
    """거래 가능 시간대(모의: KRX 정규장 / 실전: KRX 정규장 + NXT 옵션 ON 시 프리·애프터마켓) 여부를 반환합니다."""
    eff_mode = mode if mode is not None else ACTIVE_MODE
    eff_nxt = NXT_ENABLED if nxt_enabled is None else bool(nxt_enabled)
    sess = get_market_session(current_dt or now_kst(), eff_mode, nxt_enabled=eff_nxt)
    if sess.tradable:
        return True, f"{sess.label} 운영 중 ({sess.exchange})"
    return False, f"{sess.label}입니다 (KRX 09:00~15:30" + (" / NXT 08:00~08:50, 15:40~20:00)." if (eff_mode == "real" and eff_nxt) else ").")


def is_nxt_excluded_error(err_msg: str) -> bool:
    """키움 주문 오류가 NXT 거래 제외/비대상 종목 거부인지 판별합니다."""
    text = str(err_msg or "")
    lowered = text.lower()
    keywords = ("nxt", "대체거래소", "거래대상", "비대상", "미지원", "매매불가", "주문불가", "거래불가", "대상종목")
    return any(k in lowered or k in text for k in keywords)


def calculate_nxt_limit_price(side: str, current_price: int) -> int:
    """NXT 시간대 슬리피지 방지를 위해 현재가 기준 ±1.5% 여유 지정가를 KRX 호가 단위로 보정합니다."""
    if current_price <= 0:
        return 0
    factor = Decimal(str(1.0 + NXT_LIMIT_BUFFER_RATE)) if side == "buy" else Decimal(str(1.0 - NXT_LIMIT_BUFFER_RATE))
    return adjust_to_krx_tick(Decimal(current_price) * factor)


def build_safe_env() -> dict[str, str]:
    """KIWOOM_MODE 환경변수 간섭을 제거하고 UTF-8 출력을 강제합니다."""
    env = os.environ.copy()
    env.pop("KIWOOM_MODE", None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def classify_cli_error(stderr: str, stdout: str, returncode: int) -> KiwoomCLIError:
    combined = "\n".join(part.strip() for part in (stderr, stdout) if part and part.strip())
    lowered = combined.lower()

    if "429" in lowered or "too many requests" in lowered or "유량" in combined or "초당" in combined:
        return KiwoomCLIError(
            "API 유량 제한(429)이 발생했습니다. 안전 백오프 대기 후 자동 재시도합니다.",
            is_rate_limit=True,
            raw_detail=combined,
        )
    if any(k in combined for k in ("휴장", "장운영", "장 운영", "거래시간", "매매시간", "장마감", "장종료")):
        return KiwoomCLIError(
            f"장 운영 시간이 아니거나 휴장일입니다. (응답: {combined})",
            raw_detail=combined,
        )
    if any(k in lowered for k in ("token", "auth", "401", "403", "credread", "자격 증명", "토큰")):
        auth_msg = f"계좌({ALLOWED_PROFILE}) 인증/토큰 오류입니다. `kiwoomcli auth status --profile {ALLOWED_PROFILE}`를 확인해 주세요. (상세: {combined})"
        notify_auth_error_throttled(auth_msg)
        return KiwoomCLIError(
            auth_msg,
            raw_detail=combined,
        )
    if any(k in lowered for k in ("connection", "timed out", "network", "dns", "ssl", "네트워크")):
        return KiwoomCLIError(
            f"네트워크 연결 오류가 발생했습니다. 잠시 후 재시도합니다. (상세: {combined})",
            raw_detail=combined,
        )
    return KiwoomCLIError(
        f"kiwoomcli 실행 오류 (종료코드 {returncode}): {combined or '상세 출력 없음'}",
        raw_detail=combined,
    )


def run_kiwoomcli(args: list[str], *, expect_json: bool = True) -> Any:
    """kiwoomcli를 활성 계좌 프로필(모의계좌/실전계좌) 안전장치를 거쳐 실행합니다."""
    if "--mode" in args:
        raise KiwoomCLIError("안전장치 차단: --mode 직접 지정은 금지됩니다.")
    if "--profile" not in args:
        raise KiwoomCLIError(f"안전장치 차단: --profile {ALLOWED_PROFILE} 없이 실행할 수 없습니다.")
    idx = args.index("--profile")
    if idx + 1 >= len(args) or args[idx + 1] != ALLOWED_PROFILE:
        raise KiwoomCLIError(
            f"안전장치 차단: 현재 활성 프로필('{ALLOWED_PROFILE}') 외에는 실행할 수 없습니다."
        )

    cmd = ["kiwoomcli", *args]
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CLI_TIMEOUT_SECONDS,
            env=build_safe_env(),
            check=False,
        )
    except FileNotFoundError as exc:
        raise KiwoomCLIError(
            "kiwoomcli 실행 파일을 찾을 수 없습니다. PATH 설정을 확인해 주세요.",
            raw_detail=str(exc),
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise KiwoomCLIError(
            f"kiwoomcli 응답 시간이 {CLI_TIMEOUT_SECONDS}초를 초과했습니다.",
            is_ambiguous=True,
            raw_detail=str(exc),
        ) from exc
    except OSError as exc:
        raise KiwoomCLIError(
            f"kiwoomcli 프로세스 실행 중 OS 오류: {exc}",
            raw_detail=str(exc),
        ) from exc

    stdout = (completed.stdout or "").strip()
    stderr = (completed.stderr or "").strip()

    if completed.returncode != 0:
        raise classify_cli_error(stderr, stdout, completed.returncode)

    if not expect_json:
        return stdout

    if not stdout:
        raise KiwoomCLIError(
            f"kiwoomcli가 빈 응답을 반환했습니다. (stderr: {stderr or '없음'})",
            raw_detail=stderr,
        )

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        match = re.search(r"(\{.*\})", stdout, flags=re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(1))
            except json.JSONDecodeError:
                raise KiwoomCLIError(
                    f"kiwoomcli JSON 응답 파싱 실패: {stdout[:300]}",
                    raw_detail=str(exc),
                ) from exc
        else:
            raise KiwoomCLIError(
                f"kiwoomcli JSON 응답 파싱 실패: {stdout[:300]}",
                raw_detail=str(exc),
            ) from exc

    if isinstance(data, dict) and "return_code" in data:
        return_code = data.get("return_code")
        if return_code not in (0, "0", None):
            return_msg = str(data.get("return_msg") or "알 수 없는 API 오류")
            if "429" in return_msg or "유량" in return_msg or "초당" in return_msg:
                raise KiwoomCLIError(
                    f"키움 API 유량 제한 오류 (코드 {return_code}): {return_msg}",
                    is_rate_limit=True,
                    raw_detail=stdout,
                )
            raise KiwoomCLIError(
                f"키움 API 오류 (코드 {return_code}): {return_msg}",
                raw_detail=stdout,
            )

    return data


def validate_startup_safety() -> None:
    """활성 계좌 프로필(모의/실전) 검증, 실전 한도·NXT 옵션 및 현금비율·비중·주기 설정을 시작 시점에 엄격히 검증합니다."""
    global ALLOWED_PROFILE, ACTIVE_MODE, REAL_MAX_PER_STOCK_KRW, NXT_ENABLED, NXT_PREMARKET_REF_HIGH_ENABLED, PROFILE

    cfg = load_trading_config()
    ALLOWED_PROFILE = str(cfg["profile"])
    ACTIVE_MODE = str(cfg["mode"])
    REAL_MAX_PER_STOCK_KRW = int(cfg["real_max_per_stock_krw"])
    NXT_ENABLED = bool(cfg.get("nxt_enabled", True))
    NXT_PREMARKET_REF_HIGH_ENABLED = bool(cfg.get("nxt_premarket_ref_high_enabled", False))
    PROFILE = ALLOWED_PROFILE

    if ALLOWED_PROFILE not in ALLOWED_PROFILES:
        log(
            f"안전장치 차단: 허용되지 않은 계좌 프로필입니다. (현재값: {ALLOWED_PROFILE!r})",
            level="ERROR",
        )
        sys.exit(1)

    if not (0 < USABLE_CASH_RATIO <= 1.0):
        log(
            f"설정 오류: USABLE_CASH_RATIO는 0 초과 1.0 이하여야 합니다. (현재값: {USABLE_CASH_RATIO})",
            level="ERROR",
        )
        sys.exit(1)

    if FALLBACK_TOTAL_CASH is not None and FALLBACK_TOTAL_CASH <= 0:
        log(
            f"설정 오류: FALLBACK_TOTAL_CASH는 None 또는 양의 정수여야 합니다. (현재값: {FALLBACK_TOTAL_CASH})",
            level="ERROR",
        )
        sys.exit(1)

    weight_sum = sum(Decimal(str(v)) for v in BUY_WEIGHTS.values())
    if weight_sum <= 0 or weight_sum > Decimal("1.0001"):
        log(
            f"설정 오류: BUY_WEIGHTS 합계는 1.0 이하여야 합니다. (현재 합계: {weight_sum})",
            level="ERROR",
        )
        sys.exit(1)

    if STOCK_CALL_INTERVAL_SECONDS < MIN_STOCK_CALL_INTERVAL_SECONDS:
        log(
            f"안전장치 차단: 유량 제한 방지를 위해 "
            f"STOCK_CALL_INTERVAL_SECONDS는 최소 {MIN_STOCK_CALL_INTERVAL_SECONDS}초 이상이어야 합니다.",
            level="ERROR",
        )
        sys.exit(1)

    if CHECK_INTERVAL_SECONDS < MIN_CHECK_INTERVAL_SECONDS:
        log(
            f"안전장치 차단: 429 유량 제한 방지를 위해 CHECK_INTERVAL_SECONDS는 최소 {MIN_CHECK_INTERVAL_SECONDS}초 이상이어야 합니다.",
            level="ERROR",
        )
        sys.exit(1)

    try:
        status_text = run_kiwoomcli(
            ["auth", "status", "--profile", ALLOWED_PROFILE],
            expect_json=False,
        )
    except KiwoomCLIError as exc:
        log(
            f"계좌({ALLOWED_PROFILE}) 인증 상태 확인 실패로 프로그램을 시작할 수 없습니다: {exc.korean_message}",
            level="ERROR",
        )
        notify_auth_error_throttled(exc.korean_message)
        sys.exit(1)

    is_demo = "모드: demo" in status_text and "mockapi.kiwoom.com" in status_text
    is_real = "모드: real" in status_text and "https://api.kiwoom.com" in status_text
    if ACTIVE_MODE == "demo" and (not is_demo or is_real):
        log(
            "안전장치 차단: '--profile 모의계좌'가 모의투자(demo / mockapi.kiwoom.com)로 확인되지 않았습니다. 즉시 종료합니다.",
            level="ERROR",
        )
        sys.exit(1)
    if ACTIVE_MODE == "real" and (not is_real or is_demo):
        log(
            "안전장치 차단: '--profile 실전계좌'가 실전투자(real / api.kiwoom.com)로 확인되지 않았습니다. 즉시 종료합니다.",
            level="ERROR",
        )
        sys.exit(1)

    reserve_pct = max(0, int(round((1.0 - sum(BUY_WEIGHTS.values())) * 100)))
    cap_info = (
        f", 실전 1종목 최대 한도={REAL_MAX_PER_STOCK_KRW:,}원(강제적용), "
        f"NXT={'ON' if NXT_ENABLED else 'OFF'}, 프리마켓 고점갱신={'ON' if NXT_PREMARKET_REF_HIGH_ENABLED else 'OFF'}"
        if ACTIVE_MODE == "real"
        else ""
    )
    _, _, _, tp1_lbl, tp2_lbl, tp3_lbl = get_active_tp_rates()
    log(
        f"안전장치 검증 통과: 프로필='{ALLOWED_PROFILE}' ({ACTIVE_MODE}){cap_info}, "
        f"현금사용비율={USABLE_CASH_RATIO * 100:.0f}%, 분할비중=J1({BUY_WEIGHTS['B1']*100:.0f}%)/"
        f"J2({BUY_WEIGHTS['B2']*100:.0f}%)/여유분({reserve_pct}%), "
        f"J존=J1(-9%)/J2(-11%)/J3(-13% 손절선), "
        f"불타기(+2%)={'ON' if PYRAMID_MODE_ENABLED else 'OFF'}(익절 {tp1_lbl}/{tp2_lbl}/{tp3_lbl})"
    )


def ensure_default_watchlist() -> None:
    """fzone_watchlist.json이 없으면 빈 배열 대신 기본 예시 파일로 생성합니다."""
    if WATCHLIST_PATH.exists():
        return
    prev_weekday = now_kst().date() - timedelta(days=1)
    while is_krx_holiday(prev_weekday):
        prev_weekday -= timedelta(days=1)
    sample = [
        {
            "code": "005930",
            "name": "삼성전자",
            "confirmed_date": prev_weekday.strftime("%Y-%m-%d"),
            "active": True,
        }
    ]
    WATCHLIST_PATH.write_text(
        json.dumps(sample, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    log(f"기본 관심 종목 파일을 생성했습니다: {WATCHLIST_PATH}")


def load_watchlist() -> list[WatchItem]:
    ensure_default_watchlist()
    raw = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("fzone_watchlist.json은 종목 객체 배열([]) 형식이어야 합니다.")
    items: list[WatchItem] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        code = normalize_stock_code(entry.get("code"))
        name = str(entry.get("name") or code).strip()
        confirmed_date = str(entry.get("confirmed_date") or "").strip()
        active = bool(entry.get("active", True))
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            log(f"잘못된 종목코드 건너뜀: {entry}", level="WARN")
            continue
        try:
            date.fromisoformat(confirmed_date)
        except ValueError:
            log(f"{name}({code}) 확정일 형식 오류('{confirmed_date}', YYYY-MM-DD 필요) -> 건너뜀", level="WARN")
            continue
        items.append(WatchItem(code=code, name=name, confirmed_date=confirmed_date, active=active))
    return items


def load_nzone_watchlist() -> list[WatchItem]:
    """N존 전용 관심 종목 파일(nzone_watchlist.json)을 로드합니다."""
    if not NZONE_WATCHLIST_PATH.exists():
        return []
    try:
        raw = json.loads(NZONE_WATCHLIST_PATH.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        log(f"N존 관심종목 파일({NZONE_WATCHLIST_PATH}) 읽기 실패: {exc}", level="WARN")
        return []
    if not isinstance(raw, list):
        return []
    items: list[WatchItem] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        code = normalize_stock_code(entry.get("code"))
        name = str(entry.get("name") or code).strip()
        confirmed_date = str(entry.get("confirmed_date") or "").strip()
        active = bool(entry.get("active", True))
        ref_high = parse_kiwoom_price(entry.get("ref_high"))
        ref_high_locked = bool(entry.get("ref_high_locked", False))
        if not re.fullmatch(r"[0-9A-Z]{6}", code):
            continue
        try:
            date.fromisoformat(confirmed_date)
        except ValueError:
            continue
        items.append(
            WatchItem(
                code=code,
                name=name,
                confirmed_date=confirmed_date,
                active=active,
                zone="N",
                ref_high=ref_high,
                ref_high_locked=ref_high_locked,
            )
        )
    return items


def remove_from_watchlist(code: str, *, zone: str = "J") -> bool:
    """매매 완료 또는 기간 만료된 종목을 해당 존(J/N) 관심종목 파일에서 자동 삭제합니다."""
    target_path = NZONE_WATCHLIST_PATH if str(zone).upper() == "N" else WATCHLIST_PATH
    if not target_path.exists():
        return False
    try:
        raw = json.loads(target_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, list):
            return False
        new_list = [
            entry
            for entry in raw
            if not (isinstance(entry, dict) and normalize_stock_code(entry.get("code")) == code)
        ]
        if len(new_list) == len(raw):
            return False
        tmp_path = target_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(new_list, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(target_path)
        return True
    except Exception as exc:
        log(f"관심종목 파일({target_path}) 종목 삭제 실패({code}): {exc}", level="WARN")
        return False


def deactivate_in_watchlist(code: str) -> None:
    """종목 매매 종료 시 fzone_watchlist.json의 active를 false로 갱신합니다."""
    if not WATCHLIST_PATH.exists():
        return
    try:
        raw = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
        changed = False
        if isinstance(raw, list):
            for entry in raw:
                if isinstance(entry, dict) and normalize_stock_code(entry.get("code")) == code:
                    if entry.get("active", True):
                        entry["active"] = False
                        changed = True
        if changed:
            tmp_path = WATCHLIST_PATH.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp_path.replace(WATCHLIST_PATH)
    except Exception as exc:
        log(f"관심종목 파일({WATCHLIST_PATH}) active 비활성화 반영 실패: {exc}", level="WARN")


def normalize_close_reason(close_category: str, detail: str = "", *, zone: str = "J") -> str:
    """종료 사유를 UI 표시용 간결한 문구(익절완료/본절종료/J3손절/N4손절/20선이탈)로 정규화합니다."""
    cat = str(close_category or "").strip()
    raw = f"{cat} {detail}".strip()
    if "본절" in raw:
        return "본절종료"
    if "손절" in raw or "J3" in raw or "N4" in raw:
        return "N4손절" if (str(zone).upper() == "N" or "N4" in raw) else "J3손절"
    if "20선" in raw:
        return "20선이탈"
    if "익절" in raw:
        return "익절완료"
    return cat or "매매완료"


def sync_nzone_watchlist_prices(states: dict[str, StockState]) -> None:
    """N존 종목별 고정 기준고점(ref_high), N1/N2/N3/N4 가격, 최근가를 nzone_watchlist.json에 동기화합니다."""
    if not NZONE_WATCHLIST_PATH.exists() or not states:
        return
    try:
        raw = json.loads(NZONE_WATCHLIST_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, list):
            return
        changed = False
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            code = normalize_stock_code(entry.get("code"))
            st = states.get(make_state_key(code, "N"))
            if st is None:
                continue
            updates: dict[str, Any] = {
                "last_price": int(st.last_price),
                "ref_high_locked": bool(st.ref_high_locked),
            }
            if st.ref_high > 0:
                updates.update(
                    {
                        "ref_high": int(st.ref_high),
                        "n1_price": int(st.n1_price),
                        "n2_price": int(st.n2_price),
                        "n3_price": int(st.n3_price),
                        "n4_price": int(st.n4_price),
                    }
                )
            if not TEST_MODE and (st.realized_pnl != 0 or st.close_reason or not st.active):
                updates["realized_pnl"] = int(st.realized_pnl)
                updates["realized_pnl_pct"] = round(float(st.realized_pnl_pct), 2)
                if st.close_reason:
                    updates["close_reason"] = str(st.close_reason)
            for k, v in updates.items():
                if entry.get(k) != v:
                    entry[k] = v
                    changed = True
        if changed:
            tmp_path = NZONE_WATCHLIST_PATH.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp_path.replace(NZONE_WATCHLIST_PATH)
    except Exception as exc:
        log(f"N존 관심종목 파일({NZONE_WATCHLIST_PATH}) 가격 동기화 실패: {exc}", level="WARN")


def sync_watchlist_prices(states: dict[str, StockState]) -> None:
    """종목별 최신 기준고점(ref_high), J1/J2/J3 가격, 최근가를 fzone_watchlist.json에 동기화합니다."""
    if not WATCHLIST_PATH.exists() or not states:
        return
    try:
        raw = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, list):
            return
        changed = False
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            code = normalize_stock_code(entry.get("code"))
            st = states.get(code)
            if st is None or st.ref_high <= 0:
                continue
            updates: dict[str, Any] = {
                "ref_high": int(st.ref_high),
                "b1_price": int(st.b1_price),
                "b2_price": int(st.b2_price),
                "b3_price": int(st.b3_price),
                "last_price": int(st.last_price),
            }
            if not TEST_MODE and (st.realized_pnl != 0 or st.close_reason or not st.active):
                updates["realized_pnl"] = int(st.realized_pnl)
                updates["realized_pnl_pct"] = round(float(st.realized_pnl_pct), 2)
                if st.close_reason:
                    updates["close_reason"] = str(st.close_reason)
            for k, v in updates.items():
                if entry.get(k) != v:
                    entry[k] = v
                    changed = True
        if changed:
            tmp_path = WATCHLIST_PATH.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp_path.replace(WATCHLIST_PATH)
    except Exception as exc:
        log(f"관심종목 파일({WATCHLIST_PATH}) J존 가격 동기화 실패: {exc}", level="WARN")


def load_persisted_state() -> tuple[dict[str, StockState], DailyAllocation | None]:
    """현재 활성 상태 파일(TEST_MODE=True: fzone_state_test.json / False: fzone_state.json)에서 상태를 로드합니다."""
    state_path = get_active_state_path()
    if not state_path.exists():
        return {}, None
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}, None
        allocation: DailyAllocation | None = None
        alloc_raw = raw.get(ALLOCATION_STATE_KEY)
        if isinstance(alloc_raw, dict):
            allocation = DailyAllocation.from_dict(alloc_raw)

        states: dict[str, StockState] = {}
        for key, value in raw.items():
            if key.startswith("_") or not isinstance(value, dict):
                continue
            if str(key).upper().startswith("N:"):
                clean_code = normalize_stock_code(str(key).split(":", 1)[1])
                st_obj = StockState.from_dict(value)
                st_obj.zone = "N"
                st_obj.code = clean_code
                states[f"N:{clean_code}"] = st_obj
            else:
                clean_code = normalize_stock_code(key)
                st_obj = StockState.from_dict(value)
                st_obj.zone = str(st_obj.zone or "J").upper()
                st_obj.code = clean_code
                states[make_state_key(clean_code, st_obj.zone)] = st_obj
        return states, allocation
    except Exception as exc:
        log(f"상태 파일({state_path}) 읽기 실패(초기 상태로 진행): {exc}", level="WARN")
        return {}, None


def save_persisted_state(
    states: dict[str, StockState],
    allocation: DailyAllocation | None,
) -> None:
    """종목별 상태와 당일 예산 배분·사용자 슬롯 설정을 현재 활성 상태 파일에 임시 파일을 거쳐 원자적으로 저장합니다."""
    state_path = get_active_state_path()
    payload: dict[str, Any] = {
        "_settings": {
            "max_slots": MAX_BUY_SLOTS,
        },
    }
    if allocation is not None:
        payload[ALLOCATION_STATE_KEY] = allocation.to_dict()
    for code, st in states.items():
        payload[code] = st.to_dict()

    tmp_path = state_path.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(state_path)
    except OSError as exc:
        log(f"상태 파일({state_path}) 저장 실패: {exc}", level="ERROR")


def get_effective_stop_loss(state: StockState) -> int:
    """
    유효 손절 기준선(B3, -13%) 가격을 반환합니다.
    - 보유 중(holding_qty > 0): 매수 시점 고정 entry_b3 기준 (F존 재설정으로 절대 낮아지지 않음)
    - 미보유(holding_qty == 0): 현재 F존 b3_price 기준
    """
    if state.holding_qty > 0:
        return state.entry_b3 if state.entry_b3 > 0 else state.b3_price
    return state.b3_price


def parse_iso_datetime(raw_value: str) -> datetime | None:
    text = str(raw_value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=KST)
    except ValueError:
        return None


def update_fzone_state(
    state: StockState,
    current_price: int,
    intraday_high: int,
    today_str: str,
) -> list[str]:
    """
    핵심 F존 동적 계산 로직:
    1) 당일 장중 최고가를 초기 ref_high로 설정하고, 미보유 시 당일 신고가(또는 현재가 > ref_high) 시 갱신.
    2) 미보유(holding_qty == 0) 상태에서만 하락 최저가(pullback_low) 및 +4% 반등 재설정을 적용.
       - 현재가가 pullback_low * 1.04(+4% 이상) 도달 시 반등 모드 전환 -> 반등 고점(rebound_high) 추적.
       - 반등이 멈추고 하락 전환 시 rebound_high를 새 ref_high로 재설정하고 B1/B2/B3 재계산.
    3) 보유 중(holding_qty > 0)에는 F존을 아래로 재설정하지 않으며 매수 시점 entry_b3를 손절선으로 고정 유지.
    4) B1(-9%), B2(-11%), B3(-13%, 손절선)를 KRX 호가 단위로 보정.
    5) 미보유 상태에서 초기 설정 또는 F존 재설정 시 현재가가 이미 B1 이하라면 b1_armed=False로 두어
       추격/지각 몰빵 매수를 차단하고, 현재가가 B1 위에 위치한 뒤 정상 하향 터치할 때만 진입을 허용.
    """
    events: list[str] = []
    effective_day_high = max(intraday_high, current_price)

    def _sync_b1_arm_on_reset() -> None:
        if state.holding_qty == 0 and not state.b1_done:
            state.b1_armed = state.b1_price > 0 and current_price > state.b1_price

    # 보유 중(holding_qty > 0): +4% 반등 재설정은 적용하지 않으며, entry_b3 손절선을 고정 유지
    if state.holding_qty > 0:
        state.last_trade_date = today_str
        if effective_day_high > state.day_high_seen:
            state.day_high_seen = effective_day_high
        if state.ref_high <= 0:
            state.ref_high = effective_day_high
            state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
        if state.entry_b3 <= 0 and state.b3_price > 0:
            state.entry_b3 = state.b3_price
        state.in_rebound = False
        state.rebound_high = 0
        return events

    if state.last_trade_date != today_str:
        state.last_trade_date = today_str
        state.day_high_seen = effective_day_high
        old_high = state.ref_high
        state.ref_high = effective_day_high
        state.pullback_low = current_price
        state.in_rebound = False
        state.rebound_high = 0
        state.rebound_reset_active = False
        state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
        _sync_b1_arm_on_reset()
        if old_high <= 0:
            events.append(
                f"[J존 초기 설정] {state.name}({state.code}) 기준 고점 {state.ref_high:,}원 / "
                f"J1(-9%): {state.b1_price:,}원 · J2(-11%): {state.b2_price:,}원 · J3(-13% 손절): {state.b3_price:,}원"
            )
        else:
            events.append(
                f"[J존 재설정] {state.name}({state.code}) 새 거래일 시작 {old_high:,}원 → {state.ref_high:,}원 / "
                f"새 J1(-9%): {state.b1_price:,}원 · J2(-11%): {state.b2_price:,}원 · J3(-13% 손절): {state.b3_price:,}원"
            )
        if not state.b1_done and not state.b1_armed:
            events.append(
                f"[J1 지각진입 차단] {state.name}({state.code}) 초기 현재가({current_price:,}원)가 "
                f"이미 J1({state.b1_price:,}원) 이하 -> J1 상향 회복 후 하향 터치 또는 +4% 반등 재설정 대기"
            )
        return events

    if state.ref_high <= 0:
        state.day_high_seen = effective_day_high
        state.ref_high = effective_day_high
        state.pullback_low = current_price
        state.in_rebound = False
        state.rebound_high = 0
        state.rebound_reset_active = False
        state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
        _sync_b1_arm_on_reset()
        events.append(
            f"[J존 초기 설정] {state.name}({state.code}) 기준 고점 {state.ref_high:,}원 / "
            f"J1(-9%): {state.b1_price:,}원 · J2(-11%): {state.b2_price:,}원 · J3(-13% 손절): {state.b3_price:,}원"
        )
        if not state.b1_done and not state.b1_armed:
            events.append(
                f"[J1 지각진입 차단] {state.name}({state.code}) 초기 현재가({current_price:,}원)가 "
                f"이미 J1({state.b1_price:,}원) 이하 -> J1 상향 회복 후 하향 터치 또는 +4% 반등 재설정 대기"
            )
        return events

    has_rebound_reset = state.rebound_reset_active or (
        state.day_high_seen > 0 and state.ref_high > 0 and state.ref_high < state.day_high_seen
    )
    is_new_day_high = effective_day_high > state.day_high_seen
    if is_new_day_high:
        state.day_high_seen = effective_day_high

    candidate_new_high = (
        effective_day_high
        if (is_new_day_high or not has_rebound_reset)
        else current_price
    )
    if candidate_new_high > state.ref_high:
        old_high = state.ref_high
        state.ref_high = candidate_new_high
        state.pullback_low = current_price
        state.in_rebound = False
        state.rebound_high = 0
        state.rebound_reset_active = state.ref_high < state.day_high_seen
        state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
        _sync_b1_arm_on_reset()
        events.append(
            f"[고점갱신] {state.name}({state.code}): {old_high:,}원 -> {state.ref_high:,}원 "
            f"(J1(-9%): {state.b1_price:,}원 / J2(-11%): {state.b2_price:,}원 / J3(-13% 손절): {state.b3_price:,}원 재계산)"
        )
        return events

    if state.in_rebound:
        if current_price > state.rebound_high:
            state.rebound_high = current_price
            events.append(
                f"[반등 고점 갱신] {state.name}({state.code}) 반등 고점 {state.rebound_high:,}원 "
                f"(저점 {state.pullback_low:,}원 대비 +{(current_price - state.pullback_low) / state.pullback_low * 100:.2f}%)"
            )
        elif current_price < state.rebound_high:
            old_high = state.ref_high
            state.ref_high = state.rebound_high
            state.pullback_low = current_price
            state.in_rebound = False
            state.rebound_high = 0
            state.rebound_reset_active = True
            state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
            _sync_b1_arm_on_reset()
            events.append(
                f"[J존 재설정] {state.name}({state.code}) +4% 반등 후 하락전환 {old_high:,}원 → {state.ref_high:,}원 / "
                f"새 J1(-9%): {state.b1_price:,}원 · J2(-11%): {state.b2_price:,}원 · J3(-13% 손절): {state.b3_price:,}원"
            )
        return events

    if state.pullback_low <= 0 or current_price < state.pullback_low:
        state.pullback_low = current_price
    elif state.pullback_low < state.ref_high:
        rebound_threshold = Decimal(state.pullback_low) * Decimal(str(REBOUND_TRIGGER_RATE))
        if Decimal(current_price) >= rebound_threshold:
            state.in_rebound = True
            state.rebound_high = current_price
            rebound_pct = (current_price - state.pullback_low) / state.pullback_low * 100
            events.append(
                f"[반등 모드 전환] {state.name}({state.code}) 하락 저점 {state.pullback_low:,}원 대비 "
                f"+{rebound_pct:.2f}% 반등(현재가 {current_price:,}원) -> 반등 고점 추적 시작"
            )

    # 현재 기준 고점에 맞춰 최신 J1(-9%)/J2(-11%)/J3(-13%) 호가 항상 동기화
    state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)

    # 현재가가 J1 위에 위치하면 정상 하향 터치 진입 대기 상태로 전환
    if not state.b1_done and state.b1_price > 0 and current_price > state.b1_price:
        if not state.b1_armed:
            state.b1_armed = True
            events.append(
                f"[J1 정상 대기 전환] {state.name}({state.code}) 현재가({current_price:,}원)가 "
                f"J1({state.b1_price:,}원) 상회 -> 향후 하향 터치 시 J1 진입 가능"
            )

    return events


WEEKDAY_KR = ["월", "화", "수", "목", "금", "토", "일"]


def format_date_kr(target_date: date) -> str:
    return f"{target_date.strftime('%Y-%m-%d')}({WEEKDAY_KR[target_date.weekday()]})"


def add_business_days(base_date: date, business_days: int) -> date:
    """주말(토·일)과 한국 증시(KRX) 휴장일을 제외하고 지정한 영업일 수만큼 더한 날짜를 반환합니다."""
    current = base_date
    remaining = business_days
    while remaining > 0:
        current += timedelta(days=1)
        if is_krx_business_day(current):
            remaining -= 1
    return current


def get_watch_schedule(confirmed_date_str: str) -> tuple[date, date, date]:
    """
    확정일 기준으로 (감시 시작일, 감시 마지막일, 자동 삭제 예정일)을 계산합니다.
    - 감시 시작일: 확정일 다음 영업일 (1영업일차)
    - 감시 마지막일: 확정일로부터 3번째 영업일 (3영업일차)
    - 자동 삭제 예정일: 확정일로부터 4번째 영업일 (만료일)
    """
    confirmed_dt = date.fromisoformat(confirmed_date_str)
    start_date = add_business_days(confirmed_dt, 1)
    last_watch_date = add_business_days(confirmed_dt, MAX_WATCH_BUSINESS_DAYS)
    expire_delete_date = add_business_days(confirmed_dt, MAX_WATCH_BUSINESS_DAYS + 1)
    return start_date, last_watch_date, expire_delete_date


def count_elapsed_business_days(confirmed_date_str: str, today_date: date) -> int:
    """
    확정일 이후 오늘까지 경과한 영업일 수(주말 및 KRX 휴장일 제외)를 계산합니다.
    - 확정일 당일 또는 이전: 0
    - 감시 시작일(확정일 다음 영업일): 1
    - 감시 3영업일차: 3
    - 4번째 영업일 이상: 4 이상 (만료 대상)
    """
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


def calculate_ma20_with_live_price(
    daily_rows: list[dict[str, Any]],
    current_price: int,
    today_yyyymmdd: str,
) -> Decimal | None:
    """일봉 차트(최신순)와 실시간 현재가를 조합해 20일 이동평균선을 계산합니다."""
    if not daily_rows:
        return None
    sorted_rows = sorted(
        (r for r in daily_rows if isinstance(r, dict) and r.get("dt")),
        key=lambda r: str(r.get("dt")),
        reverse=True,
    )
    closes: list[int] = [current_price]
    remaining = (
        sorted_rows[1:]
        if sorted_rows and str(sorted_rows[0].get("dt")).strip() == today_yyyymmdd
        else sorted_rows
    )
    for row in remaining:
        if len(closes) >= MA20_PERIOD:
            break
        px = parse_kiwoom_price(row.get("cur_prc"))
        if px > 0:
            closes.append(px)

    if len(closes) < MA20_PERIOD:
        return None
    return Decimal(sum(closes)) / Decimal(MA20_PERIOD)


class FZoneAutoBot:
    """F존 동적 계산 + 4% 반등 재설정 + 3단계 분할 익절 + 예수금 자동 균등 배분 봇."""

    def __init__(self, *, rebalance: bool = False) -> None:
        self.states, self.allocation = load_persisted_state()
        self.rebalance_requested: bool = rebalance
        self.buy_halted_reason: str = ""
        self._daily_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._last_quote_call_monotonic: float = 0.0
        self._consecutive_429: int = 0
        self._state_lock = threading.RLock()
        self._slot_lock = threading.Lock()
        self._buying_slots: set[str] = set()
        self._slot_full_logged: set[str] = set()
        self._order_in_flight: set[str] = set()
        self._nxt_excluded_codes: set[str] = set()
        self._eligible_map: dict[str, tuple[WatchItem, int]] = {}
        self._nzone_eligible_map: dict[str, tuple[WatchItem, int]] = {}
        self._last_quote_log_mono: dict[str, float] = {}
        self._test_signal_notified: set[tuple[str, str, int, str]] = set()
        self._test_signal_cooldown_mono: dict[tuple[str, str], float] = {}
        self._buy_skip_logged: set[tuple[str, str, int, str]] = set()
        self._ref_sync_lock = threading.Lock()
        self._hub: RealtimeQuoteHub | None = None

    def _notify_test_signal_once(
        self,
        code: str,
        name: str,
        signal_key: str,
        *,
        current_price: int,
        target_price: int,
        today_str: str,
        virtual_qty: int = 0,
        detail: str = "",
        icon: str = "🎯",
        cooldown_sec: float = 60.0,
    ) -> bool:
        """
        TEST_MODE=True일 때 종목·단계·목표가당 1회만 텔레그램 목표가 도달 알림을 발송합니다.
        - 같은 날 동일 종목의 동일 단계·동일 목표가에 대한 WebSocket 반복 틱 중복 알림을 차단합니다.
        - 같은 종목·동일 단계에 최소 60초 쿨다운을 함께 적용해 1초 단위 알림 도배를 원천 방지합니다.
        """
        if not TEST_MODE:
            return False
        dedup_key = (code, signal_key, int(target_price), today_str)
        if dedup_key in self._test_signal_notified:
            return False
        cd_key = (code, signal_key)
        now_m = time.monotonic()
        last_m = self._test_signal_cooldown_mono.get(cd_key, 0.0)
        if last_m > 0 and (now_m - last_m) < cooldown_sec:
            return False
        self._test_signal_notified.add(dedup_key)
        self._test_signal_cooldown_mono[cd_key] = now_m

        qty_text = f"{int(virtual_qty):,}주" if int(virtual_qty) > 0 else "0주(예산 부족)"
        lines = [
            f"{icon} {name}({code}) {signal_key} 도달",
            f"• 현재가: {current_price:,}원 / 목표가: {target_price:,}원",
            f"• 가상 수량: {qty_text} (실제 주문 생략)",
        ]
        if detail:
            lines.append(f"• {detail}")
        notify_telegram("\n".join(lines))
        log(
            f"[TEST 텔레그램 신호 알림] {name}({code}) {signal_key} 도달 "
            f"(현재가 {current_price:,}원 / 목표가 {target_price:,}원 / 가상 수량 {qty_text})"
            f"{f' | {detail}' if detail else ''}",
            level="TRADE",
        )
        return True

    def get_occupied_slot_codes(self) -> set[str]:
        """현재 보유 중(holding_qty > 0)이거나 신규 J1 진입 진행 중인 종목코드 집합을 반환합니다."""
        held = {code for code, st in self.states.items() if st.holding_qty > 0}
        return held | set(self._buying_slots)

    def get_bot_held_buy_amount(self) -> int:
        """현재 봇이 보유 중인 종목들의 총 매입금액 합계를 반환합니다."""
        total = 0
        for st in self.states.values():
            if st.holding_qty > 0:
                if st.avg_price > 0:
                    total += int(round(st.avg_price * st.holding_qty))
                elif st.invested_amount > 0:
                    total += int(round(st.invested_amount))
        return total

    def _wait_stock_call_interval(self) -> None:
        """종목별 시세 조회 간 최소 간격(1.2초)을 보장해 모의투자 초당 1건 제한(429)을 방지합니다."""
        min_gap = max(STOCK_CALL_INTERVAL_SECONDS, MIN_STOCK_CALL_INTERVAL_SECONDS)
        if self._last_quote_call_monotonic > 0:
            elapsed = time.monotonic() - self._last_quote_call_monotonic
            if elapsed < min_gap:
                time.sleep(min_gap - elapsed)

    def _handle_rate_limit_backoff(self, stock_label: str, exc: KiwoomCLIError) -> float:
        """429 유량 제한 발생 시 지수 백오프(5초→10초→20초→최대 30초)로 안전 대기합니다."""
        self._consecutive_429 += 1
        backoff = min(
            RATE_LIMIT_WAIT_SECONDS * (2 ** (self._consecutive_429 - 1)),
            RATE_LIMIT_MAX_WAIT_SECONDS,
        )
        log(
            f"[시세 조회 오류] {stock_label} (중단 없이 재시도): "
            f"API 유량 제한(429) 감지 (연속 {self._consecutive_429}회) -> {backoff:.1f}초 백오프 대기 후 재시도",
            level="ERROR",
        )
        time.sleep(backoff)
        self._last_quote_call_monotonic = time.monotonic()
        return backoff

    def persist(self) -> None:
        save_persisted_state(self.states, self.allocation)
        sync_watchlist_prices(self.states)
        sync_nzone_watchlist_prices(self.states)

    def fetch_available_cash(self) -> tuple[int, str]:
        """
        모의계좌 예수금(주문가능금액)을 조회합니다.
        검증된 모의계좌 API: `kiwoomcli domestic accounts cash --cash-basis estimated` (kt00001)
        - 1순위: `ord_alow_amt` (주문가능금액)
        - 2순위: `entr` (예수금)
        """
        data = run_kiwoomcli(
            [
                "domestic",
                "accounts",
                "cash",
                "--cash-basis",
                "estimated",
                "--profile",
                ALLOWED_PROFILE,
                "--format",
                "json",
            ],
            expect_json=True,
        )
        if not isinstance(data, dict):
            raise KiwoomCLIError("예수금 조회 응답 형식이 올바르지 않습니다.")

        raw_ord_alow = str(data.get("ord_alow_amt") or "").strip()
        raw_entr = str(data.get("entr") or "").strip()

        if raw_ord_alow:
            return parse_kiwoom_int(raw_ord_alow), "kt00001:ord_alow_amt(주문가능금액)"
        if raw_entr:
            return parse_kiwoom_int(raw_entr), "kt00001:entr(예수금)"
        raise KiwoomCLIError("예수금 조회 응답에 ord_alow_amt 및 entr 필드가 비어 있습니다.")

    def fetch_price(self, code: str, fallback_name: str) -> QuoteInfo:
        data = run_kiwoomcli(
            [
                "domestic",
                "quotes",
                "price",
                "--code",
                code,
                "--profile",
                ALLOWED_PROFILE,
                "--format",
                "json",
            ],
            expect_json=True,
        )
        cur_prc = parse_kiwoom_price(data.get("cur_prc") if data.get("cur_prc") is not None else data.get("price"))
        if cur_prc <= 0:
            raise KiwoomCLIError(f"{fallback_name}({code}) 현재가 값이 유효하지 않습니다: {data.get('cur_prc')!r}")
        high_pric = parse_kiwoom_price(
            data.get("high_pric") if data.get("high_pric") is not None else data.get("high")
        )
        low_pric = parse_kiwoom_price(
            data.get("low_pric") if data.get("low_pric") is not None else data.get("low")
        )
        prev_close_val = parse_kiwoom_price(data.get("pred_close_pric"))
        name = str(data.get("stk_nm") or fallback_name).strip()
        flu_rt = str(data.get("flu_rt") or "0.00").strip()
        raw_tm = str(data.get("tm") or "").strip()

        # 실전 NXT 시간대에는 검증된 ka10095(watchlist-info)로 <CODE>_NX / <CODE>_AL 시세를 우선 조회
        # (NXT 거래 제외 종목이나 시세 없음 시 기존 KRX 시세로 안전 폴백)
        quote_exchange = "KRX"
        sess = get_market_session(now_kst(), ACTIVE_MODE, nxt_enabled=NXT_ENABLED)
        if sess.is_nxt and ACTIVE_MODE == "real":
            try:
                wl_data = run_kiwoomcli(
                    [
                        "domestic",
                        "stocks",
                        "watchlist-info",
                        "--codes",
                        f"{code}_NX|{code}_AL",
                        "--profile",
                        ALLOWED_PROFILE,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                rows = wl_data.get("atn_stk_infr") if isinstance(wl_data, dict) else None
                if isinstance(rows, list):
                    nx_row = next(
                        (r for r in rows if isinstance(r, dict) and str(r.get("stk_cd") or "").upper().endswith("_NX")),
                        None,
                    )
                    al_row = next(
                        (r for r in rows if isinstance(r, dict) and str(r.get("stk_cd") or "").upper().endswith("_AL")),
                        None,
                    )
                    picked = None
                    if nx_row and parse_kiwoom_price(nx_row.get("cur_prc")) > 0:
                        picked = nx_row
                    elif al_row and parse_kiwoom_price(al_row.get("cur_prc")) > 0 and is_nxt_trade_timestamp(al_row.get("cntr_tm")):
                        picked = al_row
                    if picked is not None:
                        nxt_cur = parse_kiwoom_price(picked.get("cur_prc"))
                        nxt_high = parse_kiwoom_price(picked.get("high_pric"))
                        nxt_low = parse_kiwoom_price(picked.get("low_pric"))
                        if nxt_cur > 0:
                            cur_prc = nxt_cur
                            high_pric = max(high_pric, nxt_high, nxt_cur)
                            if nxt_low > 0:
                                low_pric = nxt_low
                            nxt_flu = str(picked.get("flu_rt") or "").strip()
                            if nxt_flu:
                                flu_rt = nxt_flu
                            nxt_tm = str(picked.get("cntr_tm") or "").strip()
                            if nxt_tm:
                                raw_tm = nxt_tm
                            quote_exchange = "NXT"
            except Exception:
                pass

        quote_time = (
            f"{raw_tm[0:2]}:{raw_tm[2:4]}:{raw_tm[4:6]}"
            if len(raw_tm) == 6 and raw_tm.isdigit()
            else (raw_tm or "-")
        )
        return QuoteInfo(
            code=code,
            name=name,
            current_price=cur_prc,
            high_price=high_pric,
            low_price=low_pric,
            prev_close=prev_close_val if prev_close_val > 0 else None,
            change_rate=flu_rt,
            quote_time=quote_time,
            exchange=quote_exchange,
        )

    def fetch_daily_candles(
        self,
        code: str,
        today_yyyymmdd: str,
        *,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        cache_key = (code, today_yyyymmdd)
        if not force_refresh and cache_key in self._daily_cache:
            return self._daily_cache[cache_key]
        data = run_kiwoomcli(
            [
                "domestic",
                "candles",
                "daily",
                "--code",
                code,
                "--date",
                today_yyyymmdd,
                "--adjusted",
                "1",
                "--pages",
                "1",
                "--profile",
                ALLOWED_PROFILE,
                "--format",
                "json",
            ],
            expect_json=True,
        )
        rows = data.get("stk_dt_pole_chart_qry") or []
        if isinstance(rows, list):
            self._daily_cache[cache_key] = rows
            return rows
        return []

    def fetch_holding_info(self, code: str) -> tuple[int, float]:
        data = run_kiwoomcli(
            [
                "domestic",
                "accounts",
                "holdings",
                "--basis",
                "total",
                "--exchange",
                EXCHANGE,
                "--profile",
                ALLOWED_PROFILE,
                "--pages",
                "0",
                "--format",
                "json",
            ],
            expect_json=True,
        )
        items = data.get("acnt_evlt_remn_indv_tot") or []
        for item in items:
            if isinstance(item, dict) and normalize_stock_code(item.get("stk_cd")) == code:
                qty = parse_kiwoom_int(item.get("rmnd_qty"))
                avg = parse_kiwoom_float(item.get("pur_pric"))
                return qty, avg
        return 0, 0.0

    def send_market_order(
        self,
        side: str,
        code: str,
        qty: int,
        *,
        current_price: int = 0,
        session_info: MarketSessionInfo | None = None,
    ) -> dict[str, Any]:
        if side not in ("buy", "sell"):
            raise KiwoomCLIError(f"허용되지 않은 주문 구분입니다: {side}")
        if not isinstance(qty, int) or qty <= 0:
            raise KiwoomCLIError(f"주문 수량은 1주 이상이어야 합니다: {qty}")

        sess = session_info or get_market_session(now_kst(), ACTIVE_MODE, nxt_enabled=NXT_ENABLED)
        exchange_arg = sess.exchange if sess.is_nxt else EXCHANGE
        order_type_arg = "market"
        limit_price: int | None = None

        # NXT 프리/애프터마켓 시간대(실전 모드)에서는 슬리피지 방지를 위해 현재가 ±1.5% 여유 지정가(KRX 호가 단위 보정) 사용
        if sess.is_nxt and current_price > 0:
            order_type_arg = "limit"
            limit_price = calculate_nxt_limit_price(side, current_price)
            if limit_price <= 0:
                raise KiwoomCLIError(f"NXT 지정가 산출 실패: current_price={current_price}")
            log(
                f"[NXT 여유 지정가 ±{NXT_LIMIT_BUFFER_RATE*100:.1f}%] {code} {side.upper()} "
                f"지정가={limit_price:,}원 (현재가 {current_price:,}원 / {sess.label})",
                level="TRADE",
            )

        args = [
            "domestic",
            "orders",
            side,
            "--exchange",
            exchange_arg,
            "--code",
            code,
            "--qty",
            str(qty),
            "--order-type",
            order_type_arg,
            "--profile",
            ALLOWED_PROFILE,
            "--format",
            "json",
        ]
        if limit_price is not None:
            args.extend(["--price", str(limit_price)])
        if not TEST_MODE:
            args.append("--confirm")
        return run_kiwoomcli(args, expect_json=True)

    def ensure_stock_state(self, item: WatchItem) -> StockState:
        zone = str(item.zone or "J").upper()
        skey = make_state_key(item.code, zone)
        existing = self.states.get(skey)
        if existing is None or existing.confirmed_date != item.confirmed_date:
            st = StockState(
                code=item.code,
                name=item.name,
                confirmed_date=item.confirmed_date,
                active=item.active,
                zone=zone,
            )
            if zone == "N" and item.ref_high > 0:
                st.ref_high = int(item.ref_high)
                st.ref_high_locked = bool(item.ref_high_locked)
                st.n1_price, st.n2_price, st.n3_price, st.n4_price = calculate_nzone_levels(st.ref_high)
                st.entry_b3 = st.n4_price
            self.states[skey] = st
            self.persist()
            return st
        existing.name = item.name
        existing.zone = zone
        if zone == "N" and existing.ref_high <= 0 and item.ref_high > 0:
            existing.ref_high = int(item.ref_high)
            existing.ref_high_locked = bool(item.ref_high_locked)
            existing.n1_price, existing.n2_price, existing.n3_price, existing.n4_price = calculate_nzone_levels(existing.ref_high)
            existing.entry_b3 = existing.n4_price
            self.persist()
        if not item.active and existing.active:
            existing.active = False
            existing.closed_reason = existing.closed_reason or "관심종목 파일에서 비활성화됨"
        return existing

    def delete_expired_stock(self, state: StockState, reason: str) -> None:
        """만료된 미보유 종목(또는 보유 0주 도달 종목)을 해당 존 관심종목과 상태 파일에서 자동 삭제합니다."""
        code = state.code
        name = state.name
        zone = str(state.zone or "J").upper()
        skey = make_state_key(code, zone)
        removed_watch = remove_from_watchlist(code, zone=zone)
        self.states.pop(skey, None)
        self.persist()
        wl_name = NZONE_WATCHLIST_FILE_NAME if zone == "N" else WATCHLIST_FILE_NAME
        log(
            f"[{zone}존][기간 만료 삭제] {name}({code}) {reason} -> "
            f"{wl_name}({'삭제 완료' if removed_watch else '이미 없음'}) 및 "
            f"{get_active_state_path().name} 정리 완료",
            level="TRADE",
        )

    def _check_idle_ma20_auto_delete(
        self,
        state: StockState,
        elapsed_days: int,
        current_price_abs: int,
        today_str: str,
        today_yyyymmdd: str,
        current_dt: datetime,
    ) -> bool:
        """
        미보유(대기 중) 종목의 장 마감 기준(15:15~15:20) 일봉 20선 이탈 시 관심종목 자동 삭제.
        - 오늘 막 스캔되어 익일 시작 예정인 '감시대기'(elapsed_days <= 0) 종목은 제외.
        - 보유 중(holding_qty > 0) 종목은 기존 20선 이탈 전량 청산 규칙 유지.
        """
        if state.holding_qty > 0 or not state.active or elapsed_days <= 0 or current_price_abs <= 0:
            return False
        cur_time = current_dt.time()
        if not (MA20_CHECK_START <= cur_time <= MA20_CHECK_END):
            return False
        if state.ma20_checked_date == today_str:
            return False

        zone = str(state.zone or "J").upper()
        zone_label = f"[{zone}존]"
        try:
            fresh_daily = self.fetch_daily_candles(state.code, today_yyyymmdd, force_refresh=True)
            ma20 = calculate_ma20_with_live_price(fresh_daily, current_price_abs, today_yyyymmdd)
        except KiwoomCLIError as exc:
            log(f"{zone_label}[20일선 점검 오류(대기)] {state.name}({state.code}): {exc.korean_message}", level="ERROR")
            return False

        state.ma20_checked_date = today_str
        if ma20 is None:
            self.persist()
            return False

        log(
            f"{zone_label}[20일선 점검(대기)] {state.name}({state.code}) 현재가 {current_price_abs:,}원 vs "
            f"20일선 {ma20:,.0f}원"
        )
        if Decimal(current_price_abs) < ma20:
            skey = make_state_key(state.code, zone)
            code = state.code
            name = state.name
            state.active = False
            state.close_reason = "20선이탈"
            state.closed_reason = f"대기 종목 일봉 20선({ma20:,.0f}원) 이탈 자동 삭제"
            remove_from_watchlist(code, zone=zone)
            self.states.pop(skey, None)
            if zone == "N":
                self._nzone_eligible_map.pop(code, None)
            else:
                self._eligible_map.pop(code, None)
            self.persist()
            log(
                f"[20선이탈-자동삭제] {zone_label} {name}({code}): "
                f"현재가({current_price_abs:,}원) < 20MA({ma20:,.0f}원) -> 대기 종목 자동 삭제",
                level="TRADE",
            )
            notify_telegram(
                f"🗑️ [20선이탈-자동삭제] {zone_label} {name}({code})\n"
                f"• 현재가({current_price_abs:,}원) < 20MA({ma20:,.0f}원)\n"
                f"• 미보유 대기 종목 관심목록에서 자동 삭제 완료"
            )
            return True

        self.persist()
        return False

    def close_stock(
        self,
        state: StockState,
        reason: str,
        *,
        close_category: str = "청산",
    ) -> None:
        """
        매수 후 전량 청산(보유 수량 0주) 시 3영업일 만료 전이라도 해당 존 관심목록과 상태에서 즉시 자동 삭제합니다.
        - TEST_MODE=True: 실제 삭제하지 않고 `[TEST] 매매 완료 자동 삭제 예정` 로그만 출력 (종료 실현손익 보존)
        - TEST_MODE=False: 관심목록 및 상태에서 즉시 삭제 후 `[매매 완료 자동 삭제]` 기록
        """
        code = state.code
        name = state.name
        zone = str(state.zone or "J").upper()
        skey = make_state_key(code, zone)
        state.active = False
        state.close_reason = normalize_close_reason(close_category, reason, zone=zone)
        state.closed_reason = f"{close_category}({reason})"
        cost_base = (
            state.invested_amount
            if state.invested_amount > 0
            else (state.avg_price * max(state.total_bought_qty, 0))
        )
        if cost_base > 0:
            state.realized_pnl_pct = round((float(state.realized_pnl) / float(cost_base)) * 100.0, 2)

        if TEST_MODE:
            self.persist()
            log(
                f"[TEST][{zone}존] 매매 완료 자동 삭제 예정 | {name}({code}) | "
                f"사유: {state.close_reason}({reason}) | 누적 실현손익: {state.realized_pnl:+,}원 ({state.realized_pnl_pct:+.2f}%) → "
                f"TEST_MODE=True이므로 관심목록/상태 실제 삭제 생략",
                level="TRADE",
            )
            return

        removed_watch = remove_from_watchlist(code, zone=zone)
        self.states.pop(skey, None)
        self.persist()
        log(
            f"[{zone}존][매매 완료 자동 삭제] {name}({code}) | 사유: {state.close_reason}({reason}) | "
            f"누적 실현손익: {state.realized_pnl:+,}원 ({state.realized_pnl_pct:+.2f}%) → "
            f"관심목록에서 제거됨 ({'watchlist 삭제 완료' if removed_watch else 'watchlist 이미 없음'}, "
            f"상태 정리 완료)",
            level="TRADE",
        )

    def classify_watchlist_eligibility(
        self,
        watchlist: list[WatchItem],
        today_date: date,
    ) -> tuple[list[tuple[WatchItem, int]], list[tuple[WatchItem, int]], list[WatchItem], int]:
        """
        활성 종목을 영업일 기준(주말 토·일 제외, 감시 3영업일)으로 분류합니다.
        - eligible_buy: 오늘 신규 매수 및 매도 감시 대상 [(item, elapsed_bdays), ...] (예산 배분 N 산정 대상)
        - hold_only: 3영업일 만료되었으나 보유 수량 > 0이라 신규 매수만 차단하고 익절/손절/20선 감시 유지 [(item, elapsed_bdays), ...]
        - scheduled_next: 확정일 당일 또는 이전이라 다음 영업일부터 감시 시작 예정 [item, ...]
        - deleted_count: 이번 점검에서 만료로 자동 삭제된 미보유 종목 수
        """
        eligible_buy: list[tuple[WatchItem, int]] = []
        hold_only: list[tuple[WatchItem, int]] = []
        scheduled_next: list[WatchItem] = []
        deleted_count = 0

        for item in watchlist:
            if not item.active:
                continue
            state = self.ensure_stock_state(item)
            if not state.active:
                continue

            elapsed_bdays = count_elapsed_business_days(item.confirmed_date, today_date)
            start_dt, last_dt, expire_dt = get_watch_schedule(item.confirmed_date)

            if elapsed_bdays <= 0:
                scheduled_next.append(item)
                continue

            if elapsed_bdays > MAX_WATCH_BUSINESS_DAYS:
                if state.holding_qty <= 0:
                    self.delete_expired_stock(
                        state,
                        f"확정일 {item.confirmed_date} 기준 {MAX_WATCH_BUSINESS_DAYS}영업일 감시 만료"
                        f"(감시 {format_date_kr(start_dt)}~{format_date_kr(last_dt)}, "
                        f"삭제예정일 {format_date_kr(expire_dt)}) 및 미보유 상태",
                    )
                    deleted_count += 1
                else:
                    if not state.expired_hold_only:
                        state.expired_hold_only = True
                        self.persist()
                        log(
                            f"[기간 만료 - 보유 유지] {state.name}({state.code}) {MAX_WATCH_BUSINESS_DAYS}영업일 만료"
                            f"(삭제예정일 {format_date_kr(expire_dt)})이나 현재 {state.holding_qty}주 보유 중 -> "
                            f"신규 매수(J1·J2)만 차단하고 익절·손절·20선 감시를 유지합니다. "
                            f"(보유 0주 도달 시 자동 삭제)",
                            level="WARN",
                        )
                    hold_only.append((item, elapsed_bdays))
            else:
                eligible_buy.append((item, elapsed_bdays))

        return eligible_buy, hold_only, scheduled_next, deleted_count

    def resolve_total_deposit(self) -> tuple[int | None, str]:
        """모의계좌 예수금을 조회하며, 실패 시 FALLBACK_TOTAL_CASH 설정에 따라 안전하게 처리합니다."""
        try:
            deposit, source = self.fetch_available_cash()
            self.buy_halted_reason = ""
            return deposit, source
        except KiwoomCLIError as exc:
            if FALLBACK_TOTAL_CASH is not None and FALLBACK_TOTAL_CASH > 0:
                self.buy_halted_reason = ""
                log(
                    f"[예산 배분 경고] 모의계좌 예수금 조회 실패({exc.korean_message}) -> "
                    f"FALLBACK_TOTAL_CASH({FALLBACK_TOTAL_CASH:,}원)로 대체합니다.",
                    level="WARN",
                )
                return FALLBACK_TOTAL_CASH, "FALLBACK_TOTAL_CASH"

            self.buy_halted_reason = (
                f"모의계좌 예수금 조회 실패 및 FALLBACK_TOTAL_CASH 미설정(None): {exc.korean_message}"
            )
            log(
                f"[매수 중단] 모의계좌 예수금 조회 실패({exc.korean_message}) 및 "
                f"FALLBACK_TOTAL_CASH=None 이므로 안전을 위해 신규 매수를 중단합니다. "
                f"(보유 중인 종목의 익절·손절·20선 청산 감시는 유지됩니다.)",
                level="ERROR",
            )
            return None, ""

    def ensure_daily_allocation(
        self,
        eligible_today: list[tuple[WatchItem, int]],
        scheduled_next: list[WatchItem],
        today_str: str,
        *,
        is_startup: bool = False,
        expired_deleted_count: int = 0,
    ) -> None:
        """
        예비비 5% 제외 + 95% 4등분 선착순 통합 4슬롯(종목당 23.75% 고정) 당일 예산을 확정·잠금합니다.
        - TEST_MODE=True(연습 모드): 실계좌 예수금 대신 전용 가상 기준 자금 10,000,000원(1,000만 원)으로
          95% ÷ 4 (1슬롯 2,375,000원 / J1 45% 1,068,750원 / J2 45% 1,068,750원) 배분을 계산하고
          별도 상태 파일(fzone_state_test.json)에 완전 분리 저장합니다.
        - TEST_MODE=False(실제 주문 모드): 실제 계좌의 주문가능 예수금 + 실전 보유 매입금액으로 계산하고
          fzone_state.json에 저장합니다. (연습 모드 가상 데이터와 절대 섞이지 않음)
        """
        eligible_codes = [item.code for item, _ in eligible_today]
        held_buy_amt = self.get_bot_held_buy_amount()
        alloc_profile = f"{ALLOWED_PROFILE}(TEST)" if TEST_MODE else ALLOWED_PROFILE

        if not eligible_codes:
            if is_startup and scheduled_next:
                if TEST_MODE:
                    base_capital = TEST_VIRTUAL_CAPITAL_KRW
                    orderable_dep = max(0, TEST_VIRTUAL_CAPITAL_KRW - held_buy_amt)
                    source = f"TEST_MODE:가상기준자금({TEST_VIRTUAL_CAPITAL_KRW:,}원)"
                else:
                    orderable_dep, source = self.resolve_total_deposit()
                    if orderable_dep is None:
                        return
                    base_capital = orderable_dep + held_buy_amt
                preview_codes = [item.code for item in scheduled_next]
                preview_alloc = compute_daily_allocation(
                    allocation_date=today_str,
                    total_deposit=base_capital,
                    active_codes=preview_codes,
                    source=source,
                    orderable_deposit=orderable_dep,
                    held_buy_amount=held_buy_amt,
                    profile=alloc_profile,
                    max_slots=MAX_BUY_SLOTS,
                )
                log(
                    format_allocation_log(
                        preview_alloc,
                        prefix="[TEST 가상 예산 배분]" if TEST_MODE else "[예산 배분]",
                    ),
                    level="BUDGET",
                )
                names = ", ".join(f"{it.name}({it.code})" for it in scheduled_next)
                log(
                    f"[예산 배분 안내] 위 {len(scheduled_next)}개({names}) 종목은 확정일 당일이므로 "
                    f"다음 영업일 장 시작 시 선착순 {MAX_BUY_SLOTS}슬롯 배분이 자동 잠금 적용됩니다."
                )
            return

        has_today_lock = (
            self.allocation is not None
            and self.allocation.date == today_str
            and self.allocation.stock_budget > 0
            and str(self.allocation.profile or "") == alloc_profile
            and int(self.allocation.max_slots or 0) == MAX_BUY_SLOTS
            and abs(float(self.allocation.usable_cash_ratio or 0.0) - USABLE_CASH_RATIO) < 0.001
            and (
                (not TEST_MODE)
                or int(self.allocation.total_deposit or 0) == TEST_VIRTUAL_CAPITAL_KRW
            )
        )

        should_recalculate = (not has_today_lock) or self.rebalance_requested

        if not should_recalculate:
            assert self.allocation is not None
            changed_meta = False
            if sorted(self.allocation.active_codes) != sorted(eligible_codes):
                self.allocation.active_codes = list(eligible_codes)
                self.allocation.active_count = len(eligible_codes)
                changed_meta = True

            # 실전 한도(real_max_per_stock_krw) 변경 시 1슬롯 예산 재반영 (TEST_MODE에서는 가상 237.5만원 그대로 적용)
            raw_slot = int(Decimal(self.allocation.usable_total) // Decimal(MAX_BUY_SLOTS))
            expected_budget = (
                min(raw_slot, REAL_MAX_PER_STOCK_KRW)
                if (ACTIVE_MODE == "real" and (not TEST_MODE) and REAL_MAX_PER_STOCK_KRW > 0)
                else raw_slot
            )
            expected_b1 = int(Decimal(expected_budget) * Decimal(str(BUY_WEIGHTS["B1"])))
            expected_b2 = int(Decimal(expected_budget) * Decimal(str(BUY_WEIGHTS["B2"])))
            expected_res = max(0, expected_budget - expected_b1 - expected_b2)
            if (
                self.allocation.stock_budget != expected_budget
                or self.allocation.b1_budget != expected_b1
                or self.allocation.b2_budget != expected_b2
                or self.allocation.reserve_budget != expected_res
            ):
                self.allocation.stock_budget = expected_budget
                self.allocation.b1_budget = expected_b1
                self.allocation.b2_budget = expected_b2
                self.allocation.reserve_budget = expected_res
                changed_meta = True

            if changed_meta:
                self.persist()
            if is_startup:
                log(
                    format_allocation_log(
                        self.allocation,
                        prefix="[TEST 가상 예산 배분(당일 잠금 유지)]" if TEST_MODE else "[예산 배분(당일 잠금 유지)]",
                    ),
                    level="BUDGET",
                )
            return

        if TEST_MODE:
            base_capital = TEST_VIRTUAL_CAPITAL_KRW
            orderable_dep = max(0, TEST_VIRTUAL_CAPITAL_KRW - held_buy_amt)
            source = f"TEST_MODE:가상기준자금({TEST_VIRTUAL_CAPITAL_KRW:,}원)"
            self.buy_halted_reason = ""
        else:
            orderable_dep, source = self.resolve_total_deposit()
            if orderable_dep is None:
                return
            base_capital = orderable_dep + held_buy_amt

        new_alloc = compute_daily_allocation(
            allocation_date=today_str,
            total_deposit=base_capital,
            active_codes=eligible_codes,
            source=source,
            orderable_deposit=orderable_dep,
            held_buy_amount=held_buy_amt,
            profile=alloc_profile,
            max_slots=MAX_BUY_SLOTS,
        )
        self.allocation = new_alloc
        self.rebalance_requested = False
        self.persist()
        log(
            format_allocation_log(
                new_alloc,
                prefix="[TEST 가상 예산 배분]" if TEST_MODE else "[예산 배분]",
            ),
            level="BUDGET",
        )

    def get_stage_budget(self, stage: str) -> tuple[int, int]:
        """잠긴 당일 배분에서 (종목당 총 슬롯 예산, 해당 단계 J1/J2 또는 N1/N2/N3 배정 예산)을 반환합니다.
        실행 중 사용자 설정 max_slots가 변경되면 즉시 새 슬롯 수 기준으로 재산출합니다."""
        if self.allocation is None or self.allocation.usable_total <= 0:
            return 0, 0
        if int(self.allocation.max_slots or 0) != MAX_BUY_SLOTS:
            raw_slot = int(Decimal(self.allocation.usable_total) // Decimal(MAX_BUY_SLOTS))
            sb = (
                min(raw_slot, REAL_MAX_PER_STOCK_KRW)
                if (ACTIVE_MODE == "real" and (not TEST_MODE) and REAL_MAX_PER_STOCK_KRW > 0)
                else raw_slot
            )
            self.allocation.max_slots = MAX_BUY_SLOTS
            self.allocation.stock_budget = sb
            self.allocation.b1_budget = int(Decimal(sb) * Decimal(str(BUY_WEIGHTS["B1"])))
            self.allocation.b2_budget = int(Decimal(sb) * Decimal(str(BUY_WEIGHTS["B2"])))
            self.allocation.reserve_budget = max(0, sb - self.allocation.b1_budget - self.allocation.b2_budget)
            self.persist()
        sb = self.allocation.stock_budget
        if sb <= 0:
            return 0, 0
        if stage in NZONE_BUY_WEIGHTS:
            return sb, int(Decimal(sb) * Decimal(str(NZONE_BUY_WEIGHTS[stage])))
        stage_map = {
            "B1": self.allocation.b1_budget,
            "B2": self.allocation.b2_budget,
        }
        return sb, stage_map.get(stage, 0)

    def is_buy_cooldown_active(self, state: StockState, current_dt: datetime) -> tuple[bool, int]:
        """같은 종목 단계별 매수 사이 최소 쿨다운(60초) 잔여 여부를 반환합니다."""
        last_dt = parse_iso_datetime(state.last_buy_at)
        if last_dt is None:
            return False, 0
        elapsed = (current_dt - last_dt).total_seconds()
        if elapsed < BUY_STAGE_COOLDOWN_SECONDS:
            remaining = max(1, int(BUY_STAGE_COOLDOWN_SECONDS - elapsed + 0.999))
            return True, remaining
        return False, 0

    def execute_buy_stage(
        self,
        state: StockState,
        stage: str,
        quote: QuoteInfo,
        current_dt: datetime | None = None,
        *,
        is_pyramid: bool = False,
        pyramid_target_price: int = 0,
    ) -> bool:
        """
        J존(J1 45% / J2 45%) 및 N존(N1 33% / N2 33% / N3 34%) 분할 매수를 선착순 통합 4슬롯(95% ÷ 4 · 종목당 23.75%) 고정 예산 기준으로 실행합니다.
        - 신규 진입(J1 또는 N1, 미보유 상태): J존·N존 통합 최대 4슬롯 제한 + 원자적 슬롯 예약(_slot_lock) 적용.
        - 보유 종목 추가 매수(J2 또는 N2/N3): 기존 슬롯 내 추가 매수이므로 3/3 만석이어도 정상 허용.
        - 매수 직전 실제 주문가능 예수금에서 예비비 5% 유보 후 가용액을 초과하지 않도록 안전 가드 적용.
        """
        is_nzone = stage in NZONE_BUY_WEIGHTS or str(state.zone or "J").upper() == "N"
        if is_nzone:
            if stage not in NZONE_BUY_WEIGHTS:
                return False
            weight = NZONE_BUY_WEIGHTS[stage]
            done_attr = {"N1": "b1_done", "N2": "b2_done", "N3": "b3_done"}[stage]
            stage_label = stage
            zone_tag = "[N존]"
            is_pyramid_b2 = False
        else:
            if stage not in BUY_WEIGHTS:
                return False
            weight = BUY_WEIGHTS[stage]
            done_attr = f"{stage.lower()}_done"
            is_pyramid_b2 = (stage == "B2" and is_pyramid)
            stage_label = "J2불타기" if is_pyramid_b2 else {"B1": "J1", "B2": "J2", "B3": "J3"}.get(stage, stage)
            zone_tag = "[J존]"

        if getattr(state, done_attr):
            return False

        eff_dt = current_dt or now_kst()
        today_str = eff_dt.strftime("%Y-%m-%d")
        if is_nzone:
            target_price = {"N1": state.n1_price, "N2": state.n2_price, "N3": state.n3_price}[stage]
        elif is_pyramid_b2:
            b1_ref_val = state.b1_fill_price if state.b1_fill_price > 0 else (state.avg_price if state.avg_price > 0 else float(state.last_buy_price))
            target_price = pyramid_target_price if pyramid_target_price > 0 else int(round(b1_ref_val * PYRAMID_TRIGGER_RATE))
        else:
            target_price = state.b1_price if stage == "B1" else state.b2_price
        skey = make_state_key(state.code, "N" if is_nzone else "J")
        skip_log_key = (skey, stage_label, int(target_price), today_str)

        if self.buy_halted_reason:
            if skip_log_key not in self._buy_skip_logged:
                self._buy_skip_logged.add(skip_log_key)
                log(
                    f"{zone_tag}[매수 중단 상태] {state.name}({state.code}) {stage_label} 매수 건너뜀 | 사유: {self.buy_halted_reason}",
                    level="WARN",
                )
            self._notify_test_signal_once(
                state.code,
                state.name,
                f"{zone_tag} {stage_label}",
                current_price=quote.current_price,
                target_price=target_price,
                today_str=today_str,
                detail=f"매수 중단 상태({self.buy_halted_reason}) — 실제 주문 생략",
            )
            return False

        # 1) 선착순 통합 max_slots 제한 (J존 + N존 공유, 1차 신규 진입 J1/N1 시에만 슬롯 카운트 적용)
        #    * 보유 종목 수보다 적은 슬롯 수로 축소된 경우에도 기존 보유분은 강제 매도하지 않고 신규 진입만 차단
        is_new_slot_entry = (stage in ("B1", "N1") and state.holding_qty <= 0)
        slot_reserved = False
        if is_new_slot_entry:
            with self._slot_lock:
                occupied = self.get_occupied_slot_codes()
                if len(occupied) < MAX_BUY_SLOTS:
                    self._slot_full_logged.clear()
                if skey not in occupied and len(occupied) >= MAX_BUY_SLOTS:
                    if skey not in self._slot_full_logged:
                        self._slot_full_logged.add(skey)
                        log(
                            f"{zone_tag}[슬롯마감] 통합 {len(occupied)}/{MAX_BUY_SLOTS} 만석으로 신규 진입 스킵 "
                            f"({state.name}({state.code}) {stage_label})",
                            level="WARN",
                        )
                    self._notify_test_signal_once(
                        state.code,
                        state.name,
                        f"{zone_tag} {stage_label}",
                        current_price=quote.current_price,
                        target_price=target_price,
                        today_str=today_str,
                        detail=f"통합 {len(occupied)}/{MAX_BUY_SLOTS} 만석 — 신규 진입 생략",
                    )
                    return False
                self._buying_slots.add(skey)
                slot_reserved = True

        try:
            stock_budget, stage_budget = self.get_stage_budget(stage)
            # 실전(real) 모드 1종목 최대 매수 한도: 실제 주문(TEST_MODE=False) 시에만 적용
            if ACTIVE_MODE == "real" and (not TEST_MODE) and REAL_MAX_PER_STOCK_KRW > 0:
                if quote.current_price > REAL_MAX_PER_STOCK_KRW:
                    if skip_log_key not in self._buy_skip_logged:
                        self._buy_skip_logged.add(skip_log_key)
                        log(
                            f"{zone_tag}[실전 한도 초과 매수 스킵] {state.name}({state.code}) {stage_label} "
                            f"1주 가격({quote.current_price:,}원) > 실전 1종목 최대 매수 한도({REAL_MAX_PER_STOCK_KRW:,}원) -> 실전 매수 건너뜀",
                            level="WARN",
                        )
                    self._notify_test_signal_once(
                        state.code,
                        state.name,
                        f"{zone_tag} {stage_label}",
                        current_price=quote.current_price,
                        target_price=target_price,
                        today_str=today_str,
                        detail=f"1주 가격({quote.current_price:,}원) > 실전 한도({REAL_MAX_PER_STOCK_KRW:,}원) — 실제 주문 생략",
                    )
                    return False
                if stock_budget > REAL_MAX_PER_STOCK_KRW:
                    stock_budget = REAL_MAX_PER_STOCK_KRW
                max_stage_cap = int(Decimal(stock_budget) * Decimal(str(weight)))
                stage_budget = min(stage_budget, max_stage_cap)

            if stock_budget <= 0 or stage_budget <= 0:
                if skip_log_key not in self._buy_skip_logged:
                    self._buy_skip_logged.add(skip_log_key)
                    log(
                        f"{zone_tag}[매수 보류] {state.name}({state.code}) {stage_label} 배정 예산이 0원입니다. 예산 배분 상태를 확인해 주세요.",
                        level="WARN",
                    )
                self._notify_test_signal_once(
                    state.code,
                    state.name,
                    f"{zone_tag} {stage_label}",
                    current_price=quote.current_price,
                    target_price=target_price,
                    today_str=today_str,
                    detail="배정 예산 0원 — 실제 주문 생략",
                )
                return False

            remaining_budget = max(0, int(stock_budget - state.invested_amount))
            effective_budget = min(stage_budget, remaining_budget)

            # 2) 실제 매수 주문 직전 계좌 예비비 5% 보호 안전 가드
            if self.allocation is not None and self.allocation.total_deposit > 0:
                reserve_floor = (
                    self.allocation.reserve_cash_amount
                    if self.allocation.reserve_cash_amount > 0
                    else int(Decimal(self.allocation.total_deposit) * Decimal(str(RESERVE_CASH_RATIO)))
                )
                live_cash: int | None = None
                if not TEST_MODE:
                    try:
                        live_cash, _ = self.fetch_available_cash()
                    except KiwoomCLIError as exc:
                        log(
                            f"{zone_tag}[예수금 안전가드 경고] {state.name}({state.code}) {stage_label} "
                            f"실시간 주문가능 예수금 재조회 실패(배정 예산 기준 진행): {exc.korean_message}",
                            level="WARN",
                        )
                else:
                    live_cash = max(0, self.allocation.total_deposit - self.get_bot_held_buy_amount())

                if live_cash is not None:
                    safe_available_cash = max(0, live_cash - reserve_floor)
                    if effective_budget > safe_available_cash:
                        reserve_pct_int = int(round(RESERVE_CASH_RATIO * 100))
                        log(
                            f"{zone_tag}[예수금 안전가드] {state.name}({state.code}) {stage_label} "
                            f"배정액({effective_budget:,}원) > 예비비 {reserve_pct_int}%({reserve_floor:,}원) 제외 가용 예수금({safe_available_cash:,}원) "
                            f"-> {safe_available_cash:,}원으로 자동 제한",
                            level="WARN",
                        )
                        effective_budget = safe_available_cash

            qty = int(effective_budget // quote.current_price)

            if qty <= 0:
                if skip_log_key not in self._buy_skip_logged:
                    self._buy_skip_logged.add(skip_log_key)
                    if ACTIVE_MODE == "real" and (not TEST_MODE) and REAL_MAX_PER_STOCK_KRW > 0:
                        log(
                            f"{zone_tag}[실전 한도 초과 매수 스킵] {state.name}({state.code}) {stage_label} "
                            f"1주 가격({quote.current_price:,}원) > 단계 배정 한도({effective_budget:,}원 / 종목한도 {REAL_MAX_PER_STOCK_KRW:,}원) -> 매수 건너뜀",
                            level="WARN",
                        )
                    else:
                        log(
                            f"{zone_tag}[매수 불가] {state.name}({state.code}) {stage_label} 조건 충족(현재가 {quote.current_price:,}원)이나 "
                            f"가용 배정 예산({effective_budget:,}원)으로 1주도 매수할 수 없어 건너뜁니다.",
                            level="WARN",
                        )
                self._notify_test_signal_once(
                    state.code,
                    state.name,
                    f"{zone_tag} {stage_label}",
                    current_price=quote.current_price,
                    target_price=target_price,
                    today_str=today_str,
                    detail=f"배정 예산({effective_budget:,}원) < 1주 가격({quote.current_price:,}원) — 실제 주문 생략",
                )
                return False

            sess_info = get_market_session(eff_dt, ACTIVE_MODE, nxt_enabled=NXT_ENABLED)
            if sess_info.is_nxt and state.code in self._nxt_excluded_codes:
                return False
            order_style = "NXT 여유지정가" if sess_info.is_nxt else "시장가"
            mode_tag = "[TEST_MODE 실제주문생략]" if TEST_MODE else ("[실전주문 실제전송]" if ACTIVE_MODE == "real" else "[모의주문 실제전송]")
            log(
                f"{mode_tag} {zone_tag}[{stage_label} 매수] {state.name}({state.code}) 현재가 {quote.current_price:,}원 | "
                f"비중 {weight * 100:.0f}% (배정 {effective_budget:,}원 / 슬롯예산 {stock_budget:,}원) -> {order_style} {qty}주 매수 시도",
                level="TRADE",
            )

            if TEST_MODE:
                result = {
                    "message": "TEST_MODE 실제 주문 생략 (가상 반영 및 텔레그램 알림 발송)",
                    "order": {
                        "side": "buy",
                        "zone": "N" if is_nzone else "J",
                        "code": state.code,
                        "qty": qty,
                        "price": quote.current_price,
                        "order_type": order_style,
                    },
                }
            else:
                try:
                    if sess_info.is_nxt:
                        result = self.send_market_order("buy", state.code, qty, current_price=quote.current_price, session_info=sess_info)
                    else:
                        result = self.send_market_order("buy", state.code, qty)
                except KiwoomCLIError as exc:
                    if sess_info.is_nxt and is_nxt_excluded_error(exc.korean_message + " " + exc.raw_detail):
                        self._nxt_excluded_codes.add(state.code)
                        log(
                            f"{zone_tag}[NXT 거래 제외 종목 주문 거부] {state.name}({state.code}) {stage_label} 매수 거부(봇 계속 실행) | "
                            f"상세 사유: {exc.korean_message}",
                            level="WARN",
                        )
                    else:
                        log(f"{zone_tag}[{stage_label} 매수 실패] {state.name}({state.code}): {exc.korean_message}", level="ERROR")
                        notify_telegram(
                            f"⚠️ {zone_tag} [주문 실패: {stage_label} 매수]\n"
                            f"• 종목: {state.name}({state.code})\n"
                            f"• 시도: {qty}주 (현재가 {quote.current_price:,}원)\n"
                            f"• 사유: {exc.korean_message}"
                        )
                    return False

            buy_ts = eff_dt.isoformat()
            prev_holding = state.holding_qty
            if is_nzone:
                tp1_r, tp2_r, tp3_r, tp1_l, tp2_l, tp3_l = NZONE_TP1_RATE, NZONE_TP2_RATE, NZONE_TP3_RATE, "+5%", "+6%", "+7%"
                sl_name = "N4"
            else:
                tp1_r, tp2_r, tp3_r, tp1_l, tp2_l, tp3_l = get_active_tp_rates()
                sl_name = "J3"

            if TEST_MODE:
                preview_msg = result.get("message", "")
                preview_order = result.get("order", {})
                log(
                    f"[TEST]{zone_tag} {'J2불타기 체결' if is_pyramid_b2 else '매수 조건 충족'} | {state.name}({state.code}) {stage_label} "
                    f"현재가 {quote.current_price:,}원 (목표가 {target_price:,}원) -> "
                    f"가상 {qty:,}주 매수 반영 (실제 주문 생략) | {preview_msg} | "
                    f"내용: {json.dumps(preview_order, ensure_ascii=False)}",
                    level="TRADE",
                )
                fill_price = float(quote.current_price)
                new_holding = prev_holding + qty
                state.avg_price = ((state.avg_price * prev_holding) + (fill_price * qty)) / new_holding
                state.holding_qty = new_holding
                state.total_bought_qty += qty
                state.invested_amount += fill_price * qty
                state.last_buy_price = quote.current_price
                state.last_buy_at = buy_ts
                if stage in ("B1", "N1"):
                    state.b1_fill_price = fill_price
                elif stage == "B2":
                    state.b2_type = "pyramid" if is_pyramid_b2 else "dip"
                if is_nzone:
                    state.entry_b3 = state.n4_price
                elif prev_holding == 0 or state.entry_b3 <= 0:
                    state.entry_b3 = state.b3_price
                setattr(state, done_attr, True)
                if self.allocation is not None:
                    self.allocation.buy_executed_today = True
                self.persist()
                locked_sl = state.n4_price if is_nzone else get_effective_stop_loss(state)
                used_slots = len(self.get_occupied_slot_codes())
                log(
                    f"[TEST_MODE {zone_tag} {stage_label} 가상 반영] {state.name}({state.code}) 슬롯 {used_slots}/{MAX_BUY_SLOTS} | "
                    f"누적매수 {state.total_bought_qty}주 | 보유 {state.holding_qty}주 | 평단가 {state.avg_price:,.0f}원 | "
                    f"고정손절선({sl_name})={locked_sl:,}원 | "
                    f"익절목표({tp1_l}/{tp2_l}/{tp3_l})={state.avg_price*tp1_r:,.0f} / "
                    f"{state.avg_price*tp2_r:,.0f} / {state.avg_price*tp3_r:,.0f}원 | "
                    f"누적투자금 {state.invested_amount:,.0f}원 / 슬롯예산 {stock_budget:,}원",
                    level="TRADE",
                )
                buy_amt = int(round(fill_price * qty))
                sig_label = f"{zone_tag} J2불타기 체결" if is_pyramid_b2 else f"{zone_tag} {stage_label} 매수 조건 충족"
                sig_icon = "🔥" if is_pyramid_b2 else ("🟣" if is_nzone else "🟢")
                self._notify_test_signal_once(
                    state.code,
                    state.name,
                    sig_label,
                    current_price=quote.current_price,
                    target_price=target_price,
                    today_str=today_str,
                    virtual_qty=qty,
                    detail=(
                        f"가상 매수금액 {buy_amt:,}원 | 슬롯 {used_slots}/{MAX_BUY_SLOTS} · "
                        f"보유 {state.holding_qty:,}주(합산평단 {state.avg_price:,.0f}원) · "
                        f"익절({tp1_l}/{tp2_l}/{tp3_l}) · 고정손절({sl_name}) {locked_sl:,}원"
                    ),
                    icon=sig_icon,
                )
                return True

            order_no = result.get("ord_no", "-")
            fill_price = float(quote.current_price)
            state.total_bought_qty += qty
            state.holding_qty = prev_holding + qty
            state.avg_price = ((state.avg_price * prev_holding) + (fill_price * qty)) / state.holding_qty
            state.invested_amount += fill_price * qty
            state.last_buy_price = quote.current_price
            state.last_buy_at = buy_ts
            if stage in ("B1", "N1"):
                state.b1_fill_price = fill_price
            elif stage == "B2":
                state.b2_type = "pyramid" if is_pyramid_b2 else "dip"
            if is_nzone:
                state.entry_b3 = state.n4_price
            elif prev_holding == 0 or state.entry_b3 <= 0:
                state.entry_b3 = state.b3_price
            setattr(state, done_attr, True)
            if self.allocation is not None:
                self.allocation.buy_executed_today = True

            time.sleep(2)
            try:
                real_qty, real_avg = self.fetch_holding_info(state.code)
                if real_qty > 0:
                    state.holding_qty = real_qty
                    if not state.tp1_done:
                        state.total_bought_qty = max(state.total_bought_qty, real_qty)
                if real_avg > 0:
                    state.avg_price = real_avg
                    if stage in ("B1", "N1"):
                        state.b1_fill_price = real_avg
            except KiwoomCLIError as exc:
                log(f"{zone_tag} 매수 후 계좌 평단가 동기화 실패(추정가 유지): {exc.korean_message}", level="WARN")

            self.persist()
            locked_sl = state.n4_price if is_nzone else get_effective_stop_loss(state)
            used_slots = len(self.get_occupied_slot_codes())
            log(
                f"{zone_tag}[{stage_label} 매수 완료] {state.name}({state.code}) 슬롯 {used_slots}/{MAX_BUY_SLOTS} | "
                f"주문번호={order_no} | 매수={qty}주 | 보유={state.holding_qty}주 | 평단가={state.avg_price:,.0f}원 | "
                f"고정손절선({sl_name})={locked_sl:,}원 | "
                f"익절목표({tp1_l}/{tp2_l}/{tp3_l})={state.avg_price*tp1_r:,.0f} / "
                f"{state.avg_price*tp2_r:,.0f} / {state.avg_price*tp3_r:,.0f}원",
                level="TRADE",
            )
            buy_amt = int(round(fill_price * qty))
            if is_pyramid_b2:
                notify_telegram(
                    f"🔥 {zone_tag} [J2불타기 체결] {state.name}({state.code}) (슬롯 {used_slots}/{MAX_BUY_SLOTS})\n"
                    f"• 1차 매수가 대비 +2.0% 도달 불타기 추가 매수 ({order_style})\n"
                    f"• 체결가: {int(round(fill_price)):,}원 | 수량: {qty:,}주 | 매수금액: {buy_amt:,}원\n"
                    f"• 보유: {state.holding_qty:,}주 (합산평단 {state.avg_price:,.0f}원) · 익절({tp1_l}/{tp2_l}/{tp3_l}) · 고정손절({sl_name}): {locked_sl:,}원"
                )
            else:
                b_icon = "🟣" if is_nzone else "🟢"
                notify_telegram(
                    f"{b_icon} {zone_tag} [{stage_label} 매수 체결] {state.name}({state.code}) (슬롯 {used_slots}/{MAX_BUY_SLOTS})\n"
                    f"• 체결가: {int(round(fill_price)):,}원 | 수량: {qty:,}주 ({order_style})\n"
                    f"• 매수금액: {buy_amt:,}원\n"
                    f"• 보유: {state.holding_qty:,}주 (평단 {state.avg_price:,.0f}원) · 익절({tp1_l}/{tp2_l}/{tp3_l}) · 고정손절({sl_name}): {locked_sl:,}원"
                )
            return True
        finally:
            if slot_reserved:
                with self._slot_lock:
                    self._buying_slots.discard(skey)

    def execute_sell(
        self,
        state: StockState,
        qty: int,
        label: str,
        quote: QuoteInfo,
        *,
        close_after: bool = False,
        tp_flag: str | None = None,
        close_category: str = "청산",
        target_price: int = 0,
        signal_key: str = "",
        current_dt: datetime | None = None,
    ) -> bool:
        if state.holding_qty <= 0:
            return False
        sell_qty = min(qty, state.holding_qty)
        if sell_qty <= 0:
            return False

        eff_dt = current_dt or now_kst()
        today_str = eff_dt.strftime("%Y-%m-%d")
        zone = str(state.zone or "J").upper()
        zone_tag = f"[{zone}존]"
        profit_pct = (
            (quote.current_price - state.avg_price) / state.avg_price * 100
            if state.avg_price > 0
            else 0.0
        )
        sess_info = get_market_session(eff_dt, ACTIVE_MODE, nxt_enabled=NXT_ENABLED)
        order_style = "NXT 여유지정가" if sess_info.is_nxt else "시장가"
        mode_tag = "[TEST_MODE 실제주문생략]" if TEST_MODE else ("[실전주문 실제전송]" if ACTIVE_MODE == "real" else "[모의주문 실제전송]")
        log(
            f"{mode_tag} {zone_tag}[{label}] {state.name}({state.code}) 현재가 {quote.current_price:,}원 "
            f"(평단가 {state.avg_price:,.0f}원 대비 {profit_pct:+.2f}%) -> {order_style} {sell_qty}주 매도 시도",
            level="TRADE",
        )

        if TEST_MODE:
            result = {
                "message": "TEST_MODE 실제 주문 생략 (가상 반영 및 텔레그램 알림 발송)",
                "order": {
                    "side": "sell",
                    "code": state.code,
                    "qty": sell_qty,
                    "price": quote.current_price,
                    "order_type": order_style,
                },
            }
        else:
            try:
                if sess_info.is_nxt:
                    result = self.send_market_order("sell", state.code, sell_qty, current_price=quote.current_price, session_info=sess_info)
                else:
                    result = self.send_market_order("sell", state.code, sell_qty)
            except KiwoomCLIError as exc:
                if sess_info.is_nxt and is_nxt_excluded_error(exc.korean_message + " " + exc.raw_detail):
                    log(
                        f"[NXT 거래 제외 종목 주문 거부] {state.name}({state.code}) [{label}] 매도 거부(정규장 재시도, 봇 계속 실행) | "
                        f"상세 사유: {exc.korean_message}",
                        level="WARN",
                    )
                else:
                    log(f"[{label} 실패] {state.name}({state.code}): {exc.korean_message}", level="ERROR")
                    notify_telegram(
                        f"⚠️ [주문 실패: {label}]\n"
                        f"• 종목: {state.name}({state.code})\n"
                        f"• 시도: {sell_qty}주 (현재가 {quote.current_price:,}원)\n"
                        f"• 사유: {exc.korean_message}"
                    )
                return False

        if TEST_MODE:
            preview_msg = result.get("message", "")
            preview_order = result.get("order", {})
            log(
                f"[TEST_MODE {label} 미리보기] {preview_msg} | "
                f"내용: {json.dumps(preview_order, ensure_ascii=False)}",
                level="TRADE",
            )
        else:
            order_no = result.get("ord_no", "-")
            log(
                f"[{label} 완료] {state.name}({state.code}) 주문번호={order_no} | "
                f"매도={sell_qty}주 | 추정수익률={profit_pct:+.2f}%",
                level="TRADE",
            )

        if tp_flag:
            setattr(state, tp_flag, True)
            tp_stage_map = {"tp1_done": 1, "tp2_done": 2, "tp3_done": 3}
            if tp_flag in tp_stage_map:
                state.tp_stage = max(state.tp_stage, tp_stage_map[tp_flag])

        est_pnl = int(round((quote.current_price - state.avg_price) * sell_qty)) if state.avg_price > 0 else 0
        state.realized_pnl = int(state.realized_pnl or 0) + est_pnl
        cost_base = (
            state.invested_amount
            if state.invested_amount > 0
            else (state.avg_price * max(state.total_bought_qty, sell_qty))
        )
        if cost_base > 0:
            state.realized_pnl_pct = round((float(state.realized_pnl) / float(cost_base)) * 100.0, 2)
        state.holding_qty = max(0, state.holding_qty - sell_qty)
        self.persist()

        icon_map = {"익절": "💰", "본절청산": "🛡️", "손절": "🔴", "20선이탈": "📉"}
        icon = icon_map.get(close_category, "📤")
        if TEST_MODE:
            raw_sig = signal_key or close_category
            eff_sig = raw_sig if raw_sig.startswith("[") else f"{zone_tag} {raw_sig}"
            eff_target = target_price if target_price > 0 else quote.current_price
            self._notify_test_signal_once(
                state.code,
                state.name,
                eff_sig,
                current_price=quote.current_price,
                target_price=eff_target,
                today_str=today_str,
                virtual_qty=sell_qty,
                detail=(
                    f"{label} | 추정손익 {est_pnl:+,}원 ({profit_pct:+.2f}%) · 잔여 {state.holding_qty:,}주"
                ),
                icon=icon,
            )
        else:
            notify_telegram(
                f"{icon} {zone_tag} [{close_category} 체결] {state.name}({state.code})\n"
                f"• 사유: {label}\n"
                f"• 매도가: {quote.current_price:,}원 | 수량: {sell_qty:,}주\n"
                f"• 추정손익: {est_pnl:+,}원 ({profit_pct:+.2f}%)\n"
                f"• 잔여수량: {state.holding_qty:,}주"
            )

        if close_after or state.holding_qty <= 0:
            self.close_stock(state, label, close_category=close_category)
            with self._slot_lock:
                occ_cnt = len(self.get_occupied_slot_codes())
                if occ_cnt < MAX_BUY_SLOTS:
                    self._slot_full_logged.clear()
                    log(
                        f"[슬롯회전] {state.name}({state.code}) 전량 청산 완료 -> "
                        f"현재 매수 슬롯 {occ_cnt}/{MAX_BUY_SLOTS} (신규 J1/N1 선착순 진입 가능)",
                        level="INFO",
                    )
        return True

    def process_eligible_stock(
        self,
        item: WatchItem,
        elapsed_days: int,
        current_dt: datetime,
    ) -> float:
        """오늘 매매 대상인 단일 종목에 대해 1회 REST 시세 조회 후 매매 판단을 실행합니다 (--once 및 테스트 호환)."""
        with self._state_lock:
            state = self.ensure_stock_state(item)
            if not state.active:
                return 0.0

        # 1) 종목별 최소 호출 간격(1.2초) 준수 후 실시간 현재가 및 당일 고가 조회
        self._wait_stock_call_interval()
        try:
            quote = self.fetch_price(state.code, state.name)
            self._last_quote_call_monotonic = time.monotonic()
            self._consecutive_429 = 0
        except KiwoomCLIError as exc:
            self._last_quote_call_monotonic = time.monotonic()
            if exc.is_rate_limit:
                return self._handle_rate_limit_backoff(f"{state.name}({state.code})", exc)
            log(
                f"[시세 조회 오류] {state.name}({state.code}) (중단 없이 재시도): {exc.korean_message}",
                level="ERROR",
            )
            return 0.0
        except Exception as exc:
            self._last_quote_call_monotonic = time.monotonic()
            log(f"[예외 발생] {state.name}({state.code}) 시세 조회 중 오류(계속 실행): {exc}", level="ERROR")
            return 0.0

        return self.evaluate_quote(item, elapsed_days, quote, current_dt, force_log=True)

    def sync_unheld_ref_highs(
        self,
        items: list[WatchItem],
        current_dt: datetime,
        *,
        reason: str = "봇 시작",
    ) -> int:
        """
        봇 시작('정지 -> 실행') 직후 및 WebSocket 재연결 시, 관심 종목 중 미보유(대기 중) 종목들의
        최신 시세(현재가·당일 고가)를 키움 REST API로 1회 일괄 조회해 기준고점(ref_high) 및
        J1(-9%)·J2(-11%)·J3(-13%) 목표가를 즉시 동기화합니다.

        안전장치:
        - 보유 중(holding_qty > 0)인 종목은 기준고점을 변경하지 않고 entry_b3 손절선을 고정 유지합니다.
        - 09:00 이전(프리마켓) + '프리마켓 고점갱신=OFF'일 때는 프리마켓 고가로 ref_high를 갱신하지 않습니다.
        - 갱신 시 현재가가 이미 J1 이하(또는 J3 이하)라면 b1_armed=False로 두어 추격 매수를 차단합니다.
        - 기존 종목별 호출 간격(1.2초) 및 429 지수 백오프 로직을 그대로 준수합니다.
        """
        if not items:
            return 0
        if not self._ref_sync_lock.acquire(blocking=False):
            return 0

        updated_count = 0
        checked_count = 0
        try:
            # 09:00 이전(프리마켓)에 '프리마켓 고점갱신' 토글이 OFF이면 ref_high 갱신 차단
            if current_dt.time() < dt_time(9, 0, 0) and not NXT_PREMARKET_REF_HIGH_ENABLED:
                log(
                    f"[고점동기화 보류] ({reason}) 09:00 이전 프리마켓 구간이며 '프리마켓 고점갱신=OFF'이므로 "
                    f"미보유 종목 기준고점(ref_high) 자동 갱신을 생략합니다.",
                    level="INFO",
                )
                return 0

            today_str = current_dt.date().strftime("%Y-%m-%d")
            unheld_targets: list[WatchItem] = []
            with self._state_lock:
                for item in items:
                    if not item.active:
                        continue
                    st = self.ensure_stock_state(item)
                    if not st.active or st.holding_qty > 0:
                        continue
                    unheld_targets.append(item)

            if not unheld_targets:
                return 0

            log(
                f"[고점동기화 시작] ({reason}) 미보유 대기 종목 {len(unheld_targets)}개 당일 고가 일괄 조회를 시작합니다.",
                level="INFO",
            )

            for item in unheld_targets:
                quote: QuoteInfo | None = None
                for attempt in range(3):
                    self._wait_stock_call_interval()
                    try:
                        quote = self.fetch_price(item.code, item.name)
                        self._last_quote_call_monotonic = time.monotonic()
                        self._consecutive_429 = 0
                        break
                    except KiwoomCLIError as exc:
                        self._last_quote_call_monotonic = time.monotonic()
                        if exc.is_rate_limit and attempt < 2:
                            self._handle_rate_limit_backoff(f"[고점동기화] {item.name}({item.code})", exc)
                            continue
                        log(
                            f"[고점동기화 오류] {item.name}({item.code}) 시세 조회 실패(건너뜀): {exc.korean_message}",
                            level="WARN",
                        )
                        break
                    except Exception as exc:
                        self._last_quote_call_monotonic = time.monotonic()
                        log(
                            f"[고점동기화 오류] {item.name}({item.code}) 예외(건너뜀): {exc}",
                            level="WARN",
                        )
                        break

                if quote is None or quote.current_price <= 0:
                    continue

                checked_count += 1
                cur_px = abs(int(quote.current_price))
                effective_day_high = max(abs(int(quote.high_price)), cur_px)

                with self._state_lock:
                    state = self.ensure_stock_state(item)
                    # 이중 가드: 동기화 도중 매수되어 보유 중으로 바뀐 종목은 절대 기준고점 변경 금지
                    if not state.active or state.holding_qty > 0:
                        continue

                    old_ref = int(state.ref_high or 0)
                    state.last_trade_date = today_str
                    state.last_price = cur_px
                    if effective_day_high > state.day_high_seen:
                        state.day_high_seen = effective_day_high

                    if effective_day_high > old_ref:
                        state.ref_high = effective_day_high
                        state.pullback_low = cur_px
                        state.in_rebound = False
                        state.rebound_high = 0
                        state.rebound_reset_active = False
                        state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
                        # 시작/재연결 시점에 현재가가 이미 J1 이하(또는 J3 이하)라면 추격 매수 차단
                        state.b1_armed = state.b1_price > 0 and cur_px > state.b1_price
                        self.persist()
                        updated_count += 1
                        log(
                            f"[고점동기화] {state.name}({state.code}): 기준고점 갱신 "
                            f"({old_ref:,}원 -> {state.ref_high:,}원) / "
                            f"J1({state.b1_price:,}원)·J2({state.b2_price:,}원)·J3({state.b3_price:,}원) 재계산 완료",
                            level="JZONE",
                        )
                        if not state.b1_armed:
                            log(
                                f"[J1 지각진입 차단] {state.name}({state.code}) 동기화 현재가({cur_px:,}원)가 "
                                f"이미 J1({state.b1_price:,}원) 이하(또는 J3 {state.b3_price:,}원 이하) -> 추격 매수 차단 유지",
                                level="WARN",
                            )
                    else:
                        if state.ref_high > 0:
                            state.b1_price, state.b2_price, state.b3_price = calculate_fzone_levels(state.ref_high)
                        # 이미 J3(-13%) 이하로 급락한 상태에서 시작하면 추격 매수 원천 차단
                        if state.b3_price > 0 and cur_px <= state.b3_price:
                            state.b1_armed = False
                        elif not state.b1_done and state.b1_price > 0 and cur_px > state.b1_price:
                            state.b1_armed = True
                        self.persist()

            log(
                f"[고점동기화 완료] ({reason}) 미보유 {checked_count}/{len(unheld_targets)}종목 점검 완료 "
                f"(기준고점 갱신 {updated_count}종목)",
                level="INFO",
            )
            return updated_count
        finally:
            self._ref_sync_lock.release()

    def _on_hub_connected(self, is_reconnect: bool) -> None:
        """WebSocket 재연결 성공 시 정지/단절 기간 동안 놓친 당일 고가를 REST로 즉시 동기화합니다."""
        if not is_reconnect:
            return
        try:
            watchlist = load_watchlist()
            active_items = [item for item in watchlist if item.active]
            if active_items:
                self.sync_unheld_ref_highs(active_items, now_kst(), reason="WebSocket 재연결")
        except Exception as exc:
            log(f"[고점동기화 오류] WebSocket 재연결 후 동기화 실패: {exc}", level="WARN")

    def on_realtime_tick(self, tick: RealtimeTick) -> None:
        """realtime_hub.py에서 실시간 체결(0B) 또는 REST 폴백 시세가 수신되는 즉시 J존·N존 매매 조건을 판정합니다."""
        now_dt = now_kst()
        if is_krx_holiday(now_dt.date()):
            return
        with self._state_lock:
            j_entry = self._eligible_map.get(tick.code)
            n_entry = self._nzone_eligible_map.get(tick.code)
        if j_entry is None and n_entry is None:
            return
        if j_entry is not None:
            item, elapsed_days = j_entry
            quote = QuoteInfo(
                code=tick.code,
                name=tick.name or item.name,
                current_price=tick.current_price,
                high_price=tick.high_price,
                low_price=tick.low_price,
                prev_close=tick.prev_close if tick.prev_close > 0 else None,
                change_rate=f"{tick.change_rate:+.2f}",
                quote_time=tick.quote_time,
                exchange=tick.exchange or "KRX",
            )
            self.evaluate_quote(item, elapsed_days, quote, now_dt, force_log=False, source_tag=tick.source)
        if n_entry is not None:
            n_item, n_elapsed = n_entry
            n_quote = QuoteInfo(
                code=tick.code,
                name=tick.name or n_item.name,
                current_price=tick.current_price,
                high_price=tick.high_price,
                low_price=tick.low_price,
                prev_close=tick.prev_close if tick.prev_close > 0 else None,
                change_rate=f"{tick.change_rate:+.2f}",
                quote_time=tick.quote_time,
                exchange=tick.exchange or "KRX",
            )
            self.evaluate_nzone_quote(n_item, n_elapsed, n_quote, now_dt, force_log=False, source_tag=tick.source)

    def evaluate_quote(
        self,
        item: WatchItem,
        elapsed_days: int,
        quote: QuoteInfo,
        current_dt: datetime,
        *,
        force_log: bool = False,
        source_tag: str = "rest",
    ) -> float:
        """수신된 시세(quote)로 J존 갱신·익절·본절청산·손절·분할매수를 즉각 판정합니다 (종목별 in_flight Lock 적용)."""
        if is_krx_holiday(current_dt.date()):
            return 0.0
        code = item.code
        reload_trading_config_if_changed()
        tp1_rate, tp2_rate, tp3_rate, tp1_lbl, tp2_lbl, tp3_lbl = get_active_tp_rates()
        with self._state_lock:
            if code in self._order_in_flight:
                return 0.0
            state = self.ensure_stock_state(item)
            if not state.active:
                return 0.0

            today_date = current_dt.date()
            today_str = today_date.strftime("%Y-%m-%d")
            today_yyyymmdd = today_date.strftime("%Y%m%d")

            # 2) J존 동적 계산 및 +4% 반등 재설정 처리
            #    * NXT 프리마켓(08:00~08:50)에서 nxt_premarket_ref_high_enabled=False 이면
            #      기준고점(ref_high) 및 J1/J2/J3 자동 갱신을 보류하고 현재가만 업데이트
            sess_now = get_market_session(current_dt, ACTIVE_MODE, nxt_enabled=NXT_ENABLED)
            skip_premarket_ref_update = (
                sess_now.session == "NXT_PRE"
                and not NXT_PREMARKET_REF_HIGH_ENABLED
                and state.holding_qty == 0
            )
            prev_ref = state.ref_high
            prev_price = state.last_price
            if skip_premarket_ref_update:
                fzone_events = []
            else:
                fzone_events = update_fzone_state(state, quote.current_price, quote.high_price, today_str)
            for ev in fzone_events:
                log(ev, level="JZONE")

            # 기존 보유 중인데 entry_b3가 비어 있는 레거시 상태 및 tp_stage 보정
            if state.holding_qty > 0 and state.entry_b3 <= 0 and state.b3_price > 0:
                state.entry_b3 = state.b3_price
            inferred_tp_stage = 3 if state.tp3_done else (2 if state.tp2_done else (1 if state.tp1_done else 0))
            if inferred_tp_stage > state.tp_stage:
                state.tp_stage = inferred_tp_stage

            state.last_price = quote.current_price
            # 고점/J존/가격 변동 시 상태 및 fzone_watchlist.json 즉시 영구 동기화
            if fzone_events or prev_ref != state.ref_high or prev_price != state.last_price or force_log:
                self.persist()

            stop_loss_price = get_effective_stop_loss(state)
            if state.holding_qty > 0 and state.tp_stage >= 1 and state.avg_price > 0:
                stop_label = f"본절감시(평단 {state.avg_price:,.0f}원) · 고정J3 {stop_loss_price:,}"
            elif state.holding_qty > 0 and state.entry_b3 > 0:
                stop_label = f"고정손절 J3 {stop_loss_price:,}"
            else:
                stop_label = f"J3(-13% 손절선) {stop_loss_price:,}"
            rebound_info = (
                "보유중(J존고정)"
                if state.holding_qty > 0
                else (
                    f"반등모드(고점 {state.rebound_high:,}원)"
                    if state.in_rebound
                    else f"저점추적({state.pullback_low:,}원)"
                )
            )
            holding_info = (
                f"보유 {state.holding_qty}주(평단 {state.avg_price:,.0f}원, "
                f"{(quote.current_price - state.avg_price) / state.avg_price * 100:+.2f}%, "
                f"익절목표({tp1_lbl}/{tp2_lbl}/{tp3_lbl}) {state.avg_price*tp1_rate:,.0f}/{state.avg_price*tp2_rate:,.0f}/{state.avg_price*tp3_rate:,.0f})"
                if state.holding_qty > 0 and state.avg_price > 0
                else "미보유"
            )
            _, _, expire_dt = get_watch_schedule(item.confirmed_date)
            day_tag = (
                f"만료·보유청산대기({elapsed_days}영업일차)"
                if state.expired_hold_only
                else f"{elapsed_days}/{MAX_WATCH_BUSINESS_DAYS}영업일·삭제예정 {format_date_kr(expire_dt)}"
            )

            now_mono = time.monotonic()
            last_log = self._last_quote_log_mono.get(code, 0.0)
            if force_log or bool(fzone_events) or (now_mono - last_log) >= 15.0:
                self._last_quote_log_mono[code] = now_mono
                src_badge = "[WS]" if source_tag == "ws" else ("[폴백]" if source_tag == "rest_fallback" else "")
                ex_badge = f"[{quote.exchange}]" if quote.exchange else ""
                log(
                    f"시세{src_badge}{ex_badge} | {quote.name}({quote.code}) [{day_tag}] "
                    f"현재가 {quote.current_price:,}원({quote.change_rate}%, {quote.quote_time}) | "
                    f"ref_high {state.ref_high:,}원 | {rebound_info} | "
                    f"J1(-9%) {state.b1_price:,} · J2(-11%) {state.b2_price:,} · {stop_label} | {holding_info}"
                )

            # 3) 거래 가능 시간 확인 (모의: KRX 정규장 / 실전: KRX + NXT 프리·애프터마켓)
            is_market_open, market_reason = check_market_hours(current_dt)
            if not is_market_open:
                if state.holding_qty > 0 and state.avg_price > 0:
                    profit_now = (quote.current_price - state.avg_price) / state.avg_price * 100
                    if (
                        quote.current_price >= state.avg_price * tp1_rate
                        or (stop_loss_price > 0 and quote.current_price <= stop_loss_price)
                    ) and (force_log or (now_mono - last_log) >= 15.0):
                        log(
                            f"[매도 보류 - 장외시간] {state.name}({state.code}) 현재가 {quote.current_price:,}원 / "
                            f"평단가 {state.avg_price:,.0f}원 ({profit_now:+.2f}%) | 사유: {market_reason}",
                            level="WARN",
                        )
                elif force_log:
                    log(
                        f"[장외시간] {market_reason} 주문을 실행하지 않고 대기합니다.",
                        level="WARN",
                    )
                return CHECK_INTERVAL_SECONDS

            current_price_abs = abs(int(quote.current_price))
            cur_dec = Decimal(current_price_abs)

            # 종목별 중복 발주 방지 Lock (in_flight) 획득 후 매매 조건 즉각 판정
            self._order_in_flight.add(code)
            try:
                # 4) 보유 중 청산 우선 판단:
                #    (a) 1차/2차 익절 후 평단가 본절 청산 (tp_stage >= 1 && 현재가 <= 평단가)
                #    (b) 고정 J3 손절 (<= entry_b3)
                #    (c) 일봉 20선 이탈 청산 (15:15~15:20)
                #    (d) 3단계 분할 익절 (+4% 50% / +5% 25% / +6% 잔여전량)
                if state.holding_qty > 0:
                    if state.tp_stage >= 1 and state.avg_price > 0:
                        avg_dec_be = Decimal(str(state.avg_price))
                        if cur_dec <= avg_dec_be:
                            log(
                                f"[본절청산] {state.name}({state.code}): {state.tp_stage}차 익절 후 "
                                f"평단가({state.avg_price:,.0f}원) 터치(현재가 {current_price_abs:,}원) -> "
                                f"잔여 {state.holding_qty}주 전량 시장가 매도",
                                level="TRADE",
                            )
                            self.execute_sell(
                                state,
                                state.holding_qty,
                                f"{state.tp_stage}차 익절 후 평단가({state.avg_price:,.0f}원) 본절 청산",
                                quote,
                                close_after=True,
                                close_category="본절청산",
                                target_price=int(round(state.avg_price)),
                                signal_key="본절청산",
                                current_dt=current_dt,
                            )
                            return CHECK_INTERVAL_SECONDS

                    if stop_loss_price > 0 and current_price_abs <= stop_loss_price:
                        self.execute_sell(
                            state,
                            state.holding_qty,
                            f"J3 손절(고정 J3 {stop_loss_price:,}원 이하)",
                            quote,
                            close_after=True,
                            close_category="손절",
                            target_price=stop_loss_price,
                            signal_key="J3손절",
                            current_dt=current_dt,
                        )
                        return CHECK_INTERVAL_SECONDS

                    cur_time = current_dt.time()
                    if MA20_CHECK_START <= cur_time <= MA20_CHECK_END and state.ma20_checked_date != today_str:
                        try:
                            fresh_daily = self.fetch_daily_candles(state.code, today_yyyymmdd, force_refresh=True)
                            ma20 = calculate_ma20_with_live_price(fresh_daily, quote.current_price, today_yyyymmdd)
                            state.ma20_checked_date = today_str
                            self.persist()
                            if ma20 is not None:
                                log(
                                    f"[20일선 점검] {state.name}({state.code}) 현재가 {quote.current_price:,}원 vs "
                                    f"20일선 {ma20:,.0f}원"
                                )
                                if cur_dec < ma20:
                                    self.execute_sell(
                                        state,
                                        state.holding_qty,
                                        f"일봉 20선({ma20:,.0f}원) 이탈 청산",
                                        quote,
                                        close_after=True,
                                        close_category="20선이탈",
                                        target_price=int(round(float(ma20))),
                                        signal_key="20선이탈",
                                        current_dt=current_dt,
                                    )
                                    return CHECK_INTERVAL_SECONDS
                        except KiwoomCLIError as exc:
                            log(f"[20일선 점검 오류] {state.name}({state.code}): {exc.korean_message}", level="ERROR")

                    # (c-2) 불타기(+2.0%) 모드 ON 시: 주가 상승 구간에서 반드시 +2.0% 불타기 체결 및 평단가 갱신을
                    #       분할 익절(+3.5%/+4.5%/+5.5%) 판정보다 먼저 실행하여, 갱신된 합산 평단가 기준으로 익절 판정
                    if (
                        JZONE_ENABLED
                        and PYRAMID_MODE_ENABLED
                        and state.active
                        and state.b1_done
                        and not state.b2_done
                        and state.tp_stage == 0
                        and not state.tp1_done
                        and not state.expired_hold_only
                    ):
                        b1_ref = (
                            state.b1_fill_price
                            if state.b1_fill_price > 0
                            else (state.avg_price if state.avg_price > 0 else float(state.last_buy_price))
                        )
                        if b1_ref > 0:
                            pyramid_target_dec = Decimal(str(b1_ref)) * Decimal(str(PYRAMID_TRIGGER_RATE))
                            if cur_dec >= pyramid_target_dec:
                                self.execute_buy_stage(
                                    state,
                                    "B2",
                                    quote,
                                    current_dt,
                                    is_pyramid=True,
                                    pyramid_target_price=int(round(float(pyramid_target_dec))),
                                )

                    if state.avg_price > 0 and state.holding_qty > 0 and state.active:
                        avg_dec = Decimal(str(state.avg_price))
                        base_qty = max(state.total_bought_qty, state.holding_qty)

                        if not state.tp1_done and cur_dec >= avg_dec * Decimal(str(tp1_rate)):
                            tp1_qty = min(state.holding_qty, max(1, int(base_qty * 0.50)))
                            self.execute_sell(
                                state,
                                tp1_qty,
                                f"1차 분할익절({tp1_lbl}, 50%)",
                                quote,
                                tp_flag="tp1_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * tp1_rate)),
                                signal_key=f"1차익절({tp1_lbl})",
                                current_dt=current_dt,
                            )

                        if (
                            state.active
                            and state.holding_qty > 0
                            and not state.tp2_done
                            and cur_dec >= avg_dec * Decimal(str(tp2_rate))
                        ):
                            tp2_qty = min(state.holding_qty, max(1, int(base_qty * 0.25)))
                            self.execute_sell(
                                state,
                                tp2_qty,
                                f"2차 분할익절({tp2_lbl}, 25%)",
                                quote,
                                tp_flag="tp2_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * tp2_rate)),
                                signal_key=f"2차익절({tp2_lbl})",
                                current_dt=current_dt,
                            )

                        if (
                            state.active
                            and state.holding_qty > 0
                            and not state.tp3_done
                            and cur_dec >= avg_dec * Decimal(str(tp3_rate))
                        ):
                            self.execute_sell(
                                state,
                                state.holding_qty,
                                f"3차 분할익절({tp3_lbl}, 잔여전량)",
                                quote,
                                close_after=True,
                                tp_flag="tp3_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * tp3_rate)),
                                signal_key=f"3차익절({tp3_lbl})",
                                current_dt=current_dt,
                            )

                    if not state.active:
                        return CHECK_INTERVAL_SECONDS

                # 4-2) 미보유(대기 중) 종목 일봉 20선 이탈 자동 삭제 (15:15~15:20, 익일 시작 감시대기 제외)
                if state.holding_qty <= 0 and state.active:
                    if self._check_idle_ma20_auto_delete(
                        state,
                        elapsed_days,
                        current_price_abs,
                        today_str,
                        today_yyyymmdd,
                        current_dt,
                    ):
                        return CHECK_INTERVAL_SECONDS

                # 5) 분할 매수 판단 (J존 ON 시에만 신규 진입/추가매수 허용, 보유 익절·손절은 위에서 항상 유지)
                if JZONE_ENABLED and state.active and state.tp_stage == 0 and not state.tp1_done and not state.expired_hold_only:
                    if stop_loss_price > 0 and current_price_abs <= stop_loss_price:
                        if force_log or (now_mono - last_log) >= 15.0:
                            log(
                                f"[매수 보류] {state.name}({state.code}) 현재가({current_price_abs:,}원)가 "
                                f"J3 손절선({stop_loss_price:,}원) 이하이므로 신규 매수를 보류합니다.",
                                level="WARN",
                            )
                        if TEST_MODE and state.b1_armed:
                            self._notify_test_signal_once(
                                state.code,
                                state.name,
                                "J3(손절선)",
                                current_price=current_price_abs,
                                target_price=stop_loss_price,
                                today_str=today_str,
                                detail="J3(-13%) 손절선 도달 — 신규 매수 보류 · 실제 주문 생략",
                                icon="🔴",
                            )
                        return CHECK_INTERVAL_SECONDS

                    if not state.b1_done:
                        if state.b1_price > 0 and current_price_abs <= state.b1_price:
                            if not state.b1_armed:
                                if force_log or (now_mono - last_log) >= 15.0:
                                    log(
                                        f"[J1 진입 보류] {state.name}({state.code}) 현재가({current_price_abs:,}원)가 "
                                        f"이미 J1({state.b1_price:,}원) 이하 구간에서 감시 시작/재설정됨 -> "
                                        f"위에서 아래로 J1 터치 또는 +4% 반등 J존 재설정 시까지 추격 매수 차단",
                                        level="WARN",
                                    )
                            else:
                                bought_b1 = self.execute_buy_stage(state, "B1", quote, current_dt)
                                # TEST_MODE에서 예산 부족(1주 미만) 등으로 가상 매수 미체결 시에도 J2 추가 도달 신호를 별도 1회 알림
                                if TEST_MODE and not bought_b1 and state.b2_price > 0 and current_price_abs <= state.b2_price:
                                    self._notify_test_signal_once(
                                        state.code,
                                        state.name,
                                        "J2",
                                        current_price=current_price_abs,
                                        target_price=state.b2_price,
                                        today_str=today_str,
                                        detail="J2(-11%) 목표가 도달 — 실제 주문 생략",
                                    )
                    elif not state.b2_done:
                        if state.b2_price > 0 and current_price_abs <= state.b2_price:
                            in_cooldown, remain_sec = self.is_buy_cooldown_active(state, current_dt)
                            if in_cooldown:
                                if force_log or (now_mono - last_log) >= 15.0:
                                    log(
                                        f"[J2 쿨다운 대기] {state.name}({state.code}) 직전 매수 후 {BUY_STAGE_COOLDOWN_SECONDS}초 쿨다운 중 "
                                        f"(잔여 {remain_sec}초)",
                                        level="INFO",
                                    )
                            elif state.last_buy_price > 0 and current_price_abs >= state.last_buy_price:
                                if force_log or (now_mono - last_log) >= 15.0:
                                    log(
                                        f"[J2 진입 보류] {state.name}({state.code}) 현재가({current_price_abs:,}원)가 "
                                        f"J1 매수가({state.last_buy_price:,}원)보다 낮지 않아 추가 매수 보류",
                                        level="INFO",
                                    )
                            else:
                                self.execute_buy_stage(state, "B2", quote, current_dt)
            finally:
                self._order_in_flight.discard(code)

        return CHECK_INTERVAL_SECONDS

    def lock_nzone_capture_day_ref_highs(
        self,
        nzone_items: list[WatchItem],
        current_dt: datetime,
    ) -> int:
        """
        N존 포착일(D일) 장 마감(15:30 이후) 또는 익일(D+1) 진입 전 기준고점(ref_high)이
        미확정(ref_high <= 0 또는 D일 15:30 이후 미잠금)인 종목의 당일 고가를 1회 확정·고정합니다.
        - D+1~D+3 감시 구간에서는 이미 확정된 ref_high를 절대 변경하지 않습니다.
        """
        locked_cnt = 0
        today_date = current_dt.date()
        today_ymd = today_date.strftime("%Y%m%d")
        for item in nzone_items:
            if not item.active:
                continue
            elapsed = count_elapsed_business_days(item.confirmed_date, today_date)
            with self._state_lock:
                st = self.ensure_stock_state(item)
                if not st.active:
                    continue
                if st.ref_high > 0 and st.ref_high_locked:
                    continue
                need_lock = (elapsed == 0 and current_dt.time() >= MARKET_CLOSE_TIME) or (elapsed >= 1 and st.ref_high <= 0)
                if elapsed >= 1 and st.ref_high > 0 and not st.ref_high_locked:
                    st.ref_high_locked = True
                    st.n1_price, st.n2_price, st.n3_price, st.n4_price = calculate_nzone_levels(st.ref_high)
                    st.entry_b3 = st.n4_price
                    self.persist()
                    locked_cnt += 1
                    continue
                if not need_lock:
                    continue

            # 포착일(D일) 일봉 또는 현재가 조회로 포착일 고가 확정
            fixed_high = 0
            confirmed_ymd = item.confirmed_date.replace("-", "")
            try:
                self._wait_stock_call_interval()
                if elapsed >= 1:
                    daily_rows = self.fetch_daily_candles(item.code, today_ymd, force_refresh=True)
                    for row in daily_rows:
                        if isinstance(row, dict) and str(row.get("dt") or "").strip() == confirmed_ymd:
                            fixed_high = parse_kiwoom_price(row.get("high_pric") or row.get("cur_prc"))
                            break
                if fixed_high <= 0:
                    q = self.fetch_price(item.code, item.name)
                    fixed_high = max(abs(int(q.high_price)), abs(int(q.current_price)))
                self._last_quote_call_monotonic = time.monotonic()
            except Exception as exc:
                log(f"[N존 타점 확정 오류] {item.name}({item.code}): {exc}", level="WARN")
                continue

            if fixed_high <= 0:
                continue

            with self._state_lock:
                st = self.ensure_stock_state(item)
                if st.ref_high_locked and st.ref_high > 0:
                    continue
                st.ref_high = fixed_high
                st.ref_high_locked = True
                st.n1_price, st.n2_price, st.n3_price, st.n4_price = calculate_nzone_levels(fixed_high)
                st.entry_b3 = st.n4_price
                self.persist()
                locked_cnt += 1
                log(
                    f"[N존 타점 확정] {st.name}({st.code}) 포착일({item.confirmed_date}) 고정고점 {st.ref_high:,}원 | "
                    f"N1(-3%) {st.n1_price:,} · N2(-6%) {st.n2_price:,} · N3(-9%) {st.n3_price:,} · N4(-12% 손절) {st.n4_price:,}원",
                    level="JZONE",
                )
        return locked_cnt

    def evaluate_nzone_quote(
        self,
        item: WatchItem,
        elapsed_days: int,
        quote: QuoteInfo,
        current_dt: datetime,
        *,
        force_log: bool = False,
        source_tag: str = "rest",
    ) -> float:
        """
        N존 핵심 자동매매 판정 (포착일 고정 고점 기준, 익일 D+1 ~ D+3):
        - ref_high 절대 고정 (+4% 반등 재설정·신고가 갱신·프리마켓 고점갱신 미적용)
        - 3단계 분할 매수: N1(-3%, 33%) / N2(-6%, 33%) / N3(-9%, 34%), 1 tick당 최대 1단계, 60초 쿨다운
        - 고정 손절: N4(-12%) 이하 전량 손절
        - 분할 익절: 합산 평단가 +5.0%(50%) / +6.0%(25%) / +7.0%(잔여전량), 1차 익절 후 N2/N3 중단 및 평단가 본절 청산
        - 일봉 20선 이탈 청산(15:15~15:20), NXT 프리/애프터마켓 여유 지정가(±1.5%) 지원
        """
        if is_krx_holiday(current_dt.date()):
            return 0.0
        code = item.code
        skey = make_state_key(code, "N")
        reload_trading_config_if_changed()
        with self._state_lock:
            if skey in self._order_in_flight:
                return 0.0
            state = self.ensure_stock_state(item)
            if not state.active:
                return 0.0
            if elapsed_days <= 0:
                return 0.0

            today_date = current_dt.date()
            today_str = today_date.strftime("%Y-%m-%d")
            today_yyyymmdd = today_date.strftime("%Y%m%d")
            current_price_abs = abs(int(quote.current_price))
            if current_price_abs <= 0:
                return 0.0

            # N존 타점 고정 보장 (포착일 ref_high 절대 불변)
            if state.ref_high <= 0 and item.ref_high > 0:
                state.ref_high = int(item.ref_high)
            if state.ref_high <= 0:
                return 0.0
            if not state.ref_high_locked or state.n1_price <= 0 or state.n4_price <= 0:
                state.ref_high_locked = True
                state.n1_price, state.n2_price, state.n3_price, state.n4_price = calculate_nzone_levels(state.ref_high)
                state.entry_b3 = state.n4_price

            inferred_tp_stage = 3 if state.tp3_done else (2 if state.tp2_done else (1 if state.tp1_done else 0))
            if inferred_tp_stage > state.tp_stage:
                state.tp_stage = inferred_tp_stage

            prev_price = state.last_price
            state.last_trade_date = today_str
            state.last_price = current_price_abs
            if prev_price != current_price_abs or force_log:
                self.persist()

            stop_loss_price = state.n4_price
            now_mono = time.monotonic()
            last_log = self._last_quote_log_mono.get(skey, 0.0)
            if force_log or (now_mono - last_log) >= 15.0:
                self._last_quote_log_mono[skey] = now_mono
                holding_info = (
                    f"보유 {state.holding_qty}주(평단 {state.avg_price:,.0f}원, "
                    f"{(current_price_abs - state.avg_price) / state.avg_price * 100:+.2f}%, "
                    f"익절(+5/+6/+7%) {state.avg_price*NZONE_TP1_RATE:,.0f}/{state.avg_price*NZONE_TP2_RATE:,.0f}/{state.avg_price*NZONE_TP3_RATE:,.0f})"
                    if state.holding_qty > 0 and state.avg_price > 0
                    else "미보유"
                )
                src_badge = "[WS]" if source_tag == "ws" else ("[폴백]" if source_tag == "rest_fallback" else "")
                ex_badge = f"[{quote.exchange}]" if quote.exchange else ""
                log(
                    f"[N존]시세{src_badge}{ex_badge} | {quote.name}({quote.code}) [{elapsed_days}/{MAX_WATCH_BUSINESS_DAYS}영업일] "
                    f"현재가 {current_price_abs:,}원({quote.change_rate}%, {quote.quote_time}) | "
                    f"고정고점 {state.ref_high:,}원 | "
                    f"N1(-3%) {state.n1_price:,} · N2(-6%) {state.n2_price:,} · N3(-9%) {state.n3_price:,} · N4(-12% 손절) {state.n4_price:,} | {holding_info}"
                )

            is_market_open, market_reason = check_market_hours(current_dt)
            if not is_market_open:
                return CHECK_INTERVAL_SECONDS

            cur_dec = Decimal(current_price_abs)
            self._order_in_flight.add(skey)
            try:
                # 1) 보유 중 청산 (N존 OFF 상태라도 보유 포지션 보호를 위해 항상 실행)
                if state.holding_qty > 0:
                    if state.tp_stage >= 1 and state.avg_price > 0:
                        if cur_dec <= Decimal(str(state.avg_price)):
                            log(
                                f"[N존][본절청산] {state.name}({state.code}): {state.tp_stage}차 익절 후 "
                                f"평단가({state.avg_price:,.0f}원) 터치(현재가 {current_price_abs:,}원) -> "
                                f"잔여 {state.holding_qty}주 전량 매도",
                                level="TRADE",
                            )
                            self.execute_sell(
                                state,
                                state.holding_qty,
                                f"{state.tp_stage}차 익절 후 평단가({state.avg_price:,.0f}원) 본절 청산",
                                quote,
                                close_after=True,
                                close_category="본절청산",
                                target_price=int(round(state.avg_price)),
                                signal_key="[N존] 본절청산",
                                current_dt=current_dt,
                            )
                            return CHECK_INTERVAL_SECONDS

                    if stop_loss_price > 0 and current_price_abs <= stop_loss_price:
                        self.execute_sell(
                            state,
                            state.holding_qty,
                            f"N4 손절(고정 N4 {stop_loss_price:,}원 이하)",
                            quote,
                            close_after=True,
                            close_category="손절",
                            target_price=stop_loss_price,
                            signal_key="[N존] N4손절",
                            current_dt=current_dt,
                        )
                        return CHECK_INTERVAL_SECONDS

                    cur_time = current_dt.time()
                    if MA20_CHECK_START <= cur_time <= MA20_CHECK_END and state.ma20_checked_date != today_str:
                        try:
                            fresh_daily = self.fetch_daily_candles(state.code, today_yyyymmdd, force_refresh=True)
                            ma20 = calculate_ma20_with_live_price(fresh_daily, current_price_abs, today_yyyymmdd)
                            state.ma20_checked_date = today_str
                            self.persist()
                            if ma20 is not None and cur_dec < ma20:
                                self.execute_sell(
                                    state,
                                    state.holding_qty,
                                    f"일봉 20선({ma20:,.0f}원) 이탈 청산",
                                    quote,
                                    close_after=True,
                                    close_category="20선이탈",
                                    target_price=int(round(float(ma20))),
                                    signal_key="[N존] 20선이탈",
                                    current_dt=current_dt,
                                )
                                return CHECK_INTERVAL_SECONDS
                        except KiwoomCLIError as exc:
                            log(f"[N존][20일선 점검 오류] {state.name}({state.code}): {exc.korean_message}", level="ERROR")

                    if state.avg_price > 0 and state.holding_qty > 0 and state.active:
                        avg_dec = Decimal(str(state.avg_price))
                        base_qty = max(state.total_bought_qty, state.holding_qty)

                        if not state.tp1_done and cur_dec >= avg_dec * Decimal(str(NZONE_TP1_RATE)):
                            tp1_qty = min(state.holding_qty, max(1, int(base_qty * 0.50)))
                            self.execute_sell(
                                state,
                                tp1_qty,
                                "1차 분할익절(+5%, 50%)",
                                quote,
                                tp_flag="tp1_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * NZONE_TP1_RATE)),
                                signal_key="[N존] 1차익절(+5%)",
                                current_dt=current_dt,
                            )

                        if (
                            state.active
                            and state.holding_qty > 0
                            and not state.tp2_done
                            and cur_dec >= avg_dec * Decimal(str(NZONE_TP2_RATE))
                        ):
                            tp2_qty = min(state.holding_qty, max(1, int(base_qty * 0.25)))
                            self.execute_sell(
                                state,
                                tp2_qty,
                                "2차 분할익절(+6%, 25%)",
                                quote,
                                tp_flag="tp2_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * NZONE_TP2_RATE)),
                                signal_key="[N존] 2차익절(+6%)",
                                current_dt=current_dt,
                            )

                        if (
                            state.active
                            and state.holding_qty > 0
                            and not state.tp3_done
                            and cur_dec >= avg_dec * Decimal(str(NZONE_TP3_RATE))
                        ):
                            self.execute_sell(
                                state,
                                state.holding_qty,
                                "3차 분할익절(+7%, 잔여전량)",
                                quote,
                                close_after=True,
                                tp_flag="tp3_done",
                                close_category="익절",
                                target_price=int(round(state.avg_price * NZONE_TP3_RATE)),
                                signal_key="[N존] 3차익절(+7%)",
                                current_dt=current_dt,
                            )

                    if not state.active:
                        return CHECK_INTERVAL_SECONDS

                # 1-2) N존 미보유(대기 중) 종목 일봉 20선 이탈 자동 삭제 (15:15~15:20, 익일 시작 감시대기 제외)
                if state.holding_qty <= 0 and state.active:
                    if self._check_idle_ma20_auto_delete(
                        state,
                        elapsed_days,
                        current_price_abs,
                        today_str,
                        today_yyyymmdd,
                        current_dt,
                    ):
                        return CHECK_INTERVAL_SECONDS

                # 2) N존 3단계 분할 매수 (N1 33% -> N2 33% -> N3 34%, NZONE_ENABLED ON & tp_stage==0 시에만)
                if NZONE_ENABLED and state.active and state.tp_stage == 0 and not state.tp1_done and not state.expired_hold_only:
                    if stop_loss_price > 0 and current_price_abs <= stop_loss_price:
                        if force_log or (now_mono - last_log) >= 15.0:
                            log(
                                f"[N존][매수 보류] {state.name}({state.code}) 현재가({current_price_abs:,}원)가 "
                                f"N4 손절선({stop_loss_price:,}원) 이하이므로 신규 매수를 보류합니다.",
                                level="WARN",
                            )
                        return CHECK_INTERVAL_SECONDS

                    if not state.b1_done:
                        if state.n1_price > 0 and current_price_abs <= state.n1_price:
                            self.execute_buy_stage(state, "N1", quote, current_dt)
                    elif not state.b2_done:
                        if state.n2_price > 0 and current_price_abs <= state.n2_price:
                            in_cooldown, remain_sec = self.is_buy_cooldown_active(state, current_dt)
                            if in_cooldown:
                                if force_log or (now_mono - last_log) >= 15.0:
                                    log(
                                        f"[N존][N2 쿨다운 대기] {state.name}({state.code}) 직전 매수 후 "
                                        f"{BUY_STAGE_COOLDOWN_SECONDS}초 쿨다운 중 (잔여 {remain_sec}초)",
                                        level="INFO",
                                    )
                            elif state.last_buy_price > 0 and current_price_abs >= state.last_buy_price:
                                pass
                            else:
                                self.execute_buy_stage(state, "N2", quote, current_dt)
                    elif not state.b3_done:
                        if state.n3_price > 0 and current_price_abs <= state.n3_price:
                            in_cooldown, remain_sec = self.is_buy_cooldown_active(state, current_dt)
                            if in_cooldown:
                                if force_log or (now_mono - last_log) >= 15.0:
                                    log(
                                        f"[N존][N3 쿨다운 대기] {state.name}({state.code}) 직전 매수 후 "
                                        f"{BUY_STAGE_COOLDOWN_SECONDS}초 쿨다운 중 (잔여 {remain_sec}초)",
                                        level="INFO",
                                    )
                            elif state.last_buy_price > 0 and current_price_abs >= state.last_buy_price:
                                pass
                            else:
                                self.execute_buy_stage(state, "N3", quote, current_dt)
            finally:
                self._order_in_flight.discard(skey)

        return CHECK_INTERVAL_SECONDS

    def run(self, *, once: bool = False) -> None:
        if TEST_MODE:
            mode_desc = "테스트 모드 (미리보기 전용, --confirm 미사용)"
        elif ACTIVE_MODE == "real":
            mode_desc = f"⚠️ 실전 주문 전송 모드 (--confirm · 1종목 한도 {REAL_MAX_PER_STOCK_KRW:,}원)"
        else:
            mode_desc = "실제 모의주문 전송 모드 (--confirm 사용)"
        log("=" * 92)
        log("J존 실시간 WebSocket 자동매매 봇(realtime_hub 연동 · 즉각 반응 + REST 자동 폴백)을 시작합니다.")
        log(
            f"설정 | 모드: {mode_desc} | 프로필: {ALLOWED_PROFILE} ({ACTIVE_MODE}) | "
            f"예수금사용비율: {USABLE_CASH_RATIO * 100:.0f}% (예비비 {RESERVE_CASH_RATIO * 100:.0f}% 유보 · 선착순 {MAX_BUY_SLOTS}슬롯 · 종목당 약 {USABLE_CASH_RATIO * 100 / MAX_BUY_SLOTS:.1f}%) | "
            f"대체예수금: {f'{FALLBACK_TOTAL_CASH:,}원' if FALLBACK_TOTAL_CASH else '미설정(조회실패시 매수중단)'} | "
            f"실시간수신: WebSocket(0B) 즉각반응 · 장애시 REST 폴백({STOCK_CALL_INTERVAL_SECONDS}초)"
        )
        log(
            f"파일 | 관심종목: {WATCHLIST_PATH.name} | 상태: {STATE_PATH.name} | 로그: {LOG_PATH.name}"
        )
        log("=" * 92)

        if once:
            current_dt = now_kst()
            today_date = current_dt.date()
            today_str = today_date.strftime("%Y-%m-%d")
            holiday_reason = get_krx_holiday_reason(today_date)
            if holiday_reason:
                log(
                    f"[휴장일] {today_str}은 한국 증시 휴장일로 자동매매 감시를 대기합니다. (사유: {holiday_reason})"
                )
                return
            watchlist = load_watchlist()
            eligible_buy, hold_only, scheduled_next, deleted_count = self.classify_watchlist_eligibility(
                watchlist, today_date
            )
            self.ensure_daily_allocation(
                eligible_buy,
                scheduled_next,
                today_str,
                is_startup=True,
                expired_deleted_count=deleted_count,
            )
            all_active_once = [it for it, _ in eligible_buy] + list(scheduled_next)
            self.sync_unheld_ref_highs(all_active_once, now_kst(), reason="1회 점검 시작")
            for item, elapsed_bdays in eligible_buy:
                self.process_eligible_stock(item, elapsed_bdays, now_kst())
            for item, elapsed_bdays in hold_only:
                self.process_eligible_stock(item, elapsed_bdays, now_kst())
            for item in scheduled_next:
                start_dt, last_dt, expire_dt = get_watch_schedule(item.confirmed_date)
                confirmed_dt = date.fromisoformat(item.confirmed_date)
                log(
                    f"[감시 대기] {item.name}({item.code}) 확정일: {format_date_kr(confirmed_dt)} | "
                    f"감시 시작일: {format_date_kr(start_dt)} | "
                    f"감시 기간: {MAX_WATCH_BUSINESS_DAYS}영업일({format_date_kr(start_dt)} ~ {format_date_kr(last_dt)}) | "
                    f"자동 삭제 예정일: {format_date_kr(expire_dt)}"
                )
            log("1회 점검 실행(--once)을 완료하고 종료합니다.")
            return

        # 실시간 공유 WebSocket 시세 허브 준비 (J존 감시 종목은 최우선 priority='high' 배정)
        # * 최초 봇 시작 시 미보유 종목 당일 고가 REST 동기화를 먼저 완료한 뒤 WebSocket 수신을 시작합니다.
        self._hub = RealtimeQuoteHub(
            profile=ALLOWED_PROFILE,
            mode=ACTIVE_MODE,
            nxt_enabled=NXT_ENABLED,
            emit_interval_sec=0.1,
            rest_fallback_enabled=True,
            rest_interval_sec=max(STOCK_CALL_INTERVAL_SECONDS, 1.25),
            name_resolver=lambda c: self.states[c].name if c in self.states else "",
        )
        self._hub.register_callback(self.on_realtime_tick)
        self._hub.register_connect_callback(self._on_hub_connected)

        is_first_loop = True
        hub_started = False
        last_scheduled_log_date = ""
        last_holiday_log_date = ""
        try:
            while True:
                reload_trading_config_if_changed()
                current_dt = now_kst()
                today_date = current_dt.date()
                today_str = today_date.strftime("%Y-%m-%d")

                # 한국 증시(KRX) 휴장일(주말·법정공휴일·대체공휴일·근로자의 날·연말 휴장일) 완전 차단 (실전·TEST_MODE 공통)
                holiday_reason = get_krx_holiday_reason(today_date)
                if holiday_reason:
                    with self._state_lock:
                        self._eligible_map = {}
                        self._nzone_eligible_map = {}
                    if last_holiday_log_date != today_str:
                        last_holiday_log_date = today_str
                        log(
                            f"[휴장일] {today_str}은 한국 증시 휴장일로 자동매매 감시를 대기합니다. (사유: {holiday_reason})"
                        )
                    time.sleep(30.0)
                    continue

                try:
                    watchlist = load_watchlist()
                    nzone_watchlist = load_nzone_watchlist()
                except Exception as exc:
                    log(f"관심종목 파일 읽기 오류 (대기 후 재시도): {exc}", level="ERROR")
                    time.sleep(5.0)
                    continue

                with self._state_lock:
                    eligible_buy, hold_only, scheduled_next, deleted_count = self.classify_watchlist_eligibility(
                        watchlist, today_date
                    )
                    n_eligible_buy, n_hold_only, n_scheduled_next, n_deleted_count = self.classify_watchlist_eligibility(
                        nzone_watchlist, today_date
                    )
                    self.ensure_daily_allocation(
                        eligible_buy + n_eligible_buy,
                        scheduled_next + n_scheduled_next,
                        today_str,
                        is_startup=is_first_loop,
                        expired_deleted_count=deleted_count + n_deleted_count,
                    )
                    new_map: dict[str, tuple[WatchItem, int]] = {}
                    for item, elapsed_bdays in eligible_buy + hold_only:
                        self.ensure_stock_state(item)
                        new_map[item.code] = (item, elapsed_bdays)
                    self._eligible_map = new_map

                    new_n_map: dict[str, tuple[WatchItem, int]] = {}
                    for item, elapsed_bdays in n_eligible_buy + n_hold_only:
                        self.ensure_stock_state(item)
                        new_n_map[item.code] = (item, elapsed_bdays)
                    self._nzone_eligible_map = new_n_map

                # N존 포착일(D일) 15:30 이후 또는 D+1 시작 시 미확정 고정고점(ref_high) 1회 확정·잠금
                if nzone_watchlist:
                    self.lock_nzone_capture_day_ref_highs(nzone_watchlist, now_kst())

                # J존 + N존 감시 중 및 익일 시작 예정 활성 종목 전체를 최우선('high') 실시간 구독 유지
                all_active_codes = list(
                    dict.fromkeys(
                        list(new_map.keys())
                        + [it.code for it in scheduled_next if it.active]
                        + list(new_n_map.keys())
                        + [it.code for it in n_scheduled_next if it.active]
                    )
                )
                self._hub.set_subscriptions(all_active_codes, priority="high")

                if is_first_loop:
                    # 봇 시작('정지 -> 실행') 직후 J존 미보유(대기 중) 종목 전체의 당일 고가·기준고점(ref_high) 즉시 동기화
                    # (N존은 포착일 고정 고점이므로 기준고점 갱신 대상에서 제외!)
                    all_active_items = [item for item in watchlist if item.active]
                    if all_active_items:
                        self.sync_unheld_ref_highs(all_active_items, now_kst(), reason="봇 시작")
                    # 보유 중인 J존/N존 종목은 기준고점을 유지한 채 초기 현재가·손익·청산조건 1회 점검
                    for item, elapsed_bdays in eligible_buy + hold_only:
                        st = self.states.get(item.code)
                        if st and st.active and st.holding_qty > 0:
                            self.process_eligible_stock(item, elapsed_bdays, now_kst())
                    for item, elapsed_bdays in n_eligible_buy + n_hold_only:
                        st = self.states.get(make_state_key(item.code, "N"))
                        if st and st.active and st.holding_qty > 0:
                            try:
                                self._wait_stock_call_interval()
                                nq = self.fetch_price(item.code, item.name)
                                self._last_quote_call_monotonic = time.monotonic()
                                self.evaluate_nzone_quote(item, elapsed_bdays, nq, now_kst(), force_log=True)
                            except Exception as exc:
                                log(f"[N존 초기 점검 오류] {item.name}({item.code}): {exc}", level="WARN")
                    if not hub_started:
                        self._hub.start()
                        hub_started = True

                if scheduled_next and (is_first_loop or last_scheduled_log_date != today_str):
                    last_scheduled_log_date = today_str
                    for item in scheduled_next:
                        start_dt, last_dt, expire_dt = get_watch_schedule(item.confirmed_date)
                        confirmed_dt = date.fromisoformat(item.confirmed_date)
                        log(
                            f"[감시 대기] {item.name}({item.code}) 확정일: {format_date_kr(confirmed_dt)} | "
                            f"감시 시작일: {format_date_kr(start_dt)} | "
                            f"감시 기간: {MAX_WATCH_BUSINESS_DAYS}영업일({format_date_kr(start_dt)} ~ {format_date_kr(last_dt)}) | "
                            f"자동 삭제 예정일: {format_date_kr(expire_dt)}"
                        )

                # 장 마감 전 15:15~15:20 구간에 체결이 뜸한 보유·대기 종목도 20일선 점검 누락 방지 (J존 + N존, 감시대기 제외)
                cur_time = current_dt.time()
                if MA20_CHECK_START <= cur_time <= MA20_CHECK_END:
                    for item, elapsed_bdays in eligible_buy + hold_only:
                        st = self.states.get(item.code)
                        if st and st.active and st.ma20_checked_date != today_str:
                            self.process_eligible_stock(item, elapsed_bdays, now_kst())
                    for item, elapsed_bdays in n_eligible_buy + n_hold_only:
                        st = self.states.get(make_state_key(item.code, "N"))
                        if st and st.active and st.ma20_checked_date != today_str:
                            try:
                                self._wait_stock_call_interval()
                                nq = self.fetch_price(item.code, item.name)
                                self._last_quote_call_monotonic = time.monotonic()
                                self.evaluate_nzone_quote(item, elapsed_bdays, nq, now_kst(), force_log=True)
                            except Exception as exc:
                                log(f"[N존 20선 점검 오류] {item.name}({item.code}): {exc}", level="WARN")

                # 장 마감 일일 요약 텔레그램 알림 (KRX 영업일 15:35 이후 1일 1회, 컨트롤러와 중복 방지)
                if is_krx_business_day(today_date) and dt_time(15, 35, 0) <= cur_time <= dt_time(20, 0, 0):
                    tg_cfg = load_telegram_config()
                    if tg_cfg.get("enabled") and tg_cfg.get("last_daily_summary_date") != today_str:
                        if mark_daily_summary_sent(today_str):
                            self._send_bot_daily_summary(today_str)

                is_first_loop = False
                time.sleep(5.0)
        except KeyboardInterrupt:
            log("사용자 요청(Ctrl+C)으로 잔나비 봇을 안전하게 종료합니다.")
        except Exception as exc:
            log(f"[치명적 예외] 봇 실행 중 예기치 않은 오류: {exc}", level="ERROR")
            notify_telegram(f"🚨 [시스템 오류: 봇 예외 종료]\n• 계좌: {ALLOWED_PROFILE}\n• 사유: {exc}")
            raise
        finally:
            if self._hub is not None:
                self._hub.stop()

    def _send_bot_daily_summary(self, today_str: str) -> None:
        """장 마감 후(15:35) 당일 매매 건수·실현손익·일별 수익률·보유 현황 요약을 텔레그램으로 발송합니다."""
        try:
            ymd = today_str.replace("-", "")
            rlzt_pl = 0
            trade_cnt = 0
            day_ret = 0.0
            try:
                daily_raw = run_kiwoomcli(
                    [
                        "domestic",
                        "accounts",
                        "realized-profit-daily",
                        "--from",
                        ymd,
                        "--to",
                        ymd,
                        "--pages",
                        "0",
                        "--profile",
                        ALLOWED_PROFILE,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                for row in (daily_raw.get("dt_rlzt_pl") or []):
                    if isinstance(row, dict) and str(row.get("dt") or "").strip() == ymd:
                        rlzt_pl += parse_kiwoom_int(row.get("tdy_sel_pl"))
                        buy_a = parse_kiwoom_int(row.get("buy_amt"))
                        if buy_a > 0:
                            day_ret = round((rlzt_pl / buy_a) * 100.0, 2)
                        trade_cnt += 1
            except Exception:
                pass

            holdings_lines: list[str] = []
            try:
                h_raw = run_kiwoomcli(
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
                        ALLOWED_PROFILE,
                        "--format",
                        "json",
                    ],
                    expect_json=True,
                )
                for row in (h_raw.get("acnt_evlt_remn_indv_tot") or []):
                    if not isinstance(row, dict):
                        continue
                    qty = parse_kiwoom_int(row.get("rmnd_qty"))
                    if qty <= 0:
                        continue
                    nm = str(row.get("stk_nm") or row.get("stk_cd") or "").strip()
                    prft_rt = parse_kiwoom_float(row.get("prft_rt"))
                    ev_pl = parse_kiwoom_int(row.get("evltv_prft"))
                    holdings_lines.append(f"  - {nm}: {qty:,}주 ({ev_pl:+,}원 / {prft_rt:+.2f}%)")
            except Exception:
                for st in self.states.values():
                    if st.active and st.holding_qty > 0:
                        holdings_lines.append(f"  - {st.name}: {st.holding_qty:,}주 (평단 {st.avg_price:,.0f}원)")

            hold_txt = "\n".join(holdings_lines) if holdings_lines else "  - 현재 보유 종목 없음"
            notify_telegram(
                f"📊 [🐵 잔나비 · 장 마감 일일 요약] ({today_str})\n"
                f"• 당일 매매 건수: {trade_cnt}건\n"
                f"• 당일 실현손익: {rlzt_pl:+,}원 ({day_ret:+.2f}%)\n"
                f"• 현재 보유 현황:\n{hold_txt}"
            )
            log(f"[텔레그램] 장 마감 일일 요약({today_str}) 발송 요청 완료")
        except Exception as exc:
            log(f"[텔레그램] 장 마감 일일 요약 생성 오류(무시): {exc}", level="WARN")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="kiwoomcli J존 자동 계산 + 4% 반등 재설정 + 3단계 분할 익절 + 예수금 자동 배분 봇"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="예수금 배분 및 관심 종목 1회 점검 후 종료합니다.",
    )
    parser.add_argument(
        "--rebalance",
        action="store_true",
        help="당일 잠긴 예산을 무시하고 현재 계좌 예수금과 활성 종목 수 N 기준으로 배분액을 다시 계산합니다.",
    )
    return parser.parse_args()


def main() -> None:
    configure_console_encoding()
    args = parse_args()

    # 단일 인스턴스 잠금 (연속 감시 실행 시 중복 프로세스 완전 차단)
    instance_lock: SingleInstanceLock | None = None
    if not args.once:
        instance_lock = SingleInstanceLock()
        acquired, existing_pid = instance_lock.acquire()
        if not acquired:
            pid_hint = f"PID {existing_pid}" if existing_pid > 0 else "기존 인스턴스"
            log(
                f"[중복 실행 차단] 이미 잔나비 봇({pid_hint})이 실행 중이므로 중복 실행을 즉시 중단합니다.",
                level="WARN",
            )
            sys.exit(0)

    try:
        validate_startup_safety()
        bot = FZoneAutoBot(rebalance=args.rebalance)
        bot.run(once=args.once)
    except SystemExit:
        raise
    except Exception as exc:
        log(f"[봇 비정상 종료] {exc}", level="ERROR")
        notify_telegram(f"🚨 [시스템 오류: 봇 비정상 종료]\n• 계좌: {ALLOWED_PROFILE}\n• 사유: {exc}")
        raise
    finally:
        if instance_lock is not None:
            instance_lock.release()


if __name__ == "__main__":
    main()
