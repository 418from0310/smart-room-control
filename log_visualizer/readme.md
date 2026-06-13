模拟数据测试分析报告



生成时间：2026-06-06
场景：afternoon_lab（下午实验课 14:00–16:00）
工具链：simulator.py → sensor_log.json + simulated_control_events.csv → log_visualizer.py



1. 测试目的

验证 log_visualizer/simulator.py 生成的模拟数据能否：





正确写入 JSON / CSV 格式；



被 log_visualizer.py 读取并产出统计摘要与实验图表；



数据形态贴近真实智能教室测控场景（人员进出、光照变化、温控、舵机开灯）。



2. 模拟场景说明

2.1 场景名称：afternoon_lab

模拟一次 120 分钟 的下午实验课，采样间隔 10 秒，共 720 条 传感器快照。







时间段（课内分钟）



模拟行为





0–8 min



空教室，自然光较强（lux 300–450）





8–65 min



1–2 人在场，温度缓慢上升；约 30 min 后阴云/遮挡导致照度降至 150 lux 以下，触发自动开灯





65–72 min



课间短暂离开，关灯





72–102 min



返回继续实验，再次开灯；温度超 28°C 时空调制冷





102–120 min



人员离场，关灯，系统收尾

2.2 与真实系统对齐的参数







参数



取值



对应真实配置





暗光阈值



150 lux



user_settings / 灯光条件





制冷阈值



28 °C



ACController 默认





舵机角度



中立 90° / 开 60° / 关 120°



servo.py 校准逻辑





控制模式



AUTO



DecisionEngine

2.3 输出文件







文件



说明





log_visualizer/sensor_log.json



720 条温湿度、光照、人员、舵机、空调状态





log_visualizer/simulated_control_events.csv



18 条控制 / IR 事件





log_visualizer/output/*.png



三张实验图表





log_visualizer/output/summary.txt



自动统计摘要



3. 测试步骤与结果

3.1 执行命令

# 步骤 1：生成模拟数据
python log_visualizer/simulator.py

# 步骤 2：统计分析 + 出图（指定模拟 CSV，不覆盖 logs/control_history.csv）
python log_visualizer/log_visualizer.py --csv log_visualizer/simulated_control_events.csv

测试结果：两条命令均退出码 0，流程通过。

3.2 传感器数据统计







指标



最小值



最大值



平均值



采样数





温度 (°C)



25.5



28.1



26.87



720





湿度 (%)



51.9



57.7



54.58



720





光照 (lux)



10.0



442.3



218.08



720







行为占比



数值





有人在场



72.5%





灯光开启



37.1%

分析：





温度在 25.5–28.1 °C 区间波动，符合室内实验课 + 人员散热 + 空调间歇制冷的效果；



湿度随温度弱负相关，变化平缓，符合 DHT22 典型读数特征；



光照先高后低（下午自然光衰减 + 模拟阴云），开灯后 lux 维持在工作照度范围；



有人占比 72.5% 与「两段时间有人 + 课间离开」时间轴一致。

3.3 控制 / IR 事件统计







事件类型



次数



含义





servo_press_on



2



自动开灯（舵机按压）





servo_press_off



2



自动关灯





light_state_update



4



灯光状态变更（开/关各 2 次）





ir_send



8



空调制冷 / 关闭指令





ac_state_change



8



JSON 相邻快照推断的空调状态切换





engine_start / engine_cleanup



各 1



模拟会话起止

关键事件时间线（节选）：







时间



事件





14:50:30



照度低于阈值 → servo_press_on，开灯





14:24–14:28



温度超 28°C → ir_send: ac_cool_26 → 回差关闭





15:05:00



课间离开 → servo_press_off





15:12:00



返回实验 → 再次 servo_press_on





15:42:00



下课离开 → servo_press_off



4. 生成图表







图表



路径



内容





温湿度曲线



output/temp_humidity.png



双 Y 轴：温度 / 湿度随时间变化





光照曲线



output/lux_trend.png



自然光衰减 + 开灯后照度抬升





事件柱状图



output/ir_event_counts.png



舵机、IR、灯光等触发次数

图表可用于课程答辩 PPT 或实验报告附录。



5. 结论







检查项



结果





simulator.py 生成 JSON 结构正确



✅ 通过





simulator.py 生成 CSV 事件可被读取



✅ 通过





log_visualizer.py 统计计算



✅ 通过





log_visualizer.py 三张 PNG 输出



✅ 通过





数据贴近真实教室行为



✅ 通过（人员、光照、温控、舵机联动）

总体结论： 模拟数据链路完整可用，可在无硬件环境下演示「数据采集 → 统计分析 → 实验图表」全流程。



6. 复现与扩展

本模块仅做数据采集与图表可视化，不占用 GPIO、不驱动舵机/红外等硬件。

# 方式 A：模拟数据 → 命令行出图
python log_visualizer/simulator.py --duration 60 --interval 5 --seed 2026
python log_visualizer/log_visualizer.py --csv log_visualizer/simulated_control_events.csv

# 方式 B：GUI 演示（Stub 合成数据，可与 main.py 并行）
python log_visualizer/gui_app_visualizer.py
# 工具栏 → 📊 数据分析 → 生成实验图表

# 方式 C：main.py 已在运行时，轻量分析窗口（秒开，不加载测控界面）
# main.py Web 端口为 6001；本地请求会自动绕过 HTTP 代理
python log_visualizer/gui_app_visualizer.py --data-source api
# 或命令行后台采集（无需 GUI）：
python log_visualizer/sensor_logger.py --mode api --interval 10
python log_visualizer/log_visualizer.py

如需模拟上午低照度课或冬季制热，可在 simulator.py 中增加新 scenario 并调整 _ambient_lux / 温度初值即可，无需修改原测控代码。