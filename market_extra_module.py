"""
잔나비마켓 확장 모듈 (market_extra_module.py).

티마 앱 스타일의 [🏆 실시간 순위] 및 [📈 시장 종합] 백엔드 데이터 집계·캐싱을 담당합니다.

설계 원칙:
- 100% 조회 전용이며, 기존 자동매매 봇(fzone_auto_bot.py), realtime_hub.py의 high 구독,
  및 섹터 대시보드(dashboard_module.py)에 절대 영향을 주지 않도록 독립 격리합니다.
- 모든 외부/키움 API 호출은 독립 try-except와 짧은 타임아웃, TTL 캐시(5~30초)로 보호하여
  429 유량 제한이나 특정 소스 장애 시에도 부분 실패('-')로 안전하게 응답합니다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from realtime_hub import RealtimeQuoteHub, normalize_stock_code

logger = logging.getLogger("fzone_market_extra")

KST = timezone(timedelta(hours=9))

RANKING_CACHE_TTL_SEC = 5.0
SUMMARY_CACHE_TTL_SEC = 15.0
CHART_MIN_CACHE_TTL_SEC = 15.0
CHART_DWM_CACHE_TTL_SEC = 30.0
STOCK_CHART_CACHE_TTL_SEC = 30.0
EXTERNAL_HTTP_TIMEOUT_SEC = 5.0

INDEX_CODE_MAP = {
    "kospi": ("001", "코스피"),
    "kosdaq": ("101", "코스닥"),
}

VALID_RANK_TABS = frozenset({"amount", "rise", "fall"})
VALID_RANK_MARKETS = frozenset({"all", "kospi", "kosdaq"})
VALID_CHART_PERIODS = frozenset({"5m", "15m", "30m", "day", "week", "month"})
VALID_STOCK_CHART_INTERVALS = frozenset({"day", "15m", "5m"})
STOCK_CODE_RE = re.compile(r"^[0-9A-Za-z]{6}$")


def now_kst() -> datetime:
    return datetime.now(KST)


def parse_signed_int(value: Any) -> int:
    if value is None:
        return 0
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    while text.startswith("--"):
        text = text[1:]
    try:
        return int(text)
    except ValueError:
        try:
            return int(round(float(text)))
        except ValueError:
            return 0


def parse_abs_int(value: Any) -> int:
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


def parse_signed_float(value: Any) -> float:
    if value is None:
        return 0.0
    text = str(value).strip().replace(",", "").replace("%", "").replace(" ", "")
    if not text:
        return 0.0
    while text.startswith("--"):
        text = text[1:]
    try:
        return float(text)
    except ValueError:
        return 0.0


def parse_abs_float(value: Any) -> float:
    return abs(parse_signed_float(value))


def _http_get_json(url: str, timeout: float = EXTERNAL_HTTP_TIMEOUT_SEC) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _fetch_naver_world_index(symbol: str, key: str, label: str) -> dict[str, Any]:
    url = f"https://api.stock.naver.com/index/{symbol}/basic"
    data = _http_get_json(url)
    price = parse_abs_float(data.get("closePrice"))
    change = parse_signed_float(data.get("compareToPreviousClosePrice"))
    rate = parse_signed_float(data.get("fluctuationsRatio"))
    # 네이버가 하락 시 compareToPreviousClosePrice에 음수 부호를 안 붙이는 경우 보정
    cmp_info = data.get("compareToPreviousPrice") or {}
    cmp_code = str(cmp_info.get("code") or "")
    if cmp_code in ("4", "5"):
        if change > 0:
            change = -change
        if rate > 0:
            rate = -rate
    return {
        "key": key,
        "name": label,
        "price": round(price, 2) if price > 0 else None,
        "change": round(change, 2),
        "change_rate": round(rate, 2),
        "status": str(data.get("marketStatus") or ""),
        "traded_at": str(data.get("localTradedAt") or ""),
    }


def _fetch_yahoo_nasdaq100_futures() -> dict[str, Any]:
    url = "https://query1.finance.yahoo.com/v8/finance/chart/NQ=F?interval=1d&range=2d"
    data = _http_get_json(url)
    result = ((data.get("chart") or {}).get("result") or [None])[0]
    if not isinstance(result, dict):
        raise RuntimeError("Yahoo NQ=F empty result")
    meta = result.get("meta") or {}
    price = parse_abs_float(meta.get("regularMarketPrice"))
    prev = parse_abs_float(meta.get("chartPreviousClose") or meta.get("previousClose"))
    change = round(price - prev, 2) if (price > 0 and prev > 0) else 0.0
    rate = round(((price - prev) / prev) * 100.0, 2) if (price > 0 and prev > 0) else 0.0
    return {
        "key": "nq_futures",
        "name": "나스닥100선물",
        "price": round(price, 2) if price > 0 else None,
        "change": change,
        "change_rate": rate,
        "status": "LIVE",
        "traded_at": "",
    }


def _fetch_naver_investor_trend(index_code: str) -> dict[str, int | None]:
    """네이버 금융 투자자별 순매수(억원): KOSPI / KOSDAQ / FUT."""
    url = f"https://m.stock.naver.com/api/index/{index_code}/trend"
    data = _http_get_json(url)
    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid naver trend payload for {index_code}")
    return {
        "individual": parse_signed_int(data.get("personalValue")),
        "foreign": parse_signed_int(data.get("foreignValue")),
        "institution": parse_signed_int(data.get("institutionalValue")),
    }


class MarketExtraService:
    """잔나비마켓 [🏆 실시간 순위] & [📈 시장 종합] 데이터 서비스."""

    def __init__(
        self,
        *,
        run_cli_fn: Callable[[list[str]], Awaitable[Any]],
        get_profile_fn: Callable[[], str],
        get_mode_fn: Callable[[], str],
        get_stock_meta_fn: Callable[[], dict[str, dict[str, Any]]],
        ensure_stock_master_fn: Callable[[], Awaitable[None]],
        get_jzone_codes_fn: Callable[[], set[str]],
        get_stock_jzone_fn: Callable[[str], dict[str, Any] | None] | None = None,
        get_stock_nzone_fn: Callable[[str], dict[str, Any] | None] | None = None,
        realtime_hub: RealtimeQuoteHub | None = None,
    ) -> None:
        self._run_cli = run_cli_fn
        self._get_profile = get_profile_fn
        self._get_mode = get_mode_fn
        self._get_stock_meta = get_stock_meta_fn
        self._ensure_stock_master = ensure_stock_master_fn
        self._get_jzone_codes = get_jzone_codes_fn
        self._get_stock_jzone = get_stock_jzone_fn
        self._get_stock_nzone = get_stock_nzone_fn
        self._realtime_hub = realtime_hub

        # 캐시 및 락
        self._ranking_lock = asyncio.Lock()
        self._ranking_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

        self._summary_lock = asyncio.Lock()
        self._summary_cache: tuple[float, dict[str, Any]] | None = None

        self._chart_lock = asyncio.Lock()
        self._chart_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

        self._stock_chart_lock = asyncio.Lock()
        self._stock_chart_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

    def _enrich_jzone_flags(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            jzone_codes = self._get_jzone_codes()
        except Exception:
            jzone_codes = set()
        out: list[dict[str, Any]] = []
        for row in items:
            copied = dict(row)
            copied["in_jzone"] = copied.get("code", "") in jzone_codes
            out.append(copied)
        return out

    # ==================== 1. 🏆 실시간 순위 ====================

    async def get_rankings(
        self,
        *,
        tab: str = "amount",
        market: str = "all",
        force: bool = False,
    ) -> dict[str, Any]:
        eff_tab = tab if tab in VALID_RANK_TABS else "amount"
        eff_market = market if market in VALID_RANK_MARKETS else "all"
        cache_key = (eff_tab, eff_market)

        now_m = time.monotonic()
        cached_entry = self._ranking_cache.get(cache_key)
        if not force and cached_entry is not None and (now_m - cached_entry[0]) < RANKING_CACHE_TTL_SEC:
            payload = dict(cached_entry[1])
            payload["items"] = self._enrich_jzone_flags(payload.get("items") or [])
            payload["cached"] = True
            return payload

        async with self._ranking_lock:
            now_m = time.monotonic()
            cached_entry = self._ranking_cache.get(cache_key)
            if not force and cached_entry is not None and (now_m - cached_entry[0]) < RANKING_CACHE_TTL_SEC:
                payload = dict(cached_entry[1])
                payload["items"] = self._enrich_jzone_flags(payload.get("items") or [])
                payload["cached"] = True
                return payload

            try:
                result = await self._fetch_rankings_live(eff_tab, eff_market)
                self._ranking_cache[cache_key] = (time.monotonic(), result)
                payload = dict(result)
                payload["items"] = self._enrich_jzone_flags(payload.get("items") or [])
                payload["cached"] = False
                return payload
            except Exception as exc:
                logger.warning("실시간 순위 조회 오류(%s/%s): %s", eff_tab, eff_market, exc)
                if cached_entry is not None:
                    stale = dict(cached_entry[1])
                    stale["items"] = self._enrich_jzone_flags(stale.get("items") or [])
                    stale["cached"] = True
                    stale["stale"] = True
                    stale["error"] = str(exc)
                    return stale
                return {
                    "tab": eff_tab,
                    "market": eff_market,
                    "items": [],
                    "count": 0,
                    "updated_at": now_kst().strftime("%H:%M:%S"),
                    "cached": False,
                    "stale": True,
                    "error": str(exc),
                }

    async def _fetch_rankings_live(self, tab: str, market: str) -> dict[str, Any]:
        profile = self._get_profile()
        mode = self._get_mode()
        exchange = "ALL" if mode == "real" else "KRX"

        try:
            await self._ensure_stock_master()
        except Exception:
            pass
        stock_meta = self._get_stock_meta() or {}

        async def _call_ranking(ex: str) -> tuple[list[dict[str, Any]], str]:
            if tab == "amount":
                data = await self._run_cli(
                    [
                        "domestic",
                        "rankings",
                        "amount",
                        "--market",
                        market,
                        "--include-managed",
                        "no",
                        "--exchange",
                        ex,
                        "--pages",
                        "1",
                        "--profile",
                        profile,
                        "--format",
                        "json",
                    ]
                )
                return list(data.get("trde_prica_upper") or []), ex
            else:
                sort_opt = "rise-rate" if tab == "rise" else "fall-rate"
                data = await self._run_cli(
                    [
                        "domestic",
                        "rankings",
                        "previous-change-rate",
                        "--market",
                        market,
                        "--sort",
                        sort_opt,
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
                        "all",
                        "--exchange",
                        ex,
                        "--pages",
                        "1",
                        "--profile",
                        profile,
                        "--format",
                        "json",
                    ]
                )
                return list(data.get("pred_pre_flu_rt_upper") or []), ex

        try:
            raw_rows, ex_used = await _call_ranking(exchange)
        except Exception:
            if exchange == "ALL":
                raw_rows, ex_used = await _call_ranking("KRX")
            else:
                raise

        # 상위 50종목 추출 (중복 제거)
        base_items: list[dict[str, Any]] = []
        seen_codes: set[str] = set()
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            code = normalize_stock_code(row.get("stk_cd"))
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)
            meta = stock_meta.get(code) or {}
            name = str(row.get("stk_nm") or meta.get("name") or code).strip()
            cur_prc = parse_abs_int(row.get("cur_prc"))
            chg_rt = round(parse_signed_float(row.get("flu_rt")), 2)
            pred_pre = parse_signed_int(row.get("pred_pre"))
            pred_sig = str(row.get("pred_pre_sig") or "").strip()
            if pred_sig in ("4", "5") and pred_pre > 0:
                pred_pre = -pred_pre
            elif pred_sig in ("1", "2") and pred_pre < 0:
                pred_pre = abs(pred_pre)
            prev_close = max(0, cur_prc - pred_pre) if cur_prc > 0 else 0
            # trde_prica: 백만원 단위 -> 억원
            tv_eok = round(parse_abs_int(row.get("trde_prica")) / 100.0, 1)

            mkt_raw = str(meta.get("market_name") or "").upper()
            if "코스닥" in mkt_raw or "KOSDAQ" in mkt_raw:
                mkt_label = "KOSDAQ"
            elif "거래소" in mkt_raw or "코스피" in mkt_raw or "KOSPI" in mkt_raw:
                mkt_label = "KOSPI"
            else:
                mkt_label = "KOSDAQ" if market == "kosdaq" else ("KOSPI" if market == "kospi" else "")

            nxt_enable = bool(meta.get("nxt_enable", False))
            list_cnt = int(meta.get("list_count") or 0)
            mcap_100b = round((list_cnt * cur_prc) / 1e11, 1) if (list_cnt > 0 and cur_prc > 0) else 0.0

            base_items.append(
                {
                    "rank": len(base_items) + 1,
                    "code": code,
                    "name": name,
                    "market": mkt_label,
                    "nxt_enable": nxt_enable,
                    "market_cap_100b": mcap_100b,
                    "price": cur_prc,
                    "change_price": pred_pre,
                    "change_rate": chg_rt,
                    "prev_close": prev_close,
                    "prev_change_rate": None,
                    "pre_amount_eok": None,
                    "total_amount_eok": tv_eok,
                    "open_price": cur_prc,
                    "high_price": cur_prc,
                    "low_price": cur_prc,
                }
            )
            if len(base_items) >= 50:
                break

        # ka10095(watchlist-info) 배치 조회로 50종목의 당일 시/고/저/종, 시총(mac), 전일종가(base_pric),
        # KRX+NXT 통합 거래대금(_AL) 및 NXT 거래대금(_NX)을 한 번에 보강 (2~4회 배치 호출로 429 안전)
        if base_items:
            al_map: dict[str, dict[str, Any]] = {}
            nx_map: dict[str, dict[str, Any]] = {}
            all_codes = [it["code"] for it in base_items]

            suffix = "_AL" if mode == "real" else ""
            for i in range(0, len(all_codes), 30):
                chunk = all_codes[i : i + 30]
                arg = "|".join(f"{c}{suffix}" for c in chunk)
                try:
                    wdata = await self._run_cli(
                        [
                            "domestic",
                            "stocks",
                            "watchlist-info",
                            "--codes",
                            arg,
                            "--profile",
                            profile,
                            "--format",
                            "json",
                        ]
                    )
                    for r in (wdata.get("atn_stk_infr") or []):
                        if isinstance(r, dict):
                            c = normalize_stock_code(r.get("stk_cd"))
                            if c:
                                al_map[c] = r
                except Exception as exc:
                    logger.debug("순위 watchlist-info(_AL) 배치 보강 오류(무시): %s", exc)

            if mode == "real":
                nxt_codes = [it["code"] for it in base_items if it["nxt_enable"]]
                for i in range(0, len(nxt_codes), 30):
                    chunk = nxt_codes[i : i + 30]
                    arg = "|".join(f"{c}_NX" for c in chunk)
                    try:
                        wdata = await self._run_cli(
                            [
                                "domestic",
                                "stocks",
                                "watchlist-info",
                                "--codes",
                                arg,
                                "--profile",
                                profile,
                                "--format",
                                "json",
                            ]
                        )
                        for r in (wdata.get("atn_stk_infr") or []):
                            if isinstance(r, dict):
                                c = normalize_stock_code(r.get("stk_cd"))
                                if c:
                                    nx_map[c] = r
                    except Exception as exc:
                        logger.debug("순위 watchlist-info(_NX) 배치 보강 오류(무시): %s", exc)

            for it in base_items:
                c = it["code"]
                al = al_map.get(c)
                if al:
                    cur = parse_abs_int(al.get("cur_prc"))
                    op = parse_abs_int(al.get("open_pric"))
                    hi = parse_abs_int(al.get("high_pric"))
                    lo = parse_abs_int(al.get("low_pric"))
                    base_p = parse_abs_int(al.get("base_pric"))
                    flu = round(parse_signed_float(al.get("flu_rt")), 2)
                    tv_al = round(parse_abs_int(al.get("trde_prica")) / 100.0, 1)
                    mac_eok = parse_abs_int(al.get("mac"))
                    if cur > 0:
                        it["price"] = cur
                        it["change_rate"] = flu
                    if op > 0:
                        it["open_price"] = op
                    if hi > 0:
                        it["high_price"] = hi
                    if lo > 0:
                        it["low_price"] = lo
                    if base_p > 0:
                        it["prev_close"] = base_p
                        if it["price"] > 0:
                            it["change_price"] = it["price"] - base_p
                    if tv_al > 0:
                        it["total_amount_eok"] = max(it["total_amount_eok"], tv_al)
                    if mac_eok > 0:
                        it["market_cap_100b"] = round(mac_eok / 1000.0, 1)

                nx = nx_map.get(c)
                if nx:
                    tv_nx = round(parse_abs_int(nx.get("trde_prica")) / 100.0, 1)
                    if tv_nx > 0:
                        it["pre_amount_eok"] = tv_nx
                        it["nxt_enable"] = True
                        if it["total_amount_eok"] < tv_nx:
                            it["total_amount_eok"] = tv_nx

                # 실시간 WebSocket 캐시에 더 최신 시세가 있으면 현재가/고저 보강
                if self._realtime_hub is not None:
                    lt = self._realtime_hub.get_latest(c)
                    if lt is not None and lt.current_price > 0:
                        it["price"] = lt.current_price
                        it["change_rate"] = round(float(lt.change_rate), 2)
                        if lt.high_price > it["high_price"]:
                            it["high_price"] = lt.high_price
                        if lt.low_price > 0 and (it["low_price"] == 0 or lt.low_price < it["low_price"]):
                            it["low_price"] = lt.low_price
                        if lt.open_price > 0 and it["open_price"] == 0:
                            it["open_price"] = lt.open_price

            # 보강된 수치 기준으로 정렬 정합성 유지
            if tab == "amount":
                base_items.sort(key=lambda x: (x["total_amount_eok"], x["change_rate"]), reverse=True)
            elif tab == "rise":
                base_items.sort(key=lambda x: (x["change_rate"], x["total_amount_eok"]), reverse=True)
            elif tab == "fall":
                base_items.sort(key=lambda x: (x["change_rate"], -x["total_amount_eok"]))
            for idx, it in enumerate(base_items, start=1):
                it["rank"] = idx

        return {
            "tab": tab,
            "market": market,
            "exchange": ex_used,
            "items": base_items,
            "count": len(base_items),
            "updated_at": now_kst().strftime("%H:%M:%S"),
            "stale": False,
            "error": None,
        }

    # ==================== 2. 📈 시장 종합 요약 ====================

    async def get_market_summary(self, *, force: bool = False) -> dict[str, Any]:
        now_m = time.monotonic()
        if not force and self._summary_cache is not None and (now_m - self._summary_cache[0]) < SUMMARY_CACHE_TTL_SEC:
            out = dict(self._summary_cache[1])
            out["cached"] = True
            return out

        async with self._summary_lock:
            now_m = time.monotonic()
            if not force and self._summary_cache is not None and (now_m - self._summary_cache[0]) < SUMMARY_CACHE_TTL_SEC:
                out = dict(self._summary_cache[1])
                out["cached"] = True
                return out

            result = await self._fetch_market_summary_live()
            self._summary_cache = (time.monotonic(), result)
            out = dict(result)
            out["cached"] = False
            return out

    async def _fetch_domestic_index_price(self, market_key: str) -> dict[str, Any]:
        code, label = INDEX_CODE_MAP[market_key]
        profile = self._get_profile()
        try:
            data = await self._run_cli(
                [
                    "domestic",
                    "sectors",
                    "price",
                    "--market",
                    market_key,
                    "--code",
                    code,
                    "--profile",
                    profile,
                    "--format",
                    "json",
                ]
            )
            price = parse_abs_float(data.get("cur_prc"))
            change = parse_signed_float(data.get("pred_pre"))
            sig = str(data.get("pred_pre_sig") or "").strip()
            if sig in ("4", "5") and change > 0:
                change = -change
            elif sig in ("1", "2") and change < 0:
                change = abs(change)
            rate = parse_signed_float(data.get("flu_rt"))
            if sig in ("4", "5") and rate > 0:
                rate = -rate
            elif sig in ("1", "2") and rate < 0:
                rate = abs(rate)
            # trde_prica: 백만원 -> 억원
            tv_eok = round(parse_abs_int(data.get("trde_prica")) / 100.0, 1)
            vol = parse_abs_int(data.get("trde_qty"))
            return {
                "key": market_key,
                "code": code,
                "name": label,
                "price": round(price, 2) if price > 0 else None,
                "change": round(change, 2),
                "change_rate": round(rate, 2),
                "trading_value_eok": tv_eok,
                "trading_volume": vol,
                "rising": parse_abs_int(data.get("rising")),
                "fall": parse_abs_int(data.get("fall")),
                "error": None,
            }
        except Exception as exc:
            logger.warning("국내 지수(%s) 조회 오류: %s", market_key, exc)
            return {
                "key": market_key,
                "code": code,
                "name": label,
                "price": None,
                "change": None,
                "change_rate": None,
                "trading_value_eok": None,
                "trading_volume": None,
                "error": str(exc),
            }

    async def _fetch_domestic_investor_flow(self, market_key: str) -> dict[str, int | None]:
        code, _ = INDEX_CODE_MAP[market_key]
        profile = self._get_profile()
        mode = self._get_mode()
        ex = "ALL" if mode == "real" else "KRX"
        try:
            data = await self._run_cli(
                [
                    "domestic",
                    "sectors",
                    "investor-flows",
                    "--market",
                    market_key,
                    "--basis",
                    "amount",
                    "--exchange",
                    ex,
                    "--pages",
                    "1",
                    "--profile",
                    profile,
                    "--format",
                    "json",
                ]
            )
            rows = data.get("inds_netprps") or []
            picked = None
            for r in rows:
                if not isinstance(r, dict):
                    continue
                rc = str(r.get("inds_cd") or "").split("_", 1)[0]
                if rc == code:
                    picked = r
                    break
            if picked is None and rows and isinstance(rows[0], dict):
                picked = rows[0]
            if picked is not None:
                return {
                    "individual": parse_signed_int(picked.get("ind_netprps")),
                    "foreign": parse_signed_int(picked.get("frgnr_netprps")),
                    "institution": parse_signed_int(picked.get("orgn_netprps")),
                }
        except Exception as exc:
            logger.warning("키움 투자자 수급(%s) 조회 실패 -> 네이버 폴백 시도: %s", market_key, exc)

        # 네이버 폴백
        try:
            naver_key = "KOSPI" if market_key == "kospi" else "KOSDAQ"
            return await asyncio.to_thread(_fetch_naver_investor_trend, naver_key)
        except Exception as exc2:
            logger.warning("네이버 투자자 수급(%s) 폴백 실패: %s", market_key, exc2)
            return {"individual": None, "foreign": None, "institution": None}

    async def _fetch_overseas_and_futures_parallel(self) -> tuple[dict[str, int | None], list[dict[str, Any]]]:
        async def _safe_call(fn, *args, fallback):
            try:
                return await asyncio.to_thread(fn, *args)
            except Exception as exc:
                logger.debug("외부 시세 조회 오류(%s): %s", getattr(fn, "__name__", ""), exc)
                return fallback

        fut_task = _safe_call(
            _fetch_naver_investor_trend,
            "FUT",
            fallback={"individual": None, "foreign": None, "institution": None},
        )
        dji_task = _safe_call(
            _fetch_naver_world_index,
            ".DJI",
            "dji",
            "다우",
            fallback={"key": "dji", "name": "다우", "price": None, "change": None, "change_rate": None, "status": ""},
        )
        ixic_task = _safe_call(
            _fetch_naver_world_index,
            ".IXIC",
            "nasdaq",
            "나스닥종합",
            fallback={"key": "nasdaq", "name": "나스닥종합", "price": None, "change": None, "change_rate": None, "status": ""},
        )
        spx_task = _safe_call(
            _fetch_naver_world_index,
            ".INX",
            "sp500",
            "S&P500",
            fallback={"key": "sp500", "name": "S&P500", "price": None, "change": None, "change_rate": None, "status": ""},
        )
        nq_task = _safe_call(
            _fetch_yahoo_nasdaq100_futures,
            fallback={"key": "nq_futures", "name": "나스닥100선물", "price": None, "change": None, "change_rate": None, "status": ""},
        )

        fut_flow, dji, ixic, spx, nq = await asyncio.gather(fut_task, dji_task, ixic_task, spx_task, nq_task)
        return fut_flow, [dji, ixic, spx, nq]

    async def _fetch_market_summary_live(self) -> dict[str, Any]:
        # 외부 HTTP(해외지수 + 선물 수급)와 키움 국내 지수/수급을 병렬로 수집
        ext_task = asyncio.create_task(self._fetch_overseas_and_futures_parallel())

        kospi_idx = await self._fetch_domestic_index_price("kospi")
        kosdaq_idx = await self._fetch_domestic_index_price("kosdaq")
        kospi_flow = await self._fetch_domestic_investor_flow("kospi")
        kosdaq_flow = await self._fetch_domestic_investor_flow("kosdaq")

        futures_flow, overseas_list = await ext_task

        return {
            "investor_flows": {
                "unit": "억원",
                "rows": [
                    {
                        "key": "individual",
                        "label": "개인",
                        "kospi": kospi_flow.get("individual"),
                        "kosdaq": kosdaq_flow.get("individual"),
                        "futures": futures_flow.get("individual"),
                    },
                    {
                        "key": "foreign",
                        "label": "외국인",
                        "kospi": kospi_flow.get("foreign"),
                        "kosdaq": kosdaq_flow.get("foreign"),
                        "futures": futures_flow.get("foreign"),
                    },
                    {
                        "key": "institution",
                        "label": "기관",
                        "kospi": kospi_flow.get("institution"),
                        "kosdaq": kosdaq_flow.get("institution"),
                        "futures": futures_flow.get("institution"),
                    },
                ],
            },
            "domestic_indices": [kospi_idx, kosdaq_idx],
            "overseas_indices": overseas_list,
            "updated_at": now_kst().strftime("%H:%M:%S"),
        }

    # ==================== 3. 📈 시장 종합 지수 차트 ====================

    async def get_market_chart(
        self,
        *,
        index: str = "kospi",
        period: str = "15m",
        force: bool = False,
    ) -> dict[str, Any]:
        eff_index = index if index in INDEX_CODE_MAP else "kospi"
        eff_period = period if period in VALID_CHART_PERIODS else "15m"
        cache_key = (eff_index, eff_period)
        ttl = CHART_MIN_CACHE_TTL_SEC if eff_period.endswith("m") else CHART_DWM_CACHE_TTL_SEC

        now_m = time.monotonic()
        cached_entry = self._chart_cache.get(cache_key)
        if not force and cached_entry is not None and (now_m - cached_entry[0]) < ttl:
            out = dict(cached_entry[1])
            out["cached"] = True
            return out

        async with self._chart_lock:
            now_m = time.monotonic()
            cached_entry = self._chart_cache.get(cache_key)
            if not force and cached_entry is not None and (now_m - cached_entry[0]) < ttl:
                out = dict(cached_entry[1])
                out["cached"] = True
                return out

            try:
                result = await self._fetch_market_chart_live(eff_index, eff_period)
                self._chart_cache[cache_key] = (time.monotonic(), result)
                out = dict(result)
                out["cached"] = False
                return out
            except Exception as exc:
                logger.warning("지수 차트 조회 오류(%s/%s): %s", eff_index, eff_period, exc)
                if cached_entry is not None:
                    stale = dict(cached_entry[1])
                    stale["cached"] = True
                    stale["stale"] = True
                    stale["error"] = str(exc)
                    return stale
                code, label = INDEX_CODE_MAP[eff_index]
                return {
                    "index": eff_index,
                    "code": code,
                    "name": label,
                    "period": eff_period,
                    "is_intraday": eff_period.endswith("m"),
                    "candles": [],
                    "summary": None,
                    "updated_at": now_kst().strftime("%H:%M:%S"),
                    "cached": False,
                    "stale": True,
                    "error": str(exc),
                }

    async def _fetch_market_chart_live(self, index_key: str, period: str) -> dict[str, Any]:
        code, label = INDEX_CODE_MAP[index_key]
        profile = self._get_profile()
        today_ymd = now_kst().strftime("%Y%m%d")
        is_intraday = period.endswith("m")

        if is_intraday:
            interval = re.sub(r"[^0-9]", "", period) or "15"
            args = [
                "domestic",
                "candles",
                "sector-minute",
                "--code",
                code,
                "--interval",
                interval,
                "--pages",
                "1",
                "--profile",
                profile,
                "--format",
                "json",
            ]
            list_key = "inds_min_pole_qry"
        elif period == "day":
            args = [
                "domestic",
                "candles",
                "sector-daily",
                "--code",
                code,
                "--date",
                today_ymd,
                "--pages",
                "1",
                "--profile",
                profile,
                "--format",
                "json",
            ]
            list_key = "inds_dt_pole_qry"
        elif period == "week":
            args = [
                "domestic",
                "candles",
                "sector-weekly",
                "--code",
                code,
                "--date",
                today_ymd,
                "--pages",
                "1",
                "--profile",
                profile,
                "--format",
                "json",
            ]
            list_key = "inds_stk_pole_qry"
        else:
            args = [
                "domestic",
                "candles",
                "sector-monthly",
                "--code",
                code,
                "--date",
                today_ymd,
                "--pages",
                "1",
                "--profile",
                profile,
                "--format",
                "json",
            ]
            list_key = "inds_mth_pole_qry"

        data = await self._run_cli(args)
        raw_rows = data.get(list_key)
        if not isinstance(raw_rows, list):
            raw_rows = next((v for v in data.values() if isinstance(v, list)), [])

        # 키움 업종 지수 OHLC는 x100 정수 문자열로 반환됨 (예: "516453" -> 5164.53)
        by_time: dict[Any, dict[str, Any]] = {}
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            close_v = round(parse_abs_int(row.get("cur_prc")) / 100.0, 2)
            open_v = round(parse_abs_int(row.get("open_pric")) / 100.0, 2)
            high_v = round(parse_abs_int(row.get("high_pric")) / 100.0, 2)
            low_v = round(parse_abs_int(row.get("low_pric")) / 100.0, 2)
            vol_v = parse_abs_int(row.get("trde_qty"))
            if close_v <= 0:
                continue
            if open_v <= 0:
                open_v = close_v
            if high_v <= 0:
                high_v = max(open_v, close_v)
            if low_v <= 0:
                low_v = min(open_v, close_v)
            high_v = max(high_v, open_v, close_v)
            low_v = min(low_v, open_v, close_v)

            if is_intraday:
                raw_tm = re.sub(r"[^0-9]", "", str(row.get("cntr_tm") or ""))
                if len(raw_tm) < 12:
                    continue
                try:
                    dt_naive = datetime(
                        int(raw_tm[0:4]),
                        int(raw_tm[4:6]),
                        int(raw_tm[6:8]),
                        int(raw_tm[8:10]),
                        int(raw_tm[10:12]),
                        int(raw_tm[12:14]) if len(raw_tm) >= 14 else 0,
                        tzinfo=timezone.utc,  # Lightweight Charts가 KST 시각 그대로 표시되도록 UTC-local 매핑
                    )
                    t_key: Any = int(dt_naive.timestamp())
                    label_str = f"{raw_tm[0:4]}-{raw_tm[4:6]}-{raw_tm[6:8]} {raw_tm[8:10]}:{raw_tm[10:12]}"
                except ValueError:
                    continue
            else:
                raw_dt = re.sub(r"[^0-9]", "", str(row.get("dt") or ""))
                if len(raw_dt) != 8:
                    continue
                t_key = f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                label_str = t_key

            by_time[t_key] = {
                "time": t_key,
                "label": label_str,
                "open": open_v,
                "high": high_v,
                "low": low_v,
                "close": close_v,
                "volume": vol_v,
            }

        candles = [by_time[k] for k in sorted(by_time.keys())]
        # 차트 반응성 및 MA120 계산을 위해 최대 350봉 유지
        if len(candles) > 350:
            candles = candles[-350:]

        # 요약 지수 정보 첨부 (캐시된 summary 우선 사용)
        idx_summary: dict[str, Any] | None = None
        if self._summary_cache is not None:
            for item in (self._summary_cache[1].get("domestic_indices") or []):
                if item.get("key") == index_key:
                    idx_summary = item
                    break
        if idx_summary is None and candles:
            last_c = candles[-1]
            prev_c = candles[-2] if len(candles) >= 2 else last_c
            chg = round(last_c["close"] - prev_c["close"], 2)
            rt = round((chg / prev_c["close"]) * 100.0, 2) if prev_c["close"] > 0 else 0.0
            idx_summary = {
                "key": index_key,
                "code": code,
                "name": label,
                "price": last_c["close"],
                "change": chg,
                "change_rate": rt,
            }

        return {
            "index": index_key,
            "code": code,
            "name": label,
            "period": period,
            "is_intraday": is_intraday,
            "candles": candles,
            "count": len(candles),
            "summary": idx_summary,
            "updated_at": now_kst().strftime("%H:%M:%S"),
            "stale": False,
            "error": None,
        }

    # ==================== 4. 개별 종목 인터랙티브 차트 (30초 캐시) ====================

    def _build_stock_chart_meta(self, code: str, candles: list[dict[str, Any]], *, zone: str = "auto") -> dict[str, Any]:
        jzone = None
        if self._get_stock_jzone is not None:
            try:
                jzone = self._get_stock_jzone(code)
            except Exception:
                jzone = None
        nzone = None
        if self._get_stock_nzone is not None:
            try:
                nzone = self._get_stock_nzone(code)
            except Exception:
                nzone = None
        stock_meta = (self._get_stock_meta() or {}).get(code) or {}
        lt = self._realtime_hub.get_latest(code) if self._realtime_hub is not None else None

        primary_zone_info = nzone if (str(zone).upper() == "N" and nzone) else (jzone or nzone)
        name = str(
            (primary_zone_info or {}).get("name")
            or (lt.name if lt is not None else "")
            or stock_meta.get("name")
            or code
        ).strip()
        cur_price = 0
        change_rate: float | None = None
        exchange = "KRX"

        if lt is not None and lt.current_price > 0:
            cur_price = int(lt.current_price)
            change_rate = round(float(lt.change_rate), 2)
            exchange = lt.exchange or "KRX"
        elif primary_zone_info is not None and parse_abs_int(primary_zone_info.get("last_price")) > 0:
            cur_price = parse_abs_int(primary_zone_info.get("last_price"))
            if primary_zone_info.get("change_rate") is not None:
                change_rate = round(parse_signed_float(primary_zone_info.get("change_rate")), 2)
            exchange = str(primary_zone_info.get("exchange") or "KRX")
        elif candles:
            cur_price = int(candles[-1]["close"])
            if len(candles) >= 2 and candles[-2]["close"] > 0:
                change_rate = round(((cur_price - candles[-2]["close"]) / candles[-2]["close"]) * 100.0, 2)

        req_z = str(zone or "auto").upper()
        if req_z == "N":
            active_zone = "N"
        elif req_z == "J":
            active_zone = "J"
        elif nzone and not jzone:
            active_zone = "N"
        else:
            active_zone = "J"

        return {
            "name": name,
            "current_price": cur_price,
            "change_rate": change_rate,
            "exchange": exchange,
            "jzone": jzone,
            "nzone": nzone,
            "active_zone": active_zone,
        }

    async def get_stock_chart(
        self,
        *,
        code: str,
        interval: str = "day",
        zone: str = "auto",
        force: bool = False,
    ) -> dict[str, Any]:
        clean_code = normalize_stock_code(code)
        if not clean_code or not STOCK_CODE_RE.match(clean_code):
            raise ValueError(f"유효한 6자리 종목코드가 아닙니다: {code}")
        eff_interval = interval if interval in VALID_STOCK_CHART_INTERVALS else "day"
        cache_key = (clean_code, eff_interval)

        now_m = time.monotonic()
        cached_entry = self._stock_chart_cache.get(cache_key)
        if not force and cached_entry is not None and (now_m - cached_entry[0]) < STOCK_CHART_CACHE_TTL_SEC:
            base = dict(cached_entry[1])
            meta = self._build_stock_chart_meta(clean_code, base.get("candles") or [], zone=zone)
            base.update(meta)
            base["cached"] = True
            return base

        async with self._stock_chart_lock:
            now_m = time.monotonic()
            cached_entry = self._stock_chart_cache.get(cache_key)
            if not force and cached_entry is not None and (now_m - cached_entry[0]) < STOCK_CHART_CACHE_TTL_SEC:
                base = dict(cached_entry[1])
                meta = self._build_stock_chart_meta(clean_code, base.get("candles") or [], zone=zone)
                base.update(meta)
                base["cached"] = True
                return base

            try:
                result = await self._fetch_stock_chart_live(clean_code, eff_interval)
                self._stock_chart_cache[cache_key] = (time.monotonic(), result)
                out = dict(result)
                out.update(self._build_stock_chart_meta(clean_code, out.get("candles") or [], zone=zone))
                out["cached"] = False
                return out
            except Exception as exc:
                logger.warning("종목 차트 조회 오류(%s/%s): %s", clean_code, eff_interval, exc)
                if cached_entry is not None:
                    stale = dict(cached_entry[1])
                    stale.update(self._build_stock_chart_meta(clean_code, stale.get("candles") or [], zone=zone))
                    stale["cached"] = True
                    stale["stale"] = True
                    stale["error"] = str(exc)
                    return stale
                meta = self._build_stock_chart_meta(clean_code, [], zone=zone)
                return {
                    "code": clean_code,
                    "interval": eff_interval,
                    "is_intraday": eff_interval != "day",
                    "candles": [],
                    "count": 0,
                    "updated_at": now_kst().strftime("%H:%M:%S"),
                    "cached": False,
                    "stale": True,
                    "error": str(exc),
                    **meta,
                }

    async def _fetch_stock_chart_live(self, code: str, interval: str) -> dict[str, Any]:
        profile = self._get_profile()
        today_ymd = now_kst().strftime("%Y%m%d")
        is_intraday = interval != "day"

        if is_intraday:
            min_scope = "5" if interval == "5m" else "15"
            args = [
                "domestic",
                "candles",
                "stock-minute",
                "--code",
                code,
                "--interval",
                min_scope,
                "--adjusted",
                "1",
                "--pages",
                "1",
                "--profile",
                profile,
                "--format",
                "json",
            ]
            list_key = "stk_min_pole_chart_qry"
        else:
            args = [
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
                profile,
                "--format",
                "json",
            ]
            list_key = "stk_dt_pole_chart_qry"

        data = await self._run_cli(args)
        raw_rows = data.get(list_key)
        if not isinstance(raw_rows, list):
            raw_rows = next((v for v in data.values() if isinstance(v, list)), [])

        by_time: dict[Any, dict[str, Any]] = {}
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            close_v = parse_abs_int(row.get("cur_prc"))
            open_v = parse_abs_int(row.get("open_pric"))
            high_v = parse_abs_int(row.get("high_pric"))
            low_v = parse_abs_int(row.get("low_pric"))
            vol_v = parse_abs_int(row.get("trde_qty"))
            if close_v <= 0:
                continue
            if open_v <= 0:
                open_v = close_v
            if high_v <= 0:
                high_v = max(open_v, close_v)
            if low_v <= 0:
                low_v = min(open_v, close_v)
            high_v = max(high_v, open_v, close_v)
            low_v = min(low_v, open_v, close_v)

            if is_intraday:
                raw_tm = re.sub(r"[^0-9]", "", str(row.get("cntr_tm") or ""))
                if len(raw_tm) < 12:
                    continue
                try:
                    dt_utc = datetime(
                        int(raw_tm[0:4]),
                        int(raw_tm[4:6]),
                        int(raw_tm[6:8]),
                        int(raw_tm[8:10]),
                        int(raw_tm[10:12]),
                        int(raw_tm[12:14]) if len(raw_tm) >= 14 else 0,
                        tzinfo=timezone.utc,
                    )
                    t_key: Any = int(dt_utc.timestamp())
                    label_str = f"{raw_tm[0:4]}-{raw_tm[4:6]}-{raw_tm[6:8]} {raw_tm[8:10]}:{raw_tm[10:12]}"
                except ValueError:
                    continue
            else:
                raw_dt = re.sub(r"[^0-9]", "", str(row.get("dt") or ""))
                if len(raw_dt) != 8:
                    continue
                t_key = f"{raw_dt[0:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
                label_str = t_key

            by_time[t_key] = {
                "time": t_key,
                "label": label_str,
                "open": open_v,
                "high": high_v,
                "low": low_v,
                "close": close_v,
                "volume": vol_v,
            }

        candles = [by_time[k] for k in sorted(by_time.keys())]
        if len(candles) > 350:
            candles = candles[-350:]

        return {
            "code": code,
            "interval": interval,
            "is_intraday": is_intraday,
            "candles": candles,
            "count": len(candles),
            "updated_at": now_kst().strftime("%H:%M:%S"),
            "stale": False,
            "error": None,
        }
