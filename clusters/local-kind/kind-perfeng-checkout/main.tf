terraform {
  required_version = "= 1.13.10"

  backend "local" {}

  required_providers {
    kind = {
      source  = "registry.terraform.io/elioseverojunior/kind"
      version = "= 0.0.4"
    }
  }
}

variable "cluster_name" {
  type = string

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$", var.cluster_name)) && var.cluster_name != "perfeng-local"
    error_message = "Use a new lowercase cluster name of at most 49 characters. The retained perfeng-local name is reserved."
  }
}

variable "plan_binding_sha256" {
  type        = string
  description = "Digest of the reviewed target and source binding saved with the plan."

  validation {
    condition     = can(regex("^[a-f0-9]{64}$", var.plan_binding_sha256))
    error_message = "Use the SHA-256 of the plan binding record."
  }
}

variable "https_port" {
  type        = number
  description = "Reviewed HTTPS listener port, shared by the host and in-cluster URL."

  # Leave the pinned node and Cilium listeners below this band and default NodePorts above it.
  validation {
    condition     = var.https_port >= 11000 && var.https_port <= 29999 && floor(var.https_port) == var.https_port
    error_message = "Use a checkout HTTPS TCP port from 11000 through 29999."
  }
}

resource "kind_cluster" "baseline" {
  name       = var.cluster_name
  node_image = "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
  # The registered lifecycle records the API identity before Cilium makes nodes Ready.
  wait_for_ready       = 0
  wait_for_nodes_ready = false

  networking {
    api_server_address  = "127.0.0.1"
    disable_default_cni = true
    kube_proxy_mode     = "none"
  }

  node {
    role = "control-plane"
    labels = {
      "workload"                       = "control-plane"
      "k8s-infrastructure.io/consumer" = "perfeng-checkout"
      "k8s-infrastructure.io/role"     = "control-plane"
    }
  }

  node {
    role = "worker"
    labels = {
      "workload"                       = "performance-generator"
      "perfeng.io/node-type"           = "generator"
      "k8s-infrastructure.io/consumer" = "perfeng-checkout"
      "k8s-infrastructure.io/role"     = "worker"
    }
  }

  node {
    role = "worker"
    labels = {
      "workload"                       = "sut"
      "perfeng.io/node-type"           = "sut"
      "k8s-infrastructure.io/consumer" = "perfeng-checkout"
      "k8s-infrastructure.io/role"     = "worker"
    }

    extra_port_mappings {
      container_port = var.https_port
      host_port      = var.https_port
      listen_address = "127.0.0.1"
      protocol       = "TCP"
    }
  }
}
