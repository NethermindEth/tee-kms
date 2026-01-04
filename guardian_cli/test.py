"""Test commands for Guardian CLI."""

import click
import sys


@click.group()
def test():
    """Run Guardian tests."""
    pass


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def unit(no_tui):
    """Run Rust unit tests in guest VM."""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config

    config = load_config()
    require_tdx_host_ssh(config)
    require_tunnel()

    if no_tui:
        from guardian_cli.commands.run_unit_tests import main

        main(launch_tui=False)
    else:
        from .tui import launch_zellij

        launch_zellij(tab_name="unit-tests", python_module="guardian_cli.commands.run_unit_tests")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
@click.option("--test", "-t", "test_name", default=None, help="Run specific test by name or path")
@click.option("--test-concurrency", "-n", default=1, type=int, help="Number of clusters to acquire (default: 1)")
def integration(no_tui, test_name, test_concurrency):
    """Run integration tests with 5-node cluster."""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config
    from guardian_cli.utils.cluster import ClusterAllocator

    config = load_config()
    require_tdx_host_ssh(config)
    require_tunnel()

    # Acquire clusters upfront
    allocator = ClusterAllocator(config)
    clusters = []
    try:
        for _ in range(test_concurrency):
            clusters.append(allocator.acquire(purpose="integration-tests"))

        cluster_ids = [c.cluster_id for c in clusters]
        cluster_ids_str = ",".join(str(cid) for cid in cluster_ids)

        if no_tui:
            from guardian_cli.commands.run_integration_tests import main

            exit_code = main(launch_tui=False, test_name=test_name, cluster_ids=cluster_ids)
            sys.exit(exit_code)
        else:
            from .tui import launch_zellij

            module_args = ["--cluster-ids", cluster_ids_str]
            if test_name:
                module_args.extend(["--test", test_name])

            launch_zellij(
                tab_name="integration-tests",
                python_module="guardian_cli.commands.run_integration_tests",
                module_args=module_args,
            )
    finally:
        # Release clusters after TUI exits or on error
        for cluster in clusters:
            allocator.release(cluster)


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
@click.option("--test", "-t", "test_name", default=None, help="Run specific test by name or path")
@click.option("--test-concurrency", "-n", default=1, type=int, help="Number of clusters to acquire (default: 1)")
def bootstrap(no_tui, test_name, test_concurrency):
    """Run bootstrap tests (fresh cluster initialization)."""
    from guardian_cli.utils import require_tdx_host_ssh, require_tunnel, load_config
    from guardian_cli.utils.cluster import ClusterAllocator

    config = load_config()
    require_tdx_host_ssh(config)
    require_tunnel()

    # Acquire clusters upfront
    allocator = ClusterAllocator(config)
    clusters = []
    try:
        for _ in range(test_concurrency):
            clusters.append(allocator.acquire(purpose="bootstrap-tests"))

        cluster_ids = [c.cluster_id for c in clusters]
        cluster_ids_str = ",".join(str(cid) for cid in cluster_ids)

        if no_tui:
            from guardian_cli.commands.run_bootstrap_tests import main

            exit_code = main(launch_tui=False, test_name=test_name, cluster_ids=cluster_ids)
            sys.exit(exit_code)
        else:
            from .tui import launch_zellij

            module_args = ["--cluster-ids", cluster_ids_str]
            if test_name:
                module_args.extend(["--test", test_name])

            launch_zellij(
                tab_name="bootstrap-tests",
                python_module="guardian_cli.commands.run_bootstrap_tests",
                module_args=module_args,
            )
    finally:
        # Release clusters after TUI exits or on error
        for cluster in clusters:
            allocator.release(cluster)
