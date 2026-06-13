"""
摄像头火焰/起火点检测模块

改进版：
1. 不再只靠颜色判断；
2. 要求疑似火焰区域持续约 3 秒；
3. 要求疑似区域存在闪烁/变化，减少灯光、窗帘、黄色物体误报；
4. 默认 DRY-RUN，不真实断电。
"""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass, asdict
from typing import Optional, Tuple

import cv2
import numpy as np

try:
    import config
except Exception:
    config = None

logger = logging.getLogger(__name__)


@dataclass
class FireStatus:
    enabled: bool = True
    fire_detected: bool = False
    alarm_active: bool = False
    confidence: float = 0.0
    area_ratio: float = 0.0
    weak_area_ratio: float = 0.0
    flicker_ratio: float = 0.0
    consecutive_frames: int = 0
    detection_duration: float = 0.0
    bbox: Optional[Tuple[int, int, int, int]] = None
    last_detection_time: Optional[float] = None
    last_alarm_time: Optional[float] = None
    message: str = "未检测到火焰"


class FireVisionDetector:
    def __init__(self):
        self.enabled = bool(getattr(config, "FIRE_DETECTION_ENABLED", True))
        self.min_area_ratio = float(getattr(config, "FIRE_MIN_AREA_RATIO", 0.006))
        self.weak_area_ratio = float(getattr(config, "FIRE_WEAK_AREA_RATIO", 0.0018))
        self.consecutive_required = int(getattr(config, "FIRE_CONSECUTIVE_FRAMES", 6))
        self.hold_seconds = float(getattr(config, "FIRE_ALARM_HOLD_SECONDS", 3.0))
        self.conf_threshold = float(getattr(config, "FIRE_CONFIDENCE_THRESHOLD", 0.35))
        self.flicker_threshold = float(getattr(config, "FIRE_FLICKER_THRESHOLD", 0.10))
        self.require_flicker = bool(getattr(config, "FIRE_REQUIRE_FLICKER", True))
        self.min_bbox_width_ratio = float(getattr(config, "FIRE_MIN_BBOX_WIDTH_RATIO", 0.06))
        self.min_bbox_height_ratio = float(getattr(config, "FIRE_MIN_BBOX_HEIGHT_RATIO", 0.05))
        self.color_space = str(getattr(config, "FIRE_FRAME_COLOR_SPACE", "RGB")).upper()

        self._status = FireStatus(enabled=self.enabled)
        self._last_mask = None
        self._last_rgb_small = None
        self._detection_start_time = None

    def reset(self) -> None:
        self._status = FireStatus(enabled=self.enabled, message="火警状态已手动复位")
        self._last_mask = None
        self._last_rgb_small = None
        self._detection_start_time = None
        logger.warning("火焰检测报警状态已手动复位")

    def update(self, frame: np.ndarray) -> dict:
        if not self.enabled:
            self._status.enabled = False
            self._status.message = "火焰检测未启用"
            return self.get_status()

        if frame is None or frame.size == 0:
            self._reset_detection("无有效摄像头画面")
            return self.get_status()

        h, w = frame.shape[:2]
        total_area = max(1, h * w)

        if self.color_space == "BGR":
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        else:
            rgb = frame

        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)

        strong_mask, weak_mask = self._build_fire_masks(hsv, rgb)

        kernel_small = np.ones((3, 3), np.uint8)
        kernel_big = np.ones((5, 5), np.uint8)

        strong_mask = cv2.morphologyEx(strong_mask, cv2.MORPH_OPEN, kernel_small)
        strong_mask = cv2.morphologyEx(strong_mask, cv2.MORPH_CLOSE, kernel_big)

        weak_mask = cv2.morphologyEx(weak_mask, cv2.MORPH_OPEN, kernel_small)
        weak_mask = cv2.morphologyEx(weak_mask, cv2.MORPH_CLOSE, kernel_big)

        mask = cv2.bitwise_or(strong_mask, weak_mask)

        max_area, bbox = self._largest_area_and_bbox(mask)
        strong_area, _ = self._largest_area_and_bbox(strong_mask)
        weak_area, _ = self._largest_area_and_bbox(weak_mask)

        area_ratio = float(max_area) / total_area
        strong_ratio = float(strong_area) / total_area
        weak_ratio = float(weak_area) / total_area

        strong_score = strong_ratio / max(self.min_area_ratio, 1e-6)
        weak_score = weak_ratio / max(self.weak_area_ratio, 1e-6)
        confidence = min(1.0, max(strong_score, weak_score))

        flicker_ratio = self._compute_flicker_ratio(rgb, mask)

        color_candidate = bool(
            confidence >= self.conf_threshold and
            (
                strong_ratio >= self.min_area_ratio or
                weak_ratio >= self.weak_area_ratio
            )
        )

        # 几何过滤：小红灯、设备指示灯、局部反光点不应触发火警
        geometry_ok = False
        if bbox is not None:
            x1, y1, x2, y2 = bbox
            bw = max(0, x2 - x1)
            bh = max(0, y2 - y1)
            geometry_ok = bool(
                bw >= w * self.min_bbox_width_ratio and
                bh >= h * self.min_bbox_height_ratio
            )

        # 关键修复：必须同时满足颜色候选 + 尺寸足够 + 闪烁变化
        if self.require_flicker:
            fire_detected = bool(
                color_candidate and
                geometry_ok and
                flicker_ratio >= self.flicker_threshold
            )
        else:
            fire_detected = bool(color_candidate and geometry_ok)

        now = time.time()

        if fire_detected:
            self._status.consecutive_frames += 1
            self._status.last_detection_time = now
            if self._detection_start_time is None:
                self._detection_start_time = now
            duration = now - self._detection_start_time
        else:
            self._status.consecutive_frames = 0
            self._detection_start_time = None
            duration = 0.0

        self._status.enabled = True
        self._status.fire_detected = fire_detected
        self._status.confidence = round(confidence, 3)
        self._status.area_ratio = round(area_ratio, 5)
        self._status.weak_area_ratio = round(weak_ratio, 5)
        self._status.flicker_ratio = round(flicker_ratio, 5)
        self._status.detection_duration = round(duration, 2)
        self._status.bbox = bbox if fire_detected else None

        should_alarm = bool(
            fire_detected and
            (
                duration >= self.hold_seconds or
                self._status.consecutive_frames >= self.consecutive_required
            )
        )

        if should_alarm:
            if not self._status.alarm_active:
                self._status.last_alarm_time = now
                logger.critical(
                    "[火灾报警] 摄像头持续 %.2fs 检测到疑似起火点，area=%.5f weak=%.5f flicker=%.5f confidence=%.2f frames=%d",
                    duration,
                    area_ratio,
                    weak_ratio,
                    flicker_ratio,
                    confidence,
                    self._status.consecutive_frames,
                )
            self._status.alarm_active = True
            self._status.message = "检测到疑似起火点，已触发紧急断电逻辑"
        elif fire_detected:
            self._status.message = f"疑似火焰确认中：{duration:.1f}/{self.hold_seconds:.1f}s"
        elif color_candidate:
            self._status.message = f"检测到暖色/小目标区域，已忽略 flicker={flicker_ratio:.3f}"
        else:
            if not self._status.alarm_active:
                self._status.message = "未检测到火焰"

        self._last_mask = mask
        return self.get_status()

    def _reset_detection(self, message: str) -> None:
        self._status.fire_detected = False
        self._status.consecutive_frames = 0
        self._status.detection_duration = 0.0
        self._status.confidence = 0.0
        self._status.area_ratio = 0.0
        self._status.weak_area_ratio = 0.0
        self._status.flicker_ratio = 0.0
        self._status.bbox = None
        self._status.message = message
        self._detection_start_time = None

    def _compute_flicker_ratio(self, rgb: np.ndarray, mask: np.ndarray) -> float:
        """计算疑似火焰区域的画面变化比例。

        普通黄色窗帘、灯条、桌面反光通常颜色稳定；
        火焰视频会存在明显亮度/颜色变化。
        """
        small_rgb = cv2.resize(rgb, (160, 120), interpolation=cv2.INTER_AREA)
        small_mask = cv2.resize(mask, (160, 120), interpolation=cv2.INTER_NEAREST)

        if self._last_rgb_small is None:
            self._last_rgb_small = small_rgb.copy()
            return 0.0

        diff = cv2.absdiff(small_rgb, self._last_rgb_small)
        gray_diff = cv2.cvtColor(diff, cv2.COLOR_RGB2GRAY)

        active = small_mask > 0
        active_count = int(np.count_nonzero(active))

        self._last_rgb_small = small_rgb.copy()

        if active_count < 8:
            return 0.0

        changed = (gray_diff > 18) & active
        return float(np.count_nonzero(changed)) / float(active_count)

    @staticmethod
    def _build_fire_masks(hsv: np.ndarray, rgb: np.ndarray):
        """构造火焰候选区域。

        阈值允许弱火焰进入候选，但最终是否触发还要看闪烁变化和持续时间。
        """

        # 明显火焰：橙黄/红色，高饱和和中高亮度
        strong_yellow = cv2.inRange(
            hsv,
            np.array([5, 75, 100], dtype=np.uint8),
            np.array([42, 255, 255], dtype=np.uint8),
        )
        strong_red1 = cv2.inRange(
            hsv,
            np.array([0, 75, 100], dtype=np.uint8),
            np.array([14, 255, 255], dtype=np.uint8),
        )
        strong_red2 = cv2.inRange(
            hsv,
            np.array([166, 75, 100], dtype=np.uint8),
            np.array([179, 255, 255], dtype=np.uint8),
        )
        strong_hsv = cv2.bitwise_or(strong_yellow, cv2.bitwise_or(strong_red1, strong_red2))

        # 弱火焰：允许更小、更暗，但仍需偏橙红
        weak_yellow = cv2.inRange(
            hsv,
            np.array([4, 45, 65], dtype=np.uint8),
            np.array([48, 255, 255], dtype=np.uint8),
        )
        weak_red1 = cv2.inRange(
            hsv,
            np.array([0, 45, 65], dtype=np.uint8),
            np.array([16, 255, 255], dtype=np.uint8),
        )
        weak_red2 = cv2.inRange(
            hsv,
            np.array([163, 45, 65], dtype=np.uint8),
            np.array([179, 255, 255], dtype=np.uint8),
        )
        weak_hsv = cv2.bitwise_or(weak_yellow, cv2.bitwise_or(weak_red1, weak_red2))

        r = rgb[:, :, 0].astype(np.int16)
        g = rgb[:, :, 1].astype(np.int16)
        b = rgb[:, :, 2].astype(np.int16)

        # 火焰一般 R/G 高，B 较低。这里保留弱火焰，但排除偏绿/偏蓝区域。
        strong_rgb = (
            (r > 115) &
            (g > 45) &
            (r > b + 35) &
            (g > b + 8)
        )

        weak_rgb = (
            (r > 80) &
            (g > 28) &
            (r > b + 22) &
            (g > b - 5) &
            ((r + g) > b * 2 + 35)
        )

        strong_mask = cv2.bitwise_and(strong_hsv, (strong_rgb.astype(np.uint8) * 255))
        weak_mask = cv2.bitwise_and(weak_hsv, (weak_rgb.astype(np.uint8) * 255))

        return strong_mask, weak_mask

    @staticmethod
    def _largest_area_and_bbox(mask: np.ndarray):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return 0.0, None

        c = max(contours, key=cv2.contourArea)
        area = float(cv2.contourArea(c))
        if area <= 0:
            return 0.0, None

        x, y, w, h = cv2.boundingRect(c)
        return area, (int(x), int(y), int(x + w), int(y + h))

    def draw_overlay(self, frame: np.ndarray) -> np.ndarray:
        status = self.get_status()
        out = frame.copy()

        bbox = status.get("bbox")
        if bbox:
            x1, y1, x2, y2 = bbox
            color = (0, 0, 255) if status.get("alarm_active") else (0, 165, 255)
            cv2.rectangle(out, (x1, y1), (x2, y2), color, 3)
            label = (
                f"FIRE {status.get('confidence', 0):.2f} "
                f"{status.get('detection_duration', 0):.1f}s "
                f"flk={status.get('flicker_ratio', 0):.2f}"
            )
            cv2.putText(out, label, (x1, max(20, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.62, color, 2)

        if status.get("alarm_active"):
            cv2.rectangle(out, (0, 0), (out.shape[1], 42), (0, 0, 180), -1)
            cv2.putText(
                out,
                "FIRE ALARM - POWER CUTOFF TRIGGERED",
                (12, 29),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.75,
                (255, 255, 255),
                2,
            )
        elif status.get("fire_detected"):
            cv2.rectangle(out, (0, 0), (out.shape[1], 34), (0, 120, 255), -1)
            cv2.putText(
                out,
                f"Possible fire: {status.get('detection_duration', 0):.1f}s",
                (12, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (20, 20, 20),
                2,
            )

        return out

    def get_status(self) -> dict:
        return asdict(self._status)
