"""
温湿度传感器工厂。

根据 config.TEMP_SENSOR_TYPE 创建 DHT22 或 SHTC3 实例，对外保持统一的
start/stop/get_status 接口，避免 Web/GUI/DecisionEngine 关心具体硬件型号。
"""

from __future__ import annotations

import logging

import config

logger = logging.getLogger(__name__)


def create_temperature_sensor():
    """按配置创建温湿度传感器实例。"""
    sensor_type = str(getattr(config, "TEMP_SENSOR_TYPE", "DHT22")).strip().upper()

    if sensor_type == "SHTC3":
        from src.sensor_shtc3 import SHTC3TemperatureSensor

        logger.info("温湿度传感器类型: SHTC3 (I2C)")
        return SHTC3TemperatureSensor()

    if sensor_type == "DHT22":
        from src.sensor_dht import TemperatureSensor

        logger.info("温湿度传感器类型: DHT22 (GPIO)")
        return TemperatureSensor()

    raise ValueError(
        f"未知 TEMP_SENSOR_TYPE: {sensor_type!r}，可选值为 'DHT22' 或 'SHTC3'"
    )
