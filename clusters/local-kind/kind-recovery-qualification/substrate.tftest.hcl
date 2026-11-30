variables {
  cluster_name        = "fixture-recovery"
  consumer            = "qual-recovery"
  https_port          = 18453
  plan_binding_sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  audit_policy_path   = "/private/registry/audit-policy.bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.json"
}

run "disposable_recovery_substrate" {
  command = plan

  plan_options {
    refresh = false
  }

  assert {
    condition = (
      kind_cluster.baseline.networking.api_server_address == "127.0.0.1" &&
      kind_cluster.baseline.networking.disable_default_cni &&
      kind_cluster.baseline.networking.kube_proxy_mode == "none" &&
      kind_cluster.baseline.wait_for_ready == 0 &&
      !kind_cluster.baseline.wait_for_nodes_ready
    )
    error_message = "The Cilium target must expose only the loopback API and defer node readiness."
  }

  assert {
    condition = alltrue([
      for node in kind_cluster.baseline.node :
      node.labels["k8s-infrastructure.io/consumer"] == "qual-recovery" &&
      node.labels["k8s-infrastructure.io/role"] == node.role
    ]) && tolist([for node in kind_cluster.baseline.node : node.role]) == tolist(["control-plane", "worker"])
    error_message = "The registered control plane and worker must support exact consumer placement."
  }

  assert {
    condition = (
      one(kind_cluster.baseline.node[0].extra_mounts).host_path == var.audit_policy_path &&
      one(kind_cluster.baseline.node[0].extra_mounts).read_only &&
      length(kind_cluster.baseline.node[1].extra_mounts) == 0
    )
    error_message = "Only the control plane may mount the exact read-only audit policy."
  }

  assert {
    condition = (
      length(kind_cluster.baseline.node[0].extra_port_mappings) == 0 &&
      one(kind_cluster.baseline.node[1].extra_port_mappings).listen_address == "127.0.0.1" &&
      one(kind_cluster.baseline.node[1].extra_port_mappings).protocol == "TCP" &&
      one(kind_cluster.baseline.node[1].extra_port_mappings).host_port == 18453 &&
      one(kind_cluster.baseline.node[1].extra_port_mappings).container_port == 8443
    )
    error_message = "Only the worker may publish the reviewed Gateway listener over loopback TCP."
  }

  assert {
    condition = (
      yamldecode(one(kind_cluster.baseline.node[0].kubeadm_config_patches)).kind == "ClusterConfiguration" &&
      yamldecode(one(kind_cluster.baseline.node[0].kubeadm_config_patches)).apiServer.extraArgs.audit-policy-file == one(kind_cluster.baseline.node[0].extra_mounts).container_path &&
      yamldecode(one(kind_cluster.baseline.node[0].kubeadm_config_patches)).apiServer.extraArgs.audit-log-path == "/var/log/qualification-audit/audit.log" &&
      yamldecode(one(kind_cluster.baseline.node[0].kubeadm_config_patches)).apiServer.extraArgs.audit-log-mode == "blocking-strict"
    )
    error_message = "The API server must audit using the mounted policy and its private local log."
  }
}

run "rejects_invalid_qualification_port" {
  command = plan

  variables {
    https_port = 80
  }

  expect_failures = [var.https_port]
}
