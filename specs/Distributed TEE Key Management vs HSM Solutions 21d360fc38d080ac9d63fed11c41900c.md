# Distributed TEE Key Management vs HSM Solutions

## Current HSM Limitations

Traditional HSMs create a fortress around cryptographic keys - everything depends on one physical device working perfectly forever. This creates several business risks:

**Operational Risk:** If the HSM fails, all cryptographic operations stop. Even with clustering, you're still dependent on identical hardware from one vendor.

**Vendor Lock-in:** Once you choose an HSM vendor, switching is extremely difficult and expensive. You're at their mercy for pricing, support, and product roadmap.

**Supply Chain Risk:** Recent years have shown how vulnerable hardware supply chains are to nation-state attacks and manufacturing compromises. One compromised batch of HSMs could expose your entire cryptographic infrastructure.

**Geographic Risk:** HSMs require physical access for many operations. If your data center becomes inaccessible, you may lose access to critical cryptographic functions.

# Distributed TEE System

### Core Design Principles

The new system distributes cryptographic operations across multiple Trusted Execution Environment (TEE) processors. Instead of putting all trust in one device, security comes from distribution of secrets and continuous verification of all components. The most sensitive cryptographic keys are never stored complete on any single machine. Instead, they're split into Shamir Shares that require multiple machines working together to perform any cryptographic operation using the root key

With the current state of TEE hardware, and HSM feature-sets, this distributed TEE system provides similar or better security guarantees, while being much cheaper to operate and run, more flexible, and High Availability by default.  If Flashbots makes progress with their trustless supply chain, this solution becomes dramatically more secure

### Critical System Components

**Distributed Key Management**

- Root cryptographic keys split into 5 shares using Shamir Secret Sharing.  Any 3 shares can reconstruct keys, so losing 2 shares doesn't compromise the service
- Root-Keys and top-level keys are stored via Shamir shares.  These root keys are used to derive application keys and signing keys.
- Derived keys are not split into shares, and stored in the encrypted memory of the TEE.  These keys are rotated periodically, and sealed to disk using processor-specific keys
    - If processor dies, these keys all need to be regenerated via Shamir ceremony to unlock root keys
    - This enables efficient singing and key-derivation, while reducing the impact if a TEE is compromised

**Node & Network Security**

- Verification & remote attestation that all nodes are valid TEEs w/ trusted software stack
- Automatic removal of any compromised nodes from the network
- Key rotation if any security anomaly is detected

**Software Transparency**

- All software built using reproducible builds that can be independently verified
- Open-source cryptographic implementation in Rust for maximum security
- No proprietary firmware or hidden functionality
- First-class auditability, and extensibility

## Security Advantages Over Traditional HSMs

### Elimination of Single Points of Failure

Traditional HSMs create a single target that, if compromised, exposes all cryptographic material.

A distributed system requires attackers to simultaneously compromise at least 3 out of 5 TEEs in different locations to expose the root key & top-level keys.  Compromising a single TEE will only expose hierarchical keys that are regenerated periodically, limiting impact.

### Supply Chain Security

Traditional HSMs require trusting one vendor's entire supply chain and manufacturing process, firmware, drivers, chip-designs, etc.

A decentralized TEE network can be run ontop of multiple hardware implementations (AMD SEV & Intel TDX), as well as multiple generations of these processors.  Distributing the nodes in this way reduces the risk of a compromised supply-chain impacting services.  And if there is a significant impact in a specific generation or manufacturing of TEEs, this system is much easier and cheaper to upgrade or migrate

While supply chain security is an extraordinarily complex unsolved problem, this solution has less single points of failure, and allows for higher levels of redundancy.  The operational simplicity is also substantial.  Nodes in this system can be run inside of a firecracker microVM, which dramatically reduces the cost for 5 nines availability hosting, while still maintaining good security properties

## Operational and Business Advantages

### High Availability and Business Continuity

The system continues operating even if multiple nodes fail:

- Loss of 2 out of 5 systems doesn't affect operations
- New systems can join the network using standard server hardware
- No dependency on specific hardware vendors for replacement parts
- Geographic distribution protects against data center outages

### Cost and Vendor Management

The system can operate with any TEE-capable processors, reducing vendor lock-in, and potentially substantial cost savings

Standard server hardware means faster procurement, easier maintenance, and broader vendor ecosystem.

Software-defined security enables rapid adaptation to new cryptographic standards without hardware replacement.

### Regulatory and Compliance Benefits

**Enhanced Auditability:** All software can be independently verified through reproducible builds, providing greater transparency than proprietary HSM firmware.

**Multi-Jurisdiction Compliance:** Geographic distribution enables compliance with various regulatory requirements simultaneously.

**Regulatory Future-Proofing:** Software-based implementation enables rapid adaptation to new compliance requirements and cryptographic algorithms/advances