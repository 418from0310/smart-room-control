"""log_visualizer 模块路径常量（不依赖修改项目原有 config）。"""

from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PKG_DIR.parent

SENSOR_LOG_PATH = PKG_DIR / "sensor_log.json"
OUTPUT_DIR = PKG_DIR / "output"
CONTROL_CSV_PATH = PROJECT_ROOT / "logs" / "control_history.csv"

DEFAULT_API_URL = "http://127.0.0.1:6001"
DEFAULT_INTERVAL_SEC = 10
DEFAULT_MAX_RECORDS = 5000
