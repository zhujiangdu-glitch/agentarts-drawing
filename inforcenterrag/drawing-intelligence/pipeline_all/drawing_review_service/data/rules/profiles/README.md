# 按出库产品线叠加的规则包（不替代出厂九包）
#
# - factory：不使用本目录；pack_data_seed.sh 默认只打 git 白名单九包
# - fengchao：蜂巢审图试用差异包放此目录
#
# 约定（避免 sync_baseline_to_fengchao 覆盖冲突）：
# 1. 共享九包 JSON / 根目录 _packages.json 只在 baseline（RAG-9.7）维护
# 2. 蜂巢多出来的包只放本目录；可选 _packages.overlay.json 列出增量包
# 3. 出库：DATA_PROFILE=fengchao bash deploy/scripts/pack_data_seed.sh
#
# 目录示例：
#   profiles/fengchao/
#     _packages.overlay.json
#     <rule-id>.json
#     _examples/...
