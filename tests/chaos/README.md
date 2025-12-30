# Chaos Tests

Chaos tests stress-test system resilience by injecting real infrastructure failures including VM kills, network outages, and simulated disasters. These tests monitor liveness and consistency metrics while inducing chaos.

## Key Characteristics

- **Actually kills VMs**: Uses real VM termination, not firewall simulation
- **Long-running**: Tests typically run for 5-10+ minutes
- **Monitors liveness**: Focuses on whether cluster survives and maintains availability
- **Combines faults**: Multiple concurrent failure types (crashes + partitions + latency)
- **Real infrastructure**: Tests actual recovery from catastrophic failures

