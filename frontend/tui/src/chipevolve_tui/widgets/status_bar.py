"""Persistent cluster status and current design scope."""

from rich.text import Text
from textual.widgets import Static

from ..models import ClusterHealthSummary, format_memory, format_metric


class StatusBar(Static):
    def show_health(
        self, health: ClusterHealthSummary, design: str | None, alert_count: int
    ) -> None:
        summary = Text("ChipEvolve  ", style="bold #e2e8f0")
        for name, status in (("EF", health.ef_status), ("DF", health.df_status)):
            summary.append(
                f"{name} {status}", style="#34d399" if status == "ok" else "#fbbf24"
            )
            if name == "EF":
                summary.append(
                    f" · W {format_metric(health.active_workers)}/{format_metric(health.workers)}"
                    f" · CPU —/{format_metric(health.cpu_budget)}"
                    f" · Mem —/{format_memory(health.memory_budget)}"
                    f" · Q {format_metric(health.queued)}  │  ",
                    style="#cbd5e1",
                )
        summary.append(
            f" │ Alerts {alert_count}",
            style="bold #fbbf24" if alert_count else "#94a3b8",
        )
        summary.append(f" │ {design or 'All designs'}", style="#cbd5e1")
        self.update(summary)
