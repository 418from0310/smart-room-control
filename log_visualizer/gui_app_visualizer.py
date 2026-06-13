# -*- coding: utf-8 -*-
"""
智能教室测控系统 — 数据采集与可视化 GUI（不占用 GPIO、不执行实际控制）。

运行:
  # 独立演示（完整测控界面 + 合成数据）
  python log_visualizer/gui_app_visualizer.py

  # main.py 已在运行时：轻量分析窗口，只读 API 采集 + 图表
  python log_visualizer/gui_app_visualizer.py --data-source api
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import random
import signal
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any
from urllib.error import URLError

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from PyQt6.QtCore import QThread, QTimer, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QAction, QFont  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from gui_app import MainWindow, logger  # noqa: E402
from log_visualizer import log_visualizer as lv  # noqa: E402
from log_visualizer.http_client import fetch_api_status  # noqa: E402
from log_visualizer.paths import (  # noqa: E402
    DEFAULT_API_URL,
    OUTPUT_DIR,
    SENSOR_LOG_PATH,
)
from log_visualizer.sensor_logger import SensorLogger  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)


def _open_folder(path: Path) -> None:
    path = path.resolve()
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


class AnalysisDataStore:
    """传感器 JSON 记录与实时曲线数据缓存。"""

    def __init__(self, *, source: str = "gui") -> None:
        self._sensor_logger = SensorLogger(
            log_path=SENSOR_LOG_PATH,
            interval_sec=1,
            source=source,
        )
        self.live_temp: deque[float | None] = deque(maxlen=60)
        self.live_lux: deque[float | None] = deque(maxlen=60)

    def record_count(self) -> int:
        return self._sensor_logger.record_count

    def ingest_state(self, state: dict[str, Any]) -> None:
        try:
            self._sensor_logger.append_from_state(state)
        except OSError as e:
            logger.warning("传感器 JSON 写入失败: %s", e)

        temp = state.get("temperature")
        lux = state.get("lux")
        self.live_temp.append(float(temp) if temp is not None else None)
        self.live_lux.append(float(lux) if lux is not None else None)

    def stop(self) -> None:
        self._sensor_logger.stop()


class ApiStatusThread(QThread):
    """后台轮询 /api/status，避免阻塞 GUI 主线程。"""

    status_ready = pyqtSignal(dict)
    fetch_failed = pyqtSignal(str)

    def __init__(self, api_url: str, interval_ms: int = 1000):
        super().__init__()
        self._api_url = api_url.rstrip("/")
        self._interval_ms = interval_ms
        self._running = True

    def run(self) -> None:
        url = f"{self._api_url}/api/status"
        while self._running:
            try:
                state = fetch_api_status(self._api_url)
                self.status_ready.emit(state)
            except (URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as e:
                self.fetch_failed.emit(f"{url}: {e}")
            self.msleep(self._interval_ms)

    def stop(self) -> None:
        self._running = False
        self.wait(2000)


class DataAnalysisPanel(QWidget):
    """数据分析面板：统计摘要、生成图表、简易实时曲线。"""

    def __init__(self, store: AnalysisDataStore, *, live_hint: str = ""):
        super().__init__()
        self._store = store
        self._live_hint = live_hint

        layout = QVBoxLayout(self)

        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        layout.addWidget(self.lbl_info)

        self.lbl_live = QLabel("")
        self.lbl_live.setWordWrap(True)
        layout.addWidget(self.lbl_live)

        self.lbl_stats = QLabel("加载中…")
        self.lbl_stats.setWordWrap(True)
        self.lbl_stats.setFont(QFont("Consolas", 10))
        layout.addWidget(self.lbl_stats)

        self._chart_container = QWidget()
        self._chart_layout = QVBoxLayout(self._chart_container)
        self._chart_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._chart_container, stretch=1)

        self._canvas = None
        self._figure = None
        self._ax_temp = None
        self._ax_lux = None
        self._init_live_chart()

        btn_row = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新统计")
        self.btn_charts = QPushButton("生成实验图表 (PNG)")
        self.btn_open = QPushButton("打开图表目录")
        btn_row.addWidget(self.btn_refresh)
        btn_row.addWidget(self.btn_charts)
        btn_row.addWidget(self.btn_open)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self.btn_refresh.clicked.connect(self.refresh_stats)
        self.btn_charts.clicked.connect(self.generate_charts)
        self.btn_open.clicked.connect(lambda: _open_folder(OUTPUT_DIR))

        self.refresh_stats()

    def _init_live_chart(self) -> None:
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self._figure = Figure(figsize=(7, 3), dpi=100)
            self._ax_temp = self._figure.add_subplot(211)
            self._ax_lux = self._figure.add_subplot(212)
            self._ax_temp.set_ylabel("温度 °C")
            self._ax_lux.set_ylabel("光照 lux")
            self._ax_lux.set_xlabel("最近采样点")
            self._figure.tight_layout()

            self._canvas = FigureCanvasQTAgg(self._figure)
            self._chart_layout.addWidget(self._canvas)
        except ImportError:
            hint = QLabel("安装 matplotlib 后可显示实时曲线: pip install matplotlib")
            hint.setStyleSheet("color: #667085;")
            self._chart_layout.addWidget(hint)

    def refresh_stats(self) -> None:
        data = lv.load_sensor_log(SENSOR_LOG_PATH)
        records = data.get("records", [])
        csv_rows = lv.load_control_csv()
        stats = lv.compute_stats(records)
        event_counts = lv.build_event_counts(csv_rows, records)
        summary = lv.format_summary(stats, event_counts)

        self.lbl_info.setText(
            f"数据文件: {SENSOR_LOG_PATH}\n"
            f"记录条数: {len(records)}  |  "
            f"采集来源: {data.get('meta', {}).get('source', '—')}"
            + (f"\n{self._live_hint}" if self._live_hint else "")
        )
        self.lbl_stats.setText(summary)

    def generate_charts(self) -> None:
        try:
            if self._store.record_count() == 0:
                QMessageBox.warning(self, "无数据", "尚无传感器记录，请运行一段时间后再生成图表。")
                return
            result = lv.generate_all(log_path=SENSOR_LOG_PATH, output_dir=OUTPUT_DIR)
            paths = "\n".join(result["charts"].values())
            QMessageBox.information(
                self,
                "图表已生成",
                f"已保存到 {OUTPUT_DIR}:\n{paths}",
            )
            self.refresh_stats()
        except ImportError:
            QMessageBox.critical(self, "缺少依赖", "请先安装 matplotlib:\npip install matplotlib")
        except ValueError as e:
            QMessageBox.warning(self, "生成失败", str(e))

    def update_live_chart(self, state: dict[str, Any] | None = None) -> None:
        if state is not None:
            temp = state.get("temperature")
            hum = state.get("humidity")
            lux = state.get("lux")
            presence = "有人" if state.get("presence") else "无人"
            self.lbl_live.setText(
                f"实时: {presence}  |  "
                f"温度 {temp}°C  |  湿度 {hum}%  |  光照 {lux} lux"
            )

        if self._canvas is None or self._ax_temp is None or self._ax_lux is None:
            return
        temps = list(self._store.live_temp)
        luxes = list(self._store.live_lux)
        if not temps:
            return

        x = list(range(len(temps)))
        self._ax_temp.clear()
        self._ax_lux.clear()
        self._ax_temp.plot(x, temps, color="#c62828", marker="o", markersize=3)
        self._ax_temp.set_ylabel("温度 °C")
        self._ax_temp.grid(True, alpha=0.3)
        self._ax_lux.plot(x, luxes, color="#f9a825", marker=".", markersize=4)
        self._ax_lux.set_ylabel("光照 lux")
        self._ax_lux.set_xlabel("最近采样点")
        self._ax_lux.grid(True, alpha=0.3)
        self._figure.tight_layout()
        self._canvas.draw_idle()


class DataAnalysisDialog(QDialog):
    """弹窗形式的数据分析对话框（供完整测控界面调用）。"""

    def __init__(self, store: AnalysisDataStore, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("数据历史与实时曲线")
        self.setMinimumSize(720, 520)
        self.resize(820, 560)

        layout = QVBoxLayout(self)
        self._panel = DataAnalysisPanel(store)
        layout.addWidget(self._panel)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def refresh_stats(self) -> None:
        self._panel.refresh_stats()

    def update_live_chart(self, state: dict[str, Any] | None = None) -> None:
        self._panel.update_live_chart(state)


class AnalysisAppWindow(QMainWindow):
    """轻量主窗口：API 只读采集 + 图表，不加载完整测控界面。"""

    def __init__(self, api_url: str):
        super().__init__()
        self._api_url = api_url.rstrip("/")
        self._store = AnalysisDataStore(source="api")
        self.setWindowTitle("智能教室 — 数据采集与可视化（API 只读）")
        self.setMinimumSize(760, 560)
        self.resize(860, 620)

        panel = DataAnalysisPanel(
            self._store,
            live_hint=f"数据来源: {self._api_url}/api/status（每秒刷新，无硬件控制）",
        )
        self.setCentralWidget(panel)
        self._panel = panel

        self._api_thread = ApiStatusThread(self._api_url)
        self._api_thread.status_ready.connect(self._on_api_status)
        self._api_thread.fetch_failed.connect(self._on_api_error)
        self._api_thread.start()
        logger.info("API 采集线程已启动")

    def _on_api_status(self, state: dict[str, Any]) -> None:
        self._store.ingest_state(state)
        self._panel.update_live_chart(state)

    def _on_api_error(self, message: str) -> None:
        logger.warning("API 状态获取失败 (%s)", message)

    def closeEvent(self, event) -> None:
        self._api_thread.stop()
        self._store.stop()
        super().closeEvent(event)


class VisualizerMainWindow(MainWindow):
    """完整测控界面 + 数据分析（模拟数据模式）。"""

    def __init__(self, engine):
        self._store = AnalysisDataStore(source="gui")
        self._analysis_dialog: DataAnalysisDialog | None = None
        logger.info("正在构建测控界面（首次启动可能较慢）…")
        super().__init__(engine)
        self.setWindowTitle("智能教室测控系统 — 数据分析版（模拟数据）")
        self._add_visualizer_toolbar()
        logger.info("测控界面已就绪")

    def _add_visualizer_toolbar(self) -> None:
        toolbars = self.findChildren(QToolBar)
        if not toolbars:
            return
        toolbar = toolbars[0]
        act = QAction("📊 数据分析", self)
        act.setToolTip("查看历史统计、实时曲线并导出实验图表")
        act.triggered.connect(self._open_analysis_dialog)
        first = toolbar.actions()[0] if toolbar.actions() else None
        toolbar.insertAction(first, act)
        toolbar.insertSeparator(first)

    def _open_analysis_dialog(self) -> None:
        if self._analysis_dialog is None:
            self._analysis_dialog = DataAnalysisDialog(self._store, self)
        self._analysis_dialog.refresh_stats()
        self._analysis_dialog.show()
        self._analysis_dialog.raise_()
        self._analysis_dialog.activateWindow()

    def record_count(self) -> int:
        return self._store.record_count()

    def _on_status(self, s: dict) -> None:
        super()._on_status(s)
        self._store.ingest_state(s)
        if self._analysis_dialog is not None and self._analysis_dialog.isVisible():
            self._analysis_dialog.update_live_chart(s)

    def closeEvent(self, event) -> None:
        self._store.stop()
        super().closeEvent(event)


def _create_stub_engine():
    """创建 Stub 决策引擎（MANUAL 模式，不驱动任何硬件）。"""
    from src.decision_engine import DecisionEngine

    class _StubTemp:
        def start(self): pass
        def stop(self): pass
        def read_once(self):
            return (
                round(random.uniform(22, 26), 1),
                round(random.uniform(40, 60), 1),
            )
        def get_status(self):
            t, h = self.read_once()
            return {"temperature": t, "humidity": h}

    class _StubLight:
        def __init__(self):
            self._lux = 300.0
            self._threshold = 150.0

        def start(self): pass
        def stop(self): pass
        def read_lux(self):
            self._lux = round(random.uniform(100, 500), 1)
            return self._lux
        def is_dark(self):
            return self._lux < self._threshold
        def set_threshold(self, v):
            self._threshold = float(v)
        @property
        def dark_threshold(self):
            return self._threshold
        def get_status(self):
            return {
                "lux": self.read_lux(),
                "is_dark": self.is_dark(),
                "dark_threshold": self._threshold,
            }

    class _StubServo:
        def __init__(self):
            self._angle = 90
            self._calibration = {
                "neutral_angle": 90,
                "on_offset": -30,
                "off_offset": 30,
            }

        def move_to(self, a):
            self._angle = max(0, min(180, a))
        def press_on(self):
            logger.debug("[Stub] 开灯（无硬件操作）")
        def press_off(self):
            logger.debug("[Stub] 关灯（无硬件操作）")
        def calibrate(self, preset, angle):
            if preset == "on":
                self._calibration["angle_on"] = angle
            elif preset == "off":
                self._calibration["angle_off"] = angle
            elif preset == "neutral":
                self._calibration["angle_neutral"] = angle
        def set_neutral(self, a):
            self._calibration["neutral_angle"] = max(0, min(180, a))
            self._angle = self._calibration["neutral_angle"]
        def set_on_offset(self, o):
            self._calibration["on_offset"] = o
        def set_off_offset(self, o):
            self._calibration["off_offset"] = o
        def get_status(self):
            return {"current_angle": self._angle, **self._calibration}
        def save_calibration(self): pass
        def load_calibration(self):
            return self._calibration.copy()
        def cleanup(self): pass

    class _StubIR:
        def __init__(self):
            self._cmds = {}
        def start_learning(self, name, timeout=10.0):
            return {"success": False, "error": "数据分析模式不支持红外学习"}
        def send_command(self, name):
            logger.debug("[Stub] IR 发送 %s（无硬件操作）", name)
            return name in self._cmds
        def list_commands(self):
            return list(self._cmds.keys())
        def delete_command(self, name):
            return self._cmds.pop(name, None) is not None
        def save_commands(self): pass
        def cleanup(self): pass

    class _StubDetector:
        def __init__(self):
            self._model_name = "yolov8n.pt"
        def start(self): pass
        def stop(self): pass
        def get_person_count(self):
            return 0
        def get_latest_frame(self):
            return None
        def get_status(self):
            return {
                "person_count": 0,
                "running": True,
                "camera_backend": "stub",
                "model_name": self._model_name,
                "stream_fps": 0,
                "infer_ms": 0,
            }
        def switch_model(self, path):
            logger.info("[模型] 切换到: %s", path)
            self._model_name = path
            return {"ok": True}

    engine = DecisionEngine(
        temperature_sensor=_StubTemp(),
        light_sensor=_StubLight(),
        detector=_StubDetector(),
        servo=_StubServo(),
        ir_controller=_StubIR(),
    )
    engine.start()
    engine.set_mode("MANUAL")
    logger.info("数据分析模式: Stub 组件 + MANUAL，不占用 GPIO")
    return engine


def _run_app(app: QApplication) -> int:
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    timer = QTimer()
    timer.start(300)
    timer.timeout.connect(lambda: None)
    return app.exec()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="数据采集与可视化 GUI（无硬件控制）",
    )
    parser.add_argument(
        "--data-source",
        choices=("simulated", "api"),
        default="simulated",
        help="simulated=完整界面+合成数据; api=轻量窗口+只读 API 采集",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_API_URL,
        help="Web 服务根地址（--data-source api 时使用）",
    )
    args = parser.parse_args()
    api_url = args.url if args.data_source == "api" else None

    if sys.platform == "win32":
        try:
            from PyQt6.QtCore import Qt as _Qt
            QApplication.setHighDpiScaleFactorRoundingPolicy(
                _Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName("智能教室测控系统 — 数据分析版")

    from PyQt6.QtGui import QFont, QFontDatabase

    font = QFont()
    available = QFontDatabase.families()
    if sys.platform == "win32":
        preferred = ["Microsoft YaHei", "Microsoft YaHei UI"]
    else:
        preferred = ["Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei"]
    for family in preferred:
        if family in available:
            font.setFamily(family)
            break
    font.setPointSize(9 if sys.platform.startswith("linux") else 10)
    app.setFont(font)

    from gui_app import STYLE, _app_icon_path

    app.setStyleSheet(STYLE)
    icon_path = _app_icon_path()
    if os.path.exists(icon_path):
        from PyQt6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon_path))

    logger.info("=" * 55)
    logger.info("  智能教室测控系统 — 数据分析 GUI")
    logger.info("  数据文件: %s", SENSOR_LOG_PATH)
    if api_url:
        logger.info("  模式: 轻量分析窗口 + API 只读")
        logger.info("  接口: %s/api/status", api_url.rstrip("/"))
    else:
        logger.info("  模式: 完整界面 + 模拟数据")
    logger.info("=" * 55)

    engine = None
    if api_url:
        window = AnalysisAppWindow(api_url)
    else:
        try:
            engine = _create_stub_engine()
        except ImportError as e:
            print(f"模块导入失败: {e}")
            sys.exit(1)
        window = VisualizerMainWindow(engine)

    window.show()
    logger.info("窗口已打开，关闭窗口即可退出")

    code = _run_app(app)

    if engine is not None:
        logger.info("正在关闭系统…")
        engine.cleanup()
        logger.info("系统已安全关闭")
    sys.exit(code)


if __name__ == "__main__":
    main()
