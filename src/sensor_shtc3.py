"""
SHTC3 温湿度传感器模块。

SHTC3 使用 I2C 通信，不依赖 DHT22 那种微秒级单总线时序，更适合在
树莓派 Web/GUI/YOLO 多线程负载下稳定读取。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import config

logger = logging.getLogger(__name__)

_CMD_WAKEUP = (0x35, 0x17)
_CMD_SLEEP = (0xB0, 0x98)
_CMD_MEASURE_T_FIRST_NO_STRETCH = (0x78, 0x66)


def _crc8(data: list[int]) -> int:
    """SHTC3 CRC-8: polynomial 0x31, init 0xFF."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x31) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


class SHTC3TemperatureSensor:
    """SHTC3 温湿度传感器，I2C 后台轮询。"""

    def __init__(
        self,
        bus: int = config.SHTC3_BUS,
        address: int = config.SHTC3_ADDR,
        interval: float = config.SHTC3_INTERVAL,
        retries: int = config.SHTC3_RETRIES,
        retry_delay: float = config.SHTC3_RETRY_DELAY,
    ):
        self._bus_number = bus
        self._address = address
        self._interval = interval
        self._retries = max(1, int(retries))
        self._retry_delay = max(0.0, float(retry_delay))

        self._temperature: Optional[float] = None
        self._humidity: Optional[float] = None
        self._last_read_time: Optional[float] = None
        self._read_error: Optional[str] = None

        self._smbus = None
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        """启动后台采样线程。"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._worker, name="SHTC3-Worker", daemon=True
        )
        self._thread.start()
        logger.info(
            "SHTC3 后台采样已启动 (I2C-%d, 地址 0x%02X, 间隔 %.1fs)",
            self._bus_number,
            self._address,
            self._interval,
        )

    def stop(self) -> None:
        """停止后台采样线程并关闭 I2C 总线。"""
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self._interval + 1)
            self._thread = None
        self._close_bus()
        logger.info("SHTC3 后台采样已停止")

    def read_once(self) -> tuple[Optional[float], Optional[float]]:
        """单次读取温湿度，失败时短间隔重试。"""
        last_error = None
        for attempt in range(1, self._retries + 1):
            try:
                return self._read_sensor()
            except (OSError, ValueError) as e:
                last_error = str(e)
                if attempt < self._retries and self._retry_delay > 0:
                    time.sleep(self._retry_delay)

        logger.warning("SHTC3 连续读取失败 (%d 次): %s", self._retries, last_error)
        return None, None

    def get_status(self) -> dict:
        """返回最新温湿度数据。"""
        with self._lock:
            return {
                "temperature": self._temperature,
                "humidity": self._humidity,
                "last_read_time": self._last_read_time,
                "error": self._read_error,
                "running": self._running,
                "sensor_type": "SHTC3",
            }

    def _worker(self) -> None:
        """后台采样线程主循环。"""
        self._open_bus()
        while self._running:
            temp, hum = self.read_once()
            with self._lock:
                if temp is not None and hum is not None:
                    self._temperature = temp
                    self._humidity = hum
                    self._last_read_time = time.time()
                    self._read_error = None
                    logger.debug("SHTC3: 温度=%.1f°C 湿度=%.1f%%", temp, hum)
                else:
                    self._read_error = "读取失败，保留上次有效值"
            time.sleep(self._interval)

    def _open_bus(self) -> None:
        """延迟打开 I2C 总线。"""
        if self._smbus is not None:
            return
        try:
            import smbus2

            self._smbus = smbus2.SMBus(self._bus_number)
            logger.info("I2C 总线 %d 已打开, SHTC3 地址 0x%02X", self._bus_number, self._address)
        except (OSError, ImportError) as e:
            logger.warning("无法打开 SHTC3 I2C 总线: %s", e)
            self._smbus = None

    def _close_bus(self) -> None:
        """关闭 I2C 总线。"""
        if self._smbus is not None:
            try:
                self._send_command(_CMD_SLEEP)
            except OSError:
                pass
            try:
                self._smbus.close()
            except Exception:
                pass
            self._smbus = None

    def _send_command(self, command: tuple[int, int]) -> None:
        """发送 16-bit SHTC3 命令。"""
        if self._smbus is None:
            raise OSError("I2C 总线未打开")

        import smbus2

        write = smbus2.i2c_msg.write(self._address, list(command))
        self._smbus.i2c_rdwr(write)

    def _read_sensor(self) -> tuple[float, float]:
        """执行一次 SHTC3 I2C 读取。"""
        if self._smbus is None:
            self._open_bus()
            if self._smbus is None:
                raise OSError("无法打开 I2C 总线")

        import smbus2

        self._send_command(_CMD_WAKEUP)
        time.sleep(0.001)
        self._send_command(_CMD_MEASURE_T_FIRST_NO_STRETCH)
        time.sleep(0.015)

        read = smbus2.i2c_msg.read(self._address, 6)
        self._smbus.i2c_rdwr(read)
        data = list(read)

        self._send_command(_CMD_SLEEP)

        if len(data) != 6:
            raise ValueError(f"SHTC3 返回长度异常: {len(data)}")
        if _crc8(data[0:2]) != data[2]:
            raise ValueError("SHTC3 温度 CRC 校验失败")
        if _crc8(data[3:5]) != data[5]:
            raise ValueError("SHTC3 湿度 CRC 校验失败")

        raw_temp = (data[0] << 8) | data[1]
        raw_hum = (data[3] << 8) | data[4]
        temperature = -45.0 + 175.0 * raw_temp / 65535.0
        humidity = 100.0 * raw_hum / 65535.0
        return round(temperature, 1), round(humidity, 1)
