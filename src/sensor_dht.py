"""
DHT22 温湿度传感器模块

基于已验证的 test_dht11.py 脚本重写，使用 adafruit_dht 库。
每次读取后调用 dht.exit() 释放内核资源，后台线程捕获所有
RuntimeError 保证永不崩溃。
"""

import logging
import threading
import time
from typing import Optional

import adafruit_dht
import board

from config import DHT22_INTERVAL, DHT22_PIN, DHT22_RETRIES, DHT22_RETRY_DELAY

logger = logging.getLogger(__name__)

# 映射 BCM 引脚号到 board 对象
_BOARD_PINS = {
    4: board.D4,
    17: board.D17,
    18: board.D18,
    22: board.D22,
    23: board.D23,
    24: board.D24,
    25: board.D25,
    27: board.D27,
}


class TemperatureSensor:
    """DHT22 温湿度传感器，adafruit_dht 库"""

    def __init__(
        self,
        pin: int = DHT22_PIN,
        interval: float = DHT22_INTERVAL,
        retries: int = DHT22_RETRIES,
        retry_delay: float = DHT22_RETRY_DELAY,
    ):
        """初始化传感器

        Args:
            pin: BCM GPIO 引脚号，默认 17
            interval: 采样间隔（秒），默认 6.0
        """
        self._pin = pin
        self._board_pin = _BOARD_PINS.get(pin, board.D17)
        self._interval = interval
        self._retries = max(1, int(retries))
        self._retry_delay = max(0.0, float(retry_delay))

        # 最近一次有效读数
        self._temperature: Optional[float] = None
        self._humidity: Optional[float] = None
        self._last_read_time: Optional[float] = None
        self._read_error: Optional[str] = None

        # 线程控制
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def _read_single(self) -> tuple[Optional[float], Optional[float], Optional[str]]:
        """执行一次底层 DHT22 读取。"""
        dht = adafruit_dht.DHT22(self._board_pin, use_pulseio=False)
        try:
            temp = dht.temperature
            hum = dht.humidity
            return temp, hum, None
        except RuntimeError as e:
            return None, None, str(e)
        except OverflowError as e:
            return None, None, str(e)
        except Exception as e:
            logger.error("DHT22 未知错误: %s", e)
            return None, None, str(e)
        finally:
            dht.exit()

    def read_once(self) -> tuple:
        """单次读取温湿度，失败时短间隔重试。

        创建 DHT22 实例，读取后立即调用 dht.exit() 释放资源。
        DHT22 对线程抢占非常敏感；Web/GUI 运行时 YOLO、视频推流等后台
        任务可能刚好撞上 6 秒采样点，因此这里做少量错峰重试。

        Returns:
            (temperature, humidity) 元组，失败时返回 (None, None)
        """
        last_error = None
        for attempt in range(1, self._retries + 1):
            temp, hum, error = self._read_single()
            if temp is not None and hum is not None:
                if attempt > 1:
                    logger.info("DHT22 第 %d 次重试读取成功", attempt - 1)
                return (temp, hum)

            last_error = error or "空读数"
            if attempt < self._retries and self._retry_delay > 0:
                logger.debug(
                    "DHT22 第 %d/%d 次读取失败: %s，%.1fs 后重试",
                    attempt,
                    self._retries,
                    last_error,
                    self._retry_delay,
                )
                time.sleep(self._retry_delay)

        logger.warning("DHT22 连续读取失败 (%d 次): %s", self._retries, last_error)
        return (None, None)

    def _worker(self) -> None:
        """后台采样线程主循环

        捕获所有 RuntimeError，永不崩溃。成功读取时更新缓存值，
        失败时保留上次有效读数。
        """
        while self._running:
            temp, hum = self.read_once()

            with self._lock:
                if temp is not None and hum is not None:
                    self._temperature = temp
                    self._humidity = hum
                    self._last_read_time = time.time()
                    self._read_error = None
                    logger.debug(
                        "DHT22: 温度=%.1f°C 湿度=%.1f%%", temp, hum
                    )
                else:
                    self._read_error = "读取失败，保留上次有效值"
                    logger.debug("DHT22: 读取失败，保留上次有效值")

            time.sleep(self._interval)

    def start(self) -> None:
        """启动后台采样线程"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._worker, name="DHT22-Worker", daemon=True
        )
        self._thread.start()
        logger.info(
            "DHT22 后台采样已启动 (间隔 %.1fs, 重试 %d 次)",
            self._interval,
            self._retries,
        )

    def stop(self) -> None:
        """停止后台采样线程"""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self._interval + 2)
            self._thread = None
        logger.info("DHT22 后台采样已停止")

    def get_status(self) -> dict:
        """返回最新温湿度数据

        即使最近一次读取失败，仍返回上次成功的有效值。

        Returns:
            dict: {
                "temperature": float | None,
                "humidity": float | None,
                "last_read_time": float | None,
                "error": str | None,
                "running": bool
            }
        """
        with self._lock:
            return {
                "temperature": self._temperature,
                "humidity": self._humidity,
                "last_read_time": self._last_read_time,
                "error": self._read_error,
                "running": self._running,
            }
