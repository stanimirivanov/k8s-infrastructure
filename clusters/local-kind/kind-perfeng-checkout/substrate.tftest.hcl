variables {
  cluster_name        = "fixture-perfeng"
  https_port          = 18455
  plan_binding_sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
}

run "three_node_checkout_substrate" {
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
    error_message = "The registered API must listen on loopback and defer Node readiness to Cilium."
  }

  assert {
    condition = (
      tolist([for node in kind_cluster.baseline.node : node.role]) == tolist(["control-plane", "worker", "worker"]) &&
      tolist([for node in kind_cluster.baseline.node : node.labels.workload]) == tolist(["control-plane", "performance-generator", "sut"]) &&
      kind_cluster.baseline.node[1].labels["perfeng.io/node-type"] == "generator" &&
      kind_cluster.baseline.node[2].labels["perfeng.io/node-type"] == "sut"
    )
    error_message = "Use the reviewed Perfeng control-plane, generator and SUT roles."
  }

  assert {
    condition = (
      length(kind_cluster.baseline.node[0].extra_port_mappings) == 0 &&
      length(kind_cluster.baseline.node[1].extra_port_mappings) == 0 &&
      one(kind_cluster.baseline.node[2].extra_port_mappings).listen_address == "127.0.0.1" &&
      one(kind_cluster.baseline.node[2].extra_port_mappings).protocol == "TCP" &&
      one(kind_cluster.baseline.node[2].extra_port_mappings).host_port == 18455 &&
      one(kind_cluster.baseline.node[2].extra_port_mappings).container_port == 18455
    )
    error_message = "Only the SUT node may expose the selected port and the private listener must accept that same port."
  }
}

run "rejects_privileged_checkout_port" {
  command = plan

  variables {
    https_port = 443
  }

  expect_failures = [var.https_port]
}

run "rejects_kubelet_port" {
  command = plan

  variables {
    https_port = 10250
  }

  expect_failures = [var.https_port]
}

run "rejects_default_nodeport_range" {
  command = plan

  variables {
    https_port = 30000
  }

  expect_failures = [var.https_port]
}

run "rejects_retained_cluster_name" {
  command = plan

  variables {
    cluster_name = "perfeng-local"
  }

  expect_failures = [var.cluster_name]
}
