"""Keyboard and workflow guide."""

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

_HELP = """[bold]Home and workspaces[/bold]
1 Home · System overview, workspace cards, and Agent Dialog
2 Experiments · QoR, baseline comparison, and experiment receipts
3 Execution · Runs, live logs, and timeline
4 Agents · Specialist roster, strategy, and workbench receipts
5 Data · Snapshots, timing paths, canonical metrics, and routing

[bold]Keys[/bold]
Esc  Leave an input, then return to Home from a workspace
? Help   a Controls   r Refresh   / Focus filter   q Quit
b Set or clear the reference experiment in Experiments. Δ compares candidate and reference.
c Bind the selected experiment and open Agent Dialog on Home.
g Open its execution run.  s Open its snapshot.  p Pause or resume the log tail.
Enter opens a selected row or applies a filter. Left/Right scroll wide tables.

[bold]Agent Dialog[/bold]
/help    List commands
/target design/key    Bind an experiment
/status    Read current cluster and active experiments
/clear    Clear the transcript
Ask a question about a registered result. Use --config for local Agent and controls.
"""


class HelpModal(ModalScreen[None]):
    BINDINGS = [
        Binding("escape", "dismiss", "Close", priority=True),
        Binding("q", "dismiss", "Close", priority=True),
    ]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help-dialog", classes="modal-panel"):
            yield Static(_HELP)
            yield Button("Close (Esc)", id="help-close")

    def on_mount(self) -> None:
        self.query_one("#help-dialog", VerticalScroll).border_title = "Quick Help"

    @on(Button.Pressed, "#help-close")
    def close_help(self) -> None:
        self.dismiss()
