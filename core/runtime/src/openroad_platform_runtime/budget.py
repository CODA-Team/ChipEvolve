"""The effective capacity shared by admission, reservation and queue reporting."""

import math


def resource_budget(cpu_cores: int, memory_bytes: int, fraction: float) -> tuple[int, int]:
    return max(1, math.ceil(cpu_cores * fraction)), max(1, math.ceil(memory_bytes * fraction))
