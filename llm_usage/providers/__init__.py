"""Provider registry: register each subscription usage provider here."""

from __future__ import annotations

from typing import List

from .qodercn import QoderCNProvider


def get_providers() -> List[QoderCNProvider]:
    return [QoderCNProvider()]
