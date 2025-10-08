import threading
import queue
import time
import signal
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Callable


class SimpleDisplay:
    """Non-interactive display that outputs directly to stdout"""
    
    def __init__(self, logger=None):
        self.logger = logger
    
    def add_output(self, line: str, important: bool = False):
        if self.logger:
            self.logger.write(line)
        print(line, flush=True)
    
    def set_current_step(self, step_name: Optional[str], step_description: Optional[str] = None):
        if step_name and step_description:
            print(f"→ {step_name}: {step_description}", flush=True)
        elif step_name:
            print(f"→ {step_name}", flush=True)
    
    def clear_current_step(self):
        pass
    
    def send_heartbeat(self):
        pass


class MessageType(Enum):
    OUTPUT_LINE = "output_line"
    STEP_CHANGE = "step_change"
    STEP_COMPLETE = "step_complete"
    ERROR = "error"
    WORK_COMPLETE = "work_complete"
    WORK_FAILED = "work_failed"
    HEARTBEAT = "heartbeat"


@dataclass
class Message:
    type: MessageType
    data: dict


class ThreadSafeDisplay:
    """Thread-safe display interface that sends messages to the TUI"""

    def __init__(self, message_queue: queue.Queue, logger=None):
        self.message_queue = message_queue
        self.logger = logger

    def add_output(self, line: str, important: bool = False):
        """Thread-safe output addition with automatic logging"""
        if self.logger:
            self.logger.write(line)

        self.message_queue.put(Message(MessageType.OUTPUT_LINE, {"line": line, "important": important}))

    def set_current_step(self, step_name: Optional[str], step_description: Optional[str] = None):
        """Thread-safe step change"""
        if step_name is None:
            self.message_queue.put(Message(MessageType.STEP_COMPLETE, {}))
        else:
            self.message_queue.put(
                Message(MessageType.STEP_CHANGE, {"step": step_name, "description": step_description or ""})
            )

    def clear_current_step(self):
        """Clear the current step"""
        self.set_current_step(None)

    def send_heartbeat(self):
        """Send a heartbeat message to keep UI responsive during long operations"""
        self.message_queue.put(Message(MessageType.HEARTBEAT, {}))


class GuardianApp:
    """Textual app that consumes messages from worker thread"""

    def __init__(self, message_queue: queue.Queue, work_complete: threading.Event, command_name: str = "Guardian CLI"):
        # ruff: noqa: E402
        from textual.app import App

        class _GuardianApp(App):
            CSS = """
            Screen {
                background: transparent;
            }
            
            #header {
                height: 3;
                border: round $primary;
                margin: 0 0 0 0;
                padding: 0 1;
                background: transparent;
            }
            
            #header-status {
                width: 70%;
            }
            
            #header-hotkeys {
                width: 30%;
                text-align: right;
            }
            
            #steps { 
                height: 8; 
                border: round $accent;
                margin: 0 0 0 0;
                padding: 1;
                background: transparent;
            }
            
            #output { 
                border: round $secondary;
                margin: 0 0 0 0;
                padding: 1;
                background: transparent;
            }
            """

            def __init__(self, outer_self):
                super().__init__()
                self.outer = outer_self

            def compose(self):
                # ruff: noqa: E402
                from textual.widgets import Static, RichLog
                from textual.containers import Vertical, Horizontal

                with Vertical():
                    with Horizontal(id="header"):
                        yield Static("", id="header-status", markup=True)
                        yield Static("q - quit guardian TUI", id="header-hotkeys", markup=True)
                    yield Static("Ready to begin...", id="steps", markup=True)
                    yield RichLog(id="output", max_lines=1000, markup=True)

            def on_mount(self):
                self.outer.on_mount(self)

            def on_key(self, event):
                self.outer.on_key(self, event)

        self.message_queue = message_queue
        self.work_complete = work_complete
        self.should_exit = False
        self.command_name = command_name
        self.start_time = time.time()
        self.app = _GuardianApp(self)

        # Display state
        self._completed_steps = []
        self._current_step = None
        self._current_desc = ""
        self._output_lines = []
        self._work_success_reported = False
        self._work_failure_reported = False

    def run(self):
        """Run the textual app"""
        return self.app.run()

    def on_mount(self, app):
        """Initialize the display when app starts"""
        app.title = "Guardian CLI"
        # Set up message processing timer (faster for smoother UI)
        app.set_interval(0.05, lambda: self.process_messages(app))
        # Set up independent UI refresh timer for uptime/spinner updates
        app.set_interval(0.1, lambda: self.refresh_display(app))
        self.refresh_display(app)

    def on_key(self, app, event):
        """Handle key presses"""
        if event.key == "ctrl+c" or event.key == "q":
            if event.key == "q":
                self.add_output_line("👋 Quit requested by user")
            else:
                self.add_output_line("❌ Operation cancelled by user")
            self.should_exit = True
            self.work_complete.set()
            app.exit()

    def process_messages(self, app):
        """Process messages from the worker thread"""
        messages_processed = 0
        max_messages_per_cycle = 10  # Prevent blocking the UI

        while messages_processed < max_messages_per_cycle:
            try:
                message = self.message_queue.get_nowait()
                self.handle_message(message, app)
                messages_processed += 1
            except queue.Empty:
                break

        # Check if work is complete - but don't auto-exit, let user quit manually
        if self.work_complete.is_set() and not self.should_exit:
            # If work completed without explicit success/failure message, mark as failed
            if not self._work_success_reported and not self._work_failure_reported:
                self.add_output_line("❌ Command completed without explicit success status - marking as failed")
                self._work_failure_reported = True

    def handle_message(self, message: Message, app):
        """Handle a single message from the worker thread"""
        if message.type == MessageType.OUTPUT_LINE:
            self.add_output_line(message.data["line"], message.data.get("important", False))

        elif message.type == MessageType.STEP_CHANGE:
            self.change_current_step(message.data["step"], message.data["description"])

        elif message.type == MessageType.STEP_COMPLETE:
            self.complete_current_step()

        elif message.type == MessageType.ERROR:
            self.add_output_line(f"❌ {message.data['error']}")

        elif message.type == MessageType.WORK_COMPLETE:
            self.add_output_line("✅ All tasks completed successfully")
            self._work_success_reported = True

        elif message.type == MessageType.WORK_FAILED:
            self.add_output_line(f"❌ Work failed: {message.data['error']}")
            self._work_failure_reported = True

        elif message.type == MessageType.HEARTBEAT:
            # Heartbeat messages don't need special handling, just ensure UI stays responsive
            pass

        # Only refresh display for non-heartbeat messages (independent timer handles regular refresh)
        if message.type != MessageType.HEARTBEAT:
            self.refresh_display(app)

    def add_output_line(self, line: str, important: bool = False):
        """Add a line to the output display"""
        if important:
            line = f"[bold]{line}[/bold]"
        self._output_lines.append(line)

    def change_current_step(self, step_name: str, step_description: str):
        """Change the current step"""
        # Complete previous step if exists
        if self._current_step:
            self._completed_steps.append((self._current_step, self._current_desc or ""))

        # Set new step
        self._current_step = step_name
        self._current_desc = step_description

        # Add to output log
        self.add_output_line(f"→ Starting: {step_name}")

    def complete_current_step(self):
        """Complete the current step"""
        if self._current_step:
            self._completed_steps.append((self._current_step, self._current_desc or ""))
            self._current_step = None
            self._current_desc = ""

    def refresh_display(self, app):
        """Refresh the display with current state"""
        try:
            # ruff: noqa: E402
            from textual.widgets import Static, RichLog

            # Update header status with command and uptime (always refresh for live uptime)
            header_status_widget = app.query_one("#header-status", Static)
            uptime = int(time.time() - self.start_time)
            uptime_str = f"{uptime // 60:02d}:{uptime % 60:02d}"
            
            # Add status indicator
            status_indicator = ""
            if self.work_complete.is_set():
                if self._work_success_reported:
                    status_indicator = " [green]✅[/green]"
                elif self._work_failure_reported:
                    status_indicator = " [red]❌[/red]"
            
            header_content = f"[bold]{self.command_name}[/bold]{status_indicator} • Uptime: [cyan]{uptime_str}[/cyan]"
            header_status_widget.update(header_content)

            # Update steps panel (always refresh for live spinner)
            steps_widget = app.query_one("#steps", Static)

            step_lines = []

            # Show completed steps (last 5)
            for step_name, step_desc in self._completed_steps[-5:]:
                step_lines.append(f"✅ [green]{step_name}[/green]: {step_desc}")

            # Show current step with animated spinner (faster animation for smoother effect)
            if self._current_step:
                spinner_chars = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
                spinner_char = spinner_chars[int(time.time() * 10) % len(spinner_chars)]
                step_lines.append(f"{spinner_char} [yellow]{self._current_step}[/yellow]: {self._current_desc}")

            if not step_lines:
                step_lines = ["[dim]Ready to begin...[/dim]"]

            steps_content = "\n".join(step_lines)
            steps_widget.update(steps_content)

            # Update output panel (only if there are new lines to avoid flicker)
            output_log = app.query_one("#output", RichLog)

            if not self._output_lines:
                if not hasattr(self, "_output_empty_shown"):
                    output_log.clear()
                    output_log.write("[dim]Waiting for output...[/dim]")
                    self._output_empty_shown = True
            else:
                # Calculate available lines for output based on terminal size
                terminal_height = app.size.height
                # Available space = terminal height - header(3) - steps(8) - borders/padding(4)
                available_output_lines = max(5, terminal_height - 3 - 8 - 4)

                # Show dynamic number of recent lines instead of hardcoded 10
                recent_lines = self._output_lines[-available_output_lines:]
                if not hasattr(self, "_last_output_lines") or self._last_output_lines != recent_lines:
                    output_log.clear()
                    for line in recent_lines:
                        output_log.write(line)
                    self._last_output_lines = recent_lines.copy()
                    if hasattr(self, "_output_empty_shown"):
                        delattr(self, "_output_empty_shown")

        except Exception as e:
            # Ignore errors during refresh to prevent crashes
            pass


class GuardianDisplay:
    """Main display class with concurrent execution support"""

    def __init__(self, logger=None, command_name="Guardian CLI"):
        self.app = None
        self.message_queue = None
        self.work_complete = None
        self.worker_thread = None
        self.work_exception = None
        self.logger = logger
        self.command_name = command_name

    @contextmanager
    def live_display(self):
        """Context manager for live display with concurrent work execution"""

        # Initialize thread-safe components
        self.message_queue = queue.Queue()
        self.work_complete = threading.Event()
        self.work_exception = None

        # Create thread-safe display interface with logger
        thread_safe_display = ThreadSafeDisplay(self.message_queue, self.logger)

        # Create the Textual app
        self.app = GuardianApp(self.message_queue, self.work_complete, self.command_name)

        # Set up signal handling
        def signal_handler(signum, frame):
            thread_safe_display.add_output("❌ Operation cancelled by user")
            self.work_complete.set()
            if self.app:
                self.app.exit()
            sys.exit(0)

        original_handler = signal.signal(signal.SIGINT, signal_handler)

        def execute_work(work_func: Callable[[ThreadSafeDisplay], None]):
            """Execute work function in a separate thread"""

            def work_wrapper():
                try:
                    work_func(thread_safe_display)
                    self.message_queue.put(Message(MessageType.WORK_COMPLETE, {}))
                except Exception as e:
                    self.work_exception = e
                    self.message_queue.put(Message(MessageType.WORK_FAILED, {"error": str(e)}))
                finally:
                    self.work_complete.set()

            # Start worker thread
            self.worker_thread = threading.Thread(target=work_wrapper, daemon=True)
            self.worker_thread.start()

        try:
            # Yield the work executor to the caller
            yield execute_work

            # Run the Textual app (blocks until work complete or user exit)
            self.app.run()

            # Wait for worker thread to complete
            if self.worker_thread and self.worker_thread.is_alive():
                self.worker_thread.join(timeout=1.0)

            # Check for work exceptions
            if self.work_exception:
                raise self.work_exception

        except KeyboardInterrupt:
            self.work_complete.set()
            raise
        finally:
            # Cleanup
            signal.signal(signal.SIGINT, original_handler)
            self.work_complete.set()


def launch_tui(logger=None, command_name="Guardian CLI") -> GuardianDisplay:
    """Launch a new Guardian display instance with optional logger and command name"""
    return GuardianDisplay(logger, command_name)


# Backward compatibility alias
create_rich_display = launch_tui
