"""
마켓 대시보드 통합 모듈 (dashboard_module.py).

기존 로컬 Market_Dashboard 의 모든 기능을 J존 자동매매 컨트롤러
(http://localhost:8001) 내부 탭으로 통합하고, 공유 `realtime_hub.py` WebSocket 엔진과
연동하여 실시간 시세 수신(priority='normal') + 초과 종목 저빈도 REST 백업을 제공합니다.

안전 원칙:
- 100% 조회 전용 (주문·계좌 명령은 절대 실행하지 않음).
- 대시보드 내부의 모든 예외는 독립 try-except로 격리되어 J존 자동매매 봇과 주문 로직에
  절대 영향을 주지 않습니다.
- J존 감시/보유 종목(`priority='high'`)이 항상 WebSocket 슬롯 1순위를 점유하며,
  대시보드 종목은 남은 슬롯에 `priority='normal'`로 배정됩니다.
- [📊 마켓 대시보드] 탭이 비활성 상태일 때는 불필요한 REST 백업 조회를 일시 중지합니다.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import json
import logging
import re
import shutil
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Awaitable

from pydantic import BaseModel

from realtime_hub import (
    RealtimeQuoteHub,
    RealtimeTick,
    get_market_session,
    normalize_stock_code,
)

logger = logging.getLogger("fzone_dashboard")

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_CONFIG_PATH = BASE_DIR / "dashboard_config.json"
LEGACY_MARKET_CONFIG_PATH = BASE_DIR / "custom_config.json"

KST = timezone(timedelta(hours=9))
EXCHANGE = "KRX"
TOP_SECTOR_COUNT = 16
TOP_STOCKS_PER_CARD = 4
UPPER_LIMIT_THRESHOLD = 29.5
NEW_LISTING_UPPER_LIMIT_THRESHOLD = 299.5
VALID_DISPLAY_LIMITS: frozenset[int] = frozenset({0, 4, 6, 8})
VALID_MIN_TRADING_VALUES: frozenset[int] = frozenset({0, 100, 300, 500, 1000})

# 저빈도 통합(KRX+NXT) REST 백업 및 구조 동기화 주기 (429 보호)
OVERFLOW_REST_INTERVAL_SEC = 25.0
FULL_STRUCTURE_REFRESH_SEC = 75.0
TAB_ACTIVE_TTL_SEC = 45.0
STOCK_CODE_PATTERN = re.compile(r"^[0-9A-Za-z]{6}$")


# ==================== 요청 모델 ====================

class DashboardRenameThemeRequest(BaseModel):
    custom_name: str


class DashboardAddStockRequest(BaseModel):
    query: str


class DashboardDisplayLimitRequest(BaseModel):
    display_limit: int


class DashboardMinTradingValueRequest(BaseModel):
    min_trading_value_eok: int


class DashboardPinThemeRequest(BaseModel):
    pinned: bool | None = None


class DashboardCreateCustomSectorRequest(BaseModel):
    name: str
    stocks: list[str]
    pinned: bool = True


class DashboardLockSectorsRequest(BaseModel):
    lock_sectors: bool


class DashboardAddFixedSectorRequest(BaseModel):
    code: str
    name: str = ""


class DashboardStockMemoRequest(BaseModel):
    memo: str
    name: str = ""


class DashboardActiveRequest(BaseModel):
    active: bool


class DashboardAddToJzoneRequest(BaseModel):
    code: str
    name: str = ""
    zone: str = "J"  # "J" (J존) | "N" (N존)


# ==================== 유틸 함수 ====================

def now_kst() -> datetime:
    return datetime.now(KST)


def normalize_name(text: str) -> str:
    return re.sub(r"[\s/_-]+", "", str(text or "")).lower()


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
            return int(float(text))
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


def compute_is_upper_limit(
    price: int,
    upper_limit_price: int,
    change_rate: float,
    signal: str = "",
    is_new_listing: bool = False,
) -> bool:
    """
    키움 API 상한가(upl_pric) 기준 실시간 상한가 판별 (래칭/고정 없음).
    1순위: upl_pric > 0 -> price >= upl_pric
    2순위(보조): 신규상장주 >= 299.5%, 일반종목 >= 29.5% (sig 2/3/4/5는 False)
    """
    if upper_limit_price > 0:
        return price >= upper_limit_price
    if is_new_listing:
        return change_rate >= NEW_LISTING_UPPER_LIMIT_THRESHOLD
    sig = str(signal or "").strip()
    if sig in ("2", "3", "4", "5"):
        return False
    if sig == "1":
        return True
    return change_rate >= UPPER_LIMIT_THRESHOLD


def is_rate_limit_error(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(k in lowered for k in ("429", "too many requests", "rate limit", "유량", "호출 횟수", "허용된 요청", "초당"))


# ==================== 설정 파일 로드/마이그레이션/저장 ====================

def default_dashboard_config() -> dict[str, Any]:
    return {
        "renamed_themes": {},
        "added_stocks": {},
        "hidden_themes": {},
        "display_limit": 0,
        "min_trading_value_eok": 0,
        "pinned_themes": [],
        "excluded_stocks": {},
        "new_listings": [],
        "lock_sectors": True,
        "fixed_sectors": [],
        "custom_sectors": {},
        "stock_memos": {},
        "ipo_auto_sync": {
            "last_pre_check_date": "",
            "last_final_check_date": "",
            "last_checked_at": "",
            "last_source": "",
            "last_added": [],
        },
    }


def _clean_stock_entries(entries: Any) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(entries, list):
        return cleaned
    for item in entries:
        if not isinstance(item, dict):
            continue
        code = normalize_stock_code(item.get("code"))
        name = str(item.get("name") or "").strip()
        if code and code not in seen:
            seen.add(code)
            cleaned.append({"code": code, "name": name or code})
    return cleaned


def ensure_dashboard_config_migrated() -> Path:
    """
    dashboard_config.json이 없고 기존 Market_Dashboard/custom_config.json이 있으면
    자동 복사하여 기존 설정(섹터, 고정, 숨김, 메모, 필터)을 100% 유지합니다.
    """
    if DASHBOARD_CONFIG_PATH.exists():
        return DASHBOARD_CONFIG_PATH
    if LEGACY_MARKET_CONFIG_PATH.exists():
        try:
            shutil.copy2(LEGACY_MARKET_CONFIG_PATH, DASHBOARD_CONFIG_PATH)
            logger.info(
                "기존 Market_Dashboard/custom_config.json -> %s 자동 이관 완료",
                DASHBOARD_CONFIG_PATH,
            )
            return DASHBOARD_CONFIG_PATH
        except OSError as exc:
            logger.warning("기존 custom_config.json 자동 복사 실패(기본 설정 생성): %s", exc)
    save_dashboard_config(default_dashboard_config())
    return DASHBOARD_CONFIG_PATH


def load_dashboard_config() -> dict[str, Any]:
    ensure_dashboard_config_migrated()
    base = default_dashboard_config()
    if not DASHBOARD_CONFIG_PATH.exists():
        return base
    try:
        raw = json.loads(DASHBOARD_CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("dashboard_config.json 파싱 실패: %s", exc)
        return base
    if not isinstance(raw, dict):
        return base

    renamed = raw.get("renamed_themes")
    if isinstance(renamed, dict):
        base["renamed_themes"] = {
            str(k).strip(): str(v).strip()
            for k, v in renamed.items()
            if str(k).strip() and str(v).strip()
        }

    added = raw.get("added_stocks")
    if isinstance(added, dict):
        clean_added: dict[str, list[dict[str, str]]] = {}
        for k, v in added.items():
            key = str(k).strip()
            items = _clean_stock_entries(v)
            if key and items:
                clean_added[key] = items
        base["added_stocks"] = clean_added

    hidden = raw.get("hidden_themes")
    if isinstance(hidden, dict):
        base["hidden_themes"] = {
            str(k).strip(): str(v).strip() or str(k).strip()
            for k, v in hidden.items()
            if str(k).strip()
        }
    elif isinstance(hidden, list):
        base["hidden_themes"] = {str(x).strip(): str(x).strip() for x in hidden if str(x).strip()}

    raw_limit = raw.get("display_limit", 0)
    try:
        limit_val = int(raw_limit)
    except (TypeError, ValueError):
        limit_val = 0
    base["display_limit"] = limit_val if limit_val in VALID_DISPLAY_LIMITS else 0

    raw_min_tv = raw.get("min_trading_value_eok", 0)
    try:
        min_tv_val = int(raw_min_tv)
    except (TypeError, ValueError):
        min_tv_val = 0
    base["min_trading_value_eok"] = min_tv_val if min_tv_val in VALID_MIN_TRADING_VALUES else 0

    pinned = raw.get("pinned_themes")
    if isinstance(pinned, list):
        seen_pins: set[str] = set()
        clean_pins: list[str] = []
        for item in pinned:
            code = str(item).strip()
            if code and code not in seen_pins:
                seen_pins.add(code)
                clean_pins.append(code)
        base["pinned_themes"] = clean_pins

    excluded = raw.get("excluded_stocks")
    if isinstance(excluded, dict):
        clean_excluded: dict[str, list[dict[str, str]]] = {}
        for k, v in excluded.items():
            key = str(k).strip()
            items = _clean_stock_entries(v)
            if key and items:
                clean_excluded[key] = items
        base["excluded_stocks"] = clean_excluded

    new_listings = raw.get("new_listings")
    if isinstance(new_listings, list):
        seen_nl: set[str] = set()
        clean_nl: list[str] = []
        for item in new_listings:
            code = normalize_stock_code(item)
            if code and code not in seen_nl:
                seen_nl.add(code)
                clean_nl.append(code)
        base["new_listings"] = clean_nl

    custom_sectors = raw.get("custom_sectors")
    if isinstance(custom_sectors, dict):
        clean_custom: dict[str, dict[str, Any]] = {}
        for k, v in custom_sectors.items():
            sec_id = str(k).strip()
            if not sec_id or not isinstance(v, dict):
                continue
            sec_name = str(v.get("name") or sec_id).strip()
            sec_stocks = _clean_stock_entries(v.get("stocks"))
            clean_custom[sec_id] = {"name": sec_name, "stocks": sec_stocks}
        base["custom_sectors"] = clean_custom

    base["lock_sectors"] = bool(raw.get("lock_sectors", True))

    raw_fixed = raw.get("fixed_sectors")
    if isinstance(raw_fixed, list):
        seen_f: set[str] = set()
        clean_fixed: list[dict[str, str]] = []
        for item in raw_fixed:
            if isinstance(item, dict):
                code = str(item.get("code") or "").strip()
                name = str(item.get("name") or "").strip()
            else:
                code = str(item or "").strip()
                name = ""
            if code and code not in seen_f:
                seen_f.add(code)
                clean_fixed.append({"code": code, "name": name or code})
        base["fixed_sectors"] = clean_fixed

    raw_memos = raw.get("stock_memos")
    if isinstance(raw_memos, dict):
        clean_memos: dict[str, dict[str, str]] = {}
        for k, v in raw_memos.items():
            code = normalize_stock_code(k)
            if not code:
                continue
            if isinstance(v, dict):
                text = str(v.get("text") or "").strip()
                updated_at = str(v.get("updated_at") or "").strip()
                stock_name = str(v.get("name") or "").strip()
            else:
                text = str(v or "").strip()
                updated_at = ""
                stock_name = ""
            if text:
                clean_memos[code] = {
                    "text": text,
                    "updated_at": updated_at,
                    "name": stock_name,
                }
        base["stock_memos"] = clean_memos

    raw_ipo_sync = raw.get("ipo_auto_sync")
    if isinstance(raw_ipo_sync, dict):
        base["ipo_auto_sync"] = {
            "last_pre_check_date": str(raw_ipo_sync.get("last_pre_check_date") or "").strip(),
            "last_final_check_date": str(raw_ipo_sync.get("last_final_check_date") or "").strip(),
            "last_checked_at": str(raw_ipo_sync.get("last_checked_at") or "").strip(),
            "last_source": str(raw_ipo_sync.get("last_source") or "").strip(),
            "last_added": _clean_stock_entries(raw_ipo_sync.get("last_added")),
        }

    return base


def save_dashboard_config(cfg: dict[str, Any]) -> None:
    tmp_path = DASHBOARD_CONFIG_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(DASHBOARD_CONFIG_PATH)


def _compute_sector_metrics(stocks: list[dict[str, Any]]) -> dict[str, Any]:
    if not stocks:
        return {
            "stock_count": 0,
            "avg_change_rate": 0.0,
            "total_trading_value_eok": 0.0,
            "top4_avg_change_rate": 0.0,
            "top4_trading_value_eok": 0.0,
            "has_upper_limit": False,
        }
    total_tv = sum(float(s.get("trading_value_eok") or 0.0) for s in stocks)
    avg_chg = sum(float(s.get("change_rate") or 0.0) for s in stocks) / len(stocks)
    top_by_chg = sorted(stocks, key=lambda s: (float(s.get("change_rate") or 0.0), float(s.get("trading_value_eok") or 0.0)), reverse=True)
    top4 = top_by_chg[:TOP_STOCKS_PER_CARD]
    top4_tv = sum(float(s.get("trading_value_eok") or 0.0) for s in top4)
    top4_avg = sum(float(s.get("change_rate") or 0.0) for s in top4) / len(top4)
    return {
        "stock_count": len(stocks),
        "avg_change_rate": round(avg_chg, 2),
        "total_trading_value_eok": round(total_tv, 1),
        "top4_avg_change_rate": round(top4_avg, 2),
        "top4_trading_value_eok": round(top4_tv, 1),
        "has_upper_limit": any(bool(s.get("is_upper_limit")) for s in stocks),
    }


class MarketDashboardService:
    """
    트레이딩 마켓 대시보드 백엔드 서비스 (J존 컨트롤러 내장 모듈).
    - 공유 `realtime_hub` WebSocket(`priority='normal'`) + 초과 종목 저빈도 REST 백업
    - 공유 CLI 실행기(`run_cli_fn`)를 통해 컨트롤러와 단일 429 유량 보호 락 공유
    """

    def __init__(
        self,
        *,
        run_cli_fn: Callable[[list[str]], Awaitable[Any]],
        get_profile_fn: Callable[[], str],
        get_mode_fn: Callable[[], str],
        get_nxt_enabled_fn: Callable[[], bool],
        realtime_hub: RealtimeQuoteHub,
        get_jzone_codes_fn: Callable[[], set[str]],
        get_zone_codes_map_fn: Callable[[], dict[str, set[str]]] | None = None,
    ) -> None:
        self._run_cli_fn = run_cli_fn
        self._get_profile_fn = get_profile_fn
        self._get_mode_fn = get_mode_fn
        self._get_nxt_enabled_fn = get_nxt_enabled_fn
        self._realtime_hub = realtime_hub
        self._get_jzone_codes_fn = get_jzone_codes_fn
        self._get_zone_codes_map_fn = get_zone_codes_map_fn

        self._config_lock = asyncio.Lock()
        self._data_lock = threading.RLock()
        self._sectors: list[dict[str, Any]] = []
        self._updated_at: str | None = None
        self._is_syncing: bool = False
        self._rate_limited: bool = False
        self._last_error: str | None = None
        self._sync_progress: dict[str, int] = {"done": 0, "total": TOP_SECTOR_COUNT}

        self._refresh_event = asyncio.Event()
        self._bg_task: asyncio.Task[Any] | None = None
        self._initial_sync_done: bool = False
        self._last_full_sync_mono: float = 0.0
        self._last_overflow_sync_mono: float = 0.0

        # 탭 활성 상태 관리 (비활성 시 불필요한 REST 보조 조회 일시 중지)
        self._tab_active: bool = False
        self._tab_active_until_mono: float = 0.0

        # 종목 마스터 & 테마 목록 캐시
        self._stock_master_by_name: dict[str, tuple[str, str]] = {}
        self._stock_master_by_code: dict[str, str] = {}
        self._new_listing_codes: set[str] = set()
        self._stock_master_loaded_at: float = 0.0
        self._kiwoom_themes_cache: list[dict[str, Any]] = []
        self._kiwoom_themes_loaded_at: float = 0.0

        # 실시간 구독 현황
        self._ws_subscribed_codes: set[str] = set()
        self._overflow_codes: list[str] = []

        # 초기 설정 마이그레이션 및 플레이스홀더 구성 (0 API 호출)
        ensure_dashboard_config_migrated()
        self._bootstrap_placeholder_sectors()

    # ==================== 탭 활성 상태 & 생명주기 ====================

    def set_tab_active(self, active: bool) -> dict[str, Any]:
        was_active = self.is_tab_active()
        self._tab_active = bool(active)
        if active:
            self._tab_active_until_mono = time.monotonic() + TAB_ACTIVE_TTL_SEC
            if not self._initial_sync_done or not was_active:
                self._refresh_event.set()
        else:
            self._tab_active_until_mono = 0.0
        return {
            "active": self._tab_active,
            "ws_normal_count": len(self._ws_subscribed_codes),
            "overflow_count": len(self._overflow_codes),
        }

    def mark_tab_active(self) -> None:
        self._tab_active = True
        self._tab_active_until_mono = time.monotonic() + TAB_ACTIVE_TTL_SEC
        if not self._initial_sync_done and not self._is_syncing:
            self._refresh_event.set()

    def is_tab_active(self) -> bool:
        return self._tab_active and time.monotonic() <= self._tab_active_until_mono

    def start(self) -> None:
        if self._bg_task is None or self._bg_task.done():
            self._bg_task = asyncio.create_task(self._background_loop())

    async def stop(self) -> None:
        if self._bg_task is not None and not self._bg_task.done():
            self._bg_task.cancel()
            try:
                await self._bg_task
            except asyncio.CancelledError:
                pass
            self._bg_task = None

    def trigger_refresh(self) -> None:
        self.mark_tab_active()
        self._last_full_sync_mono = 0.0
        self._refresh_event.set()

    def _bootstrap_placeholder_sectors(self) -> None:
        """API 조회 전에도 저장된 15개 고정 섹터·커스텀 종목·메모가 즉시 표시되도록 초기화합니다."""
        try:
            cfg = load_dashboard_config()
            custom_sectors: dict[str, dict[str, Any]] = cfg.get("custom_sectors") or {}
            fixed_sectors: list[dict[str, str]] = cfg.get("fixed_sectors") or []
            added_map: dict[str, list[dict[str, str]]] = cfg.get("added_stocks") or {}
            renamed_map: dict[str, str] = cfg.get("renamed_themes") or {}

            sectors: list[dict[str, Any]] = []
            for idx, entry in enumerate(fixed_sectors):
                code = str(entry.get("code") or "").strip()
                if not code:
                    continue
                is_custom = code in custom_sectors
                orig_name = str(custom_sectors[code]["name"] if is_custom else (entry.get("name") or code)).strip()
                disp_name = renamed_map.get(code) or orig_name

                raw_stocks: list[dict[str, str]] = []
                if is_custom:
                    raw_stocks.extend(custom_sectors[code].get("stocks") or [])
                raw_stocks.extend(added_map.get(code) or [])

                stocks: list[dict[str, Any]] = []
                seen: set[str] = set()
                for st in raw_stocks:
                    sc = normalize_stock_code(st.get("code"))
                    if not sc or sc in seen:
                        continue
                    seen.add(sc)
                    stocks.append(
                        {
                            "code": sc,
                            "name": str(st.get("name") or sc),
                            "price": 0,
                            "upper_limit_price": 0,
                            "change_rate": 0.0,
                            "volume": 0,
                            "trading_value_eok": 0.0,
                            "high_price": 0,
                            "is_upper_limit": False,
                            "is_custom": is_custom or (sc in {normalize_stock_code(a["code"]) for a in (added_map.get(code) or [])}),
                            "exchange": "KRX",
                        }
                    )

                metrics = _compute_sector_metrics(stocks)
                sectors.append(
                    {
                        "code": code,
                        "name": disp_name,
                        "original_name": orig_name,
                        "is_custom_sector": is_custom,
                        "api_rank": idx + 1,
                        "api_change_rate": 0.0,
                        **metrics,
                        "stocks": stocks,
                    }
                )

            with self._data_lock:
                self._sectors = sectors
            self.sync_realtime_subscriptions()
        except Exception as exc:
            logger.warning("대시보드 초기 플레이스홀더 구성 실패: %s", exc)

    # ==================== 실시간 WebSocket 구독 연동 (priority='normal') ====================

    def sync_realtime_subscriptions(self) -> list[str]:
        """
        현재 화면에 노출되는 대시보드 종목들을 `realtime_hub`에 `priority='normal'`로 등록합니다.
        - `priority='high'`(J존 감시·보유 종목)는 절대 밀려나지 않으며, 남은 슬롯에만 배정됩니다.
        - 슬롯을 초과한 종목은 `self._overflow_codes`에 보관해 저빈도 REST 백업으로 조회합니다.
        """
        try:
            cfg = load_dashboard_config()
            hidden_codes = set((cfg.get("hidden_themes") or {}).keys())
            pinned_order = {code: idx for idx, code in enumerate(cfg.get("pinned_themes") or [])}
            if self._get_zone_codes_map_fn is not None:
                zmap = self._get_zone_codes_map_fn() or {}
                jzone_codes = set(zmap.get("J") or set())
                nzone_codes = set(zmap.get("N") or set())
            else:
                jzone_codes = set(self._get_jzone_codes_fn() or set())
                nzone_codes = set()
            all_zone_codes = jzone_codes | nzone_codes

            with self._data_lock:
                visible_sectors = [s for s in self._sectors if s.get("code") not in hidden_codes]
                visible_sectors.sort(
                    key=lambda s: (
                        0 if s.get("code") in pinned_order else 1,
                        pinned_order.get(s.get("code"), 9999),
                        -float(s.get("top4_avg_change_rate") or 0.0),
                    )
                )

                # 1차 우선배정: 각 섹터의 상위 4종목 -> 2차 배정: 나머지 종목
                prioritized_codes: list[str] = []
                seen: set[str] = set()
                for s in visible_sectors:
                    for st in (s.get("stocks") or [])[:TOP_STOCKS_PER_CARD]:
                        c = normalize_stock_code(st.get("code"))
                        if c and STOCK_CODE_PATTERN.match(c) and c not in seen and c not in all_zone_codes:
                            seen.add(c)
                            prioritized_codes.append(c)
                for s in visible_sectors:
                    for st in (s.get("stocks") or [])[TOP_STOCKS_PER_CARD:]:
                        c = normalize_stock_code(st.get("code"))
                        if c and STOCK_CODE_PATTERN.match(c) and c not in seen and c not in all_zone_codes:
                            seen.add(c)
                            prioritized_codes.append(c)

            subscribed_all = self._realtime_hub.set_subscriptions(prioritized_codes, priority="normal")
            sub_set = set(subscribed_all)
            overflow = [c for c in prioritized_codes if c not in sub_set]

            with self._data_lock:
                self._ws_subscribed_codes = sub_set
                self._overflow_codes = overflow
            return subscribed_all
        except Exception as exc:
            logger.warning("대시보드 실시간 구독 동기화 오류(무시): %s", exc)
            return []

    def apply_realtime_tick(self, tick: RealtimeTick) -> dict[str, Any] | None:
        """
        `realtime_hub.py`에서 0B 체결 틱이 들어올 때 대시보드 메모리 캐시를 즉각 갱신하고,
        대시보드 탭이 활성 상태이면 브라우저 SSE 푸시용 경량 패치를 반환합니다.
        """
        try:
            code = normalize_stock_code(tick.code)
            if not code or tick.current_price <= 0:
                return None

            cfg_new_listings: set[str] = set()
            with self._data_lock:
                if not self._sectors:
                    return None
                matched_sectors: list[dict[str, Any]] = []
                updated_stock_payload: dict[str, Any] | None = None
                is_nl = code in self._new_listing_codes

                for sec in self._sectors:
                    sec_hit = False
                    for st in sec.get("stocks") or []:
                        if normalize_stock_code(st.get("code")) != code:
                            continue
                        st["price"] = int(tick.current_price)
                        st["change_rate"] = round(float(tick.change_rate), 2)
                        if tick.open_price > 0:
                            st["open_price"] = int(tick.open_price)
                        if tick.high_price > 0:
                            st["high_price"] = max(int(st.get("high_price") or 0), int(tick.high_price), int(tick.current_price))
                        if tick.low_price > 0:
                            prev_lo = int(st.get("low_price") or 0)
                            st["low_price"] = min(prev_lo, int(tick.low_price), int(tick.current_price)) if prev_lo > 0 else min(int(tick.low_price), int(tick.current_price))
                        combined_tv = (
                            float(tick.combined_trading_value_eok)
                            if float(getattr(tick, "combined_trading_value_eok", 0.0) or 0.0) > 0
                            else self._realtime_hub.get_combined_tv_eok(code, fallback_eok=float(st.get("trading_value_eok") or 0.0))
                        )
                        if combined_tv > 0:
                            st["trading_value_eok"] = round(max(float(st.get("trading_value_eok") or 0.0), combined_tv), 1)
                        if tick.volume > 0:
                            st["volume"] = int(tick.volume)
                        st["exchange"] = tick.exchange or "KRX"
                        st["is_upper_limit"] = compute_is_upper_limit(
                            price=st["price"],
                            upper_limit_price=int(st.get("upper_limit_price") or 0),
                            change_rate=st["change_rate"],
                            is_new_listing=is_nl or (code in cfg_new_listings),
                        )
                        sec_hit = True
                        if updated_stock_payload is None:
                            updated_stock_payload = {
                                "code": code,
                                "price": st["price"],
                                "change_rate": st["change_rate"],
                                "trading_value_eok": st["trading_value_eok"],
                                "open_price": int(st.get("open_price") or 0),
                                "high_price": int(st.get("high_price") or 0),
                                "low_price": int(st.get("low_price") or 0),
                                "is_upper_limit": st["is_upper_limit"],
                                "exchange": st["exchange"],
                                "quote_time": tick.quote_time,
                            }
                    if sec_hit:
                        metrics = _compute_sector_metrics(sec["stocks"])
                        sec.update(metrics)
                        matched_sectors.append(
                            {
                                "code": sec["code"],
                                "top4_avg_change_rate": sec["top4_avg_change_rate"],
                                "top4_trading_value_eok": sec["top4_trading_value_eok"],
                                "avg_change_rate": sec["avg_change_rate"],
                                "total_trading_value_eok": sec["total_trading_value_eok"],
                                "has_upper_limit": sec["has_upper_limit"],
                            }
                        )

                if not matched_sectors or updated_stock_payload is None:
                    return None
                self._updated_at = tick.received_ts

            if not self.is_tab_active():
                return None

            return {
                "stock": updated_stock_payload,
                "sectors": matched_sectors,
                "updated_at": tick.received_ts,
            }
        except Exception as exc:
            logger.debug("대시보드 실시간 틱 반영 오류(격리됨): %s", exc)
            return None

    # ==================== 백그라운드 동기화 (탭 활성 시에만 REST 백업) ====================

    async def _background_loop(self) -> None:
        # 서버 시작 직후에는 컨트롤러/봇 초기화에 API 유량을 양보
        await asyncio.sleep(3.0)
        while True:
            try:
                now_mono = time.monotonic()
                tab_active = self.is_tab_active()

                if not tab_active:
                    # 다른 탭(봇 컨트롤 / 매매 달력)을 보고 있을 때는 REST 보조 조회 일시 중지!
                    self._refresh_event.clear()
                    try:
                        await asyncio.wait_for(self._refresh_event.wait(), timeout=5.0)
                    except asyncio.TimeoutError:
                        continue
                    continue

                need_full = (not self._initial_sync_done) or ((now_mono - self._last_full_sync_mono) >= FULL_STRUCTURE_REFRESH_SEC)
                need_tv_refresh = (
                    self._initial_sync_done
                    and ((now_mono - self._last_overflow_sync_mono) >= OVERFLOW_REST_INTERVAL_SEC)
                )

                if need_full:
                    await self._sync_full_once()
                elif need_tv_refresh:
                    await self._refresh_overflow_stocks_once()
                else:
                    self._refresh_event.clear()
                    try:
                        await asyncio.wait_for(self._refresh_event.wait(), timeout=5.0)
                    except asyncio.TimeoutError:
                        pass
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("대시보드 백그라운드 루프 예외(격리됨): %s", exc)
                self._last_error = f"대시보드 동기화 오류: {exc}"
                await asyncio.sleep(8.0)

    # ==================== 키움 조회 API 래퍼 (컨트롤러 _cli_lock 공유) ====================

    async def _run_readonly_cli(self, sub_args: list[str]) -> dict[str, Any]:
        profile = self._get_profile_fn() or "실전계좌"
        args = [*sub_args, "--profile", profile, "--format", "json"]
        data = await self._run_cli_fn(args)
        if not isinstance(data, dict):
            raise RuntimeError("대시보드 API가 유효한 JSON 객체를 반환하지 않았습니다.")
        return data

    async def _ensure_stock_master(self) -> None:
        if self._stock_master_by_code and (time.monotonic() - self._stock_master_loaded_at) < 3600:
            return
        by_name: dict[str, tuple[str, str]] = {}
        by_code: dict[str, str] = {}
        today_ymd = now_kst().strftime("%Y%m%d")
        new_listings: set[str] = set()

        for mtype in ("kospi", "kosdaq"):
            try:
                data = await self._run_readonly_cli(
                    ["domestic", "stocks", "info-list", "--market-type", mtype, "--pages", "0"]
                )
                for row in (data.get("list") or []):
                    if not isinstance(row, dict):
                        continue
                    code = normalize_stock_code(row.get("code"))
                    name = str(row.get("name") or "").strip()
                    reg_day = str(row.get("regDay") or "").strip()
                    if code and name:
                        by_code[code] = name
                        by_name[normalize_name(name)] = (code, name)
                        if reg_day == today_ymd:
                            new_listings.add(code)
            except Exception as exc:
                logger.warning("대시보드 종목 마스터(%s) 조회 실패: %s", mtype, exc)

        if by_code:
            self._stock_master_by_code = by_code
            self._stock_master_by_name = by_name
            self._new_listing_codes = new_listings
            self._stock_master_loaded_at = time.monotonic()

    async def _fetch_watchlist_quotes(self, codes: list[str]) -> dict[str, dict[str, Any]]:
        """
        ka10095 지정종목 정보요청 (최대 50종목 일괄 조회, upl_pric 포함).
        - 실전 모드에서는 `_AL` 접미사(SOR 통합: KRX + NXT 프리·정규·애프터마켓 전체 합산)로 조회합니다.
        - NXT 거래 제외 종목도 `_AL`이 KRX 단독 시세/거래대금을 자동 반환하며, 혹시 누락되거나 0원인 종목만
          KRX 기본 코드로 1회 안전 폴백 조회합니다.
        """
        clean: list[str] = []
        seen: set[str] = set()
        for raw in codes:
            c = normalize_stock_code(raw)
            if c and c not in seen:
                seen.add(c)
                clean.append(c)
        if not clean:
            return {}

        cfg = load_dashboard_config()
        cfg_nl = set(cfg.get("new_listings") or [])
        use_al = self._get_mode_fn() == "real"
        result: dict[str, dict[str, Any]] = {}

        def _parse_rows(data: dict[str, Any], *, is_combined: bool) -> None:
            for item in (data.get("atn_stk_infr") or []):
                if not isinstance(item, dict):
                    continue
                code = normalize_stock_code(item.get("stk_cd"))
                if not code:
                    continue
                price = abs(parse_signed_int(item.get("cur_prc")))
                if price <= 0:
                    continue
                name = str(item.get("stk_nm") or self._stock_master_by_code.get(code) or code).strip()
                upl_pric = abs(parse_signed_int(item.get("upl_pric")))
                open_pric = abs(parse_signed_int(item.get("open_pric")))
                high_pric = max(abs(parse_signed_int(item.get("high_pric"))), price)
                raw_low = abs(parse_signed_int(item.get("low_pric")))
                low_pric = min(raw_low, price) if raw_low > 0 else 0
                change_rate = round(parse_float(item.get("flu_rt")), 2)
                volume = abs(parse_signed_int(item.get("trde_qty")))
                trde_prica_m = abs(parse_signed_int(item.get("trde_prica")))
                if trde_prica_m > 0:
                    tv_eok = round(trde_prica_m / 100.0, 1)
                else:
                    tv_eok = round((price * volume) / 100_000_000.0, 1)
                sig = str(item.get("pred_pre_sig") or "").strip()
                is_nl = (code in self._new_listing_codes) or (code in cfg_nl)

                result[code] = {
                    "code": code,
                    "name": name,
                    "price": price,
                    "upper_limit_price": upl_pric,
                    "open_price": open_pric,
                    "high_price": high_pric,
                    "low_price": low_pric,
                    "change_rate": change_rate,
                    "volume": volume,
                    "trading_value_eok": tv_eok,
                    "is_upper_limit": compute_is_upper_limit(
                        price=price,
                        upper_limit_price=upl_pric,
                        change_rate=change_rate,
                        signal=sig,
                        is_new_listing=is_nl,
                    ),
                    "exchange": "KRX+NXT" if is_combined else "KRX",
                }

        for i in range(0, len(clean), 50):
            batch = clean[i : i + 50]
            req_codes = [f"{c}_AL" for c in batch] if use_al else batch
            try:
                data = await self._run_readonly_cli(
                    ["domestic", "stocks", "watchlist-info", "--codes", "|".join(req_codes)]
                )
                _parse_rows(data, is_combined=use_al)
            except Exception as exc:
                if is_rate_limit_error(str(exc)):
                    self._rate_limited = True
                    await asyncio.sleep(3.0)
                elif use_al:
                    # _AL 호출 자체가 실패하면 KRX 기본 코드로 안전 폴백
                    try:
                        fb_data = await self._run_readonly_cli(
                            ["domestic", "stocks", "watchlist-info", "--codes", "|".join(batch)]
                        )
                        _parse_rows(fb_data, is_combined=False)
                    except Exception:
                        pass
                continue

            # _AL 응답에서 누락되거나 현재가 0원인 종목만 KRX 단독 폴백 (NXT 제외 종목 보호)
            if use_al:
                missing = [c for c in batch if c not in result or int(result[c].get("price") or 0) <= 0]
                if missing:
                    try:
                        fb_data = await self._run_readonly_cli(
                            ["domestic", "stocks", "watchlist-info", "--codes", "|".join(missing)]
                        )
                        _parse_rows(fb_data, is_combined=False)
                    except Exception:
                        pass

        # realtime_hub에 통합(KRX+NXT) 누적 거래대금 기준선 동기화
        if result:
            self._realtime_hub.update_combined_tv_baselines(
                {c: float(q.get("trading_value_eok") or 0.0) for c, q in result.items() if float(q.get("trading_value_eok") or 0.0) > 0}
            )
        return result

    async def _fetch_theme_stocks(self, theme_code: str) -> list[dict[str, Any]]:
        """ka90002 테마구성종목요청 (실전 모드 시 KRX+NXT 통합 ALL 조회, 실패 시 KRX 폴백)."""
        target_ex = "ALL" if self._get_mode_fn() == "real" else EXCHANGE
        try:
            data = await self._run_readonly_cli(
                [
                    "domestic",
                    "themes",
                    "by-stock",
                    "--code",
                    theme_code,
                    "--days",
                    "1",
                    "--exchange",
                    target_ex,
                    "--pages",
                    "1",
                ]
            )
        except Exception:
            data = await self._run_readonly_cli(
                [
                    "domestic",
                    "themes",
                    "by-stock",
                    "--code",
                    theme_code,
                    "--days",
                    "1",
                    "--exchange",
                    EXCHANGE,
                    "--pages",
                    "1",
                ]
            )
        cfg = load_dashboard_config()
        cfg_nl = set(cfg.get("new_listings") or [])
        stocks: list[dict[str, Any]] = []
        seen: set[str] = set()

        for row in (data.get("thema_comp_stk") or []):
            if not isinstance(row, dict):
                continue
            code = normalize_stock_code(row.get("stk_cd"))
            if not code or code in seen:
                continue
            seen.add(code)
            name = str(row.get("stk_nm") or code).strip()
            price = abs(parse_signed_int(row.get("cur_prc")))
            change_rate = round(parse_float(row.get("flu_rt")), 2)
            volume = abs(parse_signed_int(row.get("acc_trde_qty")))
            tv_eok = round((price * volume) / 100_000_000.0, 1) if price > 0 and volume > 0 else 0.0
            sig = str(row.get("flu_sig") or "").strip()
            is_nl = (code in self._new_listing_codes) or (code in cfg_nl)
            stocks.append(
                {
                    "code": code,
                    "name": name,
                    "price": price,
                    "upper_limit_price": 0,
                    "open_price": 0,
                    "high_price": price,
                    "low_price": 0,
                    "change_rate": change_rate,
                    "volume": volume,
                    "trading_value_eok": tv_eok,
                    "is_upper_limit": compute_is_upper_limit(
                        price=price,
                        upper_limit_price=0,
                        change_rate=change_rate,
                        signal=sig,
                        is_new_listing=is_nl,
                    ),
                    "is_custom": False,
                    "exchange": "KRX",
                }
            )
        return stocks

    def _overlay_realtime_hub_ticks(self, stocks: list[dict[str, Any]]) -> None:
        """realtime_hub 메모리 캐시에 더 최신 0B 실시간 체결가가 있으면 즉시 덧씌웁니다."""
        all_ticks = self._realtime_hub.get_all_latest()
        if not all_ticks:
            return
        for st in stocks:
            code = normalize_stock_code(st.get("code"))
            tick = all_ticks.get(code)
            if tick is None or tick.current_price <= 0:
                continue
            st["price"] = int(tick.current_price)
            st["change_rate"] = round(float(tick.change_rate), 2)
            if tick.open_price > 0:
                st["open_price"] = int(tick.open_price)
            if tick.high_price > 0:
                st["high_price"] = max(int(st.get("high_price") or 0), int(tick.high_price), int(tick.current_price))
            if tick.low_price > 0:
                prev_lo = int(st.get("low_price") or 0)
                st["low_price"] = min(prev_lo, int(tick.low_price), int(tick.current_price)) if prev_lo > 0 else min(int(tick.low_price), int(tick.current_price))
            combined_tv = (
                float(tick.combined_trading_value_eok)
                if float(getattr(tick, "combined_trading_value_eok", 0.0) or 0.0) > 0
                else self._realtime_hub.get_combined_tv_eok(code, fallback_eok=float(st.get("trading_value_eok") or 0.0))
            )
            if combined_tv > 0:
                st["trading_value_eok"] = round(max(float(st.get("trading_value_eok") or 0.0), combined_tv), 1)
            st["exchange"] = tick.exchange or "KRX"
            st["is_upper_limit"] = compute_is_upper_limit(
                price=st["price"],
                upper_limit_price=int(st.get("upper_limit_price") or 0),
                change_rate=st["change_rate"],
                is_new_listing=code in self._new_listing_codes,
            )

    def _build_sector_record(
        self,
        *,
        code: str,
        original_name: str,
        is_custom_sector: bool,
        api_rank: int,
        api_change_rate: float,
        official_stocks: list[dict[str, Any]],
        quotes_map: dict[str, dict[str, Any]],
        cfg: dict[str, Any],
    ) -> dict[str, Any]:
        renamed_map: dict[str, str] = cfg.get("renamed_themes") or {}
        added_list: list[dict[str, str]] = (cfg.get("added_stocks") or {}).get(code) or []
        excluded_codes = {
            normalize_stock_code(e.get("code"))
            for e in ((cfg.get("excluded_stocks") or {}).get(code) or [])
        }
        custom_sec = (cfg.get("custom_sectors") or {}).get(code)

        merged: dict[str, dict[str, Any]] = {}

        if is_custom_sector and isinstance(custom_sec, dict):
            for entry in (custom_sec.get("stocks") or []):
                sc = normalize_stock_code(entry.get("code"))
                if not sc:
                    continue
                q = quotes_map.get(sc)
                merged[sc] = {
                    "code": sc,
                    "name": (q.get("name") if q else None) or str(entry.get("name") or sc),
                    "price": int(q["price"]) if q else 0,
                    "upper_limit_price": int(q["upper_limit_price"]) if q else 0,
                    "open_price": int(q.get("open_price") or 0) if q else 0,
                    "high_price": int(q["high_price"]) if q else 0,
                    "low_price": int(q.get("low_price") or 0) if q else 0,
                    "change_rate": float(q["change_rate"]) if q else 0.0,
                    "volume": int(q["volume"]) if q else 0,
                    "trading_value_eok": float(q["trading_value_eok"]) if q else 0.0,
                    "is_upper_limit": bool(q["is_upper_limit"]) if q else False,
                    "is_custom": True,
                    "exchange": str(q.get("exchange") or "KRX") if q else "KRX",
                }
        else:
            for st in official_stocks:
                sc = normalize_stock_code(st.get("code"))
                if not sc or sc in excluded_codes:
                    continue
                row = dict(st)
                q = quotes_map.get(sc)
                if q:
                    row["price"] = int(q["price"]) or row["price"]
                    row["upper_limit_price"] = int(q["upper_limit_price"])
                    row["open_price"] = int(q.get("open_price") or 0) or int(row.get("open_price") or 0)
                    row["high_price"] = max(int(q["high_price"]), row["price"])
                    row["low_price"] = int(q.get("low_price") or 0) or int(row.get("low_price") or 0)
                    row["change_rate"] = float(q["change_rate"])
                    row["volume"] = int(q["volume"]) or row["volume"]
                    row["trading_value_eok"] = float(q["trading_value_eok"]) or row["trading_value_eok"]
                    row["is_upper_limit"] = bool(q["is_upper_limit"])
                    row["exchange"] = str(q.get("exchange") or "KRX")
                row["is_custom"] = False
                merged[sc] = row

            for entry in added_list:
                sc = normalize_stock_code(entry.get("code"))
                if not sc or sc in merged:
                    continue
                q = quotes_map.get(sc)
                merged[sc] = {
                    "code": sc,
                    "name": (q.get("name") if q else None) or str(entry.get("name") or sc),
                    "price": int(q["price"]) if q else 0,
                    "upper_limit_price": int(q["upper_limit_price"]) if q else 0,
                    "open_price": int(q.get("open_price") or 0) if q else 0,
                    "high_price": int(q["high_price"]) if q else 0,
                    "low_price": int(q.get("low_price") or 0) if q else 0,
                    "change_rate": float(q["change_rate"]) if q else 0.0,
                    "volume": int(q["volume"]) if q else 0,
                    "trading_value_eok": float(q["trading_value_eok"]) if q else 0.0,
                    "is_upper_limit": bool(q["is_upper_limit"]) if q else False,
                    "is_custom": True,
                    "exchange": str(q.get("exchange") or "KRX") if q else "KRX",
                }

        stock_list = list(merged.values())
        self._overlay_realtime_hub_ticks(stock_list)
        metrics = _compute_sector_metrics(stock_list)
        disp_name = renamed_map.get(code) or original_name
        return {
            "code": code,
            "name": disp_name,
            "original_name": original_name,
            "is_custom_sector": is_custom_sector,
            "api_rank": api_rank,
            "api_change_rate": round(api_change_rate, 2),
            **metrics,
            "stocks": stock_list,
        }

    async def _sync_full_once(self) -> None:
        """고정 섹터(또는 lock_sectors=OFF 시 상위 키움 테마) 구성종목 + ka10095 시세/상한가 일괄 동기화."""
        if self._is_syncing:
            return
        self._is_syncing = True
        self._rate_limited = False
        self._last_error = None

        try:
            await self._ensure_stock_master()
            cfg = load_dashboard_config()
            lock_sectors = bool(cfg.get("lock_sectors", True))
            custom_sectors: dict[str, dict[str, Any]] = cfg.get("custom_sectors") or {}
            fixed_sectors: list[dict[str, str]] = cfg.get("fixed_sectors") or []
            hidden_codes = set((cfg.get("hidden_themes") or {}).keys())
            added_map: dict[str, list[dict[str, str]]] = cfg.get("added_stocks") or {}

            target_list: list[dict[str, Any]] = []
            seen_codes: set[str] = set()

            if lock_sectors and fixed_sectors:
                for idx, entry in enumerate(fixed_sectors):
                    code = str(entry.get("code") or "").strip()
                    if not code or code in seen_codes:
                        continue
                    seen_codes.add(code)
                    is_custom = code in custom_sectors
                    orig_name = str(custom_sectors[code]["name"] if is_custom else (entry.get("name") or code)).strip()
                    target_list.append(
                        {
                            "code": code,
                            "original_name": orig_name,
                            "is_custom_sector": is_custom,
                            "api_rank": idx + 1,
                            "api_change_rate": 0.0,
                        }
                    )
            else:
                # 커스텀 섹터 먼저 포함 + 키움 상위 테마(ka90001)
                for idx, (cid, cinfo) in enumerate(custom_sectors.items()):
                    if cid not in seen_codes:
                        seen_codes.add(cid)
                        target_list.append(
                            {
                                "code": cid,
                                "original_name": str(cinfo.get("name") or cid),
                                "is_custom_sector": True,
                                "api_rank": idx + 1,
                                "api_change_rate": 0.0,
                            }
                        )
                try:
                    t_data = await self._run_readonly_cli(
                        [
                            "domestic",
                            "themes",
                            "lookup",
                            "--search-type",
                            "0",
                            "--date-type",
                            "1",
                            "--change-type",
                            "1",
                            "--exchange",
                            EXCHANGE,
                            "--pages",
                            "2",
                        ]
                    )
                    rows = t_data.get("thema_grp") or []
                    if isinstance(rows, list) and rows:
                        self._kiwoom_themes_cache = rows
                        self._kiwoom_themes_loaded_at = time.monotonic()
                        rows_sorted = sorted(rows, key=lambda r: parse_float(r.get("flu_rt")), reverse=True)
                        for idx, row in enumerate(rows_sorted):
                            tcode = str(row.get("thema_grp_cd") or "").strip()
                            tname = str(row.get("thema_nm") or tcode).strip()
                            if not tcode or tcode in seen_codes or tcode in hidden_codes:
                                continue
                            seen_codes.add(tcode)
                            target_list.append(
                                {
                                    "code": tcode,
                                    "original_name": tname,
                                    "is_custom_sector": False,
                                    "api_rank": idx + 1,
                                    "api_change_rate": parse_float(row.get("flu_rt")),
                                }
                            )
                            if len(target_list) >= TOP_SECTOR_COUNT + len(custom_sectors):
                                break
                except Exception as exc:
                    if is_rate_limit_error(str(exc)):
                        self._rate_limited = True
                    else:
                        self._last_error = f"테마 목록 조회 오류: {exc}"

            self._sync_progress = {"done": 0, "total": max(1, len(target_list))}

            # 1) 공식 키움 테마의 구성종목(ka90002) 순차 조회 (단일 _cli_lock으로 429 보호)
            official_by_theme: dict[str, list[dict[str, Any]]] = {}
            all_stock_codes: list[str] = []
            seen_stock_codes: set[str] = set()

            def _collect_code(c: str) -> None:
                nc = normalize_stock_code(c)
                if nc and nc not in seen_stock_codes:
                    seen_stock_codes.add(nc)
                    all_stock_codes.append(nc)

            with self._data_lock:
                prev_map = {s["code"]: s for s in self._sectors}

            for idx, t in enumerate(target_list):
                tcode = t["code"]
                if t["is_custom_sector"]:
                    for st in (custom_sectors.get(tcode, {}).get("stocks") or []):
                        _collect_code(st.get("code", ""))
                else:
                    try:
                        official_stocks = await self._fetch_theme_stocks(tcode)
                        official_by_theme[tcode] = official_stocks
                        for st in official_stocks:
                            _collect_code(st["code"])
                    except Exception as exc:
                        if is_rate_limit_error(str(exc)):
                            self._rate_limited = True
                            await asyncio.sleep(2.5)
                        prev_sec = prev_map.get(tcode)
                        if prev_sec:
                            official_by_theme[tcode] = [
                                dict(s) for s in (prev_sec.get("stocks") or []) if not s.get("is_custom")
                            ]
                            for st in official_by_theme[tcode]:
                                _collect_code(st["code"])
                    for st in (added_map.get(tcode) or []):
                        _collect_code(st.get("code", ""))

                self._sync_progress["done"] = idx + 1

            # 2) ka10095 일괄 조회 (50종목씩 배치)로 정확한 현재가·상한가(upl_pric)·거래대금 획득
            quotes_map = await self._fetch_watchlist_quotes(all_stock_codes)

            # 3) 최종 섹터 레코드 조립 및 저장
            cfg_fresh = load_dashboard_config()
            built_sectors: list[dict[str, Any]] = []
            for t in target_list:
                tcode = t["code"]
                rec = self._build_sector_record(
                    code=tcode,
                    original_name=t["original_name"],
                    is_custom_sector=t["is_custom_sector"],
                    api_rank=t["api_rank"],
                    api_change_rate=t["api_change_rate"],
                    official_stocks=official_by_theme.get(tcode, []),
                    quotes_map=quotes_map,
                    cfg=cfg_fresh,
                )
                built_sectors.append(rec)

            with self._data_lock:
                self._sectors = built_sectors
                self._updated_at = now_kst().strftime("%H:%M:%S")
                self._initial_sync_done = True
                self._last_full_sync_mono = time.monotonic()
                self._last_overflow_sync_mono = time.monotonic()

            # 4) 실시간 WebSocket(priority='normal') 구독 슬롯 갱신
            self.sync_realtime_subscriptions()
        except Exception as exc:
            logger.warning("대시보드 전체 동기화 오류(격리됨): %s", exc)
            self._last_error = f"대시보드 동기화 오류: {exc}"
        finally:
            self._is_syncing = False

    async def _refresh_overflow_stocks_once(self) -> None:
        """
        대시보드 탭이 활성화된 동안 저빈도(25초) 배치 `ka10095(_AL 통합)`로
        노출 종목들의 KRX+NXT 통합 누적 거래대금 및 초과 종목 시세를 갱신합니다.
        (50종목씩 배치 조회이므로 2~3회 호출로 429 부담 없이 NXT 체결분까지 정확히 반영)
        """
        with self._data_lock:
            target_codes: list[str] = []
            seen: set[str] = set()
            for sec in self._sectors:
                for st in sec.get("stocks") or []:
                    sc = normalize_stock_code(st.get("code"))
                    if sc and sc not in seen:
                        seen.add(sc)
                        target_codes.append(sc)
        if not target_codes:
            self._last_overflow_sync_mono = time.monotonic()
            return
        try:
            quotes_map = await self._fetch_watchlist_quotes(target_codes)
            if not quotes_map:
                self._last_overflow_sync_mono = time.monotonic()
                return
            with self._data_lock:
                for sec in self._sectors:
                    changed = False
                    for st in sec.get("stocks") or []:
                        q = quotes_map.get(normalize_stock_code(st.get("code")))
                        if not q:
                            continue
                        st["price"] = int(q["price"]) or st["price"]
                        st["upper_limit_price"] = int(q["upper_limit_price"])
                        if int(q.get("open_price") or 0) > 0:
                            st["open_price"] = int(q["open_price"])
                        st["high_price"] = max(int(q["high_price"]), st["price"])
                        if int(q.get("low_price") or 0) > 0:
                            st["low_price"] = int(q["low_price"])
                        st["change_rate"] = float(q["change_rate"])
                        st["volume"] = int(q["volume"]) or st["volume"]
                        if float(q["trading_value_eok"]) > 0:
                            st["trading_value_eok"] = max(float(st.get("trading_value_eok") or 0.0), float(q["trading_value_eok"]))
                        st["is_upper_limit"] = bool(q["is_upper_limit"])
                        changed = True
                    if changed:
                        sec.update(_compute_sector_metrics(sec["stocks"]))
                self._updated_at = now_kst().strftime("%H:%M:%S")
                self._last_overflow_sync_mono = time.monotonic()
        except Exception as exc:
            logger.debug("대시보드 통합 거래대금 REST 백업 오류(격리됨): %s", exc)
            self._last_overflow_sync_mono = time.monotonic()

    # ==================== 스냅샷 조회 ====================

    def get_snapshot(self, sort_by: str = "change") -> dict[str, Any]:
        cfg = load_dashboard_config()
        renamed_map: dict[str, str] = cfg.get("renamed_themes") or {}
        hidden_map: dict[str, str] = cfg.get("hidden_themes") or {}
        pinned_list: list[str] = cfg.get("pinned_themes") or []
        pinned_order = {c: idx for idx, c in enumerate(pinned_list)}
        excluded_map: dict[str, list[dict[str, str]]] = cfg.get("excluded_stocks") or {}
        stock_memos: dict[str, dict[str, str]] = cfg.get("stock_memos") or {}
        display_limit = int(cfg.get("display_limit") or 0)
        min_tv_eok = int(cfg.get("min_trading_value_eok") or 0)
        lock_sectors = bool(cfg.get("lock_sectors", True))
        if self._get_zone_codes_map_fn is not None:
            zmap = self._get_zone_codes_map_fn() or {}
            jzone_codes = set(zmap.get("J") or set())
            nzone_codes = set(zmap.get("N") or set())
        else:
            jzone_codes = set(self._get_jzone_codes_fn() or set())
            nzone_codes = set()
        all_zone_codes = jzone_codes | nzone_codes
        all_ticks = self._realtime_hub.get_all_latest()
        hub_status = self._realtime_hub.get_status()
        sess = get_market_session(now_kst(), self._get_mode_fn(), nxt_enabled=self._get_nxt_enabled_fn())

        visible_sectors: list[dict[str, Any]] = []
        with self._data_lock:
            sectors_copy = list(self._sectors)
            ws_sub_set = set(self._ws_subscribed_codes)
            overflow_cnt = len(self._overflow_codes)

        for raw_sec in sectors_copy:
            code = str(raw_sec["code"])
            if code in hidden_map:
                continue

            orig_name = str(raw_sec.get("original_name") or raw_sec.get("name") or code)
            disp_name = renamed_map.get(code) or orig_name
            is_renamed = (code in renamed_map) and (renamed_map[code] != orig_name)
            is_pinned = code in pinned_order

            stocks_out: list[dict[str, Any]] = []
            for st in (raw_sec.get("stocks") or []):
                sc = normalize_stock_code(st.get("code"))
                item = dict(st)
                tick = all_ticks.get(sc)
                if tick is not None and tick.current_price > 0:
                    item["price"] = int(tick.current_price)
                    item["change_rate"] = round(float(tick.change_rate), 2)
                    combined_tv = (
                        float(tick.combined_trading_value_eok)
                        if float(getattr(tick, "combined_trading_value_eok", 0.0) or 0.0) > 0
                        else self._realtime_hub.get_combined_tv_eok(sc, fallback_eok=float(item.get("trading_value_eok") or 0.0))
                    )
                    if combined_tv > 0:
                        item["trading_value_eok"] = round(max(float(item.get("trading_value_eok") or 0.0), combined_tv), 1)
                    if tick.open_price > 0:
                        item["open_price"] = int(tick.open_price)
                    if tick.high_price > 0:
                        item["high_price"] = max(int(item.get("high_price") or 0), int(tick.high_price), int(tick.current_price))
                    if tick.low_price > 0:
                        prev_lo = int(item.get("low_price") or 0)
                        item["low_price"] = min(prev_lo, int(tick.low_price), int(tick.current_price)) if prev_lo > 0 else min(int(tick.low_price), int(tick.current_price))
                    item["exchange"] = tick.exchange or sess.exchange
                    item["is_upper_limit"] = compute_is_upper_limit(
                        price=item["price"],
                        upper_limit_price=int(item.get("upper_limit_price") or 0),
                        change_rate=item["change_rate"],
                        is_new_listing=sc in self._new_listing_codes,
                    )
                in_jzone = sc in jzone_codes
                in_nzone = sc in nzone_codes
                zones_list: list[str] = []
                if in_jzone:
                    zones_list.append("J존")
                if in_nzone:
                    zones_list.append("N존")
                item["in_jzone"] = in_jzone
                item["in_nzone"] = in_nzone
                item["zones"] = zones_list
                item["is_ws"] = sc in ws_sub_set
                stocks_out.append(item)

            if sort_by == "amount":
                stocks_out.sort(key=lambda s: (float(s.get("trading_value_eok") or 0.0), float(s.get("change_rate") or 0.0)), reverse=True)
            else:
                stocks_out.sort(key=lambda s: (float(s.get("change_rate") or 0.0), float(s.get("trading_value_eok") or 0.0)), reverse=True)

            filtered_stocks = (
                [s for s in stocks_out if float(s.get("trading_value_eok") or 0.0) >= min_tv_eok]
                if min_tv_eok > 0
                else stocks_out
            )
            top_stocks = filtered_stocks[:TOP_STOCKS_PER_CARD]

            top4_tv = round(sum(float(s.get("trading_value_eok") or 0.0) for s in top_stocks), 1)
            top4_avg = round(
                (sum(float(s.get("change_rate") or 0.0) for s in top_stocks) / len(top_stocks))
                if top_stocks
                else 0.0,
                2,
            )
            total_tv = round(sum(float(s.get("trading_value_eok") or 0.0) for s in stocks_out), 1)
            avg_chg = round(
                (sum(float(s.get("change_rate") or 0.0) for s in stocks_out) / len(stocks_out))
                if stocks_out
                else 0.0,
                2,
            )

            visible_sectors.append(
                {
                    "code": code,
                    "name": disp_name,
                    "original_name": orig_name,
                    "is_renamed": is_renamed,
                    "is_pinned": is_pinned,
                    "is_custom_sector": bool(raw_sec.get("is_custom_sector", False)),
                    "stock_count": len(stocks_out),
                    "filtered_stock_count": len(filtered_stocks),
                    "avg_change_rate": avg_chg,
                    "total_trading_value_eok": total_tv,
                    "top4_avg_change_rate": top4_avg,
                    "top4_trading_value_eok": top4_tv,
                    "has_upper_limit": any(bool(s.get("is_upper_limit")) for s in stocks_out),
                    "top_stocks": top_stocks,
                    "all_stocks": stocks_out,
                    "excluded_stocks": excluded_map.get(code, []),
                }
            )

        # 상단 고정 섹터 우선 -> 정렬 기준(상승률순 / 거래대금순)
        def _sector_sort_key(sec: dict[str, Any]) -> tuple[int, int, float, float]:
            is_pin = sec["is_pinned"]
            pin_idx = pinned_order.get(sec["code"], 9999) if is_pin else 9999
            if sort_by == "amount":
                return (0 if is_pin else 1, pin_idx, -sec["top4_trading_value_eok"], -sec["top4_avg_change_rate"])
            return (0 if is_pin else 1, pin_idx, -sec["top4_avg_change_rate"], -sec["top4_trading_value_eok"])

        visible_sectors.sort(key=_sector_sort_key)
        total_visible = len(visible_sectors)
        shown_sectors = visible_sectors[:display_limit] if display_limit > 0 else visible_sectors

        hidden_list = [
            {
                "code": hcode,
                "name": renamed_map.get(hcode) or hname,
                "original_name": hname,
            }
            for hcode, hname in hidden_map.items()
        ]
        hidden_list.sort(key=lambda x: x["name"])

        return {
            "sort": sort_by,
            "display_limit": display_limit,
            "min_trading_value_eok": min_tv_eok,
            "lock_sectors": lock_sectors,
            "count": len(shown_sectors),
            "total_visible_count": total_visible,
            "pinned_count": len(pinned_list),
            "hidden_count": len(hidden_list),
            "hidden_themes": hidden_list,
            "stock_memos": stock_memos,
            "jzone_codes": sorted(jzone_codes),
            "nzone_codes": sorted(nzone_codes),
            "sectors": shown_sectors,
            "updated_at": self._updated_at,
            "is_syncing": self._is_syncing,
            "rate_limited": self._rate_limited,
            "error": self._last_error,
            "sync_progress": dict(self._sync_progress),
            "realtime": {
                **hub_status,
                "ws_dashboard_count": len(ws_sub_set - all_zone_codes),
                "overflow_rest_count": overflow_cnt,
            },
        }

    # ==================== 사용자 CRUD (100% 기존 기능 이식) ====================

    async def set_display_limit(self, display_limit: int) -> dict[str, Any]:
        if display_limit not in VALID_DISPLAY_LIMITS:
            raise ValueError("지원하지 않는 표시 개수입니다. (0, 4, 6, 8)")
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["display_limit"] = display_limit
            save_dashboard_config(cfg)
        return {"display_limit": display_limit}

    async def set_min_trading_value(self, min_eok: int) -> dict[str, Any]:
        if min_eok not in VALID_MIN_TRADING_VALUES:
            raise ValueError("지원하지 않는 최소 거래대금 필터입니다. (0, 100, 300, 500, 1000)")
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["min_trading_value_eok"] = min_eok
            save_dashboard_config(cfg)
        return {"min_trading_value_eok": min_eok}

    async def set_lock_sectors(self, locked: bool) -> dict[str, Any]:
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["lock_sectors"] = bool(locked)
            if locked and not cfg.get("fixed_sectors"):
                with self._data_lock:
                    cfg["fixed_sectors"] = [
                        {"code": s["code"], "name": s.get("original_name") or s["name"]}
                        for s in self._sectors
                    ]
            save_dashboard_config(cfg)
        self._last_full_sync_mono = 0.0
        self._refresh_event.set()
        return {"lock_sectors": bool(locked)}

    async def rename_theme(self, theme_code: str, custom_name: str) -> dict[str, Any]:
        code = str(theme_code or "").strip()
        name = str(custom_name or "").strip()
        if not code or not name:
            raise ValueError("섹터 이름을 입력해 주세요.")
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["renamed_themes"][code] = name
            save_dashboard_config(cfg)
        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == code:
                    sec["name"] = name
        return {"code": code, "custom_name": name}

    async def reset_theme_name(self, theme_code: str) -> dict[str, Any]:
        code = str(theme_code or "").strip()
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["renamed_themes"].pop(code, None)
            save_dashboard_config(cfg)
        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == code:
                    sec["name"] = sec.get("original_name") or code
        return {"code": code, "reset": True}

    async def toggle_pin_theme(self, theme_code: str, pinned: bool | None = None) -> dict[str, Any]:
        code = str(theme_code or "").strip()
        async with self._config_lock:
            cfg = load_dashboard_config()
            pins: list[str] = list(cfg.get("pinned_themes") or [])
            currently = code in pins
            next_state = (not currently) if pinned is None else bool(pinned)
            if next_state and not currently:
                pins.append(code)
            elif not next_state and currently:
                pins = [p for p in pins if p != code]
            cfg["pinned_themes"] = pins
            save_dashboard_config(cfg)
        self.sync_realtime_subscriptions()
        return {"code": code, "pinned": next_state}

    async def hide_theme(self, theme_code: str) -> dict[str, Any]:
        code = str(theme_code or "").strip()
        orig_name = code
        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == code:
                    orig_name = str(sec.get("original_name") or sec.get("name") or code)
                    break
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["hidden_themes"][code] = orig_name
            cfg["pinned_themes"] = [p for p in (cfg.get("pinned_themes") or []) if p != code]
            save_dashboard_config(cfg)
        self.sync_realtime_subscriptions()
        return {"code": code, "hidden": True}

    async def unhide_theme(self, theme_code: str) -> dict[str, Any]:
        code = str(theme_code or "").strip()
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["hidden_themes"].pop(code, None)
            save_dashboard_config(cfg)
        self.sync_realtime_subscriptions()
        return {"code": code, "hidden": False}

    async def unhide_all_themes(self) -> dict[str, Any]:
        async with self._config_lock:
            cfg = load_dashboard_config()
            count = len(cfg.get("hidden_themes") or {})
            cfg["hidden_themes"] = {}
            save_dashboard_config(cfg)
        self.sync_realtime_subscriptions()
        return {"restored_count": count}

    async def _resolve_stock_query(self, query: str) -> tuple[str, str]:
        token = str(query or "").strip()
        if not token:
            raise ValueError("종목명 또는 6자리 종목코드를 입력해 주세요.")
        clean_code = normalize_stock_code(token)
        if STOCK_CODE_PATTERN.match(clean_code) and any(ch.isdigit() for ch in clean_code):
            if clean_code in self._stock_master_by_code:
                return clean_code, self._stock_master_by_code[clean_code]
            quotes = await self._fetch_watchlist_quotes([clean_code])
            if clean_code in quotes:
                return clean_code, quotes[clean_code]["name"]
            return clean_code, clean_code

        await self._ensure_stock_master()
        norm_q = normalize_name(token)
        if norm_q in self._stock_master_by_name:
            return self._stock_master_by_name[norm_q]

        starts = [pair for k, pair in self._stock_master_by_name.items() if k.startswith(norm_q)]
        if len(starts) == 1:
            return starts[0]
        contains = [pair for k, pair in self._stock_master_by_name.items() if norm_q in k]
        if len(contains) == 1:
            return contains[0]
        if contains:
            sample = ", ".join(f"{nm}({cd})" for cd, nm in contains[:5])
            raise LookupError(f"'{token}'과 일치하는 종목이 여러 개입니다: {sample}")
        raise LookupError(f"'{token}' 종목을 찾을 수 없습니다.")

    async def create_custom_sector(self, name: str, stock_queries: list[str], pinned: bool = True) -> dict[str, Any]:
        sec_name = str(name or "").strip()
        if not sec_name:
            raise ValueError("섹터 이름을 입력해 주세요.")
        tokens = [str(x).strip() for x in (stock_queries or []) if str(x).strip()]
        if not tokens:
            raise ValueError("최소 1개 이상의 종목을 입력해 주세요.")

        resolved: list[dict[str, str]] = []
        seen: set[str] = set()
        not_found: list[str] = []
        for tok in tokens:
            try:
                sc, sn = await self._resolve_stock_query(tok)
                if sc not in seen:
                    seen.add(sc)
                    resolved.append({"code": sc, "name": sn})
            except Exception:
                not_found.append(tok)

        if not resolved:
            raise ValueError(f"유효한 종목을 찾지 못했습니다: {', '.join(not_found[:5])}")

        quotes_map = await self._fetch_watchlist_quotes([r["code"] for r in resolved])
        sec_id = f"custom_{int(time.time() * 1000)}"

        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["custom_sectors"][sec_id] = {"name": sec_name, "stocks": resolved}
            if not any(f.get("code") == sec_id for f in (cfg.get("fixed_sectors") or [])):
                cfg["fixed_sectors"].append({"code": sec_id, "name": sec_name})
            if pinned and sec_id not in (cfg.get("pinned_themes") or []):
                cfg["pinned_themes"].append(sec_id)
            save_dashboard_config(cfg)

        new_rec = self._build_sector_record(
            code=sec_id,
            original_name=sec_name,
            is_custom_sector=True,
            api_rank=999,
            api_change_rate=0.0,
            official_stocks=[],
            quotes_map=quotes_map,
            cfg=load_dashboard_config(),
        )
        with self._data_lock:
            self._sectors.append(new_rec)
        self.sync_realtime_subscriptions()
        return {"sector": new_rec, "not_found": not_found}

    async def delete_custom_sector(self, sector_code: str) -> dict[str, Any]:
        code = str(sector_code or "").strip()
        async with self._config_lock:
            cfg = load_dashboard_config()
            if code not in (cfg.get("custom_sectors") or {}):
                raise LookupError(f"커스텀 섹터({code})를 찾을 수 없습니다.")
            cfg["custom_sectors"].pop(code, None)
            cfg["fixed_sectors"] = [f for f in (cfg.get("fixed_sectors") or []) if f.get("code") != code]
            cfg["pinned_themes"] = [p for p in (cfg.get("pinned_themes") or []) if p != code]
            cfg["renamed_themes"].pop(code, None)
            cfg["hidden_themes"].pop(code, None)
            save_dashboard_config(cfg)
        with self._data_lock:
            self._sectors = [s for s in self._sectors if s["code"] != code]
        self.sync_realtime_subscriptions()
        return {"code": code, "deleted": True}

    async def list_kiwoom_themes(self, query: str = "", remote: bool = False) -> list[dict[str, Any]]:
        q = str(query or "").strip()
        if remote or not self._kiwoom_themes_cache or (time.monotonic() - self._kiwoom_themes_loaded_at) > 600:
            args = [
                "domestic",
                "themes",
                "lookup",
                "--search-type",
                "1" if (remote and q) else "0",
                "--date-type",
                "1",
                "--change-type",
                "1",
                "--exchange",
                EXCHANGE,
                "--pages",
                "3",
            ]
            if remote and q:
                args.extend(["--theme-name", q])
            try:
                data = await self._run_readonly_cli(args)
                rows = data.get("thema_grp") or []
                if isinstance(rows, list) and not (remote and q):
                    self._kiwoom_themes_cache = rows
                    self._kiwoom_themes_loaded_at = time.monotonic()
            except Exception as exc:
                logger.warning("키움 테마 목록 조회 오류: %s", exc)
                rows = list(self._kiwoom_themes_cache)
        else:
            rows = list(self._kiwoom_themes_cache)

        cfg = load_dashboard_config()
        fixed_codes = {f.get("code") for f in (cfg.get("fixed_sectors") or [])}
        norm_q = normalize_name(q)
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("thema_grp_cd") or "").strip()
            name = str(row.get("thema_nm") or code).strip()
            if not code or code in seen:
                continue
            if norm_q and norm_q not in normalize_name(name) and norm_q not in code.lower():
                continue
            seen.add(code)
            out.append(
                {
                    "code": code,
                    "name": name,
                    "change_rate": round(parse_float(row.get("flu_rt")), 2),
                    "stock_count": parse_signed_int(row.get("stk_num")),
                    "already_added": code in fixed_codes,
                }
            )
        out.sort(key=lambda x: x["change_rate"], reverse=True)
        return out[:80]

    async def add_kiwoom_theme_to_fixed(self, theme_code: str, theme_name: str = "") -> dict[str, Any]:
        code = str(theme_code or "").strip()
        if not code:
            raise ValueError("테마 코드가 필요합니다.")
        name = str(theme_name or code).strip()

        official_stocks = await self._fetch_theme_stocks(code)
        quotes_map = await self._fetch_watchlist_quotes([s["code"] for s in official_stocks])

        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["hidden_themes"].pop(code, None)
            if not any(f.get("code") == code for f in (cfg.get("fixed_sectors") or [])):
                cfg["fixed_sectors"].append({"code": code, "name": name})
            save_dashboard_config(cfg)

        new_rec = self._build_sector_record(
            code=code,
            original_name=name,
            is_custom_sector=False,
            api_rank=999,
            api_change_rate=0.0,
            official_stocks=official_stocks,
            quotes_map=quotes_map,
            cfg=load_dashboard_config(),
        )
        with self._data_lock:
            self._sectors = [s for s in self._sectors if s["code"] != code]
            self._sectors.append(new_rec)
        self.sync_realtime_subscriptions()
        return {"sector": new_rec}

    async def add_custom_stock(self, theme_code: str, query: str) -> dict[str, Any]:
        tcode = str(theme_code or "").strip()
        sc, sn = await self._resolve_stock_query(query)
        quotes = await self._fetch_watchlist_quotes([sc])
        q = quotes.get(sc)
        if q and q.get("name"):
            sn = q["name"]

        async with self._config_lock:
            cfg = load_dashboard_config()
            is_custom_sector = tcode in (cfg.get("custom_sectors") or {})
            if is_custom_sector:
                lst = list(cfg["custom_sectors"][tcode].get("stocks") or [])
                if not any(normalize_stock_code(x.get("code")) == sc for x in lst):
                    lst.append({"code": sc, "name": sn})
                    cfg["custom_sectors"][tcode]["stocks"] = lst
            else:
                # 제외 목록에 있었으면 복원
                excl = (cfg.get("excluded_stocks") or {}).get(tcode) or []
                new_excl = [x for x in excl if normalize_stock_code(x.get("code")) != sc]
                if new_excl:
                    cfg["excluded_stocks"][tcode] = new_excl
                else:
                    cfg["excluded_stocks"].pop(tcode, None)

                added = list((cfg.get("added_stocks") or {}).get(tcode) or [])
                if not any(normalize_stock_code(x.get("code")) == sc for x in added):
                    added.append({"code": sc, "name": sn})
                    cfg["added_stocks"][tcode] = added
            save_dashboard_config(cfg)

        new_stock = {
            "code": sc,
            "name": sn,
            "price": int(q["price"]) if q else 0,
            "upper_limit_price": int(q["upper_limit_price"]) if q else 0,
            "open_price": int(q.get("open_price") or 0) if q else 0,
            "high_price": int(q["high_price"]) if q else 0,
            "low_price": int(q.get("low_price") or 0) if q else 0,
            "change_rate": float(q["change_rate"]) if q else 0.0,
            "volume": int(q["volume"]) if q else 0,
            "trading_value_eok": float(q["trading_value_eok"]) if q else 0.0,
            "is_upper_limit": bool(q["is_upper_limit"]) if q else False,
            "is_custom": True,
            "exchange": str(q.get("exchange") or "KRX") if q else "KRX",
        }
        self._overlay_realtime_hub_ticks([new_stock])

        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == tcode:
                    sec["stocks"] = [s for s in sec["stocks"] if normalize_stock_code(s.get("code")) != sc]
                    sec["stocks"].append(new_stock)
                    sec.update(_compute_sector_metrics(sec["stocks"]))
                    break
        self.sync_realtime_subscriptions()
        return {"added": new_stock}

    async def remove_custom_stock(self, theme_code: str, stock_code: str) -> dict[str, Any]:
        tcode = str(theme_code or "").strip()
        sc = normalize_stock_code(stock_code)
        removed_name = sc
        action = "removed_custom"

        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == tcode:
                    for s in sec["stocks"]:
                        if normalize_stock_code(s.get("code")) == sc:
                            removed_name = str(s.get("name") or sc)
                            break

        async with self._config_lock:
            cfg = load_dashboard_config()
            if tcode in (cfg.get("custom_sectors") or {}):
                lst = cfg["custom_sectors"][tcode].get("stocks") or []
                cfg["custom_sectors"][tcode]["stocks"] = [
                    x for x in lst if normalize_stock_code(x.get("code")) != sc
                ]
                action = "removed_custom"
            else:
                added = (cfg.get("added_stocks") or {}).get(tcode) or []
                was_added = any(normalize_stock_code(x.get("code")) == sc for x in added)
                if was_added:
                    new_added = [x for x in added if normalize_stock_code(x.get("code")) != sc]
                    if new_added:
                        cfg["added_stocks"][tcode] = new_added
                    else:
                        cfg["added_stocks"].pop(tcode, None)
                    action = "removed_added"
                else:
                    excl = list((cfg.get("excluded_stocks") or {}).get(tcode) or [])
                    if not any(normalize_stock_code(x.get("code")) == sc for x in excl):
                        excl.append({"code": sc, "name": removed_name})
                        cfg["excluded_stocks"][tcode] = excl
                    action = "excluded_official"
            save_dashboard_config(cfg)

        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == tcode:
                    sec["stocks"] = [s for s in sec["stocks"] if normalize_stock_code(s.get("code")) != sc]
                    sec.update(_compute_sector_metrics(sec["stocks"]))
                    break
        self.sync_realtime_subscriptions()
        return {"code": sc, "removed_name": removed_name, "action": action}

    async def restore_excluded_stock(self, theme_code: str, stock_code: str) -> dict[str, Any]:
        tcode = str(theme_code or "").strip()
        sc = normalize_stock_code(stock_code)
        restored_name = sc

        async with self._config_lock:
            cfg = load_dashboard_config()
            excl = (cfg.get("excluded_stocks") or {}).get(tcode) or []
            for item in excl:
                if normalize_stock_code(item.get("code")) == sc:
                    restored_name = str(item.get("name") or sc)
                    break
            new_excl = [x for x in excl if normalize_stock_code(x.get("code")) != sc]
            if new_excl:
                cfg["excluded_stocks"][tcode] = new_excl
            else:
                cfg["excluded_stocks"].pop(tcode, None)
            save_dashboard_config(cfg)

        quotes = await self._fetch_watchlist_quotes([sc])
        q = quotes.get(sc)
        restored_stock = {
            "code": sc,
            "name": (q.get("name") if q else None) or restored_name,
            "price": int(q["price"]) if q else 0,
            "upper_limit_price": int(q["upper_limit_price"]) if q else 0,
            "open_price": int(q.get("open_price") or 0) if q else 0,
            "high_price": int(q["high_price"]) if q else 0,
            "low_price": int(q.get("low_price") or 0) if q else 0,
            "change_rate": float(q["change_rate"]) if q else 0.0,
            "volume": int(q["volume"]) if q else 0,
            "trading_value_eok": float(q["trading_value_eok"]) if q else 0.0,
            "is_upper_limit": bool(q["is_upper_limit"]) if q else False,
            "is_custom": False,
            "exchange": str(q.get("exchange") or "KRX") if q else "KRX",
        }
        self._overlay_realtime_hub_ticks([restored_stock])

        with self._data_lock:
            for sec in self._sectors:
                if sec["code"] == tcode:
                    if not any(normalize_stock_code(s.get("code")) == sc for s in sec["stocks"]):
                        sec["stocks"].append(restored_stock)
                        sec.update(_compute_sector_metrics(sec["stocks"]))
                    break
        self.sync_realtime_subscriptions()
        return {"restored": restored_stock}

    async def save_stock_memo(self, stock_code: str, memo_text: str, stock_name: str = "") -> dict[str, Any]:
        sc = normalize_stock_code(stock_code)
        if not sc:
            raise ValueError("유효한 종목코드가 필요합니다.")
        text = str(memo_text or "").strip()
        async with self._config_lock:
            cfg = load_dashboard_config()
            if not text:
                cfg["stock_memos"].pop(sc, None)
                save_dashboard_config(cfg)
                return {"code": sc, "deleted": True}
            ts = now_kst().strftime("%Y-%m-%d %H:%M:%S")
            existing_name = (cfg["stock_memos"].get(sc) or {}).get("name", "")
            cfg["stock_memos"][sc] = {
                "text": text,
                "updated_at": ts,
                "name": str(stock_name or existing_name or self._stock_master_by_code.get(sc) or sc).strip(),
            }
            save_dashboard_config(cfg)
        return {"code": sc, "memo": cfg["stock_memos"][sc]}

    async def delete_stock_memo(self, stock_code: str) -> dict[str, Any]:
        sc = normalize_stock_code(stock_code)
        if not sc:
            raise ValueError("유효한 종목코드가 필요합니다.")
        async with self._config_lock:
            cfg = load_dashboard_config()
            cfg["stock_memos"].pop(sc, None)
            save_dashboard_config(cfg)
        return {"code": sc, "deleted": True}

    # ==================== 당일 신규상장주 자동 조회 & '신규주' 카드 등록 ====================

    @staticmethod
    def _is_eligible_ipo_common_stock(
        name: str,
        *,
        market_name: str = "",
        company_class: str = "",
        up_name: str = "",
        audit_info: str = "",
        state_txt: str = "",
    ) -> bool:
        """스팩(SPAC), ETF, ETN, 리츠(REITs), 관리·거래정지 종목을 제외하고 일반 신규상장 주식만 통과시킵니다."""
        upper_nm = str(name or "").strip().upper()
        if not upper_nm:
            return False
        upper_mkt = str(market_name or "").strip().upper()
        if upper_mkt in ("ETF", "ETN", "ELW", "KONEX", "코넥스"):
            return False
        combined_meta = f"{upper_nm} {str(company_class or '').upper()} {str(up_name or '').upper()}"
        for kw in ("스팩", "SPAC", "ETF", "ETN", "리츠", "REIT", "인버스", "레버리지", "선물", "채권", "신주인수권"):
            if kw in combined_meta:
                return False
        if "관리종목" in str(audit_info or "") or "관리종목" in str(state_txt or "") or "거래정지" in str(state_txt or ""):
            return False
        return True

    @classmethod
    def _fetch_krx_kind_today_ipos_sync(cls, target_date_str: str) -> list[dict[str, str]]:
        """보조 소스: KRX KIND 상장법인목록에서 당일(YYYY-MM-DD) 신규상장 일반 주식을 조회합니다."""
        url = "https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml,*/*",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_bytes = resp.read()

        text = ""
        for enc in ("euc-kr", "cp949", "utf-8"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            text = raw_bytes.decode("cp949", errors="ignore")

        results: list[dict[str, str]] = []
        seen: set[str] = set()
        # KIND 엑셀(HTML 테이블) 행 파싱: 회사명, 시장구분, 종목코드, 업종, 주요제품, 상장일 ...
        for tr_match in re.finditer(r"<tr[^>]*>(.*?)</tr>", text, re.IGNORECASE | re.DOTALL):
            row_html = tr_match.group(1)
            if target_date_str not in row_html:
                continue
            cells = [
                html_lib.unescape(re.sub(r"<[^>]+>", "", td)).strip()
                for td in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.IGNORECASE | re.DOTALL)
            ]
            if len(cells) < 5:
                continue
            # 상장일이 target_date_str과 정확히 일치하는 행만 추출
            if not any(c == target_date_str for c in cells):
                continue
            name = cells[0]
            # 6자리 종목코드 탐색 (시장구분 유무에 관계없이 정확히 추출)
            code = ""
            market_nm = ""
            for cell in cells[1:4]:
                cand_cd = normalize_stock_code(cell)
                if STOCK_CODE_PATTERN.match(cand_cd) and any(ch.isdigit() for ch in cand_cd):
                    code = cand_cd
                    break
                if cell in ("유가", "코스피", "코스닥", "코넥스"):
                    market_nm = "코스피" if cell in ("유가", "코스피") else cell
            if not code or code in seen:
                continue
            if not cls._is_eligible_ipo_common_stock(name, market_name=market_nm):
                continue
            seen.add(code)
            results.append(
                {
                    "code": code,
                    "name": name,
                    "market_name": market_nm or "KRX",
                    "listing_date": target_date_str,
                }
            )
        return results

    async def fetch_today_ipo_stocks(self, target_date_str: str | None = None) -> tuple[list[dict[str, str]], str, str]:
        """
        당일(YYYY-MM-DD) 국내 코스피/코스닥 일반 신규상장 종목을 조회합니다.
        1순위: 키움 REST API 종목 마스터(info-list, regDay 필드)
        2순위(폴백): KRX KIND 상장법인목록(corpList.do)
        반환: (종목 리스트, 사용 소스명, 오류 메시지)
        """
        tdate = (target_date_str or "").strip() or now_kst().date().strftime("%Y-%m-%d")
        t_ymd = tdate.replace("-", "")
        kiwoom_err = ""

        # 1차 소스: 키움 REST API 종목 마스터 (kospi + kosdaq)
        try:
            found: list[dict[str, str]] = []
            seen: set[str] = set()
            fetched_any_market = False
            for mtype in ("kospi", "kosdaq"):
                data = await self._run_readonly_cli(
                    [
                        "domestic",
                        "stocks",
                        "info-list",
                        "--market-type",
                        mtype,
                        "--pages",
                        "0",
                    ]
                )
                rows = data.get("list") or []
                if isinstance(rows, list) and rows:
                    fetched_any_market = True
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    reg_day = str(row.get("regDay") or "").strip().replace("-", "")
                    if reg_day != t_ymd:
                        continue
                    code = normalize_stock_code(row.get("code"))
                    name = str(row.get("name") or "").strip()
                    if not code or not STOCK_CODE_PATTERN.match(code) or code in seen:
                        continue
                    mkt_name = str(row.get("marketName") or ("코스피" if mtype == "kospi" else "코스닥")).strip()
                    if not self._is_eligible_ipo_common_stock(
                        name,
                        market_name=mkt_name,
                        company_class=str(row.get("companyClassName") or ""),
                        up_name=str(row.get("upName") or ""),
                        audit_info=str(row.get("auditInfo") or ""),
                        state_txt=str(row.get("state") or ""),
                    ):
                        continue
                    seen.add(code)
                    found.append(
                        {
                            "code": code,
                            "name": name,
                            "market_name": mkt_name,
                            "listing_date": tdate,
                        }
                    )
                    # 마스터 캐시에도 즉시 반영
                    self._stock_master_by_code[code] = name
                    self._stock_master_by_name[normalize_name(name)] = (code, name)
            if fetched_any_market:
                return found, "kiwoom_api", ""
            kiwoom_err = "키움 종목 마스터 응답이 비어 있습니다."
        except Exception as exc:
            kiwoom_err = str(exc)
            logger.warning("신규상장주 1차 조회(키움 종목 마스터) 실패 -> KIND 폴백 시도: %s", exc)

        # 2차 폴백 소스: KRX KIND 상장법인목록
        try:
            kind_found = await asyncio.to_thread(self._fetch_krx_kind_today_ipos_sync, tdate)
            for item in kind_found:
                self._stock_master_by_code[item["code"]] = item["name"]
                self._stock_master_by_name[normalize_name(item["name"])] = (item["code"], item["name"])
            return kind_found, "krx_kind", ""
        except Exception as kind_exc:
            err_msg = f"키움 API({kiwoom_err}) 및 KIND 폴백({kind_exc}) 모두 실패"
            logger.warning("신규상장주 조회 실패(자동매매 영향 없음): %s", err_msg)
            return [], "none", err_msg

    @staticmethod
    def _find_or_create_ipo_sector(cfg: dict[str, Any]) -> tuple[str, bool]:
        """dashboard_config에서 '신규주' 섹터를 찾고, 없으면 자동 생성하여 반환합니다."""
        custom_sectors: dict[str, dict[str, Any]] = cfg.setdefault("custom_sectors", {})
        renamed_themes: dict[str, str] = cfg.setdefault("renamed_themes", {})
        fixed_sectors: list[dict[str, str]] = cfg.setdefault("fixed_sectors", [])
        hidden_themes: dict[str, str] = cfg.setdefault("hidden_themes", {})

        target_id = ""
        for sec_id, sec_obj in custom_sectors.items():
            if not isinstance(sec_obj, dict):
                continue
            disp_name = str(renamed_themes.get(sec_id) or sec_obj.get("name") or "").strip()
            orig_name = str(sec_obj.get("name") or "").strip()
            if disp_name == "신규주" or orig_name == "신규주":
                target_id = sec_id
                break

        created = False
        if not target_id:
            target_id = "custom_ipo_new_listings"
            custom_sectors[target_id] = {"name": "신규주", "stocks": []}
            created = True

        if not any(isinstance(f, dict) and f.get("code") == target_id for f in fixed_sectors):
            fixed_sectors.append({"code": target_id, "name": "신규주"})
        hidden_themes.pop(target_id, None)
        return target_id, created

    async def sync_daily_ipo_listings(
        self,
        *,
        target_date_str: str | None = None,
        stage: str = "manual",
    ) -> dict[str, Any]:
        """
        당일 신규상장주를 조회해 잔나비마켓 '신규주' 카드 맨 위에 중복 없이 자동 등록하고
        실시간 시세(realtime_hub)와 대시보드 표에 즉시 반영합니다.
        """
        tdate = (target_date_str or "").strip() or now_kst().date().strftime("%Y-%m-%d")
        ts_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")
        found, source_name, err_msg = await self.fetch_today_ipo_stocks(tdate)

        added: list[dict[str, str]] = []
        already_present: list[dict[str, str]] = []
        sec_id = ""
        created_sector = False

        async with self._config_lock:
            cfg = load_dashboard_config()
            ipo_sync = cfg.setdefault(
                "ipo_auto_sync",
                {
                    "last_pre_check_date": "",
                    "last_final_check_date": "",
                    "last_checked_at": "",
                    "last_source": "",
                    "last_added": [],
                },
            )
            if not err_msg:
                ipo_sync["last_checked_at"] = ts_str
                ipo_sync["last_source"] = source_name
                if stage == "pre":
                    ipo_sync["last_pre_check_date"] = tdate
                elif stage == "final":
                    ipo_sync["last_final_check_date"] = tdate

            if found:
                sec_id, created_sector = self._find_or_create_ipo_sector(cfg)
                sec_obj = cfg["custom_sectors"][sec_id]
                existing_stocks: list[dict[str, str]] = list(sec_obj.get("stocks") or [])
                existing_codes = {normalize_stock_code(s.get("code")) for s in existing_stocks}

                to_prepend: list[dict[str, str]] = []
                for item in found:
                    code = normalize_stock_code(item["code"])
                    name = str(item["name"]).strip() or code
                    if code in existing_codes:
                        already_present.append({"code": code, "name": name})
                    else:
                        entry = {"code": code, "name": name}
                        to_prepend.append(entry)
                        added.append(entry)
                        existing_codes.add(code)

                if to_prepend:
                    # 당일 신규상장주는 '신규주' 카드 맨 위에 배치
                    sec_obj["stocks"] = to_prepend + existing_stocks
                    # 신규상장 당일 상한가(400%) 판정용 new_listings에도 등록
                    nl_list: list[str] = list(cfg.get("new_listings") or [])
                    for entry in to_prepend:
                        if entry["code"] not in nl_list:
                            nl_list.append(entry["code"])
                    cfg["new_listings"] = nl_list
                    ipo_sync["last_added"] = added
            else:
                # 기존 '신규주' 섹터 ID만 확인 (없을 때 억지로 빈 카드 생성은 안 함)
                for sid, sobj in (cfg.get("custom_sectors") or {}).items():
                    if isinstance(sobj, dict) and str(sobj.get("name") or "").strip() == "신규주":
                        sec_id = sid
                        break

            save_dashboard_config(cfg)
            fresh_cfg = load_dashboard_config()

        # 새로 추가된 종목이 있으면 즉시 시세 조회 + 메모리 섹터 반영 + 실시간 WebSocket 구독
        if added and sec_id:
            try:
                quotes_map = await self._fetch_watchlist_quotes([a["code"] for a in added])
            except Exception as q_exc:
                logger.warning("신규주 시세 즉시 조회 오류(백그라운드 갱신 계속): %s", q_exc)
                quotes_map = {}

            new_stock_records: list[dict[str, Any]] = []
            for a in added:
                sc = a["code"]
                q = quotes_map.get(sc) or {}
                rec = {
                    "code": sc,
                    "name": str(q.get("name") or a["name"] or sc),
                    "price": int(q.get("price") or 0),
                    "upper_limit_price": int(q.get("upper_limit_price") or 0),
                    "open_price": int(q.get("open_price") or 0),
                    "high_price": int(q.get("high_price") or 0),
                    "low_price": int(q.get("low_price") or 0),
                    "change_rate": float(q.get("change_rate") or 0.0),
                    "volume": int(q.get("volume") or 0),
                    "trading_value_eok": float(q.get("trading_value_eok") or 0.0),
                    "is_upper_limit": bool(q.get("is_upper_limit") or False),
                    "is_custom": True,
                    "exchange": str(q.get("exchange") or "KRX"),
                }
                new_stock_records.append(rec)
            self._overlay_realtime_hub_ticks(new_stock_records)

            with self._data_lock:
                target_sec = next((s for s in self._sectors if s["code"] == sec_id), None)
                if target_sec is not None:
                    cur_codes = {normalize_stock_code(s.get("code")) for s in target_sec["stocks"]}
                    prepend_recs = [r for r in new_stock_records if normalize_stock_code(r["code"]) not in cur_codes]
                    if prepend_recs:
                        target_sec["stocks"] = prepend_recs + target_sec["stocks"]
                        target_sec.update(_compute_sector_metrics(target_sec["stocks"]))
                elif created_sector or sec_id in (fresh_cfg.get("custom_sectors") or {}):
                    built = self._build_sector_record(
                        code=sec_id,
                        original_name="신규주",
                        is_custom_sector=True,
                        api_rank=999,
                        api_change_rate=0.0,
                        official_stocks=[],
                        quotes_map=quotes_map,
                        cfg=fresh_cfg,
                    )
                    self._sectors.append(built)

            self.sync_realtime_subscriptions()
            self.trigger_refresh()

        return {
            "target_date": tdate,
            "stage": stage,
            "source": source_name,
            "found": found,
            "added": added,
            "already_present": already_present,
            "sector_code": sec_id,
            "sector_name": "신규주",
            "created_sector": created_sector,
            "checked_at": ts_str,
            "error": err_msg,
        }
