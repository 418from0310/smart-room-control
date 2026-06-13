#!/usr/bin/env python3
"""Apply Fire Safety + Emergency Power Cutoff patch to smart-room-control project."""
from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
PATCH_ROOT = Path(__file__).resolve().parents[1]
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def backup(path: Path) -> None:
    if path.exists():
        bak = path.with_suffix(path.suffix + f".bak_fire_{STAMP}")
        shutil.copy2(path, bak)
        print(f"[backup] {path} -> {bak}")


def ensure(cond: bool, msg: str) -> None:
    if not cond:
        raise RuntimeError(msg)


def install_new_files() -> None:
    for rel in ["src/fire_safety.py", "src/power_controller.py", "scripts/demo_fire_safety_results.py"]:
        src = PATCH_ROOT / rel
        dst = ROOT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() == dst.resolve():
            print(f"[keep] {dst}")
            continue
        if dst.exists():
            backup(dst)
        shutil.copy2(src, dst)
        print(f"[write] {dst}")


def patch_config() -> None:
    path = ROOT / "config.py"
    ensure(path.exists(), "config.py not found; run this script in project root")
    text = read(path)
    if "FIRE_DETECTION_ENABLED" in text:
        print("[skip] config.py already has fire safety config")
        return
    backup(path)
    text += r'''

# ============ 摄像头火灾检测与紧急断电 ============
# 注意：树莓派 GPIO 不能直接切断市电。真实断电必须接入合规继电器/接触器/空气开关脱扣模块。
FIRE_DETECTION_ENABLED: bool = True
FIRE_CHECK_INTERVAL: float = 0.8          # 火焰检测最小间隔，避免占用过高 CPU
FIRE_MIN_AREA_RATIO: float = 0.012        # 火焰色块面积占比阈值，环境复杂时可调高到 0.02~0.05
FIRE_CONSECUTIVE_FRAMES: int = 3          # 连续命中 N 帧才触发火警
FIRE_CONFIDENCE_THRESHOLD: float = 0.55   # 火焰检测估计置信度阈值

# 默认 DRY-RUN：只在终端/网页告警，不真实输出 GPIO，适合课堂演示和首次测试。
# 确认继电器接线、强电隔离和安全措施后，再改为 False。
POWER_CUTOFF_DRY_RUN: bool = True
POWER_CUTOFF_RELAY_PIN: int = 24          # BCM GPIO24 (Pin 18)，可按实际继电器改
POWER_CUTOFF_ACTIVE_HIGH: bool = True     # True: GPIO 高电平触发断电；False: 低电平触发
POWER_CUTOFF_ALLOW_WEB_RESET: bool = True # 允许网页按钮复位；真实场景建议改 False，现场人工复位
'''
    write(path, text)
    print("[patch] config.py fire safety config appended")


def patch_detector() -> None:
    path = ROOT / "src" / "detector.py"
    ensure(path.exists(), "src/detector.py not found")
    text = read(path)
    if "FIRE_SAFETY_PATCH" in text:
        print("[skip] detector.py already patched")
        return
    backup(path)

    marker = "logger = logging.getLogger(__name__)\n"
    insert = r'''

# FIRE_SAFETY_PATCH: camera fire detection support
try:
    from src.fire_safety import FireVisionDetector
    HAS_FIRE_SAFETY = True
except Exception as _fire_import_error:  # pragma: no cover
    FireVisionDetector = None
    HAS_FIRE_SAFETY = False
    logger.warning("火焰检测模块不可用: %s", _fire_import_error)
'''
    ensure(marker in text, "detector.py logger marker not found")
    text = text.replace(marker, marker + insert, 1)

    marker = "        logger.info(f\"YOLO模型 [{self.model_name}] 加载完成\")\n"
    insert = r'''

        # FIRE_SAFETY_PATCH: 火焰检测器。默认与人员检测共用摄像头帧。
        self.fire_detector = None
        self._last_fire_check = 0.0
        self._fire_check_interval = float(getattr(config, "FIRE_CHECK_INTERVAL", 0.8))
        if bool(getattr(config, "FIRE_DETECTION_ENABLED", True)) and HAS_FIRE_SAFETY:
            self.fire_detector = FireVisionDetector()
            logger.info("摄像头火焰检测模块已启用")
'''
    ensure(marker in text, "detector.py init marker not found")
    text = text.replace(marker, marker + insert, 1)

    marker = "            t0 = time.perf_counter()\n"
    insert = r'''            # FIRE_SAFETY_PATCH: 在人员 YOLO 推理前做轻量火焰检测。
            # 该检测不依赖额外模型，适合树莓派实时运行。
            self._update_fire_detection(frame)

'''
    ensure(marker in text, "detector.py detect-loop marker not found")
    text = text.replace(marker, insert + marker, 1)

    marker = "    def set_detection_interval(self, seconds):\n"
    insert = r'''    # ------------------------------------------------------------------ #
    #  火焰检测状态接口
    # ------------------------------------------------------------------ #

    def _update_fire_detection(self, frame):
        """按固定间隔更新火焰检测状态。"""
        if self.fire_detector is None:
            return
        now = time.time()
        if now - self._last_fire_check < self._fire_check_interval:
            return
        self._last_fire_check = now
        try:
            self.fire_detector.update(frame)
        except Exception as e:
            logger.error("火焰检测异常: %s", e, exc_info=True)

    def get_fire_status(self):
        if self.fire_detector is None:
            return {
                "enabled": False,
                "fire_detected": False,
                "alarm_active": False,
                "confidence": 0.0,
                "area_ratio": 0.0,
                "consecutive_frames": 0,
                "bbox": None,
                "message": "火焰检测模块未启用",
            }
        return self.fire_detector.get_status()

    def reset_fire_status(self):
        if self.fire_detector is not None:
            self.fire_detector.reset()
        return self.get_fire_status()

'''
    ensure(marker in text, "detector.py API marker not found")
    text = text.replace(marker, insert + marker, 1)

    marker = '            "infer_fps": round(1000 / infer_ms, 1) if infer_ms > 0 else 0,\n'
    repl = marker + '            "fire": self.get_fire_status(),\n'
    ensure(marker in text, "detector.py get_status marker not found")
    text = text.replace(marker, repl, 1)

    marker = "        return out\n\n    def get_latest_frame"
    repl = r'''        # FIRE_SAFETY_PATCH: 叠加火警框/横幅
        if self.fire_detector is not None:
            try:
                out = self.fire_detector.draw_overlay(out)
            except Exception as e:
                logger.debug("火焰检测叠加失败: %s", e)
        return out

    def get_latest_frame'''
    ensure(marker in text, "detector.py overlay marker not found")
    text = text.replace(marker, repl, 1)

    write(path, text)
    print("[patch] src/detector.py")


def patch_decision_engine() -> None:
    path = ROOT / "src" / "decision_engine.py"
    ensure(path.exists(), "src/decision_engine.py not found")
    text = read(path)
    if "FIRE_SAFETY_PATCH" in text:
        print("[skip] decision_engine.py already patched")
        return
    backup(path)

    text = text.replace("        ac_controller=None,\n        decision_interval", "        ac_controller=None,\n        power_controller=None,\n        decision_interval", 1)
    text = text.replace("        self.ac_controller = ac_controller or self._create_ac_controller()\n", "        self.ac_controller = ac_controller or self._create_ac_controller()\n        # FIRE_SAFETY_PATCH: 紧急断电控制器\n        self.power_controller = power_controller or self._create_power_controller()\n", 1)

    marker = "    def _create_ac_controller(self):\n"
    ensure(marker in text, "decision_engine.py _create_ac_controller marker not found")
    # insert new factory after _create_ac_controller function block by before start section marker
    marker2 = "    # ------------------------------------------------------------------\n    # 启动 / 停止\n"
    insert = r'''    @staticmethod
    def _create_power_controller():
        """创建紧急断电控制器。"""
        from src.power_controller import PowerCutController
        return PowerCutController()

'''
    ensure(marker2 in text, "decision_engine.py start section marker not found")
    text = text.replace(marker2, insert + marker2, 1)

    marker = "        try:\n            self.ir_controller.cleanup()\n        except Exception as e:\n            logger.warning(\"红外控制器清理异常: %s\", e)\n\n        self.data_logger.log_event"
    insert = r'''        try:
            self.power_controller.cleanup()
        except Exception as e:
            logger.warning("紧急断电控制器清理异常: %s", e)

        self.data_logger.log_event'''
    ensure(marker in text, "decision_engine.py cleanup marker not found")
    text = text.replace(marker, insert, 1)

    marker = '            "time_condition": {\n                "sunrise": str(self.time_condition.sunrise),\n                "sunset": str(self.time_condition.sunset),\n            },\n'
    repl = marker + r'''            "fire_safety": {
                "fire": self.detector.get_fire_status() if hasattr(self.detector, "get_fire_status") else {},
                "power": self.power_controller.get_status(),
            },
'''
    ensure(marker in text, "decision_engine.py get_state marker not found")
    text = text.replace(marker, repl, 1)

    marker = "    def _decision_loop(self) -> None:\n"
    insert = r'''    # ------------------------------------------------------------------
    # FIRE_SAFETY_PATCH: 火灾报警与紧急断电
    # ------------------------------------------------------------------

    def _handle_fire_safety(self) -> None:
        """轮询摄像头火焰检测状态，触发紧急断电锁存。"""
        if not hasattr(self.detector, "get_fire_status"):
            return
        fire_status = self.detector.get_fire_status()
        if fire_status.get("alarm_active"):
            power_status = self.power_controller.get_status()
            if not power_status.get("cutoff_active"):
                self._on_fire_alarm(fire_status)

    def _on_fire_alarm(self, fire_status: dict) -> None:
        """火警触发后的安全动作：断电锁存 + 尽量关闭受控设备。"""
        logger.critical("[火灾联动] 摄像头检测到起火点，开始执行紧急断电流程: %s", fire_status)
        try:
            self.power_controller.cut_all("camera_fire_detected", evidence=fire_status)
        except Exception as e:
            logger.error("紧急断电控制器执行失败: %s", e, exc_info=True)

        # 同时尝试关闭系统可控负载，作为继电器断电之外的软件层保护。
        try:
            self.ac_controller.force_off()
        except Exception as e:
            logger.warning("火警关闭空调失败: %s", e)
        try:
            self.servo.press_off()
            self.set_light_state(False, source="fire_emergency")
        except Exception as e:
            logger.warning("火警关闭灯光失败: %s", e)

        try:
            self.data_logger.log_event("fire_emergency_cutoff", {"fire": fire_status, "power": self.power_controller.get_status()})
        except Exception:
            pass

    def reset_fire_alarm(self) -> dict[str, Any]:
        """网页/接口手动复位火警与断电锁存。真实场景仅在确认安全后使用。"""
        fire = {}
        if hasattr(self.detector, "reset_fire_status"):
            fire = self.detector.reset_fire_status()
        power = self.power_controller.reset()
        try:
            self.data_logger.log_event("fire_alarm_reset", {"fire": fire, "power": power})
        except Exception:
            pass
        return {"ok": True, "fire": fire, "power": power}

'''
    ensure(marker in text, "decision_engine.py decision_loop marker not found")
    text = text.replace(marker, insert + marker, 1)

    marker = "        # 1. 更新人员在场状态\n        person_count = self.detector.get_person_count()\n"
    repl = marker + r'''        # FIRE_SAFETY_PATCH: 火警优先级最高，一旦触发则跳过普通自动控制。
        self._handle_fire_safety()
        if self.power_controller.get_status().get("cutoff_active"):
            return

'''
    ensure(marker in text, "decision_engine.py _tick marker not found")
    text = text.replace(marker, repl, 1)

    write(path, text)
    print("[patch] src/decision_engine.py")


def patch_web_server() -> None:
    path = ROOT / "src" / "web_server.py"
    ensure(path.exists(), "src/web_server.py not found")
    text = read(path)
    if "FIRE_SAFETY_PATCH" in text:
        print("[skip] web_server.py already patched")
        return
    backup(path)
    marker = "    @app.route(\"/api/mode\", methods=[\"POST\"])\n"
    insert = r'''    # FIRE_SAFETY_PATCH: 火警状态复位接口
    @app.route("/api/fire/reset", methods=["POST"])
    def api_fire_reset():
        """手动复位火警与紧急断电锁存。"""
        try:
            if hasattr(engine, "reset_fire_alarm"):
                return jsonify(engine.reset_fire_alarm()), 200
            return jsonify({"ok": False, "error": "当前引擎不支持火警复位"}), 400
        except Exception as e:
            logger.error("火警复位失败: %s", e, exc_info=True)
            return jsonify({"ok": False, "error": str(e)}), 500

'''
    ensure(marker in text, "web_server.py api_mode marker not found")
    text = text.replace(marker, insert + marker, 1)
    write(path, text)
    print("[patch] src/web_server.py")


def patch_index() -> None:
    path = ROOT / "templates" / "index.html"
    ensure(path.exists(), "templates/index.html not found")
    text = read(path)
    if "FIRE_SAFETY_PATCH" in text:
        print("[skip] index.html already patched")
        return
    backup(path)

    css_marker = "/* Status dot */\n"
    css = r'''
/* FIRE_SAFETY_PATCH */
.fire-card{border-color:var(--border);transition:all .2s;}
.fire-card.alarm{border-color:var(--danger);box-shadow:0 0 0 2px rgba(198,40,40,.12),var(--shadow-card);}
.fire-card.warn{border-color:var(--warning);box-shadow:0 0 0 2px rgba(183,121,31,.10),var(--shadow-card);}
.fire-state{font-size:13px;font-weight:700;}
.fire-state.normal{color:var(--success);}
.fire-state.warn{color:var(--warning);}
.fire-state.alarm{color:var(--danger);}
.emergency-btn{width:100%;margin-top:8px;}
'''
    ensure(css_marker in text, "index.html css marker not found")
    text = text.replace(css_marker, css + css_marker, 1)

    html_marker = "    <div class=\"card\">\n      <div class=\"card-header\"><div class=\"card-title\"><span class=\"icon\">🌡️</span> 环境</div></div>"
    fire_card = r'''    <!-- FIRE_SAFETY_PATCH: Fire alarm card -->
    <div class="card fire-card" id="fireCard">
      <div class="card-header"><div class="card-title"><span class="icon">🔥</span> 火灾联动</div><span class="card-badge" id="powerBadge">DRY-RUN</span></div>
      <div class="card-body">
        <div class="data-row"><span class="data-label">火焰状态</span><span class="fire-state normal" id="fireState">正常</span></div>
        <div class="data-row"><span class="data-label">置信度</span><span><span class="data-value" id="fireConf">0.00</span></span></div>
        <div class="data-row"><span class="data-label">断电状态</span><span class="data-value" id="powerState">未触发</span></div>
        <button class="btn btn-red emergency-btn" onclick="resetFireAlarm()">复位火警/断电锁存</button>
      </div>
    </div>

'''
    ensure(html_marker in text, "index.html info-panel marker not found")
    text = text.replace(html_marker, fire_card + html_marker, 1)

    js_marker = "function fetchStatus(){\n  fetch('/api/status').then(r=>r.json()).then(d=>{\n"
    ensure(js_marker in text, "index.html fetchStatus marker not found")
    # Add helper before fetchStatus
    helper = r'''
// FIRE_SAFETY_PATCH
function updateFireSafetyUI(d){
  var fs=d.fire_safety||{}, fire=fs.fire||{}, power=fs.power||{};
  var card=document.getElementById('fireCard');
  var state=document.getElementById('fireState');
  var conf=document.getElementById('fireConf');
  var powerState=document.getElementById('powerState');
  var powerBadge=document.getElementById('powerBadge');
  if(!card||!state)return;
  var alarm=!!(fire.alarm_active||power.cutoff_active);
  var warn=!!fire.fire_detected;
  card.className='card fire-card'+(alarm?' alarm':(warn?' warn':''));
  state.className='fire-state '+(alarm?'alarm':(warn?'warn':'normal'));
  state.textContent=alarm?'火警触发':(warn?'疑似火焰':'正常');
  conf.textContent=(fire.confidence!=null?Number(fire.confidence).toFixed(2):'0.00');
  powerState.textContent=power.cutoff_active?'已触发断电':'未触发';
  powerState.style.color=power.cutoff_active?'var(--danger)':'var(--text-main)';
  powerBadge.textContent=power.dry_run?'DRY-RUN':'GPIO'+(power.relay_pin!=null?power.relay_pin:'');
}
function resetFireAlarm(){
  if(!confirm('确认复位火警和断电锁存？真实场景必须先确认现场安全。'))return;
  fetch('/api/fire/reset',{method:'POST'}).then(r=>r.json()).then(()=>fetchStatus());
}

'''
    text = text.replace(js_marker, helper + js_marker, 1)

    status_marker = "    if(d.model_name)document.getElementById('modelBadge').textContent=d.model_name;\n"
    repl = status_marker + "    updateFireSafetyUI(d);\n"
    ensure(status_marker in text, "index.html status update marker not found")
    text = text.replace(status_marker, repl, 1)

    write(path, text)
    print("[patch] templates/index.html")


def main() -> None:
    ensure((ROOT / "main.py").exists() and (ROOT / "src").exists(), "请在 smart-room-control 项目根目录执行本脚本")
    install_new_files()
    patch_config()
    patch_detector()
    patch_decision_engine()
    patch_web_server()
    patch_index()
    print("\n[OK] 摄像头火灾检测 + 紧急断电补丁已应用。")
    print("下一步：source .venv/bin/activate && python main.py")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        sys.exit(1)
