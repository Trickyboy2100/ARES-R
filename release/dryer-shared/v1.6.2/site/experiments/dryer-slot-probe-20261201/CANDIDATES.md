# 5号泊位候选
AB2F5 复用 fetch5.py。ID3检测，预抓取55mm，前伸闭爪，上抬共享让位高度，后撤100mm，持物结束。
AB2P5 从任意当前位姿新扫ID3，cuRobo到泊位上方共享让位高度，MoveL下降到泊位，松爪40%，后撤55mm。
共享参数 slot_parameters.json 的 slot_clearance_height_mm 当前为70，沿BODY Z+。
用户于2026-12-01确认此前40mm取料流程完整成功。70mm取料与本放回候选尚待实机验证。
