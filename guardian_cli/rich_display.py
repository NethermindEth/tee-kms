"""Rich-based display manager for Guardian CLI operations"""

import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Optional, Callable, List

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text


class GuardianRichDisplay:
    """Rich display manager for Guardian CLI with two-panel layout"""

    def __init__(self, output_lines: int = 25):
        self.console = Console()
        self.output_buffer = deque(maxlen=output_lines)
        self.steps_buffer = deque(maxlen=10)
        self._lock = threading.Lock()
        self.current_step = None
        self.scroll_position = 0
        self.max_scroll_position = 0

    def _create_display(self) -> Group:
        """Create the two-panel display layout"""
        with self._lock:
            # Steps panel content
            if self.steps_buffer:
                steps_text = "\n".join(self.steps_buffer)
            else:
                steps_text = "[dim]Waiting for operation to begin...[/dim]"

            # Output panel content with scrolling
            if self.output_buffer:
                # Calculate visible window
                visible_lines = min(20, len(self.output_buffer))
                start_idx = max(0, len(self.output_buffer) - visible_lines - self.scroll_position)
                end_idx = len(self.output_buffer) - self.scroll_position

                if end_idx <= 0:
                    visible_output = list(self.output_buffer)[-visible_lines:]
                else:
                    visible_output = list(self.output_buffer)[start_idx:end_idx]

                output_text = "\n".join(visible_output)

                # Add scroll indicator if needed
                if len(self.output_buffer) > visible_lines:
                    total_lines = len(self.output_buffer)
                    showing_start = start_idx + 1
                    showing_end = min(end_idx, total_lines)
                    scroll_info = f"[dim]Lines {showing_start}-{showing_end} of {total_lines}[/dim]"
                    output_text = f"{scroll_info}\n{output_text}"
            else:
                output_text = "[dim]Waiting for command output...[/dim]"

        return Group(
            Panel(
                steps_text,
                title="🔧 Operation Steps",
                border_style="blue",
                padding=(0, 1),
                height=8,
            ),
            Text(""),
            Panel(
                output_text,
                title="📋 Command Output",
                border_style="cyan",
                padding=(0, 1),
                height=22,
            ),
        )

    @contextmanager
    def live_display(self):
        """Context manager for the live display"""
        with Live(self._create_display(), refresh_per_second=4, console=self.console) as live:

            def update():
                live.update(self._create_display())

            try:
                yield update
            finally:
                update()

    def add_step(self, description: str, status: str = "pending"):
        """Add or update a step in the steps panel"""
        with self._lock:
            # Status indicators
            status_icons = {"pending": "⏳", "in_progress": "🔄", "completed": "✅", "failed": "❌"}

            icon = status_icons.get(status, "⏳")

            if status == "completed":
                step_text = f"{icon} [green]{description}[/green]"
            elif status == "failed":
                step_text = f"{icon} [red]{description}[/red]"
            elif status == "in_progress":
                step_text = f"{icon} [yellow]{description}[/yellow]"
            else:
                step_text = f"{icon} {description}"

            # Update existing step or add new one
            if self.current_step and self.steps_buffer:
                # Replace the last step if it's the current one being updated
                self.steps_buffer[-1] = step_text
            else:
                self.steps_buffer.append(step_text)

            if status == "in_progress":
                self.current_step = description

    def start_step(self, description: str):
        """Start a new step"""
        self.add_step(description, "in_progress")
        self.add_output(f"→ {description}", important=True)

    def complete_step(self, success: bool = True):
        """Mark current step as complete"""
        if self.current_step:
            status = "completed" if success else "failed"
            self.add_step(self.current_step, status)

            if success:
                self.add_output("✓ Completed", important=True)
            else:
                self.add_output("✗ Failed", important=True)

            self.current_step = None

    def add_output(self, line: str, important: bool = False):
        """Add a line to the output buffer"""
        with self._lock:
            if important:
                self.output_buffer.append(f"[bold]{line}[/bold]")
            else:
                self.output_buffer.append(line)

            # Update max scroll position
            self.max_scroll_position = max(0, len(self.output_buffer) - 20)

    def scroll_up(self, lines: int = 5):
        """Scroll output up"""
        with self._lock:
            self.scroll_position = min(self.scroll_position + lines, self.max_scroll_position)

    def scroll_down(self, lines: int = 5):
        """Scroll output down"""
        with self._lock:
            self.scroll_position = max(0, self.scroll_position - lines)

    def scroll_to_bottom(self):
        """Scroll to bottom of output"""
        with self._lock:
            self.scroll_position = 0

    def clear_output(self):
        """Clear the output buffer"""
        with self._lock:
            self.output_buffer.clear()
            self.scroll_position = 0
            self.max_scroll_position = 0

    def clear_steps(self):
        """Clear the steps buffer"""
        with self._lock:
            self.steps_buffer.clear()
            self.current_step = None

    def run_command_streaming(
        self, command_generator, update_callback: Callable, step_description: Optional[str] = None
    ):
        """
        Run a streaming command with rich display integration

        Args:
            command_generator: Generator that yields command output lines
            update_callback: Function to call after each update
            step_description: Optional step description to track
        """
        if step_description:
            self.start_step(step_description)

        try:
            for line in command_generator:
                self.add_output(line)
                update_callback()

            if step_description:
                self.complete_step(success=True)
        except Exception as e:
            self.add_output(f"Error: {e}", important=True)
            if step_description:
                self.complete_step(success=False)
            raise


def create_rich_display(output_lines: int = 25) -> GuardianRichDisplay:
    """Factory function to create a GuardianRichDisplay instance"""
    return GuardianRichDisplay(output_lines=output_lines)
