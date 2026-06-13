"""
日志可视化脚本 — 读取 sensor_log.json 与 control_history.csv，生成实验图表。

用法:
  python log_visualizer/log_visualizer.py
  python log_visualizer/log_visualizer.py --chart temp_humidity
  python log_visualizer/log_visualizer.py --from "2026-06-06 14:00:00" --to "2026-06-06 15:00:00"
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

_PKG_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _PKG_DIR.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from log_visualizer.paths import CONTROL_CSV_PATH, OUTPUT_DIR, SENSOR_LOG_PATH  # noqa: E402

_TIMESTAMP_FMT = "%Y-%m-%d %H:%M:%S"
_NUMERIC_FIELDS = ("temperature", "humidity", "lux")


def _parse_ts(text: str) -> datetime | None:
    text = (text or "").strip()
    if not text:
        return None
    for fmt in (_TIMESTAMP_FMT, "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def load_sensor_log(path: Path | None = None) -> dict[str, Any]:
    log_path = Path(path or SENSOR_LOG_PATH)
    if not log_path.exists():
        return {"meta": {}, "records": []}
    with open(log_path, encoding="utf-8") as f:
        data = json.load(f)
    data.setdefault("records", [])
    return data


def load_control_csv(path: Path | None = None) -> list[dict[str, str]]:
    csv_path = Path(path or CONTROL_CSV_PATH)
    if not csv_path.exists():
        return []
    rows: list[dict[str, str]] = []
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(dict(row))
    return rows


def filter_records_by_time(
    records: list[dict[str, Any]],
    from_ts: str | None = None,
    to_ts: str | None = None,
) -> list[dict[str, Any]]:
    start = _parse_ts(from_ts) if from_ts else None
    end = _parse_ts(to_ts) if to_ts else None
    if start is None and end is None:
        return list(records)

    filtered: list[dict[str, Any]] = []
    for rec in records:
        ts = _parse_ts(str(rec.get("timestamp", "")))
        if ts is None:
            continue
        if start and ts < start:
            continue
        if end and ts > end:
            continue
        filtered.append(rec)
    return filtered


def compute_stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    """计算数值字段 min/max/avg 及布尔占比。"""
    stats: dict[str, Any] = {"sample_count": len(records), "fields": {}}

    for field in _NUMERIC_FIELDS:
        values = [
            float(rec[field])
            for rec in records
            if rec.get(field) is not None and rec[field] != ""
        ]
        if values:
            stats["fields"][field] = {
                "count": len(values),
                "min": round(min(values), 2),
                "max": round(max(values), 2),
                "avg": round(sum(values) / len(values), 2),
            }
        else:
            stats["fields"][field] = {"count": 0, "min": None, "max": None, "avg": None}

    if records:
        stats["presence_ratio"] = round(
            sum(1 for r in records if r.get("presence")) / len(records), 4
        )
        stats["light_on_ratio"] = round(
            sum(1 for r in records if r.get("light_on")) / len(records), 4
        )
    else:
        stats["presence_ratio"] = 0.0
        stats["light_on_ratio"] = 0.0

    return stats


def infer_ac_state_changes(records: list[dict[str, Any]]) -> int:
    """相邻快照 ac_state 变化次数（空调/IR 状态切换代理指标）。"""
    count = 0
    prev = None
    for rec in records:
        state = rec.get("ac_state")
        if prev is not None and state != prev:
            count += 1
        prev = state
    return count


def build_event_counts(
    csv_rows: list[dict[str, str]],
    records: list[dict[str, Any]],
) -> dict[str, int]:
    """合并 CSV 控制事件与 JSON 推断事件。"""
    counter: Counter[str] = Counter()
    for row in csv_rows:
        event = (row.get("event") or "").strip()
        if event:
            counter[event] += 1

    ac_changes = infer_ac_state_changes(records)
    if ac_changes:
        counter["ac_state_change"] += ac_changes

    return dict(counter)


def format_summary(stats: dict[str, Any], event_counts: dict[str, int]) -> str:
    lines = [
        "=== 传感器数据统计 ===",
        f"采样点数: {stats['sample_count']}",
    ]
    labels = {
        "temperature": "温度(°C)",
        "humidity": "湿度(%)",
        "lux": "光照(lux)",
    }
    for key, label in labels.items():
        f = stats["fields"].get(key, {})
        if f.get("count", 0):
            lines.append(
                f"{label}: min={f['min']}  max={f['max']}  avg={f['avg']}  (n={f['count']})"
            )
        else:
            lines.append(f"{label}: 无有效数据")

    lines.append(f"有人占比: {stats.get('presence_ratio', 0) * 100:.1f}%")
    lines.append(f"开灯占比: {stats.get('light_on_ratio', 0) * 100:.1f}%")
    lines.append("")
    lines.append("=== 控制 / IR 相关事件次数 ===")
    if event_counts:
        for name, cnt in sorted(event_counts.items(), key=lambda x: (-x[1], x[0])):
            lines.append(f"  {name}: {cnt}")
    else:
        lines.append("  （无事件数据）")
    return "\n".join(lines)


def _setup_matplotlib():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei",
        "SimHei",
        "Noto Sans CJK SC",
        "DejaVu Sans",
    ]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _records_to_series(records: list[dict[str, Any]]) -> tuple[list[datetime], dict[str, list[float | None]]]:
    times: list[datetime] = []
    series: dict[str, list[float | None]] = {k: [] for k in _NUMERIC_FIELDS}
    for rec in records:
        ts = _parse_ts(str(rec.get("timestamp", "")))
        if ts is None:
            continue
        times.append(ts)
        for key in _NUMERIC_FIELDS:
            val = rec.get(key)
            series[key].append(float(val) if val is not None and val != "" else None)
    return times, series


def plot_temp_humidity(records: list[dict[str, Any]], out_path: Path) -> Path:
    plt = _setup_matplotlib()
    times, series = _records_to_series(records)
    if not times:
        raise ValueError("无有效时间序列数据，无法绘制温湿度图")

    fig, ax1 = plt.subplots(figsize=(10, 5))
    temp = series["temperature"]
    hum = series["humidity"]

    ax1.set_xlabel("时间")
    ax1.set_ylabel("温度 (°C)", color="#c62828")
    ax1.plot(times, temp, color="#c62828", marker="o", markersize=3, label="温度")
    ax1.tick_params(axis="y", labelcolor="#c62828")
    ax1.grid(True, alpha=0.3)

    ax2 = ax1.twinx()
    ax2.set_ylabel("湿度 (%)", color="#1565c0")
    ax2.plot(times, hum, color="#1565c0", marker="s", markersize=3, label="湿度")
    ax2.tick_params(axis="y", labelcolor="#1565c0")

    fig.autofmt_xdate()
    plt.title("温湿度随时间变化")
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def plot_lux(records: list[dict[str, Any]], out_path: Path) -> Path:
    plt = _setup_matplotlib()
    times, series = _records_to_series(records)
    if not times:
        raise ValueError("无有效时间序列数据，无法绘制光照图")

    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(times, series["lux"], color="#f9a825", marker=".", markersize=4)
    ax.set_xlabel("时间")
    ax.set_ylabel("光照强度 (lux)")
    ax.set_title("光照强度随时间变化")
    ax.grid(True, alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def plot_ir_counts(
    event_counts: dict[str, int],
    out_path: Path,
) -> Path:
    plt = _setup_matplotlib()
    if not event_counts:
        event_counts = {"无数据": 0}

    names = list(event_counts.keys())
    values = [event_counts[n] for n in names]

    fig, ax = plt.subplots(figsize=(8, 5))
    bars = ax.bar(names, values, color="#3f596d", edgecolor="#334a5c")
    ax.set_ylabel("触发次数")
    ax.set_title("控制 / 红外相关事件触发次数")
    ax.tick_params(axis="x", rotation=30)
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            str(val),
            ha="center",
            va="bottom",
            fontsize=9,
        )
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def generate_all(
    *,
    log_path: Path | None = None,
    csv_path: Path | None = None,
    output_dir: Path | None = None,
    from_ts: str | None = None,
    to_ts: str | None = None,
) -> dict[str, Any]:
    """生成全部图表与统计摘要，返回结果字典。"""
    out_dir = Path(output_dir or OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)

    data = load_sensor_log(log_path)
    records = filter_records_by_time(data.get("records", []), from_ts, to_ts)
    csv_rows = load_control_csv(csv_path)

    stats = compute_stats(records)
    event_counts = build_event_counts(csv_rows, records)
    summary = format_summary(stats, event_counts)

    summary_path = out_dir / "summary.txt"
    summary_path.write_text(summary, encoding="utf-8")

    charts: dict[str, str] = {}
    if records:
        charts["temp_humidity"] = str(
            plot_temp_humidity(records, out_dir / "temp_humidity.png")
        )
        charts["lux"] = str(plot_lux(records, out_dir / "lux_trend.png"))
    charts["ir_counts"] = str(
        plot_ir_counts(event_counts, out_dir / "ir_event_counts.png")
    )

    return {
        "stats": stats,
        "event_counts": event_counts,
        "summary": summary,
        "summary_path": str(summary_path),
        "charts": charts,
        "record_count": len(records),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="传感器日志可视化")
    parser.add_argument("--log", type=Path, default=SENSOR_LOG_PATH)
    parser.add_argument("--csv", type=Path, default=CONTROL_CSV_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--from", dest="from_ts", default=None, help="起始时间")
    parser.add_argument("--to", dest="to_ts", default=None, help="结束时间")
    parser.add_argument(
        "--chart",
        choices=("all", "temp_humidity", "lux", "ir_counts"),
        default="all",
    )
    args = parser.parse_args()

    try:
        if args.chart == "all":
            result = generate_all(
                log_path=args.log,
                csv_path=args.csv,
                output_dir=args.output,
                from_ts=args.from_ts,
                to_ts=args.to_ts,
            )
            print(result["summary"])
            print()
            print("图表已保存:")
            for name, path in result["charts"].items():
                print(f"  {name}: {path}")
            print(f"摘要: {result['summary_path']}")
        else:
            data = load_sensor_log(args.log)
            records = filter_records_by_time(
                data.get("records", []), args.from_ts, args.to_ts
            )
            args.output.mkdir(parents=True, exist_ok=True)
            if args.chart == "temp_humidity":
                path = plot_temp_humidity(records, args.output / "temp_humidity.png")
            elif args.chart == "lux":
                path = plot_lux(records, args.output / "lux_trend.png")
            else:
                csv_rows = load_control_csv(args.csv)
                counts = build_event_counts(csv_rows, records)
                path = plot_ir_counts(counts, args.output / "ir_event_counts.png")
            print(f"已保存: {path}")
    except ValueError as e:
        print(f"错误: {e}", file=sys.stderr)
        sys.exit(1)
    except ImportError:
        print("请先安装 matplotlib: pip install matplotlib", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
