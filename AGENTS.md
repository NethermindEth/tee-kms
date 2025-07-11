# Agent Guidelines for TEE Guardian

## Build/Test Commands

- `cargo build` - Build all workspace crates
- `cargo test` - Run all Rust unit tests (pure logic + TDX hardware tests, shows ignored count)
- `cargo test -p attestation` - Test specific crate
- `cargo test test_name` - Run single test by name
- `uv run guardian test` - Run Python E2E tests (requires TDX hardware)
- `pytest tests/test_attestation_service.py` - Run attestation service E2E tests
- `pytest tests/test_attestation_security.py` - Run security validation tests
- Do not run cargo fmt commands. Those are handled by pre-commit hooks

## Comprehensive Testing Strategy

### **Testing Philosophy**
- **Rust Tests**: Fast, reliable, run on any hardware - focus on pure logic, algorithms, data structures, validation
- **Python Tests**: Real-world validation on TDX hardware - focus on multi-node scenarios, external services, E2E workflows
- **Security Critical**: Comprehensive input validation and security testing in Python on real hardware
- **Simplicity Focus**: Minimal test infrastructure, maximum functional coverage, readable by new developers
- **Audit-Friendly**: Rust crates contain only essential unit tests inline with source code for easy auditing

### **Rust Tests (Any Hardware)**
**Location**: `crates/*/src/` (inline with source code only)
**Purpose**: Unit tests for pure logic, data validation, serialization, algorithms

**Categories**:

1. **Pure Logic Tests** - Algorithm correctness without hardware dependencies
   ```rust
   #[test]
   fn test_pcr_to_rtmr_mapping() {
       assert_eq!(TdxAttester::pcr_to_rtmr(1), 0);
       // Tests mapping algorithm correctness
   }
   ```

2. **Data Structure & Serialization Tests** - JSON/binary serialization without hardware
   ```rust
   #[test] 
   fn test_attestation_serialization() {
       let attestation = TdxAttestation { /* mock data */ };
       let serialized = serde_json::to_string(&attestation).unwrap();
       let deserialized: TdxAttestation = serde_json::from_str(&serialized).unwrap();
       assert_eq!(deserialized.quote, attestation.quote);
   }
   ```

3. **Validation & Error Handling Tests** - Input validation and edge cases
   ```rust
   #[test]
   fn test_pad_function_edge_cases() {
       let empty_data = b"";
       let padded = pad(empty_data);
       assert_eq!(padded, [0u8; 48]);
       
       let long_data = [0xFFu8; 60];
       let padded = pad(&long_data);
       assert_eq!(&padded[..48], &[0xFFu8; 48]);
   }
   ```

4. **Hardware-Aware Tests** - Expect failure in test environment, handle gracefully
   ```rust
   #[test]
   fn test_tdx_attester_creation_without_device() {
       let result = TdxAttester::new();
       assert!(result.is_err()); // Expected in non-TDX environment
       if let Err(e) = result {
           assert!(matches!(e, AttestationError::TdxNotAvailable));
       }
   }
   
   #[test]
   fn test_quote_generation_simulation() {
       let attester = TdxAttester::default();
       let result = attester.generate_quote(&[0x42u8; 64]);
       match result {
           Ok(quote) => assert!(quote.len() > 64), // If TDX available
           Err(_) => assert!(true), // Expected in test environment
       }
   }
   ```

**Key Principles for Rust Tests**:
- ✅ All tests run on any hardware - no real TEE required
- ✅ Use mock data for TDX quotes, RTMR values, certificates
- ✅ Test algorithm correctness, data validation, serialization
- ✅ Hardware-aware tests expect failure and handle gracefully
- ✅ Comprehensive edge case and boundary testing
- ✅ **NO INTEGRATION OR E2E TESTS** - These are handled by Python tests
- ✅ Tests are inline with source code for easy auditing

### **Python Tests (TDX Hardware Required)**
**Location**: `tests/` (root level)
**Purpose**: Multi-node scenarios, external service verification, end-to-end workflows

**Structure** (Simple & Readable for New Developers):

```python
# tests/test_single_node.py - Basic functionality
def test_node_boots_and_reports_healthy():
    """Node starts successfully and reports healthy status"""
    
def test_real_tdx_quote_generation():
    """Generate real TDX quote and verify it contains expected data"""
    
def test_intel_dcap_verification():
    """Verify real TDX quote using Intel DCAP service"""
    
def test_intel_trust_authority_verification():
    """Verify real TDX quote using Intel Trust Authority"""

# tests/test_cluster_consensus.py - Multi-node scenarios
def test_3_node_key_derivation_consensus():
    """3 nodes derive same key from same inputs"""
    
def test_5_node_threshold_operations():
    """5-node cluster performs 3-of-5 threshold crypto operations"""
    
def test_certificate_authority_consensus():
    """CA operations reach consensus across cluster"""

# tests/test_failure_recovery.py - Chaos engineering  
def test_single_node_failure_recovery():
    """Cluster continues operating when 1 node fails"""
    
def test_minority_partition_tolerance():
    """Cluster survives minority network partition"""
    
def test_failed_node_rejoin():
    """Failed nodes successfully rejoin cluster"""

# tests/test_attestation_service.py - Attestation service E2E tests
def test_generate_attestation_valid_request():
    """Generate attestation with valid request on TDX hardware"""
    
def test_verify_attestation_with_real_quote():
    """Verify attestation using real TDX quote"""
    
def test_attestation_consistency():
    """Multiple attestations with same nonce have consistent RTMR values"""

# tests/test_attestation_security.py - Security validation
def test_sql_injection_prevention():
    """SQL injection attempts are properly handled"""
    
def test_rate_limiting():
    """Rate limiting enforcement"""
    
def test_malformed_json_handling():
    """Malformed JSON handling"""
```

**Python Test Design Principles**:
- ✅ **One test = One scenario** - No complex test matrices
- ✅ **Descriptive names** - `test_cluster_survives_single_node_failure()`
- ✅ **Clear setup/teardown** - Explicit VM management with `uv run guardian`
- ✅ **Minimal abstractions** - Direct HTTP calls, no complex frameworks
- ✅ **Readable assertions** - `assert response.status_code == 200`
- ✅ **Comprehensive comments** - Explain WHY we're testing each scenario

**Example Test Structure**:
```python
def test_threshold_key_recovery():
    """
    Verify that we can recover keys using threshold cryptography
    when some nodes are offline.
    
    Scenario: 5-node cluster, 2 nodes fail, 3 remaining nodes
    should still be able to perform key operations.
    """
    # 1. Start 5-node cluster
    cluster = start_cluster(nodes=5)
    
    # 2. Store a key when all nodes healthy
    key_id = store_test_key(cluster.node(0), "test-recovery-key")
    
    # 3. Stop 2 nodes (minority)
    cluster.stop_node(3)
    cluster.stop_node(4)
    
    # 4. Verify key operations still work with 3 nodes
    retrieved_key = retrieve_key(cluster.node(0), key_id)
    assert retrieved_key is not None
    
    # 5. Cleanup
    cluster.stop_all()
```

### **Test Separation Logic**

**Rust Tests Handle**:
- ✅ HTTP request/response parsing and validation
- ✅ Key derivation algorithms and cryptographic functions
- ✅ Certificate generation and validation logic
- ✅ TDX quote parsing and structure validation (with mock data)
- ✅ Consensus algorithm logic and state management
- ✅ Error handling paths and edge cases
- ✅ Configuration parsing and validation
- ✅ Data serialization/deserialization

**Python Tests Handle**:
- ✅ Real TDX hardware attestation and quote generation
- ✅ Intel DCAP/Trust Authority service integration
- ✅ Multi-VM cluster coordination and consensus
- ✅ Network failures and recovery scenarios
- ✅ End-to-end user workflows and API integration
- ✅ Security boundary validation with real services
- ✅ Chaos engineering and failure injection
- ✅ **ALL INTEGRATION AND E2E TESTING** - Moved from Rust for simplicity
- ✅ HTTP endpoint testing, CORS, security headers, rate limiting
- ✅ Input validation, injection prevention, error handling

### **Test Execution Commands**

```bash
# Rust Tests (run on any hardware - unit tests only)
cargo test                           # All Rust unit tests
cargo test -p attestation           # Specific crate tests
cargo test -p attestation-service   # Attestation service unit tests
cargo test test_pcr_to_rtmr_mapping  # Single test

# Python Tests (require TDX hardware - all integration/E2E)
uv run guardian test                 # All Python E2E tests
uv run guardian test --suite basic  # Basic functionality tests
uv run guardian test --suite consensus  # Consensus tests
uv run guardian test --suite chaos  # Chaos engineering tests
pytest tests/test_attestation_service.py  # Attestation service E2E
pytest tests/test_attestation_security.py # Security validation
uv run guardian test health          # Quick health check
```

## E2E Testing Requirements

- **NO UTILITY SCRIPTS IN .nix FILES** - JSON configs go in dev/ directory
- **Keep things simple & no redundancy** - ie, no nix check commands for determinism (handled by nix build --rebuild)
- **Minimal config lines** - Each line must be critical, defend every addition
- **Maximally readable** - Add comments only if it would confuse a senior dev
- **Less is More** - Minimize the size of the TCB whenever possible.  This repo will ONLY be run on 5th gen Xeon processors with TDX.  DO NOT add compatibility, 32bit, etc... Any features/functionality not critical to the service functionality needs to be disabled (ie, video drivers, UDP networking, ...)

