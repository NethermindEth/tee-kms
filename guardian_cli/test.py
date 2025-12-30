import click

SOCKET_PATH = "/tmp/guardian_control.sock"


@click.group()
def test():
    pass


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def unit(no_tui):
    """Run Rust unit tests in guest VM"""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config

    require_tdx_host_ssh(load_config())
    require_tunnel()

    if no_tui:
        from guardian_cli.commands.run_unit_tests import main as run_unit_tests

        run_unit_tests(launch_tui=False)
    else:
        from .tui import launch_zellij

        launch_zellij(tab_name="unit-tests", python_module="guardian_cli.commands.run_unit_tests")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
@click.option(
    "--test",
    "-t",
    default=None,
    help="Run specific test by name (e.g., test_leader_election) or full path (e.g., tests/integration/test_file.py::test_name)",
)
def integration(no_tui, test):
    """Run integration tests with 5-node test cluster"""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config

    require_tdx_host_ssh(load_config())
    require_tunnel()

    if no_tui:
        from guardian_cli.commands.run_integration_tests import main as run_integration_tests

        raise SystemExit(run_integration_tests(launch_tui=False, test_name=test))
    else:
        from .tui import launch_zellij

        module_args = ["--test", test] if test else []
        launch_zellij(
            tab_name="integration-tests",
            python_module="guardian_cli.commands.run_integration_tests",
            module_args=module_args,
        )


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
@click.option(
    "--test",
    "-t",
    default=None,
    help="Run specific test by name (e.g., test_cluster_bootstrap) or full path (e.g., tests/bootstrap/test_file.py::test_name)",
)
def bootstrap(no_tui, test):
    """Run bootstrap tests (fresh cluster initialization)"""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config

    require_tdx_host_ssh(load_config())
    require_tunnel()

    if no_tui:
        from guardian_cli.commands.run_bootstrap_tests import main as run_bootstrap_tests

        raise SystemExit(run_bootstrap_tests(launch_tui=False, test_name=test))
    else:
        from .tui import launch_zellij

        module_args = ["--test", test] if test else []
        launch_zellij(
            tab_name="bootstrap-tests",
            python_module="guardian_cli.commands.run_bootstrap_tests",
            module_args=module_args,
        )
