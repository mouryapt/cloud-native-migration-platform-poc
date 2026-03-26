"""
Tests for Ansible YAML structure.

Reads the actual Ansible files created in this project and validates
that required keys, tasks, roles, and modules are present.
No Ansible binary required — we parse and validate YAML structure.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent
ANSIBLE_DIR = REPO_ROOT / "ansible"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_yaml(path: Path) -> Any:
    with open(path) as fh:
        return yaml.safe_load(fh)


def load_yaml_all(path: Path) -> list[Any]:
    with open(path) as fh:
        return list(yaml.safe_load_all(fh))


def task_names(tasks: list[dict]) -> list[str]:
    return [t.get("name", "") for t in tasks if isinstance(t, dict)]


def module_keys(tasks: list[dict]) -> set[str]:
    """Collect all Ansible module keys used across tasks (keys that are not 'name', 'when', etc.)."""
    meta_keys = {"name", "when", "loop", "notify", "register", "ignore_errors", "tags",
                 "changed_when", "failed_when", "become", "vars", "with_items", "block",
                 "rescue", "always", "no_log", "environment", "delegate_to", "run_once"}
    modules = set()
    for task in tasks:
        if not isinstance(task, dict):
            continue
        for key in task.keys():
            if key not in meta_keys:
                modules.add(key)
    return modules


# ---------------------------------------------------------------------------
# Tests for ansible/site.yml
# ---------------------------------------------------------------------------

class TestSitePlaybook:
    @pytest.fixture(scope="class")
    def plays(self):
        return load_yaml(ANSIBLE_DIR / "site.yml")

    def test_file_exists(self):
        assert (ANSIBLE_DIR / "site.yml").exists()

    def test_site_yml_is_a_list(self, plays):
        assert isinstance(plays, list), "site.yml should be a list of plays"

    def test_at_least_three_plays(self, plays):
        assert len(plays) >= 3

    def test_all_plays_have_hosts(self, plays):
        for play in plays:
            assert "hosts" in play, f"Play missing 'hosts': {play.get('name', '')}"

    def test_all_plays_have_name(self, plays):
        for play in plays:
            assert "name" in play, "Each play should have a 'name'"

    def test_linux_baseline_role_referenced(self, plays):
        role_names = []
        for play in plays:
            for role in play.get("roles", []):
                if isinstance(role, dict):
                    role_names.append(role.get("role", ""))
                else:
                    role_names.append(role)
        assert any("linux-baseline" in r for r in role_names)

    def test_docker_install_role_referenced(self, plays):
        role_names = []
        for play in plays:
            for role in play.get("roles", []):
                if isinstance(role, dict):
                    role_names.append(role.get("role", ""))
                else:
                    role_names.append(role)
        assert any("docker-install" in r for r in role_names)

    def test_k8s_node_role_referenced(self, plays):
        role_names = []
        for play in plays:
            for role in play.get("roles", []):
                if isinstance(role, dict):
                    role_names.append(role.get("role", ""))
                else:
                    role_names.append(role)
        assert any("k8s-node" in r for r in role_names)

    def test_k8s_nodes_host_group_referenced(self, plays):
        hosts = [play.get("hosts") for play in plays]
        assert any("k8s_nodes" in str(h) for h in hosts)


# ---------------------------------------------------------------------------
# Tests for linux-baseline role
# ---------------------------------------------------------------------------

class TestLinuxBaselineRole:
    @pytest.fixture(scope="class")
    def tasks(self):
        path = ANSIBLE_DIR / "roles" / "linux-baseline" / "tasks" / "main.yml"
        return load_yaml(path)

    def test_file_exists(self):
        assert (ANSIBLE_DIR / "roles" / "linux-baseline" / "tasks" / "main.yml").exists()

    def test_tasks_is_a_list(self, tasks):
        assert isinstance(tasks, list)

    def test_at_least_five_tasks(self, tasks):
        assert len(tasks) >= 5

    def test_ssh_hardening_task_present(self, tasks):
        names = task_names(tasks)
        assert any("ssh" in n.lower() or "sshd" in n.lower() for n in names), \
            f"No SSH hardening task found in: {names}"

    def test_sysctl_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "sysctl" in modules, f"sysctl module not found. Modules used: {modules}"

    def test_package_install_task_present(self, tasks):
        modules = module_keys(tasks)
        assert any(m in modules for m in ("package", "apt", "yum")), \
            f"No package installation module found. Modules: {modules}"

    def test_lineinfile_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "lineinfile" in modules

    def test_auditd_task_present(self, tasks):
        names_and_content = str(tasks).lower()
        assert "auditd" in names_and_content or "audit" in names_and_content


# ---------------------------------------------------------------------------
# Tests for docker-install role
# ---------------------------------------------------------------------------

class TestDockerInstallRole:
    @pytest.fixture(scope="class")
    def tasks(self):
        path = ANSIBLE_DIR / "roles" / "docker-install" / "tasks" / "main.yml"
        return load_yaml(path)

    def test_file_exists(self):
        assert (ANSIBLE_DIR / "roles" / "docker-install" / "tasks" / "main.yml").exists()

    def test_tasks_is_a_list(self, tasks):
        assert isinstance(tasks, list)

    def test_docker_daemon_config_task_present(self, tasks):
        names = task_names(tasks)
        assert any("daemon" in n.lower() or "docker" in n.lower() for n in names)

    def test_service_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "service" in modules or "systemd" in modules

    def test_copy_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "copy" in modules

    def test_old_docker_removal_task_present(self, tasks):
        content = str(tasks).lower()
        assert "docker.io" in content or "old" in content or "remove" in content


# ---------------------------------------------------------------------------
# Tests for k8s-node role
# ---------------------------------------------------------------------------

class TestK8sNodeRole:
    @pytest.fixture(scope="class")
    def tasks(self):
        path = ANSIBLE_DIR / "roles" / "k8s-node" / "tasks" / "main.yml"
        return load_yaml(path)

    def test_file_exists(self):
        assert (ANSIBLE_DIR / "roles" / "k8s-node" / "tasks" / "main.yml").exists()

    def test_swap_disabled_task_present(self, tasks):
        content = str(tasks).lower()
        assert "swap" in content

    def test_kernel_modules_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "modprobe" in modules or "copy" in modules

    def test_sysctl_task_present(self, tasks):
        modules = module_keys(tasks)
        assert "sysctl" in modules

    def test_containerd_config_task_present(self, tasks):
        content = str(tasks).lower()
        assert "containerd" in content

    def test_kubelet_task_present(self, tasks):
        content = str(tasks).lower()
        assert "kubelet" in content

    def test_kubernetes_components_installation(self, tasks):
        content = str(tasks).lower()
        assert "kubeadm" in content or "kubectl" in content


# ---------------------------------------------------------------------------
# Tests for inventory
# ---------------------------------------------------------------------------

class TestInventory:
    @pytest.fixture(scope="class")
    def inventory(self):
        return load_yaml(ANSIBLE_DIR / "inventory" / "hosts.yml")

    def test_file_exists(self):
        assert (ANSIBLE_DIR / "inventory" / "hosts.yml").exists()

    def test_inventory_has_all_group(self, inventory):
        assert "all" in inventory

    def test_all_group_has_children(self, inventory):
        assert "children" in inventory["all"]

    def test_k8s_nodes_group_present(self, inventory):
        children = inventory["all"].get("children", {})
        assert "k8s_nodes" in children

    def test_k8s_nodes_has_hosts(self, inventory):
        children = inventory["all"].get("children", {})
        k8s = children.get("k8s_nodes", {})
        assert "hosts" in k8s
        assert len(k8s["hosts"]) > 0

    def test_k8s_nodes_have_ansible_host(self, inventory):
        children = inventory["all"].get("children", {})
        hosts = children.get("k8s_nodes", {}).get("hosts", {})
        for host_name, host_vars in hosts.items():
            assert "ansible_host" in host_vars, f"Host {host_name} missing ansible_host"

    def test_global_vars_set(self, inventory):
        global_vars = inventory["all"].get("vars", {})
        assert "ansible_user" in global_vars or len(global_vars) > 0
