"""VLM few-shot 示例拼图（gateway 兼容层）。"""

from audit_model_service.audit.example_merge import (
    ExampleMergeConfig,
    LabelPair,
    build_few_shot_pairs,
    merge_example_images,
)

__all__ = [
    "ExampleMergeConfig",
    "LabelPair",
    "build_few_shot_pairs",
    "merge_example_images",
]
