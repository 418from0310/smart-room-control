"""为 main_log 扩展 Web 界面：自定义首页 + 传感器趋势 API + 视频推流色彩修正。"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from flask import jsonify, render_template
from jinja2 import ChoiceLoader, FileSystemLoader

from log_visualizer.sensor_trend_buffer import SensorTrendBuffer

logger = logging.getLogger("main_log")

_LOG_DIR = Path(__file__).resolve().parent
_TEMPLATE_DIR = _LOG_DIR / "templates"


def start_trend_sampler(engine, buffer: SensorTrendBuffer) -> threading.Thread:
    """后台线程：定期从 DecisionEngine 采样温湿度/光照。"""

    def _loop() -> None:
        while True:
            try:
                buffer.maybe_record(engine.get_state())
            except Exception as exc:
                logger.debug("趋势采样失败: %s", exc)
            time.sleep(1.0)

    thread = threading.Thread(target=_loop, name="SensorTrendSampler", daemon=True)
    thread.start()
    return thread


def _bridge_detector_web_jpeg(detector) -> None:
    """
    web_server 推流固定走 get_latest_frame + cv2.imencode(BGR)。
    将 get_latest_frame 桥接到 LogPersonDetector.get_web_jpeg_bytes()，
    使 PIL/RGB 编码路径真正生效。
    """
    if getattr(detector, "_main_log_web_jpeg_bridged", False):
        return
    get_jpeg = getattr(detector, "get_web_jpeg_bytes", None)
    if get_jpeg is None:
        return

    def get_latest_frame():
        jpeg = get_jpeg()
        if jpeg is None:
            return None
        arr = np.frombuffer(jpeg, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)

    detector.get_latest_frame = get_latest_frame
    detector._main_log_web_jpeg_bridged = True
    logger.info("Web 推流已桥接到 get_web_jpeg_bytes（PIL/RGB JPEG 编码）")


def patch_web_server(trend_buffer: SensorTrendBuffer) -> None:
    """包装 src.web_server.create_app：使用 index_log.html 与趋势 API。"""
    import src.web_server as web_server_module

    if getattr(web_server_module, "_MAIN_LOG_WEB_PATCHED", False):
        return
    web_server_module._MAIN_LOG_WEB_PATCHED = True

    original_create_app = web_server_module.create_app

    def create_app(engine):
        _bridge_detector_web_jpeg(engine.detector)
        app, socketio = original_create_app(engine)

        app.jinja_loader = ChoiceLoader(
            [
                FileSystemLoader(str(_TEMPLATE_DIR)),
                app.jinja_loader,
            ]
        )

        def index_log():
            return render_template("index_log.html")

        app.view_functions["index"] = index_log

        @app.route("/api/sensor/trends")
        def sensor_trends():
            threshold = 150.0
            try:
                light_status = engine.light_sensor.get_status()
                threshold = float(light_status.get("dark_threshold", threshold))
            except Exception:
                pass
            return jsonify(trend_buffer.snapshot(dark_threshold=threshold))

        logger.info("Web 已启用传感器趋势图 (/api/sensor/trends)")
        return app, socketio

    web_server_module.create_app = create_app
