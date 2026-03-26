"""
pytest fixtures — shared across all test modules.
Uses moto to mock AWS services so no real credentials are required.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from typing import Any, Generator

import boto3
import pytest
from moto import mock_aws


# ---------------------------------------------------------------------------
# Ensure AWS moto env vars are set before any boto3 calls
# ---------------------------------------------------------------------------

os.environ.setdefault("AWS_DEFAULT_REGION", "eu-west-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_SECURITY_TOKEN", "testing")
os.environ.setdefault("AWS_SESSION_TOKEN", "testing")


# ---------------------------------------------------------------------------
# Moto-backed EC2 fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def aws_credentials():
    """Mock AWS credentials so moto intercepts all boto3 calls."""
    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "eu-west-2"


@pytest.fixture(scope="function")
def moto_ec2(aws_credentials):
    """Start moto EC2 mock and yield a boto3 EC2 client."""
    with mock_aws():
        client = boto3.client("ec2", region_name="eu-west-2")
        yield client


@pytest.fixture(scope="function")
def populated_ec2(moto_ec2):
    """
    EC2 mock pre-populated with a mix of stateless and stateful instances.
    Returns the boto3 EC2 client plus a list of created instance IDs.
    """
    client = moto_ec2

    # Get the default VPC
    vpcs = client.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])
    vpc_id = vpcs["Vpcs"][0]["VpcId"]

    subnets = client.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])
    subnet_id = subnets["Subnets"][0]["SubnetId"]

    instance_ids = []

    # 1. Stateless web frontend
    resp = client.run_instances(
        ImageId="ami-0abcdef1234567890",
        MinCount=1,
        MaxCount=1,
        InstanceType="t3.medium",
        SubnetId=subnet_id,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "web-frontend-prod"},
                    {"Key": "Role", "Value": "web"},
                    {"Key": "Environment", "Value": "production"},
                ],
            }
        ],
    )
    instance_ids.append(resp["Instances"][0]["InstanceId"])

    # 2. Stateless API service
    resp = client.run_instances(
        ImageId="ami-0abcdef1234567890",
        MinCount=1,
        MaxCount=1,
        InstanceType="t3.large",
        SubnetId=subnet_id,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "api-gateway-prod"},
                    {"Key": "Role", "Value": "api"},
                    {"Key": "Environment", "Value": "production"},
                ],
            }
        ],
    )
    instance_ids.append(resp["Instances"][0]["InstanceId"])

    # 3. Stateful database
    resp = client.run_instances(
        ImageId="ami-0abcdef1234567890",
        MinCount=1,
        MaxCount=1,
        InstanceType="r5.large",
        SubnetId=subnet_id,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "postgres-primary"},
                    {"Key": "Role", "Value": "database"},
                    {"Key": "Environment", "Value": "production"},
                ],
            }
        ],
    )
    instance_ids.append(resp["Instances"][0]["InstanceId"])

    # 4. Stateless worker
    resp = client.run_instances(
        ImageId="ami-0abcdef1234567890",
        MinCount=1,
        MaxCount=1,
        InstanceType="c5.large",
        SubnetId=subnet_id,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "background-worker"},
                    {"Key": "Role", "Value": "worker"},
                ],
            }
        ],
    )
    instance_ids.append(resp["Instances"][0]["InstanceId"])

    # 5. Stateful cache
    resp = client.run_instances(
        ImageId="ami-0abcdef1234567890",
        MinCount=1,
        MaxCount=1,
        InstanceType="r5.xlarge",
        SubnetId=subnet_id,
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [
                    {"Key": "Name", "Value": "redis-cache"},
                    {"Key": "Role", "Value": "redis"},
                ],
            }
        ],
    )
    instance_ids.append(resp["Instances"][0]["InstanceId"])

    yield client, instance_ids


# ---------------------------------------------------------------------------
# Temp directory fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="function")
def tmp_dir():
    """Provide a temporary directory that is cleaned up after the test."""
    with tempfile.TemporaryDirectory() as d:
        yield d


# ---------------------------------------------------------------------------
# Sample VM inventory fixture (plain dict, no AWS calls)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def sample_vm_inventory() -> list[dict[str, Any]]:
    """Return a static VM inventory for tests that don't need moto."""
    return [
        {
            "instance_id": "i-0aaaa111111111111",
            "instance_type": "t3.medium",
            "state": "running",
            "private_ip": "10.0.1.10",
            "public_ip": None,
            "region": "eu-west-2",
            "availability_zone": "eu-west-2a",
            "platform": "linux",
            "tags": {"Name": "web-frontend", "Role": "web"},
            "volumes": [{"volume_id": "vol-abc", "device_name": "/dev/xvda", "size_gb": 20, "volume_type": "gp3", "encrypted": True, "iops": 3000}],
            "security_groups": ["sg-001"],
            "subnet_id": "subnet-001",
            "vpc_id": "vpc-001",
            "launch_time": "2024-01-15T10:00:00Z",
            "workload_classification": "stateless",
            "migration_priority": "high",
            "migration_complexity": "low",
            "estimated_migration_hours": 4,
            "recommended_k8s_resources": {
                "requests": {"cpu": "1", "memory": "1Gi"},
                "limits": {"cpu": "2", "memory": "2Gi"},
            },
            "migration_notes": ["Suitable for Kubernetes Deployment"],
        },
        {
            "instance_id": "i-0bbbb222222222222",
            "instance_type": "r5.large",
            "state": "running",
            "private_ip": "10.0.2.20",
            "public_ip": None,
            "region": "eu-west-2",
            "availability_zone": "eu-west-2b",
            "platform": "linux",
            "tags": {"Name": "postgres-primary", "Role": "database"},
            "volumes": [
                {"volume_id": "vol-def", "device_name": "/dev/xvda", "size_gb": 50, "volume_type": "gp3", "encrypted": True, "iops": 3000},
                {"volume_id": "vol-ghi", "device_name": "/dev/xvdb", "size_gb": 200, "volume_type": "io1", "encrypted": True, "iops": 10000},
            ],
            "security_groups": ["sg-002"],
            "subnet_id": "subnet-002",
            "vpc_id": "vpc-001",
            "launch_time": "2024-01-10T08:00:00Z",
            "workload_classification": "stateful",
            "migration_priority": "low",
            "migration_complexity": "high",
            "estimated_migration_hours": 16,
            "recommended_k8s_resources": {
                "requests": {"cpu": "2", "memory": "8Gi"},
                "limits": {"cpu": "4", "memory": "16Gi"},
            },
            "migration_notes": ["Requires PersistentVolumeClaim in Kubernetes"],
        },
        {
            "instance_id": "i-0cccc333333333333",
            "instance_type": "t3.large",
            "state": "running",
            "private_ip": "10.0.3.30",
            "public_ip": "54.1.2.3",
            "region": "eu-west-2",
            "availability_zone": "eu-west-2c",
            "platform": "linux",
            "tags": {"Name": "api-gateway", "Role": "api"},
            "volumes": [{"volume_id": "vol-jkl", "device_name": "/dev/xvda", "size_gb": 20, "volume_type": "gp3", "encrypted": True, "iops": 3000}],
            "security_groups": ["sg-003"],
            "subnet_id": "subnet-003",
            "vpc_id": "vpc-001",
            "launch_time": "2024-02-01T12:00:00Z",
            "workload_classification": "stateless",
            "migration_priority": "high",
            "migration_complexity": "low",
            "estimated_migration_hours": 4,
            "recommended_k8s_resources": {
                "requests": {"cpu": "2", "memory": "2Gi"},
                "limits": {"cpu": "4", "memory": "4Gi"},
            },
            "migration_notes": ["Suitable for Kubernetes Deployment"],
        },
    ]


@pytest.fixture(scope="function")
def sample_migration_plan(sample_vm_inventory, tmp_dir) -> str:
    """Write a sample migration plan JSON to tmp_dir and return the path."""
    plan = {
        "scan_timestamp": "2024-03-25T10:00:00Z",
        "region": "eu-west-2",
        "summary": {
            "total_vms": len(sample_vm_inventory),
            "stateless_count": 2,
            "stateful_count": 1,
            "high_priority": 2,
            "medium_priority": 0,
            "low_priority": 1,
            "estimated_total_hours": 24,
        },
        "vms": sample_vm_inventory,
        "migration_waves": [
            {"wave": 1, "description": "Stateless, high-priority", "vms": ["i-0aaaa111111111111", "i-0cccc333333333333"]},
            {"wave": 2, "description": "Stateful workloads", "vms": ["i-0bbbb222222222222"]},
        ],
        "prerequisites": ["EKS cluster provisioned", "ECR configured"],
    }
    path = os.path.join(tmp_dir, "migration_plan.json")
    with open(path, "w") as fh:
        json.dump(plan, fh)
    return path
