"""
Clean Rich-based Guardian CLI display.
Simple, focused implementation that actually works.
"""

from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.spinner import Spinner
from rich.text import Text
from collections import deque
import threading
import time
from contextlib import contextmanager
from typing import Optional, List


class GuardianDisplay:
    """Simple Rich-based display with clean API"""

    def __init__(self):
        self.console = Console()
        self.current_step_name: Optional[str] = None
        self.current_step_description: Optional[str] = None
        self.completed_steps: List[tuple[str, str]] = []
        self.output_lines = deque(maxlen=1000)
        self.spinner = Spinner("dots")
        self._lock = threading.RLock()  # Use RLock for better thread safety
        self._live_instance = None
        self._auto_refresh_enabled = True

    def set_current_step(self, step_name: Optional[str], step_description: Optional[str] = None):
        """Set the current step (completes previous step automatically)"""
        with self._lock:
            # Complete previous step if exists
            if self.current_step_name:
                self.completed_steps.append((self.current_step_name, self.current_step_description or ""))

            # Set new step
            self.current_step_name = step_name
            self.current_step_description = step_description

            # Add to output log
            if step_name:
                self.add_output(f"→ Starting: {step_name}", important=True)

            # Auto-refresh if live instance is available
            if self._live_instance and self._auto_refresh_enabled:
                self._refresh_display()

    def clear_current_step(self):
        """Clear the current step"""
        self.set_current_step(None)

    def force_refresh(self):
        """Force an immediate refresh of the display"""
        if self._live_instance:
            self._refresh_display()

    def add_output(self, line: str, important: bool = False):
        """Add a line to the output display"""
        with self._lock:
            if important:
                line = f"[bold]{line}[/bold]"
            self.output_lines.append(line)
            # Auto-refresh if live instance is available
            if self._live_instance and self._auto_refresh_enabled:
                self._refresh_display()

    def _create_display(self):
        """Create the display layout"""
        with self._lock:
            # Steps panel
            step_lines = []

            # Show completed steps (last 5)
            for step_name, step_desc in self.completed_steps[-5:]:
                step_lines.append(f"✅ [green]{step_name}[/green]: {step_desc}")

            # Show current step with spinner
            if self.current_step_name:
                spinner_text = self.spinner.render(time.time())
                step_lines.append(
                    f"{spinner_text} [yellow]{self.current_step_name}[/yellow]: {self.current_step_description or ''}"
                )

            if not step_lines:
                step_lines = ["[dim]Ready to begin...[/dim]"]

            steps_content = "\n".join(step_lines)
            steps_panel = Panel(steps_content, title="🔧 Operation Steps", border_style="blue", height=8)

            # Output panel
            if self.output_lines:
                output_content = "\n".join(list(self.output_lines)[-10:])  # Show last 10 lines
            else:
                output_content = "[dim]Waiting for output...[/dim]"

            output_panel = Panel(output_content, title="📋 Command Output", border_style="cyan", height=12)

            return [steps_panel, Text(""), output_panel]

    def _refresh_display(self):
        """Internal method to refresh the live display"""
        if self._live_instance:
            try:
                from rich.console import Group

                # Use lock to ensure thread-safe updates
                with self._lock:
                    self._live_instance.update(Group(*self._create_display()))
            except Exception:
                # Ignore refresh errors to prevent crashes
                pass

    @contextmanager
    def live_display(self):
        """Context manager for live display with auto-refresh"""
        from rich.console import Group

        with Live(
            Group(*self._create_display()),
            refresh_per_second=10,  # Increased from 2 to 10 FPS for smoother updates
            transient=True,
            console=self.console,
            auto_refresh=True,  # Enable auto-refresh
        ) as live:
            # Store live instance for auto-refresh
            self._live_instance = live

            def manual_update():
                """Manual update function for backward compatibility"""
                self._refresh_display()

            try:
                yield manual_update
            except KeyboardInterrupt:
                # Clean exit on Ctrl+C
                self._auto_refresh_enabled = False  # Disable auto-refresh during cleanup
                self.add_output("❌ Operation cancelled by user", important=True)
                self._refresh_display()
                return
            finally:
                self._auto_refresh_enabled = False  # Disable auto-refresh during cleanup
                self._refresh_display()
                self._live_instance = None


class DisplayContext:
    """Context manager for Guardian display"""

    def __init__(self, display: GuardianDisplay):
        self.display = display

    def __enter__(self):
        return self.display

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass


def launch_tui() -> GuardianDisplay:
    """Launch a new Guardian display instance"""
    return GuardianDisplay()


# Backward compatibility alias
create_rich_display = launch_tui
