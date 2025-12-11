"""
Shared status rendering for Guardian CLI.
Renders Rich Panel to string for file-based display.
Includes progress utilities and background rendering.
"""

import time
import threading
from rich.console import Console
from rich.layout import Layout
from rich.text import Text
from rich.panel import Panel
from rich.progress import Progress, TimeElapsedColumn, Task


class ConciseTimeElapsedColumn(TimeElapsedColumn):
    """Renders time elapsed in a concise format."""

    def render(self, task: Task) -> Text:
        """Show time elapsed in concise format."""
        text = super().render(task)
        time_str = text.plain

        if time_str == "-:--:--":
            return text

        # Split the time string (format: H:MM:SS or H:M:S)
        parts = time_str.split(":")
        if len(parts) == 3:
            hours, minutes, seconds = parts

            # Format concisely: only show hours if > 0
            if int(hours) > 0:
                return Text(f"{hours}h {minutes}m {seconds}s", style="progress.elapsed")
            elif int(minutes) > 0:
                return Text(f"{minutes}m {seconds}s", style="progress.elapsed")
            else:
                return Text(f"{seconds}s", style="progress.elapsed")

        return text


def render_status_panel(title, panes, active_idx, metrics_content, progress_obj):
    """
    Render status panel to ANSI string.

    Args:
        title: Panel title (e.g. "Guardian Unit Tests")
        panes: List of pane dicts with name, spawned (from PaneManager)
        active_idx: Index of active pane
        metrics_content: List of strings (with markup) or single Rich renderable for left area
        progress_obj: Rich Progress object (persistent, stateful)

    Returns:
        ANSI-formatted string ready to write to file
    """
    # Force exact dimensions: auto-width, 6 lines content (6 + 2 border = 8 total)
    console = Console(force_terminal=True, width=None, height=6, legacy_windows=False)

    # Create main layout: top row split left/right, bottom row split left/right
    layout = Layout()
    layout.split_column(Layout(name="top", ratio=4), Layout(name="bottom", size=1))

    # TOP ROW: 2/3 left (metrics), 1/3 right (progress)
    layout["top"].split_row(Layout(name="metrics", ratio=2), Layout(name="progress", ratio=1))

    # LEFT TOP: Metrics (from caller)
    if isinstance(metrics_content, list):
        layout["top"]["metrics"].update(Text.from_markup("\n".join(metrics_content)))
    else:
        layout["top"]["metrics"].update(metrics_content)

    # RIGHT TOP: Progress
    layout["top"]["progress"].update(progress_obj)

    # BOTTOM ROW: 2/3 left (tabs), 1/3 right (help)
    layout["bottom"].split_row(Layout(name="tabs", ratio=2), Layout(name="help", ratio=1))

    # LEFT BOTTOM: Pane bar
    pane_parts = []
    for i, pane in enumerate(panes):
        pane_name = pane.get("name", f"Pane {i + 1}")
        status_indicator = "●" if pane.get("spawned", False) else "○"
        if i == active_idx:
            pane_parts.append(f"[bold cyan]{status_indicator} {pane_name} ({i + 1})[/bold cyan]")
        else:
            pane_parts.append(f"[dim]{status_indicator} {pane_name} ({i + 1})[/dim]")

    layout["bottom"]["tabs"].update(Text.from_markup(" | ".join(pane_parts)))

    # RIGHT BOTTOM: Help text
    layout["bottom"]["help"].update(Text("Ctrl+Q: Exit | Ctrl+1,2,3: Switch Tab | Ctrl+S: Scroll", style="dim"))

    # Wrap entire layout in single panel
    panel = Panel(
        layout, title=f"[bold cyan]{title}[/bold cyan]", title_align="left", border_style="cyan", padding=(0, 1)
    )

    # Render to string
    with console.capture() as capture:
        console.print(panel)

    return capture.get().rstrip("\n")


def start_background_renderer(
    title,
    pane_manager,
    progress_obj,
    metrics_callback,
    output_file="/tmp/guardian_status.txt",
    interval=0.1,
):
    """
    Start a background thread that continuously renders status to file.

    Args:
        title: Panel title (e.g. "Guardian Unit Tests")
        pane_manager: PaneManager instance for tab management
        progress_obj: Rich Progress object to display
        metrics_callback: Callable that returns list of metric strings
        output_file: Path to write rendered status
        interval: Rendering interval in seconds

    Returns:
        Tuple of (stop_callback, thread) where stop_callback() stops the renderer
    """
    renderer_running = {"value": True}

    def background_renderer():
        """Background thread that renders status to file."""
        while renderer_running["value"]:
            try:
                if pane_manager is None:
                    time.sleep(interval)
                    continue

                # Get tabs and active index from pane manager
                tabs = pane_manager.get_tabs_for_display()
                active_idx = pane_manager.get_active_tab_index()

                # Get metrics content from callback
                metrics_content = metrics_callback()

                output = render_status_panel(
                    title=title,
                    panes=tabs,
                    active_idx=active_idx,
                    metrics_content=metrics_content,
                    progress_obj=progress_obj,
                )

                with open(output_file, "w") as f:
                    f.write(output)
            except Exception:
                pass  # Ignore errors, keep rendering

            time.sleep(interval)

    # Start renderer thread
    renderer = threading.Thread(target=background_renderer, daemon=True)
    renderer.start()

    # Return stop callback and thread
    def stop_renderer():
        renderer_running["value"] = False

    return stop_renderer, renderer
