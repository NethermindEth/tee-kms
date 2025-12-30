# Integration Tests

Integration tests run on top of existing healthy clusters and verify operational behavior including key management, consensus operations, and cluster dynamics.

## Key Characteristics

- **Runs on existing clusters**: Tests use pre-initialized, healthy VM clusters
- **Uses firewall for isolation**: Network partitions and node disconnections are simulated using firewall rules rather than killing VMs
- **Fast recovery**: After tests complete, firewall rules reset and cluster returns to full health after one election cycle
- **No VM teardown**: VMs remain running between tests, reducing overhead

## Test Categories

- Healthy cluster of VMs must be running
- Guardian CLI configured and accessible
- Firewall control capabilities available
