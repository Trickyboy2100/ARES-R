# AA0P0 · 料盘放回天平

2026-11-18原生成功，run_id=844be70a9f7c4452a60aecdd837166a6，168.10s，RELEASED_RETREATED_CENTER。第一步为BODY负Y侧让位，随后ID9检测、预放置60mm、下降60mm、松爪、退出40mm、回center。成功轮从让位XYZ附近起始；HOLD到让位XYZ在前轮另有实机证据，最终版本从fresh HOLD的连贯回归待下轮。

参数：demos/right_arm_scale_tray_place_v1/parameters.json。成功绑定与实际范围：同目录commissioning.json。源码：release/function-AA0P0/run_place.py，复用scripts/run_dmp_place_demo.py与原payload runtime。

原生标记Golden；当前ROS放置功能未交付。控制器健康、释放回读401，session=3d886ae461844956a9aa604003dd5dc1为RELEASED_CONFIRMED。全部中间问题、时间和私有归档见docs/reports/2026-11-18_AA0F0_B_V11_ROS_DELIVERY_AND_AA0P0.md。
