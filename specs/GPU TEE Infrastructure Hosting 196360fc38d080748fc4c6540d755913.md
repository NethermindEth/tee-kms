# GPU/TEE Infrastructure Hosting

Status: Planning
Owner: Mateusz Jędrzejewski
Dates: May 7, 2025
Access Scope: Angkor Platform
Angkor Internal Teams: Core Platform Services (https://www.notion.so/Core-Platform-Services-3bc7b3f2c252481b9837037bfc0594f4?pvs=21)
Assignee: Eli Barbieri, Xiaowei Fan, Mario Apra
Billing Code: https://www.notion.so/1ec360fc38d08060ab08ee1f2a3dae83
Groups: https://www.notion.so/ee7ba113aee9481c9cb32a74a8ebce83
ID: ANG-PROJ-180
Platform Project Code: angproj180
Parent project: Multi-Cloud platform (https://www.notion.so/Multi-Cloud-platform-f3885d3483a0481f85aa84de6cd123a8?pvs=21)
Revenue source: No
Summary: The project aims to host a TEE compute platform with K8s orchestration, focusing on secure key management and redundancy. It proposes a distributed key management system using microVMs and emphasizes the commercialization of managed services, including a fully managed Postgres database with robust recovery features.
💡 Projects: GPU/TEE Infrastructure Hosting (https://www.notion.so/GPU-TEE-Infrastructure-Hosting-1ec360fc38d080d4af28f383e7c17485?pvs=21)
Bus Factor: 3
Created time: February 10, 2025 2:34 AM
Partner: Internal

## About this project

- Host a TEE compute platform on bare-metal with full-featured K8s Orchestration (auto-scaling, declarative resources, etc…)
- Build up the underlying infrastructure, tooling, and tech to easily add different TEE compute in the future (Nvidia Hopper TEEs, ARM Trustzone, etc)
- Production-Grade redundancy, failover, availability, and disaster-recovery.

## The Core Issue

Running a non-trivial workload inside of a TEE requires a few things:

1. Attest & Verify that a processor is a valid unit produced by Intel/AMD
2. Measure the loaded firmware, kernel, OS & system software at boot, then Attest & Verify
3. get/use keys to encrypt storage to write to disk, certificates for Attested TLS, etc

There is pretty good tooling for the first 2 tasks, but the third is a major gap.  Any robust TEE deployment will need a way to persist state between reboots and across different processors.  Many use-cases will also require the ability to create a verified and secure network connection between other TEEs.

This is also a difficult problem for enterprises, typically being solved using dedicated PCIe security cards called HSMs (Hardware Security Modules).  However, these need to be deployed in secure data-center cages on on-premises racks, which is at-odds with the decentralized ethos of crypto, and adds significant operational complexity and cost.  Backups and redundancy are also human-centric processes, and get complex and expensive quickly.

Using TEEs and cryptography from the 1980’s, we can built a system which matches or exceeds the security assumptions of a physical HSM deployment, while also providing high-availability and sophisticated disaster-recovery capabilities

### Distributed TEE Key Management

Using the following model, a robust system can be constructed

- Nodes in the network run inside of a barebones firecracker-vm (microVM solution developed by AWS & open sourced).  This allows other nodes to fully measure and verify the hardware and software stack before distributing key material to new nodes
- Before allowing a new node to join, there will be a full remote-attestation where all of the nodes verify the hardware and software of the incoming node.  This allows efficient and simple bootstrapping
- All keys are hierarchically derived from the root key.  This root key is shamir-sharded, and the full copy of the key doesn’t exist on any of the nodes.  As new nodes join, the root-key is recovered and then re-sharded to match the number of nodes

This is also a very extensible system.  If we are able to reliably & trustlessly add new nodes, we can utilize the general-purposed compute inside of the TEE and leverage the existing trust model.  This can be used to generate/provision/rotate arbitrary keys, power other services, or act as a distributed Certificate Authority *(this enables aTLS quite elegantly)*

This also has a huge amount of future flexibility.  This could be properly decentralized by using a high-bond validator set, perhaps through an EigenLayer AVS, etc.  This is also not just appealing for crypto-centric workloads… Cloud-service providers are investing in managed confidential compute, and this solution is very competitive with existing HSM-backed designs for managing keys, and also can be extended to act as a certificate authority and more

### Confidential Containers (CoCo)

Confidential Containers is the underlying runtime for all Kubernetes Pods.  CoCo is an extension on top of Kata Containers, which is an established solution for running each k8s pod inside of its own virtual machine.  CoCo extends Kata by adding hardware attestation, key management, and software launch measurements.  These extensions allow the k8s cluster to treat all underlying workloads identically, while leveraging TEEs in the backend.

CoCo builds out the full attestation pipeline, and provides implementations for attestation, key management, image encryption, and kata-containers shims.  The critical piece of infrastructure that CoCo needs is a trustless & secure KBS (Key Broker Service).  The reference KBS implementation inside of CoCo runs on non-tee pods in a restricted K8s namespace called `coco-trustee`.  This makes all confidential workloads vulnerable, since a malicious kubernetes operator is able to manipulate the KBS and replace it with a pod that doesn’t perform the required verification of the CPU authenticity cert-chain.  By running this KBS outside of the cluster entirely, and requiring certificates that are signed by the root-key of the KBS, this attack vector is completely removed

### Commercialization

This platform fundamentally provides TEE Compute, bundled with ingress networking and load balancing, alongside abstractions for persistent storage volumes and application management. This can be a good option for applications that are currently on Phala cloud and want to scale dynamically, as well as traditional secure on-prem k8s workloads that are not crypto related at all.

There are also substantial opportunities to build managed products on top of this platform and sell these managed services. 

- CloudNativePG could be deployed on this network, and we could sell a fully managed Postgres database where all data is encrypted at rest, in transit, and during use.  CloudNativePG deployments also have very robust RPO (recovery point objective) and RTO (recovery time objective) and PITR (point in time recovery) characteristics.  This could be a really good option for dapps that need a stateful backend, while still allowing a DAO to rollback the DB state to predetermined points in time via governance decisions.

On top of these options, the distributed key management service can also be a product.  It will be open-sourced, but we could use a commercial-use limiting liscense, or sell consulting/support to enterprise customers *(a fully managed deployment of this solution would be substantially cheaper than HSM-based solutions).*

### Development

This effort can be efficiently broken into a few totally separate tracks:

**Extend Bare-Metal K8s Code & Config**

- Move node configs in cluster to CPUs that support SEV-SNP or TDX (if nessecary)
- Install CoCo/Kata-Containers into clusters & Configure

**Implement Distributed Key Management**

- Implement the required boot chain and implement Remote Attestation
- Implement Shamir sharing protocol (used for root key, root certificate)

**Implement Additional K8s Operators**

- Phase in new k8s operators/resources… Start with encrypted storage
- Add in Nebula Mesh networking, blockchain tx signing, etc…

---

## Project Components

- Bare-Metal K8s cluster & Platform Ops

[Confidential Containers Runtime](https://www.notion.so/Confidential-Containers-Runtime-21c360fc38d080738e85d4e3c2fb0e0a?pvs=21)

[(NAME PENDING) — TEE Verification Service](https://www.notion.so/NAME-PENDING-TEE-Verification-Service-21c360fc38d08072980fc1f059b9377d?pvs=21)

### Technical Specifications

[(NAME PENDING) — Distributed Certificate Authority](https://www.notion.so/NAME-PENDING-Distributed-Certificate-Authority-21f360fc38d08057a0f5eee5c0ffe07c?pvs=21)

### Threat Modeling

[Distributed TEE Key Management vs HSM Solutions](https://www.notion.so/Distributed-TEE-Key-Management-vs-HSM-Solutions-21d360fc38d080ac9d63fed11c41900c?pvs=21)

---

## Project tasks

[Tasks](GPU%20TEE%20Infrastructure%20Hosting%20196360fc38d080748fc4c6540d755913/Tasks%20196360fc38d0800398b4d91f181cf655.csv)