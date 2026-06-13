"""
智能教室场景模拟器 — 生成贴近实测的 sensor_log.json 与控制事件 CSV。

模拟一次完整的「下午实验课」：人员进出、光照变化、温升触发空调、
舵机开/关灯等，用于答辩展示与 log_visualizer 联调。

用法:
  python log_visualizer/simulator.py
  python log_visualizer/simulator.py --scenario afternoon_lab --interval 10
  python log_visualizer/simulator.py --output log_visualizer/sensor_log.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_PKG_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _PKG_DIR.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from log_visualizer.paths import DEFAULT_MAX_RECORDS, SENSOR_LOG_PATH  # noqa: E402

_TIMESTAMP_FMT = "%Y-%m-%d %H:%M:%S"

# 与项目 config / user_settings 默认值对齐
DARK_LUX_THRESHOLD = 150.0
COOLING_THRESHOLD = 28.0
HEATING_THRESHOLD = 18.0
SERVO_NEUTRAL = 90
SERVO_ON_ANGLE = 60
SERVO_OFF_ANGLE = 120


@dataclass
class SimState:
    """模拟器内部状态（单步递推）。"""

    temperature: float = 25.5
    humidity: float = 52.0
    lux: float = 280.0
    presence: bool = False
    person_count: int = 0
    light_on: bool = False
    ac_state: str = "off"
    servo_angle: int = SERVO_NEUTRAL
    mode: str = "AUTO"


@dataclass
class SimConfig:
    """场景参数。"""

    interval_sec: int = 10
    duration_minutes: int = 120
    start_time: datetime = field(default_factory=lambda: datetime.now().replace(
        hour=14, minute=0, second=0, microsecond=0
    ))
    dark_threshold: float = DARK_LUX_THRESHOLD
    cooling_threshold: float = COOLING_THRESHOLD
    seed: int = 42


def _noise(scale: float, rng: random.Random) -> float:
    return rng.uniform(-scale, scale)


def _ambient_lux(elapsed_min: float, rng: random.Random) -> float:
    """窗外自然光：下午逐渐减弱；30 分钟后模拟阴云/建筑遮挡，照度明显下降。"""
    base = 420 - elapsed_min * 2.2
    if elapsed_min > 30:
        shade = 200 * min(1.0, (elapsed_min - 30) / 25)
        base -= shade
    cloud = math.sin(elapsed_min / 8) * 25
    return max(20.0, base + cloud + _noise(12, rng))


def _presence_at(elapsed_min: float) -> tuple[bool, int]:
    """实验课时间轴：14:08 进人，15:42 离开，中间短暂离开 15:05-15:12。"""
    if elapsed_min < 8:
        return False, 0
    if elapsed_min < 65:
        return True, 1 + (1 if 20 < elapsed_min < 35 else 0)
    if elapsed_min < 72:
        return False, 0
    if elapsed_min < 102:
        return True, 2
    return False, 0


def _write_json(records: list[dict[str, Any]], path: Path, interval_sec: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "meta": {
            "version": 1,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "interval_sec": interval_sec,
            "source": "simulator",
            "scenario": "afternoon_lab",
            "max_records": DEFAULT_MAX_RECORDS,
        },
        "records": records,
    }
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def _write_csv(events: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=("timestamp", "event", "payload_json"))
        writer.writeheader()
        writer.writerows(events)


def _append_event(
    events: list[dict[str, str]],
    ts: datetime,
    event: str,
    payload: dict[str, Any],
) -> None:
    events.append({
        "timestamp": ts.strftime(_TIMESTAMP_FMT),
        "event": event,
        "payload_json": json.dumps(payload, ensure_ascii=False),
    })


def simulate_afternoon_lab(cfg: SimConfig) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """生成一次下午实验课时序数据。"""
    rng = random.Random(cfg.seed)
    state = SimState()
    records: list[dict[str, Any]] = []
    events: list[dict[str, str]] = []

    steps = int(cfg.duration_minutes * 60 / cfg.interval_sec)
    start = cfg.start_time
    _append_event(events, start, "engine_start", {"mode": "AUTO", "source": "simulator"})

    prev_light = state.light_on
    prev_ac = state.ac_state

    for i in range(steps):
        ts = start + timedelta(seconds=i * cfg.interval_sec)
        elapsed_min = (i * cfg.interval_sec) / 60.0

        # 环境光：关灯时以自然光为主；开灯后室内维持工作照度
        ambient = _ambient_lux(elapsed_min, rng)
        presence, person_count = _presence_at(elapsed_min)
        state.presence = presence
        state.person_count = person_count

        # 温湿度：有人在场缓慢升温；空调制冷时降温；湿度与温度弱负相关
        if presence:
            state.temperature += 0.04 + _noise(0.02, rng)
        else:
            state.temperature -= 0.015 + _noise(0.01, rng)

        if state.ac_state == "cooling":
            state.temperature -= 0.12 + _noise(0.03, rng)
        elif state.ac_state == "heating":
            state.temperature += 0.08 + _noise(0.02, rng)

        state.temperature = max(17.0, min(32.0, round(state.temperature, 1)))
        state.humidity = max(
            35.0,
            min(70.0, round(58 - (state.temperature - 24) * 1.2 + _noise(1.5, rng), 1)),
        )

        # 灯光决策：AUTO + 有人 + 光照低于阈值 → 开灯
        should_light_on = (
            state.mode == "AUTO"
            and presence
            and ambient < cfg.dark_threshold
        )
        if should_light_on and not state.light_on:
            state.light_on = True
            state.servo_angle = SERVO_ON_ANGLE
            _append_event(events, ts, "servo_press_on", {"trigger": "auto", "simulated": True})
        elif not should_light_on and state.light_on and (
            not presence or ambient > cfg.dark_threshold + 25
        ):
            state.light_on = False
            state.servo_angle = SERVO_OFF_ANGLE
            _append_event(events, ts, "servo_press_off", {"trigger": "auto", "simulated": True})
        elif state.light_on:
            state.lux = min(420.0, 180 + ambient * 0.15 + _noise(8, rng))
            state.servo_angle = SERVO_NEUTRAL
        else:
            state.lux = round(ambient + _noise(10, rng), 1)
            state.servo_angle = SERVO_NEUTRAL

        # 空调状态机（简化版 ac_controller）
        if not presence:
            if state.ac_state != "off":
                state.ac_state = "off"
                _append_event(events, ts, "ac_force_off", {"trigger": "presence_lost", "simulated": True})
                _append_event(events, ts, "ir_send", {"command": "ac_power_off", "source": "auto"})
        elif state.temperature > cfg.cooling_threshold:
            if state.ac_state != "cooling":
                state.ac_state = "cooling"
                _append_event(events, ts, "ir_send", {"command": "ac_cool_26", "source": "auto"})
        elif state.temperature < HEATING_THRESHOLD:
            if state.ac_state != "heating":
                state.ac_state = "heating"
                _append_event(events, ts, "ir_send", {"command": "ac_heat_24", "source": "auto"})
        elif state.ac_state == "cooling" and state.temperature <= cfg.cooling_threshold - 2:
            state.ac_state = "off"
            _append_event(events, ts, "ir_send", {"command": "ac_power_off", "source": "auto"})

        if state.light_on != prev_light:
            _append_event(
                events, ts, "light_state_update",
                {"from": prev_light, "to": state.light_on, "source": "auto"},
            )
            prev_light = state.light_on

        if state.ac_state != prev_ac and presence:
            prev_ac = state.ac_state

        records.append({
            "timestamp": ts.strftime(_TIMESTAMP_FMT),
            "temperature": state.temperature,
            "humidity": state.humidity,
            "lux": round(state.lux, 1),
            "presence": state.presence,
            "person_count": state.person_count,
            "light_on": state.light_on,
            "ac_state": state.ac_state,
            "servo_angle": state.servo_angle,
            "mode": state.mode,
        })

    end_ts = start + timedelta(seconds=(steps - 1) * cfg.interval_sec)
    _append_event(events, end_ts, "engine_cleanup", {"source": "simulator"})
    return records, events


def run_simulation(
    *,
    output_json: Path | None = None,
    output_csv: Path | None = None,
    interval_sec: int = 10,
    duration_minutes: int = 120,
    seed: int = 42,
) -> dict[str, Any]:
    """执行模拟并写入文件，返回摘要信息。"""
    json_path = Path(output_json or SENSOR_LOG_PATH)
    csv_path = Path(output_csv or _PKG_DIR / "simulated_control_events.csv")

    cfg = SimConfig(interval_sec=interval_sec, duration_minutes=duration_minutes, seed=seed)
    records, events = simulate_afternoon_lab(cfg)

    _write_json(records, json_path, interval_sec)
    _write_csv(events, csv_path)

    return {
        "json_path": str(json_path),
        "csv_path": str(csv_path),
        "record_count": len(records),
        "event_count": len(events),
        "start": records[0]["timestamp"] if records else None,
        "end": records[-1]["timestamp"] if records else None,
        "interval_sec": interval_sec,
        "duration_minutes": duration_minutes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="智能教室场景数据模拟器")
    parser.add_argument("--scenario", default="afternoon_lab", choices=("afternoon_lab",))
    parser.add_argument("--interval", type=int, default=10, help="采样间隔(秒)")
    parser.add_argument("--duration", type=int, default=120, help="模拟时长(分钟)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=SENSOR_LOG_PATH)
    parser.add_argument(
        "--csv",
        type=Path,
        default=_PKG_DIR / "simulated_control_events.csv",
        help="模拟控制事件 CSV",
    )
    args = parser.parse_args()

    result = run_simulation(
        output_json=args.output,
        output_csv=args.csv,
        interval_sec=args.interval,
        duration_minutes=args.duration,
        seed=args.seed,
    )
    print("模拟完成:")
    print(f"  场景: {args.scenario}")
    print(f"  时间: {result['start']} ~ {result['end']}")
    print(f"  传感器记录: {result['record_count']} 条 -> {result['json_path']}")
    print(f"  控制事件: {result['event_count']} 条 -> {result['csv_path']}")
    print()
    print("下一步生成图表:")
    print(f"  python log_visualizer/log_visualizer.py --csv {result['csv_path']}")


if __name__ == "__main__":
    main()
