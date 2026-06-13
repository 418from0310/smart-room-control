"""
智能教室/实验室网络化测控系统 - 统一配置

只保留硬件已验证的引脚与采样参数，以及标准目录路径。
不包含任何继电器（relay）相关常量。

参考来源（已验证可用的测试脚本）：
  - test_dht11.py  → DHT22_PIN, DHT22_INTERVAL
  - test_bh1750.py → BH1750_BUS, BH1750_ADDR, BH1750_MODE, BH1750_INTERVAL
  - test_ir.py     → IR_RECV_PIN, IR_SEND_PIN
  - test_servo.py  → SERVO_PIN, SERVO_MIN_ANGLE, SERVO_MAX_ANGLE,
                     SERVO_MIN_PULSE, SERVO_MAX_PULSE
"""

from pathlib import Path

# ============ 项目目录 ============
# 所有路径都基于 config.py 所在目录（仓库根目录）派生，保证可移植
PROJECT_ROOT: Path = Path(__file__).resolve().parent
DATA_DIR: Path = PROJECT_ROOT / "data"
LOGS_DIR: Path = PROJECT_ROOT / "logs"
ASSETS_DIR: Path = PROJECT_ROOT / "assets"
WEIGHTS_DIR: Path = PROJECT_ROOT / "weights"

# ============ DHT22 温湿度传感器 ============
# adafruit_dht.DHT22(board.D17, use_pulseio=False)
DHT22_PIN: int = 17           # BCM GPIO17 (Pin 11)
DHT22_INTERVAL: float = 6.0   # 采样间隔 6 秒（DHT22 最小 2 秒，留余量）
DHT22_RETRIES: int = 3        # 应用端读取失败后短间隔重试，避开YOLO等线程抢占
DHT22_RETRY_DELAY: float = 1.2

# ============ BH1750 光照传感器 ============
# smbus2.SMBus(1) → I2C-1 (Pin 3 SDA / Pin 5 SCL)
BH1750_BUS: int = 1           # I2C 总线号
BH1750_ADDR: int = 0x23       # I2C 地址（ADDR 接 GND）
BH1750_MODE: int = 0x10       # 连续高分辨率模式 1 lx
BH1750_INTERVAL: float = 2.0  # 采样间隔 2 秒

# ============ 红外收发 ============
# lgpio chip 0
IR_RECV_PIN: int = 4          # BCM GPIO4  (Pin 7)  红外接收模块 OUT
IR_SEND_PIN: int = 18         # BCM GPIO18 (Pin 12) 红外发射模块 DAT

# ============ 舵机（灯光开关） ============
# gpiozero.AngularServo + LGPIOFactory
SERVO_PIN: int = 23           # BCM GPIO23 (Pin 16) 舵机信号线
SERVO_MIN_ANGLE: int = 0
SERVO_MAX_ANGLE: int = 180
SERVO_MIN_PULSE: float = 0.0005   # 0.5 ms
SERVO_MAX_PULSE: float = 0.0025   # 2.5 ms

# ============ 摄像头 & YOLO 人员检测 ============
CAMERA_SOURCE: int = 0            # 摄像头设备号（0 = 默认）
CAMERA_WIDTH: int = 640
CAMERA_HEIGHT: int = 480
CAMERA_TARGET_FPS: int = 30
DETECTION_INTERVAL: float = 2.0   # YOLO 推理间隔（秒）
YOLO_MODEL: str = "yolov8n.pt"    # 默认模型（相对于 WEIGHTS_DIR）
YOLO_CONFIDENCE: float = 0.5      # 检测置信度阈值
PERSON_CLASS_ID: int = 0          # COCO person class
STREAM_JPEG_QUALITY: int = 70     # 推流 JPEG 压缩质量


# ============ 摄像头火灾检测与紧急断电 ============
# 注意：树莓派 GPIO 不能直接切断市电。真实断电必须接入合规继电器/接触器/空气开关脱扣模块。
FIRE_DETECTION_ENABLED: bool = True   # 启用摄像头火焰检测
FIRE_CHECK_INTERVAL: float = 0.5   # 每 0.5 秒检测一次
FIRE_MIN_AREA_RATIO: float = 0.010   # 强火焰面积阈值
FIRE_CONSECUTIVE_FRAMES: int = 6   # 连续约 3 秒确认后触发
FIRE_CONFIDENCE_THRESHOLD: float = 0.50   # 火焰候选置信度阈值

# 默认 DRY-RUN：只在终端/网页告警，不真实输出 GPIO，适合课堂演示和首次测试。
# 确认继电器接线、强电隔离和安全措施后，再改为 False。
POWER_CUTOFF_DRY_RUN: bool = True   # 安全演示模式，不真实输出 GPIO
POWER_CUTOFF_RELAY_PIN: int = 24          # BCM GPIO24 (Pin 18)，可按实际继电器改
POWER_CUTOFF_ACTIVE_HIGH: bool = True     # True: GPIO 高电平触发断电；False: 低电平触发
POWER_CUTOFF_ALLOW_WEB_RESET: bool = True # 允许网页按钮复位；真实场景建议改 False，现场人工复位






FIRE_WEAK_AREA_RATIO: float = 0.0035   # 弱火焰面积阈值，避免小红灯误报

FIRE_ALARM_HOLD_SECONDS: float = 3.0   # 持续检测 3 秒后触发

FIRE_FRAME_COLOR_SPACE: str = "RGB"   # Picamera2 通常输出 RGB

FIRE_FORCE_ALARM_TEST: bool = False   # 关闭强制火警

FIRE_FLICKER_THRESHOLD: float = 0.10   # 火焰闪烁变化阈值

FIRE_REQUIRE_FLICKER: bool = True   # 要求候选区域存在闪烁/变化

FIRE_MIN_BBOX_WIDTH_RATIO: float = 0.06   # 候选区域最小宽度，过滤小红灯

FIRE_MIN_BBOX_HEIGHT_RATIO: float = 0.05   # 候选区域最小高度，过滤小红灯
