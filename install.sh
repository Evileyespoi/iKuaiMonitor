#!/bin/sh
# iKuaiMonitor 一键部署脚本（Alpine Linux）
# 用法:  chmod +x install.sh && ./install.sh
#
# 部署布局（脚本/数据/日志 三段分离）：
#   /etc/iKuaiMonitor/                部署根目录
#     iKuaiMonitor.py                 命令行入口
#     chatid.py                       获取 chat_id 工具
#     selftest.py / regress.py        测试脚本
#     src/ikmon/                      脚本包（只读）
#     config.ini                      配置（权限 600）
#     data/                           运行时数据
#     logs/                           日志（独立）
#
# 前提: 已把本目录内容整体放到 /etc/iKuaiMonitor/（含 src/ 子目录）

set -e

IKMON_HOME=/etc/iKuaiMonitor
DATA_DIR=${IKMON_HOME}/data
LOG_DIR=${IKMON_HOME}/logs

echo "==> [1/6] 安装 Python 3"
apk add --no-cache python3

echo "==> [2/6] 创建目录（数据 / 日志 分离）"
mkdir -p "${DATA_DIR}"
mkdir -p "${LOG_DIR}"
chmod 700 "${DATA_DIR}"
chmod 700 "${LOG_DIR}"

echo "==> [3/6] 设置权限"
# config.ini 含爱快账号密码与 Telegram token，仅 root 可读
[ -f "${IKMON_HOME}/config.ini" ] && chmod 600 "${IKMON_HOME}/config.ini"

echo "==> [4/6] 安装 OpenRC 服务"
cp "${IKMON_HOME}/iKuaiMonitor.initd" /etc/init.d/iKuaiMonitor
chmod +x /etc/init.d/iKuaiMonitor
rc-update add iKuaiMonitor default 2>/dev/null || true

echo "==> [5/6] 自检"
cd "${IKMON_HOME}"
python3 selftest.py >/dev/null 2>&1 && echo "     自检通过" || echo "     自检未通过（不影响安装，可稍后排查）"

echo "==> [6/6] 完成"
echo
echo "接下来请编辑配置："
echo "  vi ${IKMON_HOME}/config.ini"
echo "  # 填 [ikuai] username/password（建议用爱快只读账号）"
echo "  #    [telegram] token/chat_id/proxy"
echo "  #    [monitor] targets，用 'IP=名称' 格式，如 192.168.1.220=myserver"
echo
echo "然后执行："
echo "  python3 ${IKMON_HOME}/iKuaiMonitor.py --probe --config ${IKMON_HOME}/config.ini  # 验证爱快取数"
echo "  python3 ${IKMON_HOME}/iKuaiMonitor.py --test-telegram --config ${IKMON_HOME}/config.ini  # 测试 TG"
echo "  python3 ${IKMON_HOME}/iKuaiMonitor.py --report-now --config ${IKMON_HOME}/config.ini  # 立即发报告"
echo "  rc-service iKuaiMonitor start"
echo "  rc-service iKuaiMonitor status"
