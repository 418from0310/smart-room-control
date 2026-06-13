"""
紧急断电控制器

默认采用 DRY-RUN 模式，只打印告警、不输出 GPIO，避免误操作强电。
如需真实控制，必须确认继电器/接触器硬件合规并在 config.py 中设置：
    POWER_CUTOFF_DRY_RUN = False
    POWER_CUTOFF_RELAY_PIN = 24
    POWER_CUTOFF_ACTIVE_HIGH = True/False
"""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass, asdict
from typing import Optional

try:
    import config
except Exception:  # pragma: no cover
    config = None

logger = logging.getLogger(__name__)


@dataclass
class PowerCutStatus:
    dry_run: bool = True
    relay_pin: Optional[int] = None
    active_high: bool = True
    cutoff_active: bool = False
    last_reason: Optional[str] = None
    last_time: Optional[float] = None
    message: str = "电源状态正常"


class PowerCutController:
    """通过 GPIO 继电器触发紧急断电。"""

    def __init__(self):
        self.dry_run = bool(getattr(config, "POWER_CUTOFF_DRY_RUN", True))
        self.relay_pin = getattr(config, "POWER_CUTOFF_RELAY_PIN", None)
        self.active_high = bool(getattr(config, "POWER_CUTOFF_ACTIVE_HIGH", True))
        self.allow_reset = bool(getattr(config, "POWER_CUTOFF_ALLOW_WEB_RESET", True))
        self._relay = None
        self._status = PowerCutStatus(
            dry_run=self.dry_run,
            relay_pin=self.relay_pin,
            active_high=self.active_high,
            message="断电控制器已就绪(DRY-RUN)" if self.dry_run else "断电控制器已就绪(GPIO)",
        )
        self._init_relay()

    def _init_relay(self) -> None:
        if self.dry_run:
            logger.warning("紧急断电控制器处于 DRY-RUN 模式：不会真实输出 GPIO")
            return
        if self.relay_pin is None:
            logger.error("POWER_CUTOFF_DRY_RUN=False 但未配置 POWER_CUTOFF_RELAY_PIN")
            self.dry_run = True
            self._status.dry_run = True
            self._status.message = "未配置继电器引脚，已退回 DRY-RUN"
            return
        try:
            from gpiozero import OutputDevice
            from gpiozero.pins.lgpio import LGPIOFactory
            # 初始 inactive，避免程序启动时误触发断电
            self._relay = OutputDevice(
                int(self.relay_pin),
                active_high=self.active_high,
                initial_value=False,
                pin_factory=LGPIOFactory(),
            )
            logger.info("紧急断电继电器初始化完成: GPIO%s active_high=%s", self.relay_pin, self.active_high)
        except Exception as e:
            logger.error("紧急断电继电器初始化失败，退回 DRY-RUN: %s", e)
            self.dry_run = True
            self._status.dry_run = True
            self._status.message = f"继电器初始化失败，已退回 DRY-RUN: {e}"

    def cut_all(self, reason: str, evidence: Optional[dict] = None) -> dict:
        """触发紧急断电。重复调用保持锁存状态。"""
        if self._status.cutoff_active:
            return self.get_status()

        self._status.cutoff_active = True
        self._status.last_reason = reason
        self._status.last_time = time.time()
        self._status.message = "已触发紧急断电" + ("(DRY-RUN，未真实输出GPIO)" if self.dry_run else "")

        logger.critical("[紧急断电] reason=%s evidence=%s dry_run=%s", reason, evidence, self.dry_run)
        if not self.dry_run and self._relay is not None:
            try:
                self._relay.on()
                logger.critical("[紧急断电] GPIO%s 已置为触发状态", self.relay_pin)
            except Exception as e:
                self._status.message = f"断电 GPIO 输出失败: {e}"
                logger.error(self._status.message)
        return self.get_status()

    def reset(self) -> dict:
        """手动复位断电锁存。真实系统建议仅在现场确认安全后使用。"""
        if not self.allow_reset:
            self._status.message = "配置禁止网页复位，请现场人工复位"
            return self.get_status()
        if not self.dry_run and self._relay is not None:
            try:
                self._relay.off()
            except Exception as e:
                logger.error("断电继电器复位失败: %s", e)
        self._status.cutoff_active = False
        self._status.last_reason = None
        self._status.message = "紧急断电状态已手动复位"
        logger.warning("紧急断电状态已手动复位")
        return self.get_status()

    def cleanup(self) -> None:
        # 安全起见，cleanup 不自动取消已经触发的断电锁存。
        try:
            if self._relay is not None and not self._status.cutoff_active:
                self._relay.off()
                self._relay.close()
        except Exception as e:
            logger.warning("断电控制器清理异常: %s", e)

    def get_status(self) -> dict:
        self._status.dry_run = self.dry_run
        self._status.relay_pin = self.relay_pin
        self._status.active_high = self.active_high
        return asdict(self._status)
