"""지금 팔면 비용을 빼고 얼마가 남는지. 비율은 config/costs.toml에 있다."""

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Costs:
    fee: float
    tax: float
    slippage: float
    no_tax_groups: frozenset[str] = frozenset()

    def _keep(self, group: str | None) -> float:
        """판 금액 가운데 손에 남는 비율"""
        return 1 - self.fee - self.slippage - (0 if group in self.no_tax_groups else self.tax)

    def net(self, qty: int, cost: float, price: float, group: str | None = None) -> float:
        """비용 뺀 손익(원). cost는 수수료를 넣지 않은 매입금액이다."""
        return qty * price * self._keep(group) - cost * (1 + self.fee)

    def even_price(self, qty: int, cost: float, group: str | None = None) -> float:
        """비용을 빼고 손익이 0이 되는 가격"""
        return cost * (1 + self.fee) / (qty * self._keep(group))


def load_costs(path: Path) -> Costs:
    with open(path, "rb") as f:
        c = tomllib.load(f)
    return Costs(c["fee"], c["tax"], c["slippage"], frozenset(c.get("no_tax_groups", [])))
