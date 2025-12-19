import click

SOCKET_PATH = "/tmp/guardian_control.sock"


@click.group()
def test():
    pass


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def unit(no_tui):
    """Run Rust unit tests in guest VM"""
    from guardian_cli.utils import ensure_ssh_connection, load_config

    ensure_ssh_connection(load_config())

    if no_tui:
        from guardian_cli.commands.run_unit_tests import main as run_unit_tests

        run_unit_tests(launch_tui=False)
    else:
        from .tui import launch_zellij

        launch_zellij(tab_name="unit-tests", python_module="guardian_cli.commands.run_unit_tests")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def integration(no_tui):
    """Run integration tests with 5-node test cluster"""
    from guardian_cli.utils import ensure_ssh_connection, load_config

    ensure_ssh_connection(load_config())

    if no_tui:
        from guardian_cli.commands.run_integration_tests import main as run_integration_tests

        raise SystemExit(run_integration_tests(launch_tui=False))
    else:
        from .tui import launch_zellij

        launch_zellij(
            tab_name="integration-tests",
            python_module="guardian_cli.commands.run_integration_tests",
        )
