"""图纸方向常量（与离线 eval_vote_ori 对齐）。"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

# k=0/1/2/3 ↔ 顺时针 0°/90°/180°/270° ↔ 原图「上」现在指向 上/右/下/左
DEG_TO_K: Dict[int, int] = {0: 0, 90: 1, 180: 2, 270: 3}
K_TO_DEG: Dict[int, int] = {0: 0, 1: 90, 2: 180, 3: 270}
K_TO_DIR: Dict[int, str] = {0: "上", 1: "右", 2: "下", 3: "左"}
DIR_TO_K: Dict[str, int] = {"上": 0, "右": 1, "下": 2, "左": 3}
VALID_DEGS: Tuple[int, ...] = (0, 90, 180, 270)

# 并列优先级：上 > 左 > 下 > 右 → 0 / 270 / 180 / 90
VOTE_TIE_DIRS: Tuple[str, ...] = ("上", "左", "下", "右")
TIE_DEGS: Tuple[int, ...] = tuple(K_TO_DEG[DIR_TO_K[d]] for d in VOTE_TIE_DIRS)

VOTE_TOP_K_DEFAULT = 5
VOTE_CLASSES_DEFAULT = ("table", "note")
LAYOUT_BOX_PAD_DEFAULT = 8

# PIL transpose：将「顺时针偏转 deg」的图校正回正向（逆变换）。
# 注意：离线 prepare_dataset.rotate_clockwise 用相反映射来「制造」旋转图，勿混用。
CORRECTION_TRANSPOSE: Dict[int, Optional[str]] = {
    0: None,
    90: "ROTATE_90",
    180: "ROTATE_180",
    270: "ROTATE_270",
}

# 兼容旧名
CLOCKWISE_TRANSPOSE = CORRECTION_TRANSPOSE
