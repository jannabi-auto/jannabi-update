"""
GitHub 기반 잔나비 원클릭 자동 업데이트 모듈 (updater.py).

- Git 설치 없이 Python 표준 라이브러리(urllib, zipfile, shutil, tempfile, subprocess)만으로
  100% 동작합니다.
- 업데이트 확인(/api/update/check) 및 적용(/api/update/apply) 시 네트워크 장애나
  저장소 미등록(404) 상태에서도 예외를 안전하게 처리하여 컨트롤러·봇이 절대 멈추지 않습니다.
- 엄격한 화이트리스트(*.py, control_static/, requirements.txt, version.json, *.bat)와
  절대 보호 블랙리스트(.env, 개인 설정/상태/관심종목/매매기록/로그/.venv)의 이중 방어로
  사용자 개인 데이터와 설정이 절대 덮어쓰이지 않도록 보장합니다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("fzone_updater")

BASE_DIR = Path(__file__).resolve().parent
VERSION_FILE_PATH = BASE_DIR / "version.json"

GITHUB_REPO_URL = "https://github.com/jannabi-auto/jannabi-update"
GITHUB_VERSION_URL = "https://raw.githubusercontent.com/jannabi-auto/jannabi-update/main/version.json"
GITHUB_ARCHIVE_URL = "https://github.com/jannabi-auto/jannabi-update/archive/refs/heads/main.zip"

CHECK_TIMEOUT_SEC = 5.0
DOWNLOAD_TIMEOUT_SEC = 35.0
KST = timezone(timedelta(hours=9))

# 절대 보호(덮어쓰기 금지) 파일 및 디렉터리 목록
PROTECTED_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".venv",
        ".git",
        "__pycache__",
        ".fzone_bot.lock",
        ".fzone_bot.pid",
        "fzone_telegram_config.json",
        "jannabi_api_config.json",
        "fzone_state.json",
        "fzone_state_test.json",
        "fzone_trading_config.json",
        "fzone_scanner_config.json",
        "nzone_scanner_config.json",
        "fzone_watchlist.json",
        "nzone_watchlist.json",
        "dashboard_config.json",
        "custom_config.json",
        "fzone_history.json",
        "fzone_test_history.json",
        "fzone_daily_pnl.json",
        "fzone_log.txt",
    }
)

TEST_MODE_LINE_RE = re.compile(r"^(TEST_MODE\s*:\s*bool\s*=\s*)(True|False)(.*)$", re.MULTILINE)

_UPDATE_LOCK = threading.Lock()


def _now_kst_str() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def parse_semver(version_str: str) -> tuple[int, ...]:
    """'v1.2.10' 또는 '1.2.0' 문자열을 비교 가능한 정수 튜플 (1, 2, 10)으로 변환합니다."""
    cleaned = str(version_str or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", cleaned)]
    if not nums:
        return (0, 0, 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_newer_version(latest: str, current: str) -> bool:
    return parse_semver(latest) > parse_semver(current)


def get_local_version(base_dir: Path | None = None) -> dict[str, str]:
    root = base_dir or BASE_DIR
    vpath = root / "version.json"
    default_info = {
        "version": "1.2.0",
        "updated_at": "",
        "notes": "",
    }
    if not vpath.exists():
        return default_info
    try:
        raw = json.loads(vpath.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            return {
                "version": str(raw.get("version") or "1.2.0").strip(),
                "updated_at": str(raw.get("updated_at") or "").strip(),
                "notes": str(raw.get("notes") or "").strip(),
            }
    except Exception as exc:
        logger.warning("로컬 version.json 읽기 오류: %s", exc)
    return default_info


def is_allowed_update_path(rel_path: Path) -> bool:
    """
    업데이트 시 덮어쓰기를 허용하는 '순수 코드 파일'인지 이중 검증합니다.
    - 허용: 루트 *.py, control_static/ 하위 전체(캐시/로그 제외), 루트 requirements.txt, 루트 version.json, 루트 *.bat
    - 금지: PROTECTED_NAMES, *.log, *.pyc, 상위 경로 탈출(..)
    """
    parts = rel_path.parts
    if not parts:
        return False
    for part in parts:
        if part in ("..", ".", "") or part.startswith(".."):
            return False
        if part in PROTECTED_NAMES:
            return False

    name_lower = rel_path.name.lower()
    if name_lower.endswith((".log", ".pyc", ".pyo", ".tmp")):
        return False
    if name_lower in {p.lower() for p in PROTECTED_NAMES}:
        return False

    # control_static/ 폴더 내부 파일 허용
    if len(parts) >= 2 and parts[0] == "control_static":
        return True

    # 프로젝트 루트 파일: *.py, *.bat, requirements.txt, version.json 만 허용
    if len(parts) == 1:
        if name_lower in ("requirements.txt", "version.json"):
            return True
        if name_lower.endswith(".py") or name_lower.endswith(".bat"):
            return True

    return False


def check_for_updates(
    *,
    version_url: str = GITHUB_VERSION_URL,
    timeout: float = CHECK_TIMEOUT_SEC,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    """
    GitHub의 version.json을 조회해 로컬 버전과 비교합니다.
    네트워크 오류나 GitHub 404 상태에서도 절대 예외를 던지지 않고 안전하게 결과를 반환합니다.
    """
    local_info = get_local_version(base_dir)
    checked_at = _now_kst_str()
    base_res: dict[str, Any] = {
        "ok": False,
        "current_version": local_info["version"],
        "current_updated_at": local_info["updated_at"],
        "current_notes": local_info["notes"],
        "latest_version": local_info["version"],
        "latest_updated_at": local_info["updated_at"],
        "latest_notes": "",
        "update_available": False,
        "checked_at": checked_at,
        "error": "",
        "repo_url": GITHUB_REPO_URL,
    }

    try:
        # 캐시 우회 쿼리 추가로 GitHub raw CDN 지연 최소화
        sep = "&" if "?" in version_url else "?"
        req_url = f"{version_url}{sep}_t={int(time.time())}"
        req = urllib.request.Request(
            req_url,
            headers={
                "User-Agent": f"Jannabi-Updater/{local_info['version']}",
                "Cache-Control": "no-cache",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        remote = json.loads(raw_bytes.decode("utf-8-sig"))
        if not isinstance(remote, dict) or not str(remote.get("version") or "").strip():
            base_res["error"] = "원격 version.json 형식이 올바르지 않습니다."
            return base_res

        latest_ver = str(remote.get("version") or "").strip()
        latest_date = str(remote.get("updated_at") or "").strip()
        latest_notes = str(remote.get("notes") or "").strip()
        avail = is_newer_version(latest_ver, local_info["version"])

        base_res.update(
            {
                "ok": True,
                "latest_version": latest_ver,
                "latest_updated_at": latest_date,
                "latest_notes": latest_notes,
                "update_available": avail,
                "error": "",
            }
        )
        return base_res
    except urllib.error.HTTPError as http_exc:
        if http_exc.code == 404:
            base_res["error"] = "GitHub 업데이트 저장소에 아직 version.json이 업로드되지 않았습니다. (HTTP 404)"
        else:
            base_res["error"] = f"GitHub 업데이트 서버 응답 오류 (HTTP {http_exc.code})"
        logger.info("업데이트 확인 HTTP 오류(무시): %s", http_exc)
        return base_res
    except urllib.error.URLError as url_exc:
        base_res["error"] = f"네트워크 연결 실패로 업데이트를 확인하지 못했습니다: {url_exc.reason}"
        logger.info("업데이트 확인 네트워크 오류(무시): %s", url_exc)
        return base_res
    except TimeoutError:
        base_res["error"] = "업데이트 확인 시간이 초과되었습니다 (5초)."
        return base_res
    except Exception as exc:
        base_res["error"] = f"업데이트 확인 중 오류: {exc}"
        logger.warning("업데이트 확인 예외(격리됨): %s", exc)
        return base_res


def _locate_package_root(extract_dir: Path) -> Path:
    """압축 해제 폴더에서 실제 소스 루트(fzone_control_app.py 포함 디렉터리)를 찾습니다."""
    if (extract_dir / "fzone_control_app.py").exists():
        return extract_dir
    for depth1 in sorted(extract_dir.iterdir()):
        if depth1.is_dir():
            if (depth1 / "fzone_control_app.py").exists():
                return depth1
            for depth2 in sorted(depth1.iterdir()):
                if depth2.is_dir() and (depth2 / "fzone_control_app.py").exists():
                    return depth2
    raise RuntimeError("다운로드된 업데이트 패키지에 fzone_control_app.py가 없어 업데이트를 중단했습니다.")


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """ZipSlip(경로 탈출) 공격을 차단하며 안전하게 ZIP을 해제합니다."""
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_dir / member.filename).resolve()
            if not str(member_path).startswith(str(dest_resolved)):
                raise RuntimeError(f"안전하지 않은 압축 경로 감지: {member.filename}")
        zf.extractall(dest_dir)


def _read_local_test_mode(bot_path: Path) -> str | None:
    if not bot_path.exists():
        return None
    try:
        m = TEST_MODE_LINE_RE.search(bot_path.read_text(encoding="utf-8"))
        return m.group(2) if m else None
    except Exception:
        return None


def _preserve_test_mode_in_file(bot_path: Path, saved_val: str | None) -> None:
    if saved_val not in ("True", "False") or not bot_path.exists():
        return
    try:
        txt = bot_path.read_text(encoding="utf-8")
        if TEST_MODE_LINE_RE.search(txt):
            updated = TEST_MODE_LINE_RE.sub(rf"\g<1>{saved_val}\g<3>", txt, count=1)
            bot_path.write_text(updated, encoding="utf-8")
    except Exception:
        pass


def apply_update(
    *,
    archive_url: str = GITHUB_ARCHIVE_URL,
    local_zip_path: Path | None = None,
    base_dir: Path | None = None,
    install_requirements: bool = True,
    stop_bot_cb: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """
    GitHub 최신 ZIP을 임시 폴더에 받아 허용된 코드 파일만 안전하게 덮어씁니다.
    - 개인 설정/상태/관심종목/매매기록/로그/.env/.venv 는 절대 덮어쓰지 않습니다.
    - requirements.txt 변경 시 가상환경(.venv)에 신규 패키지를 자동 설치합니다.
    """
    root = (base_dir or BASE_DIR).resolve()
    if not _UPDATE_LOCK.acquire(blocking=False):
        raise RuntimeError("이미 업데이트가 진행 중입니다.")

    try:
        prev_ver = get_local_version(root)["version"]
        prev_req_text = (
            (root / "requirements.txt").read_text(encoding="utf-8")
            if (root / "requirements.txt").exists()
            else ""
        )
        prev_test_mode = _read_local_test_mode(root / "fzone_auto_bot.py")

        with tempfile.TemporaryDirectory(prefix="jannabi_update_") as tmp_str:
            tmp_dir = Path(tmp_str)
            zip_file = tmp_dir / "update.zip"
            extract_dir = tmp_dir / "extracted"
            extract_dir.mkdir(parents=True, exist_ok=True)

            if local_zip_path is not None:
                shutil.copy2(local_zip_path, zip_file)
            else:
                req = urllib.request.Request(
                    archive_url,
                    headers={"User-Agent": f"Jannabi-Updater/{prev_ver}"},
                )
                with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_SEC) as resp:
                    zip_file.write_bytes(resp.read())

            _safe_extract_zip(zip_file, extract_dir)
            pkg_root = _locate_package_root(extract_dir)

            # 허용된 파일만 선별 (이중 화이트리스트 + 보호 목록 차단)
            files_to_copy: list[tuple[Path, Path]] = []
            skipped_protected: list[str] = []
            for src_file in sorted(p for p in pkg_root.rglob("*") if p.is_file()):
                rel = src_file.relative_to(pkg_root)
                if is_allowed_update_path(rel):
                    files_to_copy.append((src_file, rel))
                else:
                    skipped_protected.append(str(rel).replace("\\", "/"))

            if not files_to_copy:
                raise RuntimeError("업데이트 패키지에서 적용할 수 있는 코드 파일을 찾지 못했습니다.")

            # 파일 덮어쓰기 전 실행 중인 봇 안전 중지
            if stop_bot_cb is not None:
                try:
                    stop_bot_cb()
                except Exception as stop_exc:
                    logger.warning("업데이트 전 봇 중지 중 경고(계속 진행): %s", stop_exc)

            updated_files: list[str] = []
            for src_file, rel in files_to_copy:
                dst_file = (root / rel).resolve()
                if not str(dst_file).startswith(str(root)):
                    continue
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                tmp_dst = dst_file.with_suffix(dst_file.suffix + ".upd_tmp")
                shutil.copy2(src_file, tmp_dst)
                tmp_dst.replace(dst_file)
                updated_files.append(str(rel).replace("\\", "/"))

            # 사용자의 기존 TEST_MODE 값 유지 (안전장치)
            if "fzone_auto_bot.py" in updated_files and prev_test_mode is not None:
                _preserve_test_mode_in_file(root / "fzone_auto_bot.py", prev_test_mode)

        # requirements.txt가 변경되었으면 새 패키지 자동 설치
        pip_ran = False
        pip_warning = ""
        new_req_path = root / "requirements.txt"
        new_req_text = new_req_path.read_text(encoding="utf-8") if new_req_path.exists() else ""
        if install_requirements and new_req_text.strip() and new_req_text.strip() != prev_req_text.strip():
            venv_py = root / ".venv" / "Scripts" / "python.exe"
            py_exe = str(venv_py) if venv_py.exists() else sys.executable
            try:
                proc = subprocess.run(
                    [py_exe, "-m", "pip", "install", "-r", str(new_req_path)],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                pip_ran = True
                if proc.returncode != 0:
                    pip_warning = (proc.stderr or proc.stdout or "").strip()[-300:]
            except Exception as pip_exc:
                pip_warning = str(pip_exc)

        new_info = get_local_version(root)
        return {
            "ok": True,
            "previous_version": prev_ver,
            "new_version": new_info["version"],
            "updated_at": new_info["updated_at"],
            "notes": new_info["notes"],
            "updated_files": updated_files,
            "updated_count": len(updated_files),
            "skipped_protected": skipped_protected,
            "pip_ran": pip_ran,
            "pip_warning": pip_warning,
            "applied_at": _now_kst_str(),
        }
    finally:
        _UPDATE_LOCK.release()


def schedule_server_restart(delay_sec: float = 1.8, *, host: str = "127.0.0.1", port: int = 8001) -> None:
    """
    업데이트 API 응답을 클라이언트에 돌려준 뒤, 백그라운드에서 컨트롤러 서버를
    새 코드로 재시작하고 현재 프로세스를 종료합니다.
    """

    def _runner() -> None:
        time.sleep(max(0.5, float(delay_sec)))
        venv_py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
        py_exe = str(venv_py) if venv_py.exists() else sys.executable
        try:
            if os.name == "nt":
                creationflags = (
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0)
                )
                cmd = (
                    f'timeout /t 2 /nobreak >nul & '
                    f'cd /d "{BASE_DIR}" & '
                    f'"{py_exe}" -m uvicorn fzone_control_app:app --host {host} --port {port}'
                )
                subprocess.Popen(
                    ["cmd", "/c", cmd],
                    cwd=str(BASE_DIR),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            else:
                subprocess.Popen(
                    [
                        "sh",
                        "-c",
                        f'sleep 2 && exec "{py_exe}" -m uvicorn fzone_control_app:app --host {host} --port {port}',
                    ],
                    cwd=str(BASE_DIR),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except Exception as exc:
            logger.error("자동 업데이트 후 서버 재시작 스폰 실패: %s", exc)
            return
        os._exit(0)

    threading.Thread(target=_runner, name="jannabi-auto-restart", daemon=True).start()
