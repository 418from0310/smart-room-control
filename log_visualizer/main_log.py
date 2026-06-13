"""
智能教室/实验室网络化测控系统 — Web 版入口（视频色彩修正版）

基于 main.py，修复 Picamera2 Web 视频红蓝反转：
  - Picamera2 保持 RGB888 直出，Web 推流经 PIL 按 RGB 编码 JPEG（绕过 cv2.imencode BGR 假设）
  - auto 默认 swap：若原版 main.py 仍偏色，说明 buffer 字节序为 BGR，编码前交换 R/B
  - 可通过环境变量 MAIN_LOG_VIDEO_MODE 强制模式：
      swap | pil | direct | bgr888 | classic

启动:
  python log_visualizer/main_log.py
  MAIN_LOG_VIDEO_MODE=swap python log_visualizer/main_log.py

不修改 log_visualizer 以外任何文件。
"""

from __future__ import annotations

import logging
import os
import queue
import random
import signal
import sys
import time
from io import BytesIO
from pathlib import Path
from typing import Literal

_PKG_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _PKG_DIR.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import cv2
import numpy as np

import config  # noqa: E402

VideoMode = Literal["bgr888", "direct", "swap", "pil", "classic"]

# ---------------------------------------------------------------------------
# 日志配置
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("main_log")


def _detect_platform() -> str:
    """检测运行平台，返回 'pi' 或 'pc'。"""
    try:
        import lgpio  # noqa: F401
        return "pi"
    except ImportError:
        pass
    try:
        import gpiozero  # noqa: F401
        return "pi"
    except ImportError:
        pass
    return "pc"


PLATFORM = _detect_platform()


def _resolve_video_mode(requested: str | None = None) -> VideoMode | None:
    """PC/非 Picamera 路径不需要视频模式。"""
    raw = (requested or os.environ.get("MAIN_LOG_VIDEO_MODE", "auto")).strip().lower()
    if raw == "auto":
        return None
    allowed = {"bgr888", "direct", "swap", "pil", "classic"}
    if raw not in allowed:
        logger.warning("未知 MAIN_LOG_VIDEO_MODE=%s，使用 auto", raw)
        return None
    return raw  # type: ignore[return-value]


def _encode_jpeg_rgb(frame_rgb: np.ndarray, quality: int) -> bytes:
    from PIL import Image

    out = BytesIO()
    Image.fromarray(frame_rgb).save(out, format="JPEG", quality=quality)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Picamera2 视频色彩修正 Detector
# ---------------------------------------------------------------------------

class LogPersonDetector:
    """
    包装 src.detector.Detector，修正 Picamera2 Web 推流色彩。

    Web 推流由 web_log_patch 桥接到 get_web_jpeg_bytes()，统一 PIL/RGB 编码。

    模式说明（MAIN_LOG_VIDEO_MODE）:
      swap    - RGB888 直出，JPEG 编码前交换 R/B（auto 默认，适配 BGR 字节序 buffer）
      pil     - RGB888 直出，按标准 RGB 编码（Picamera2 文档行为）
      direct  - 同 pil，不做通道交换
      bgr888  - Picamera2 重配为 BGR888（需硬件支持）
      classic - 与原版 main.py 相同（采集时 RGB→BGR）
    """

    def __init__(self, video_mode: VideoMode | None = None):
        from src.detector import Detector

        self._inner = Detector()
        self._video_mode: VideoMode = "swap"
        self._uses_picamera = False
        self._bgr888_active = False
        self._forced_mode = video_mode

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _reconfigure_picamera_bgr888(self) -> bool:
        inner = self._inner
        if inner.picam2 is None:
            return False
        try:
            inner.picam2.stop()
            cfg = inner.picam2.create_video_configuration(
                main={
                    "size": (config.CAMERA_WIDTH, config.CAMERA_HEIGHT),
                    "format": "BGR888",
                },
                controls={
                    "FrameRate": config.CAMERA_TARGET_FPS,
                    "NoiseReductionMode": 0,
                },
                buffer_count=2,
            )
            inner.picam2.configure(cfg)
            inner.picam2.start()
            time.sleep(0.5)
            self._bgr888_active = True
            logger.info("Picamera2 已切换为 BGR888")
            return True
        except Exception as exc:
            logger.warning("Picamera2 BGR888 配置失败: %s", exc)
            self._bgr888_active = False
            try:
                inner.picam2.start()
            except Exception:
                pass
            return False

    def _choose_video_mode(self) -> None:
        if self._forced_mode is not None:
            chosen = self._forced_mode
            if chosen == "bgr888" and not self._reconfigure_picamera_bgr888():
                logger.warning("强制 bgr888 失败，回退 swap")
                chosen = "swap"
        else:
            chosen = "swap"

        self._video_mode = chosen
        logger.info("视频色彩模式: %s", self._video_mode)

    def _frame_stored_as_bgr(self) -> bool:
        if self._video_mode == "classic":
            return True
        if self._video_mode == "bgr888":
            return self._bgr888_active
        return False

    def start(self):
        import threading

        inner = self._inner
        inner._try_open_camera()
        self._uses_picamera = inner.picam2 is not None and not inner.simulated

        if self._uses_picamera:
            self._choose_video_mode()
        else:
            self._video_mode = "classic"

        inner.running = True
        if inner.simulated:
            t_cap = threading.Thread(target=inner._simulated_capture_loop, daemon=True)
            t_det = threading.Thread(target=inner._detect_loop, daemon=True)
        elif inner.picam2 is not None:
            if self._frame_stored_as_bgr():
                t_cap = threading.Thread(target=inner._capture_loop_picamera2, daemon=True)
            else:
                t_cap = threading.Thread(target=self._capture_loop_picamera2, daemon=True)
            t_det = threading.Thread(
                target=self._detect_loop if not self._frame_stored_as_bgr() else inner._detect_loop,
                daemon=True,
            )
        elif hasattr(inner, "_libcamera_proc") and inner._libcamera_proc is not None:
            t_cap = threading.Thread(target=inner._capture_loop_libcamera, daemon=True)
            t_det = threading.Thread(target=inner._detect_loop, daemon=True)
        else:
            t_cap = threading.Thread(target=inner._capture_loop_opencv, daemon=True)
            t_det = threading.Thread(target=inner._detect_loop, daemon=True)

        t_cap.start()
        t_det.start()
        return t_cap, t_det

    def _capture_loop_picamera2(self):
        inner = self._inner
        logger.info("Picamera2 读帧 (%s, main_log)", self._video_mode)
        while inner.running:
            inner._push_frame(inner.picam2.capture_array())

    def _detect_loop(self):
        """RGB888 直出模式：火焰检测用 RGB，YOLO 用 BGR 副本。"""
        inner = self._inner
        logger.info("检测线程 (RGB 火焰 + BGR YOLO, main_log)")
        while inner.running:
            time.sleep(inner.detection_interval)
            if inner.model_loading:
                continue

            with inner._frame_lock:
                frame_rgb = inner._raw_frame.copy() if inner._raw_frame is not None else None

            if frame_rgb is None or inner.simulated:
                with inner._detect_lock:
                    inner.person_count = 0
                    inner.last_detection_time = time.time()
                continue

            inner._update_fire_detection(frame_rgb)
            frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
            t0 = time.perf_counter()
            with inner._model_lock:
                results = inner.model(
                    frame_bgr,
                    classes=[config.PERSON_CLASS_ID],
                    conf=config.YOLO_CONFIDENCE,
                    verbose=False,
                )
            infer_ms = (time.perf_counter() - t0) * 1000
            count = len(results[0].boxes)

            with inner._detect_lock:
                inner.person_count = count
                inner._annotated_frame = results[0].plot()
                inner.last_detection_time = time.time()
                inner._last_boxes = []
                inner._last_labels = []
                for box in results[0].boxes:
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    conf = float(box.conf[0])
                    cls = int(box.cls[0])
                    name = results[0].names.get(cls, str(cls))
                    inner._last_boxes.append((int(x1), int(y1), int(x2), int(y2)))
                    inner._last_labels.append(f"{name} {conf:.2f}")

            with inner._perf_lock:
                inner._infer_ms = round(infer_ms, 1)

    def _to_rgb_for_jpeg(self, raw: np.ndarray) -> np.ndarray:
        """叠加检测框并转为 PIL JPEG 编码所需的 RGB 数组。"""
        if self._frame_stored_as_bgr():
            bgr = self._inner._overlay_boxes(raw)
            return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

        rgb = raw
        if self._video_mode == "swap":
            rgb = raw[:, :, ::-1].copy()
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        bgr = self._inner._overlay_boxes(bgr)
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    def _prepare_jpeg_bytes(self, frame: np.ndarray | None) -> bytes | None:
        if frame is None:
            return None
        quality = int(config.STREAM_JPEG_QUALITY)
        return _encode_jpeg_rgb(self._to_rgb_for_jpeg(frame), quality)

    def get_web_jpeg_bytes(self) -> bytes | None:
        with self._inner._frame_lock:
            frame = self._inner._raw_frame
        return self._prepare_jpeg_bytes(frame)

    def get_frame_bytes(self):
        with self._inner._frame_lock:
            frame = self._inner._raw_frame
        if frame is None:
            try:
                frame = self._inner._frame_queue.get(timeout=0.05)
            except queue.Empty:
                return None
        return self._prepare_jpeg_bytes(frame)

    get_frame_bytes_nowait = get_frame_bytes


# ---------------------------------------------------------------------------
# PC 模式 Stub 类（与 main.py 相同）
# ---------------------------------------------------------------------------

class StubTemperatureSensor:
    def __init__(self):
        self._running = False

    def start(self):
        self._running = True
        logger.info("[Stub] 温湿度传感器已启动 (模拟)")

    def stop(self):
        self._running = False

    def read_once(self):
        return (
            round(random.uniform(22.0, 26.0), 1),
            round(random.uniform(40.0, 60.0), 1),
        )

    def get_status(self):
        temp, hum = self.read_once()
        return {"temperature": temp, "humidity": hum}


class StubLightSensor:
    def __init__(self):
        self._running = False
        self._lux = 300.0

    def start(self):
        self._running = True
        logger.info("[Stub] 光照传感器已启动 (模拟)")

    def stop(self):
        self._running = False

    def read_lux(self):
        self._lux = round(random.uniform(100.0, 500.0), 1)
        return self._lux

    def is_dark(self):
        return self._lux < 150.0

    def get_status(self):
        return {"lux": self.read_lux(), "is_dark": self.is_dark()}


class StubServoController:
    def __init__(self):
        self._angle = 90
        self._calibration = {
            "angle_on": 60,
            "angle_off": 120,
            "angle_neutral": 90,
            "action_duration": 0.5,
        }

    def move_to(self, angle: int):
        self._angle = max(0, min(180, angle))

    def press_on(self):
        logger.info("[Stub] 舵机执行开灯动作 (模拟)")

    def press_off(self):
        logger.info("[Stub] 舵机执行关灯动作 (模拟)")

    def calibrate(self, preset: str, angle: int):
        if preset in ("on", "off", "neutral"):
            self._calibration[f"angle_{preset}"] = angle

    def save_calibration(self):
        pass

    def load_calibration(self):
        return self._calibration.copy()

    def get_status(self):
        return {"angle": self._angle, "calibration": self._calibration.copy()}

    def cleanup(self):
        logger.info("[Stub] 舵机资源已释放 (模拟)")


class StubIRController:
    def __init__(self):
        self._commands: dict = {}

    def start_learning(self, command_name: str, timeout: float = 10.0):
        return {"success": False, "reason": "PC 模拟模式不支持红外学习"}

    def send_command(self, command_name: str, repeat: int = 3):
        return command_name in self._commands

    def list_commands(self):
        return list(self._commands.keys())

    def delete_command(self, command_name: str):
        return self._commands.pop(command_name, None) is not None

    def save_commands(self):
        pass

    def load_commands(self):
        return self._commands.copy()

    def cleanup(self):
        pass


class StubDetector:
    def __init__(self):
        self._running = False
        self._model_name = "yolov8n.pt"

    def start(self):
        self._running = True

    def stop(self):
        self._running = False

    def get_person_count(self):
        return 0

    def get_latest_frame(self):
        import numpy as np

        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        frame[:] = (30, 30, 40)
        font = cv2.FONT_HERSHEY_SIMPLEX
        lines = [
            "Smart Room Control",
            "main_log.py",
            time.strftime("%Y-%m-%d %H:%M:%S"),
            f"Model: {self._model_name}",
            "PC Simulation Mode",
        ]
        y0 = 160
        for i, line in enumerate(lines):
            tw = cv2.getTextSize(line, font, 0.65, 1)[0][0]
            x = (640 - tw) // 2
            color = (0, 200, 120) if i < 2 else (150, 150, 150)
            cv2.putText(frame, line, (x, y0 + i * 40), font, 0.65, color, 1)
        return frame

    def switch_model(self, path):
        self._model_name = path
        return {"ok": True}

    def get_status(self):
        return {
            "person_count": 0,
            "running": self._running,
            "camera_backend": "none (PC mode)",
            "model_name": self._model_name,
            "stream_fps": 15,
            "infer_ms": 0,
        }


# ---------------------------------------------------------------------------
# 主函数
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(description="Web 测控入口（视频色彩修正版）")
    parser.add_argument(
        "--video-mode",
        choices=("auto", "bgr888", "direct", "swap", "pil", "classic"),
        default="auto",
        help="Picamera2 色彩模式，auto=swap（PIL 编码 + R/B 交换）",
    )
    args = parser.parse_args()
    forced_mode = _resolve_video_mode(
        None if args.video_mode == "auto" else args.video_mode
    )

    logger.info("=" * 55)
    logger.info("  智能教室/实验室 网络化测控系统 (main_log 视频修正版)")
    logger.info("  运行模式: %s", "树莓派 (Pi)" if PLATFORM == "pi" else "PC 模拟")
    logger.info("=" * 55)

    if PLATFORM == "pi":
        logger.info("检测到树莓派环境，使用真实硬件 + 视频色彩修正 Detector")
        from src.sensor_dht import TemperatureSensor
        from src.sensor_light import LightSensor
        from src.servo import ServoController
        from src.ir_controller import IRController

        temperature_sensor = TemperatureSensor()
        light_sensor = LightSensor()
        servo = ServoController()
        ir_controller = IRController()
        detector = LogPersonDetector(video_mode=forced_mode)
    else:
        logger.info("PC 模拟模式，使用 Stub 组件")
        temperature_sensor = StubTemperatureSensor()
        light_sensor = StubLightSensor()
        servo = StubServoController()
        ir_controller = StubIRController()
        detector = StubDetector()

    from src.decision_engine import DecisionEngine

    engine = DecisionEngine(
        temperature_sensor=temperature_sensor,
        light_sensor=light_sensor,
        detector=detector,
        servo=servo,
        ir_controller=ir_controller,
    )

    logger.info("启动决策引擎...")
    engine.start()

    from log_visualizer.sensor_trend_buffer import SensorTrendBuffer
    from log_visualizer.web_log_patch import patch_web_server, start_trend_sampler

    trend_buffer = SensorTrendBuffer(interval_sec=5.0)
    patch_web_server(trend_buffer)
    start_trend_sampler(engine, trend_buffer)

    from src.web_server import create_app

    app, socketio = create_app(engine)

    def _shutdown(signum, _frame):
        sig_name = signal.Signals(signum).name
        logger.info("收到信号 %s，正在关闭系统...", sig_name)
        engine.cleanup()
        logger.info("系统已安全关闭")
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    host = "0.0.0.0"
    port = 6001
    logger.info("Web 服务启动: http://%s:%d", host, port)
    logger.info("趋势图: 视频下方温度/光照折线图（每 5s 采样）")
    logger.info("按 Ctrl+C 停止系统")

    socketio.run(app, host=host, port=port, allow_unsafe_werkzeug=True)


if __name__ == "__main__":
    main()
