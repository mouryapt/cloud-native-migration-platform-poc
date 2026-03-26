# Cloud-Native Migration Platform POC

A proof-of-concept demonstrating enterprise-grade VM-to-Kubernetes migration infrastructure across AWS EKS and GCP GKE, featuring automated workload classification, Helm chart generation, blue/green rollback management, and comprehensive observability.

## Architecture Overview

```
cloud-native-migration-platform-poc/
├── terraform/
│   ├── aws/          # EKS cluster, VPC, IAM (3-AZ HA)
│   └── gcp/          # GKE cluster, VPC, Cloud Storage
├── ansible/
│   ├── site.yml                          # Master playbook
│   ├── inventory/hosts.yml               # Node inventory
│   └── roles/
│       ├── linux-baseline/               # CIS L1 hardening
│       ├── docker-install/               # Docker CE + daemon config
│       └── k8s-node/                     # Kubernetes node prep
├── migration/
│   ├── vm_inventory_scanner.py           # EC2 scan + workload classification
│   ├── eks_migration_planner.py          # K8s manifest + Helm chart generation
│   └── rollback_manager.py              # Blue/green cutover + auto-rollback
├── observability/
│   ├── prometheus_rules.yml              # Recording rules
│   ├── alert_rules.yml                   # Alerting rules
│   └── grafana_dashboard.json            # Pre-built dashboard
├── .github/workflows/ci.yml              # CI: test + tf validate + ansible lint
└── tests/                                # 50+ pytest tests (moto-mocked)
```

## Key Capabilities

### 1. Multi-Cloud Terraform (AWS + GCP)
- **AWS**: EKS 1.28 cluster with 3-AZ VPC, private node groups, NAT gateways, IAM roles/policies
- **GCP**: GKE cluster with private nodes, Workload Identity, VPC-native networking, Cloud Storage bucket

### 2. Ansible Automation
- **Linux Baseline**: CIS Benchmark L1 — SSH hardening, UFW firewall, kernel sysctl, auditd, fail2ban
- **Docker Install**: Docker CE with systemd cgroup driver, daemon tuning for Kubernetes compatibility
- **K8s Node Prep**: Swap disabled, kernel modules (overlay/br_netfilter), containerd, kubeadm/kubelet/kubectl

### 3. Migration Python Toolkit

#### `vm_inventory_scanner.py`
Scans EC2 instances and classifies workloads:
- **Stateless**: web/API/frontend services → Kubernetes Deployment
- **Stateful**: databases/caches/services with multiple volumes → StatefulSet + PVC
- Outputs a JSON migration plan with prioritised waves

```bash
python migration/vm_inventory_scanner.py --region eu-west-2 --output migration_plan.json
```

#### `eks_migration_planner.py`
Generates Kubernetes manifests and Helm chart stubs:
- Deployment or StatefulSet manifests per VM
- Service manifests
- PersistentVolumeClaim for stateful workloads
- Full Helm chart stub (Chart.yaml, values.yaml, templates)

```bash
python migration/eks_migration_planner.py --plan migration_plan.json --output k8s_manifests/ --namespace migration
```

#### `rollback_manager.py`
Blue/green cutover lifecycle management:
- Begin cutover (blue → green)
- Continuous health checks with configurable thresholds
- Automatic rollback on health check failure
- State persisted to JSON for audit trail

```bash
# Begin cutover
python migration/rollback_manager.py begin --service my-app --target green

# Check active slot
python migration/rollback_manager.py status --service my-app

# Manual rollback
python migration/rollback_manager.py rollback --cutover-id my-app-20240325120000 --reason "Manual rollback"
```

### 4. Observability Stack
- **Prometheus recording rules**: CPU/memory/disk node metrics, namespace pod metrics, deployment availability
- **Alert rules**: Node high CPU/memory, pod crash-looping, PVC pending, migration health degradation, EKS API latency
- **Grafana dashboard**: Cluster overview, migration workload health, node resource trends, blue/green status

### 5. CI/CD Pipeline (GitHub Actions)
- Python tests with moto AWS mocking (no real credentials required)
- `pytest --cov` coverage reporting
- Terraform `fmt` and `validate` for both AWS and GCP modules
- ansible-lint and yamllint
- Bandit security scan
- CI gate job requiring all checks to pass

## Getting Started

### Prerequisites
- Python 3.11+
- Terraform >= 1.5
- AWS CLI configured (or use moto for testing)
- kubectl + helm

### Run Tests

```bash
pip install -r requirements.txt
python -m pytest tests/ -v --tb=short
```

### Deploy AWS Infrastructure

```bash
cd terraform/aws
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

### Deploy GCP Infrastructure

```bash
cd terraform/gcp
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

### Run Ansible Playbooks

```bash
cd ansible
ansible-playbook site.yml -i inventory/hosts.yml --tags baseline
ansible-playbook site.yml -i inventory/hosts.yml --tags docker,kubernetes
```

## Test Coverage

| Test Module | Tests | What Is Covered |
|---|---|---|
| `test_vm_inventory.py` | 12 | EC2 scan, workload classification, stateless/stateful detection, migration plan |
| `test_migration_planner.py` | 12 | Manifest generation, Helm stubs, StatefulSet vs Deployment, PVC creation |
| `test_rollback_manager.py` | 12 | Cutover lifecycle, health checks, rollback state, traffic split |
| `test_terraform_modules.py` | 12 | HCL file structure validation (resources, variables, outputs) |
| `test_ansible_playbooks.py` | 12 | YAML structure validation (tasks, roles, inventory) |
| **Total** | **60** | All pass, no real cloud credentials required |

## Design Decisions

- **moto** is used for all AWS API calls in tests — no real credentials or AWS account needed
- Terraform files are validated structurally in Python tests (HCL parsed as text patterns)
- Rollback state is persisted to a JSON file for simplicity; replace with DynamoDB/Redis for production
- Helm chart stubs are intentionally minimal — they provide the scaffolding for teams to add templates

## Author

Mourya Padmanabhuni — Senior DevOps Engineer | [GitHub](https://github.com/mouryapt) | [LinkedIn](https://www.linkedin.com/in/mourya-padmanabhuni/)
