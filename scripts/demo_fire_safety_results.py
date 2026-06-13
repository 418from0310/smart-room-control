#!/usr/bin/env python3
"""Generate demo result figures for the fire safety module."""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import cv2
import numpy as np
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.fire_safety import FireVisionDetector  # noqa: E402


def make_frame(with_fire: bool, idx: int, w: int = 640, h: int = 480) -> np.ndarray:
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    frame[:] = (35, 40, 45)
    cv2.rectangle(frame, (60, 320), (580, 430), (70, 70, 80), -1)
    cv2.putText(frame, "Smart Room Camera Demo", (30, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (180, 180, 180), 2)
    if with_fire:
        # draw synthetic flame-like regions in BGR/RGB-compatible orange/yellow/red
        cx = 320 + (idx % 3 - 1) * 10
        pts1 = np.array([[cx - 55, 355], [cx - 20, 240], [cx + 5, 355]], np.int32)
        pts2 = np.array([[cx - 15, 355], [cx + 25, 220], [cx + 60, 355]], np.int32)
        cv2.fillPoly(frame, [pts1], (0, 120, 255))
        cv2.fillPoly(frame, [pts2], (0, 210, 255))
        cv2.ellipse(frame, (cx, 345), (55, 75), 0, 0, 360, (0, 80, 255), -1)
        cv2.ellipse(frame, (cx + 12, 330), (25, 45), 0, 0, 360, (0, 245, 255), -1)
    return frame


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out_dir", default="outputs/fire_safety_demo")
    args = ap.parse_args()
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    detector = FireVisionDetector()
    rows = []
    frames = []
    for i in range(18):
        with_fire = 6 <= i <= 13
        frame = make_frame(with_fire, i)
        status = detector.update(frame)
        annotated = detector.draw_overlay(frame)
        rows.append({
            "step": i,
            "with_fire_synthetic": int(with_fire),
            "fire_detected": int(status.get("fire_detected", False)),
            "alarm_active": int(status.get("alarm_active", False)),
            "confidence": status.get("confidence", 0),
            "area_ratio": status.get("area_ratio", 0),
            "consecutive_frames": status.get("consecutive_frames", 0),
        })
        if i in (2, 7, 9, 14):
            p = out_dir / f"demo_frame_{i:02d}.png"
            cv2.imwrite(str(p), annotated)
            frames.append(p)

    csv_path = out_dir / "fire_safety_demo.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    x = [r["step"] for r in rows]
    conf = [float(r["confidence"]) for r in rows]
    alarm = [int(r["alarm_active"]) for r in rows]
    detected = [int(r["fire_detected"]) for r in rows]

    plt.figure(figsize=(8, 4))
    plt.plot(x, conf, marker="o", label="fire confidence")
    plt.plot(x, detected, marker="s", label="fire detected")
    plt.plot(x, alarm, marker="^", label="power cutoff latched")
    plt.xlabel("frame step")
    plt.ylabel("value")
    plt.title("Fire detection and emergency cutoff timeline")
    plt.ylim(-0.05, 1.05)
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    fig1 = out_dir / "fig1_fire_detection_timeline.png"
    plt.savefig(fig1, dpi=180)
    plt.close()

    plt.figure(figsize=(5, 4))
    labels = ["normal", "fire detected", "cutoff latched"]
    values = [
        sum(1 for r in rows if not r["fire_detected"] and not r["alarm_active"]),
        sum(1 for r in rows if r["fire_detected"]),
        sum(1 for r in rows if r["alarm_active"]),
    ]
    plt.bar(labels, values)
    plt.ylabel("frames")
    plt.title("Demo frame state counts")
    plt.xticks(rotation=15)
    plt.tight_layout()
    fig2 = out_dir / "fig2_fire_alarm_counts.png"
    plt.savefig(fig2, dpi=180)
    plt.close()

    print(f"[OK] CSV: {csv_path}")
    print(f"[OK] Figures: {fig1}, {fig2}")
    for p in frames:
        print(f"[OK] Annotated frame: {p}")


if __name__ == "__main__":
    main()
