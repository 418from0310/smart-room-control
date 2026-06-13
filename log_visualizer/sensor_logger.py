"""
传感器数据记录脚本 — 旁路采集，不修改原测控代码。

用法:
  # Web 版 main.py 运行时，轮询 /api/status
  python log_visualizer/sensor_logger.py --mode api --interval 10

  # 写入一条演示数据（测试 JSON 读写）
  python log_visualizer/sensor_logger.py --mode demo
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import URLError

# 保证从项目根目录或 log_visualizer 目录均可运行
_PKG_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _PKG_DIR.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from log_visualizer.http_client import fetch_api_status  # noqa: E402
from log_visualizer.paths import (  # noqa: E402
    DEFAULT_API_URL,
    DEFAULT_INTERVAL_SEC,
    DEFAULT_MAX_RECORDS,
    SENSOR_LOG_PATH,
)

logger = logging.getLogger(__name__)

_TIMESTAMP_FMT = "%Y-%m-%d %H:%M:%S"


def _now_str() -> str:
    return datetime.now().strftime(_TIMESTAMP_FMT)


def _empty_document(
    *,
    interval_sec: int = DEFAULT_INTERVAL_SEC,
    source: str = "none",
    max_records: int = DEFAULT_MAX_RECORDS,
) -> dict[str, Any]:
    return {
        "meta": {
            "version": 1,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "interval_sec": interval_sec,
            "source": source,
            "max_records": max_records,
        },
        "records": [],
    }


class SensorLogger:
    """将 DecisionEngine.get_state() 或 /api/status 快照写入 sensor_log.json。"""

    def __init__(
        self,
        log_path: Path | None = None,
        interval_sec: int = DEFAULT_INTERVAL_SEC,
        max_records: int = DEFAULT_MAX_RECORDS,
        source: str = "engine",
    ):
        self.log_path = Path(log_path or SENSOR_LOG_PATH)
        self.interval_sec = interval_sec
        self.max_records = max_records
        self.source = source
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._last_record: dict[str, Any] | None = None
        self._ensure_file()

    def _ensure_file(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.log_path.exists() or self.log_path.stat().st_size == 0:
            self._write_document(
                _empty_document(
                    interval_sec=self.interval_sec,
                    source=self.source,
                    max_records=self.max_records,
                )
            )

    def _read_document(self) -> dict[str, Any]:
        try:
            with open(self.log_path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return _empty_document(source=self.source)
            data.setdefault("meta", {})
            data.setdefault("records", [])
            return data
        except (OSError, json.JSONDecodeError):
            return _empty_document(source=self.source)

    def _write_document(self, data: dict[str, Any]) -> None:
        tmp = self.log_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp.replace(self.log_path)

    @staticmethod
    def state_to_record(state: dict[str, Any]) -> dict[str, Any]:
        """将 engine.get_state() / /api/status 映射为一条记录。"""
        servo = state.get("servo") or {}
        return {
            "timestamp": _now_str(),
            "temperature": state.get("temperature"),
            "humidity": state.get("humidity"),
            "lux": state.get("lux"),
            "presence": bool(state.get("presence", False)),
            "person_count": int(state.get("person_count") or 0),
            "light_on": bool(state.get("light_on", False)),
            "ac_state": state.get("ac_state", "off"),
            "servo_angle": servo.get("current_angle"),
            "mode": state.get("mode", "AUTO"),
        }

    def append_record(self, record: dict[str, Any]) -> None:
        with self._lock:
            data = self._read_document()
            meta = data["meta"]
            meta["source"] = self.source
            meta["interval_sec"] = self.interval_sec
            meta["max_records"] = self.max_records
            if not meta.get("created_at"):
                meta["created_at"] = datetime.now().isoformat(timespec="seconds")

            records: list[dict[str, Any]] = data["records"]
            records.append(record)
            overflow = len(records) - self.max_records
            if overflow > 0:
                data["records"] = records[overflow:]
            self._write_document(data)
            self._last_record = record

    def append_from_state(self, state: dict[str, Any]) -> None:
        self.append_record(self.state_to_record(state))

    @property
    def record_count(self) -> int:
        return len(self._read_document().get("records", []))

    def start_api_polling(self, base_url: str = DEFAULT_API_URL) -> None:
        if self._running:
            return
        self.source = "api"
        self._running = True
        self._thread = threading.Thread(
            target=self._api_loop,
            args=(base_url.rstrip("/"),),
            name="SensorLogger-API",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "API 采集已启动: %s/api/status, 间隔 %ds",
            base_url,
            self.interval_sec,
        )

    def _api_loop(self, base_url: str) -> None:
        url = f"{base_url.rstrip('/')}/api/status"
        while self._running:
            try:
                state = fetch_api_status(base_url)
                self.append_from_state(state)
                logger.debug("已记录一条传感器快照")
            except (URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as e:
                logger.warning("API 采集失败 (%s): %s", url, e)
            time.sleep(self.interval_sec)

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=self.interval_sec + 2)
        self._thread = None


def _run_demo(log_path: Path) -> None:
    """写入若干条模拟数据，便于测试可视化。"""
    sl = SensorLogger(log_path=log_path, source="demo", interval_sec=5)
    base = datetime.now()
    for i in range(30):
        ts = (base.timestamp() + i * 10)
        record = {
            "timestamp": datetime.fromtimestamp(ts).strftime(_TIMESTAMP_FMT),
            "temperature": round(22 + random.uniform(0, 6) + 2 * (i % 5) / 5, 1),
            "humidity": round(40 + random.uniform(0, 20), 1),
            "lux": round(max(20, 500 - i * 12 + random.uniform(-30, 30)), 1),
            "presence": i % 8 < 6,
            "person_count": 1 if i % 8 < 6 else 0,
            "light_on": i % 8 < 6 and i * 12 > 200,
            "ac_state": "cooling" if i > 20 else "off",
            "servo_angle": 90 + (10 if i % 2 else -10),
            "mode": "AUTO",
        }
        sl.append_record(record)
    print(f"已写入 {sl.record_count} 条演示数据 -> {log_path}")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="传感器数据记录（JSON）")
    parser.add_argument(
        "--mode",
        choices=("api", "demo"),
        default="api",
        help="api=轮询 Web API; demo=写入模拟数据",
    )
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SEC)
    parser.add_argument("--max-records", type=int, default=DEFAULT_MAX_RECORDS)
    parser.add_argument("--url", default=DEFAULT_API_URL, help="Web 服务根地址")
    parser.add_argument("--log", type=Path, default=SENSOR_LOG_PATH)
    args = parser.parse_args()

    if args.mode == "demo":
        _run_demo(args.log)
        return

    sl = SensorLogger(
        log_path=args.log,
        interval_sec=args.interval,
        max_records=args.max_records,
        source="api",
    )
    sl.start_api_polling(args.url)
    print(f"正在记录到 {args.log}，Ctrl+C 停止…")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        sl.stop()
        print(f"已停止，共 {sl.record_count} 条记录")


if __name__ == "__main__":
    main()
