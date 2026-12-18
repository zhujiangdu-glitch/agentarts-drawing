#!/usr/bin/env bash
# 提示现场安装 SO / 授权 / CLI（不把二进制打进 Git）
set -euo pipefail
echo "请在目标 Linux 宿主机上由现场人员完成："
echo "  1) 放置 libfilelock900.so（如 /usr/lib/ 或与 CLI 同目录）"
echo "  2) 放置授权文件到 /opt/filelocklic.dat（或厂商指定路径）"
echo "  3) 放置并 chmod +x filelock900_test（客户 Linux-BIS3.3/BIS3.3外部）"
echo "  4) 中间件可达；本机 IP 已在 SDK 后台注册"
echo "  5) 先用 CLI 点检: ./filelock900_test -i --url <SEC_URL> --ip <注册IP>"
echo "  6) cp conf/application-local.env.example conf/application-local.env 并填写"
echo "  7) FILE_CRYPTO_MODE=cli ./scripts/run.sh   # 默认 Python，无需 Java"
echo
echo "可选遗留：FILE_CRYPTO_RUNTIME=java（需 JRE + jar）"
