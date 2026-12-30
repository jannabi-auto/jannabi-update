"""
텔레그램 실시간 알림 공통 모듈 (telegram_notifier.py).

- 설정 파일(`fzone_telegram_config.json`)에 알림 ON/OFF, Bot Token, Chat ID,
  일일 요약 발송 일자(`last_daily_summary_date`)를 영구 저장합니다.
- 모든 알림 발송은 짧은 타임아웃(3초)과 예외 처리 + 데몬 스레드(비동기)로 처리되어
  네트워크 지연이나 텔레그램 서버 오류가 자동매매 봇 실행을 절대 멈추지 않습니다.
- 모든 알림 메시지 맨 앞에 현재 모드 말머리(`[모의]`, `[실전]`, `[연습(TEST)]`)를 자동 부착합니다.
"""

from __future__ import annotations

import http.client
import json
import logging
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("fzone_telegram")

BASE_DIR = Path(__file__).resolve().parent
TELEGRAM_CONFIG_PATH = BASE_DIR / "fzone_telegram_config.json"
KST = timezone(timedelta(hours=9))
DEFAULT_ASYNC_TIMEOUT_SEC = 7.0
TEST_TIMEOUT_SEC = 10.0
DEFAULT_TIMEOUT_SEC = DEFAULT_ASYNC_TIMEOUT_SEC

TELEGRAM_API_HOST = "api.telegram.org"
TELEGRAM_API_PORT = 443

DEFAULT_TELEGRAM_CONFIG: dict[str, Any] = {
    "enabled": False,
    "bot_token": "",
    "chat_id": "",
    "last_daily_summary_date": "",
    "updated_at": "",
}

_FILE_LOCK = threading.RLock()


class IPv4HTTPSConnection(http.client.HTTPSConnection):
    """IPv6 지연으로 인한 타임아웃을 원천 차단하기 위해 IPv4(AF_INET)로만 연결하는 HTTPSConnection."""

    def connect(self) -> None:
        infos = socket.getaddrinfo(
            self.host,
            self.port,
            socket.AF_INET,
            socket.SOCK_STREAM,
        )
        if not infos:
            raise socket.gaierror(f"{self.host}에 대한 IPv4 주소를 찾을 수 없습니다.")

        last_err: OSError | None = None
        raw_sock: socket.socket | None = None
        for family, socktype, proto, _canonname, sockaddr in infos:
            sock: socket.socket | None = None
            try:
                sock = socket.socket(family, socktype, proto)
                if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(sockaddr)
                raw_sock = sock
                break
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

        if raw_sock is None:
            if last_err is not None:
                raise last_err
            raise OSError(f"{self.host}:{self.port} IPv4 소켓 연결 실패")

        if self._tunnel_host:
            self.sock = raw_sock
            self._tunnel()
            server_hostname = self._tunnel_host
        else:
            server_hostname = self.host

        self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)


def _now_kst_str() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def mask_bot_token(token: str) -> str:
    text = str(token or "").strip()
    if not text:
        return ""
    if len(text) <= 10:
        return "*" * len(text)
    return f"{text[:6]}{'*' * 8}{text[-4:]}"


def format_mode_prefix(*, mode: str = "demo", test_mode: bool = False) -> str:
    if test_mode:
        return "[연습(TEST)]"
    return "[실전]" if str(mode).lower() == "real" else "[모의]"


def load_telegram_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_TELEGRAM_CONFIG)
    with _FILE_LOCK:
        if TELEGRAM_CONFIG_PATH.exists():
            try:
                raw = json.loads(TELEGRAM_CONFIG_PATH.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    cfg.update(raw)
            except Exception as exc:
                logger.warning("fzone_telegram_config.json 읽기 오류: %s", exc)
        else:
            try:
                tmp = TELEGRAM_CONFIG_PATH.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(TELEGRAM_CONFIG_PATH)
            except OSError:
                pass
    cfg["enabled"] = bool(cfg.get("enabled", False))
    cfg["bot_token"] = str(cfg.get("bot_token") or "").strip()
    cfg["chat_id"] = str(cfg.get("chat_id") or "").strip()
    cfg["last_daily_summary_date"] = str(cfg.get("last_daily_summary_date") or "").strip()
    cfg["updated_at"] = str(cfg.get("updated_at") or "").strip()
    return cfg


def get_public_telegram_config() -> dict[str, Any]:
    cfg = load_telegram_config()
    token = cfg["bot_token"]
    return {
        "enabled": cfg["enabled"],
        "has_bot_token": bool(token),
        "bot_token_masked": mask_bot_token(token),
        "chat_id": cfg["chat_id"],
        "last_daily_summary_date": cfg["last_daily_summary_date"],
        "updated_at": cfg["updated_at"],
    }


def save_telegram_config(
    *,
    enabled: bool,
    bot_token: str | None = None,
    chat_id: str | None = None,
    clear_token: bool = False,
) -> dict[str, Any]:
    with _FILE_LOCK:
        cfg = load_telegram_config()
        cfg["enabled"] = bool(enabled)
        if clear_token:
            cfg["bot_token"] = ""
        elif bot_token is not None:
            cleaned_tok = str(bot_token).strip()
            # 마스킹 문자열이나 빈 값이 들어오면 기존 저장 토큰 유지
            if cleaned_tok and "********" not in cleaned_tok:
                cfg["bot_token"] = cleaned_tok
        if chat_id is not None:
            cfg["chat_id"] = str(chat_id).strip()
        cfg["updated_at"] = _now_kst_str()

        tmp = TELEGRAM_CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(TELEGRAM_CONFIG_PATH)
    return get_public_telegram_config()


def mark_daily_summary_sent(today_str: str) -> bool:
    """당일 일일 요약 발송 일자를 원자적으로 기록합니다. 이미 발송했으면 False를 반환합니다."""
    with _FILE_LOCK:
        cfg = load_telegram_config()
        if cfg.get("last_daily_summary_date") == today_str:
            return False
        cfg["last_daily_summary_date"] = today_str
        cfg["updated_at"] = _now_kst_str()
        try:
            tmp = TELEGRAM_CONFIG_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(TELEGRAM_CONFIG_PATH)
        except OSError:
            pass
        return True


def send_telegram_sync(
    message: str,
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
    timeout_sec: float = DEFAULT_ASYNC_TIMEOUT_SEC,
) -> tuple[bool, str]:
    """
    텔레그램 Bot API(sendMessage)로 IPv4 강제 HTTPS 연결을 통해 메시지를 전송합니다.
    (일반 비동기 알림 기본 7초 / 테스트 발송 10초 타임아웃)
    절대 예외를 외부로 전파하지 않고 (성공여부, 상세결과) 튜플을 반환합니다.
    """
    cfg = load_telegram_config()
    tok = str(bot_token or "").strip()
    if not tok or "********" in tok:
        tok = cfg["bot_token"]
    cid = str(chat_id if chat_id is not None else cfg["chat_id"]).strip()

    if not tok:
        return False, "Bot Token이 설정되지 않았습니다."
    if not cid:
        return False, "Chat ID가 설정되지 않았습니다."

    eff_timeout = max(1.0, float(timeout_sec))
    path = f"/bot{tok}/sendMessage"
    body = json.dumps(
        {
            "chat_id": cid,
            "text": str(message or "")[:4000],
            "disable_web_page_preview": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    conn: IPv4HTTPSConnection | None = None
    try:
        ctx = ssl.create_default_context()
        conn = IPv4HTTPSConnection(
            TELEGRAM_API_HOST,
            TELEGRAM_API_PORT,
            timeout=eff_timeout,
            context=ctx,
        )
        conn.request(
            "POST",
            path,
            body=body,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Content-Length": str(len(body)),
                "Connection": "close",
            },
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip().startswith("{") else {}

        if resp.status == 200 and parsed.get("ok") is True:
            return True, "전송 성공 (IPv4)"

        desc = str(parsed.get("description") or resp.reason or f"HTTP {resp.status}")
        if resp.status == 401 or "unauthorized" in desc.lower():
            return False, f"인증 실패(HTTP {resp.status}): Bot Token이 올바른지 확인해 주세요. ({desc})"
        if "chat not found" in desc.lower():
            return False, f"Chat ID 오류(HTTP {resp.status}): 텔레그램에서 내 봇과 먼저 대화를 시작(/start)하고 Chat ID를 확인해 주세요. ({desc})"
        return False, f"텔레그램 API 오류(HTTP {resp.status}): {desc}"
    except socket.gaierror as exc:
        return False, f"DNS 조회 실패({TELEGRAM_API_HOST}, IPv4): 인터넷 연결 또는 DNS 설정을 확인해 주세요. ({exc})"
    except (socket.timeout, TimeoutError) as exc:
        return False, f"연결/응답 시간 초과({eff_timeout:.0f}초, IPv4): 방화벽·프록시·네트워크 지연을 확인해 주세요. ({exc})"
    except ConnectionRefusedError as exc:
        return False, f"연결 거부됨(Connection Refused, IPv4): 방화벽 또는 보안 프로그램 차단 여부를 확인해 주세요. ({exc})"
    except ssl.SSLError as exc:
        return False, f"SSL/TLS 보안 연결 오류(IPv4): {exc}"
    except (http.client.HTTPException, OSError) as exc:
        return False, f"네트워크 연결 오류({type(exc).__name__}, IPv4): {exc}"
    except Exception as exc:
        return False, f"텔레그램 전송 예외({type(exc).__name__}): {exc}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def send_telegram_async(
    message: str,
    *,
    mode: str = "demo",
    test_mode: bool = False,
    respect_enabled: bool = True,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> bool:
    """
    모드 말머리([모의]/[실전]/[연습(TEST)])를 붙여 백그라운드 데몬 스레드로 즉시 발송합니다.
    자동매매 루프를 절대 차단하지 않으며, 알림이 꺼져 있거나 미설정이면 즉시 False를 반환합니다.
    """
    try:
        cfg = load_telegram_config()
        if respect_enabled and not cfg["enabled"]:
            return False
        if not cfg["bot_token"] or not cfg["chat_id"]:
            return False

        prefix = format_mode_prefix(mode=mode, test_mode=test_mode)
        full_text = message if message.startswith(prefix) else f"{prefix} {message}"

        def _worker() -> None:
            try:
                ok, detail = send_telegram_sync(
                    full_text,
                    bot_token=cfg["bot_token"],
                    chat_id=cfg["chat_id"],
                    timeout_sec=timeout_sec,
                )
                if not ok:
                    logger.warning("텔레그램 비동기 알림 실패: %s", detail)
            except Exception as exc:
                logger.warning("텔레그램 스레드 예외 무시: %s", exc)

        t = threading.Thread(target=_worker, name="TelegramNotify", daemon=True)
        t.start()
        return True
    except Exception as exc:
        logger.warning("텔레그램 알림 예약 예외 무시: %s", exc)
        return False
