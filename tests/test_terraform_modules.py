"""
Tests for Terraform HCL file structure.

These tests read the actual .tf files created in this project and validate
that required Terraform blocks, resource types, variables, and outputs are present.
No Terraform binary is required — we validate the HCL source text directly.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

# Resolve paths relative to the repo root (two levels up from tests/)
REPO_ROOT = Path(__file__).parent.parent
AWS_TF_DIR = REPO_ROOT / "terraform" / "aws"
GCP_TF_DIR = REPO_ROOT / "terraform" / "gcp"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def read_tf(path: Path) -> str:
    with open(path) as fh:
        return fh.read()


def assert_block_present(content: str, block_type: str, name: str | None = None):
    """Assert a Terraform block (resource/variable/output) is present."""
    if name:
        pattern = rf'{block_type}\s+"[^"]*"\s+"[^"]*"'
        # For resource blocks: resource "type" "name"
        # More flexible check:
        assert re.search(rf'{block_type}\s+', content), \
            f"Block type '{block_type}' not found in file"
    else:
        assert block_type in content, f"'{block_type}' not found in Terraform file"


# ---------------------------------------------------------------------------
# AWS Terraform tests
# ---------------------------------------------------------------------------

class TestAWSTerraformMain:
    @pytest.fixture(scope="class")
    def main_tf(self):
        return read_tf(AWS_TF_DIR / "main.tf")

    def test_file_exists(self):
        assert (AWS_TF_DIR / "main.tf").exists()

    def test_terraform_block_present(self, main_tf):
        assert "terraform {" in main_tf

    def test_required_version_present(self, main_tf):
        assert "required_version" in main_tf

    def test_aws_provider_present(self, main_tf):
        assert 'provider "aws"' in main_tf

    def test_vpc_resource_present(self, main_tf):
        assert 'resource "aws_vpc"' in main_tf

    def test_eks_cluster_resource_present(self, main_tf):
        assert 'resource "aws_eks_cluster"' in main_tf

    def test_eks_node_group_resource_present(self, main_tf):
        assert 'resource "aws_eks_node_group"' in main_tf

    def test_iam_role_for_cluster_present(self, main_tf):
        assert 'resource "aws_iam_role"' in main_tf

    def test_public_subnets_present(self, main_tf):
        assert 'resource "aws_subnet"' in main_tf

    def test_nat_gateway_present(self, main_tf):
        assert 'resource "aws_nat_gateway"' in main_tf

    def test_internet_gateway_present(self, main_tf):
        assert 'resource "aws_internet_gateway"' in main_tf

    def test_iam_policy_attachments_present(self, main_tf):
        assert 'resource "aws_iam_role_policy_attachment"' in main_tf

    def test_security_group_present(self, main_tf):
        assert 'resource "aws_security_group"' in main_tf


class TestAWSTerraformVariables:
    @pytest.fixture(scope="class")
    def variables_tf(self):
        return read_tf(AWS_TF_DIR / "variables.tf")

    def test_file_exists(self):
        assert (AWS_TF_DIR / "variables.tf").exists()

    def test_cluster_name_variable_present(self, variables_tf):
        assert '"cluster_name"' in variables_tf

    def test_aws_region_variable_present(self, variables_tf):
        assert '"aws_region"' in variables_tf

    def test_kubernetes_version_variable_present(self, variables_tf):
        assert '"kubernetes_version"' in variables_tf

    def test_environment_variable_present(self, variables_tf):
        assert '"environment"' in variables_tf

    def test_vpc_cidr_variable_present(self, variables_tf):
        assert '"vpc_cidr"' in variables_tf

    def test_node_instance_types_variable_present(self, variables_tf):
        assert '"node_instance_types"' in variables_tf

    def test_scaling_variables_present(self, variables_tf):
        assert '"node_desired_capacity"' in variables_tf
        assert '"node_min_capacity"' in variables_tf
        assert '"node_max_capacity"' in variables_tf


class TestAWSTerraformOutputs:
    @pytest.fixture(scope="class")
    def outputs_tf(self):
        return read_tf(AWS_TF_DIR / "outputs.tf")

    def test_file_exists(self):
        assert (AWS_TF_DIR / "outputs.tf").exists()

    def test_cluster_endpoint_output(self, outputs_tf):
        assert '"cluster_endpoint"' in outputs_tf

    def test_cluster_name_output(self, outputs_tf):
        assert '"cluster_name"' in outputs_tf

    def test_vpc_id_output(self, outputs_tf):
        assert '"vpc_id"' in outputs_tf

    def test_node_group_arn_output(self, outputs_tf):
        assert '"node_group_arn"' in outputs_tf

    def test_kubeconfig_command_output(self, outputs_tf):
        assert '"kubeconfig_command"' in outputs_tf


# ---------------------------------------------------------------------------
# GCP Terraform tests
# ---------------------------------------------------------------------------

class TestGCPTerraformMain:
    @pytest.fixture(scope="class")
    def main_tf(self):
        return read_tf(GCP_TF_DIR / "main.tf")

    def test_file_exists(self):
        assert (GCP_TF_DIR / "main.tf").exists()

    def test_google_provider_present(self, main_tf):
        assert 'provider "google"' in main_tf

    def test_gke_cluster_resource_present(self, main_tf):
        assert 'resource "google_container_cluster"' in main_tf

    def test_gke_node_pool_present(self, main_tf):
        assert 'resource "google_container_node_pool"' in main_tf

    def test_vpc_network_present(self, main_tf):
        assert 'resource "google_compute_network"' in main_tf

    def test_subnet_present(self, main_tf):
        assert 'resource "google_compute_subnetwork"' in main_tf

    def test_storage_bucket_present(self, main_tf):
        assert 'resource "google_storage_bucket"' in main_tf

    def test_nat_gateway_present(self, main_tf):
        assert 'resource "google_compute_router_nat"' in main_tf

    def test_firewall_rule_present(self, main_tf):
        assert 'resource "google_compute_firewall"' in main_tf

    def test_workload_identity_configured(self, main_tf):
        assert "workload_identity_config" in main_tf


class TestGCPTerraformVariables:
    @pytest.fixture(scope="class")
    def variables_tf(self):
        return read_tf(GCP_TF_DIR / "variables.tf")

    def test_project_id_variable(self, variables_tf):
        assert '"project_id"' in variables_tf

    def test_region_variable(self, variables_tf):
        assert '"region"' in variables_tf

    def test_cluster_name_variable(self, variables_tf):
        assert '"cluster_name"' in variables_tf

    def test_node_machine_type_variable(self, variables_tf):
        assert '"node_machine_type"' in variables_tf

    def test_storage_location_variable(self, variables_tf):
        assert '"storage_location"' in variables_tf


class TestGCPTerraformOutputs:
    @pytest.fixture(scope="class")
    def outputs_tf(self):
        return read_tf(GCP_TF_DIR / "outputs.tf")

    def test_cluster_endpoint_output(self, outputs_tf):
        assert '"cluster_endpoint"' in outputs_tf

    def test_migration_bucket_output(self, outputs_tf):
        assert '"migration_bucket_name"' in outputs_tf

    def test_kubeconfig_command_output(self, outputs_tf):
        assert '"kubeconfig_command"' in outputs_tf

    def test_workload_identity_output(self, outputs_tf):
        assert '"workload_identity_pool"' in outputs_tf
