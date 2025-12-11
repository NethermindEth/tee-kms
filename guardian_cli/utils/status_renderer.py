"""
Shared status rendering for Guardian CLI.
Renders Rich Panel to string for file-based display.
Includes progress utilities and background rendering.
"""

import time
import threading
from contextlib import contextmanager
from pathlib import Path
from rich.console import Console
from rich.layout import Layout
from rich.text import Text
from rich.panel import Panel
from rich.progress import Progress, TimeElapsedColumn, Task, SpinnerColumn, BarColumn, TextColumn


class ScrollingProgress(Progress):
    """
    Progress wrapper that auto-hides old tasks when exceeding max_visible.
    Maintains FIFO queue of tasks - oldest tasks scroll off when new ones are added.
    """

    def __init__(self, *args, max_visible=5, **kwargs):
        super().__init__(*args, **kwargs)
        self._task_queue = []  # Ordered list of task IDs (FIFO)
        self._max_visible = max_visible

    def add_task(self, description, start=True, total=100.0, completed=0, visible=True, **fields):
        """Add task and auto-hide oldest if exceeding max_visible."""
        task_id = super().add_task(
            description, start=start, total=total, completed=completed, visible=visible, **fields
        )
        self._task_queue.append(task_id)

        # Hide oldest tasks if we exceed max_visible
        visible_count = sum(1 for tid in self._task_queue if self.tasks[tid].visible)
        while visible_count > self._max_visible:
            # Find oldest visible task and hide it
            for tid in self._task_queue:
                if self.tasks[tid].visible:
                    self.update(tid, visible=False)
                    visible_count -= 1
                    break

        return task_id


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


@contextmanager
def guardian_tui(title, tabs_config, metrics):
    """
    Context manager for Guardian TUI setup and teardown.
    Handles all tab management, progress rendering, and cleanup automatically.

    Args:
        title: Panel title (e.g. "Guardian Unit Tests")
        tabs_config: List of tab dicts with {name, tab_index, command, args, is_main}
        metrics: TestMetrics instance with to_metrics_list() method

    Yields:
        Tuple of (pane_manager, progress) for use in test commands

    Example:
        metrics = TestMetrics()
        with guardian_tui("Unit Tests", tabs, metrics) as (mgr, prog):
            task = prog.add_task("Running tests", total=100)
            # ... run tests ...
            prog.update(task, completed=100)
    """
    from .pane_manager import TabManager

    # Cleanup old state files
    for f in ["/tmp/guardian_status.txt", "/tmp/guardian_panes.json", "/tmp/guardian_state.json"]:
        try:
            Path(f).unlink(missing_ok=True)
        except Exception:
            pass

    # Initialize tab manager
    pane_manager = TabManager()
    for tab in tabs_config:
        pane_manager.register_tab(
            name=tab["name"],
            tab_index=tab["tab_index"],
            command=tab.get("command"),
            args=tab.get("args", []),
            is_main=tab.get("is_main", False),
        )

    # Start control server for tab switching
    pane_manager.start_control_server()

    # Initialize Progress object with scrolling (max 5 visible tasks)
    progress = ScrollingProgress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=None),
        SpinnerColumn(spinner_name="dots"),
        ConciseTimeElapsedColumn(),
        expand=True,
        max_visible=5,
    )

    # Start background renderer
    stop_renderer, _ = start_background_renderer(
        title=title,
        pane_manager=pane_manager,
        progress_obj=progress,
        metrics_callback=metrics.to_metrics_list,
    )

    try:
        yield pane_manager, progress

        # Keep running so user can switch tabs
        print("\nPress Ctrl+C to exit")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    finally:
        if stop_renderer:
            stop_renderer()
