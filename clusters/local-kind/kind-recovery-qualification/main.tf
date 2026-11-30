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
    condition     = can(regex("^[a-z]([a-z0-9-]{0,47}[a-z0-9])?$", var.cluster_name))
    error_message = "Use a lowercase cluster name of at most 49 characters, beginning with a letter and ending with a letter or digit."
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

variable "consumer" {
  type        = string
  description = "Reviewed consumer label for capability and workload placement."

  validation {
    condition = (
      length(var.consumer) >= 2 && length(var.consumer) <= 32 &&
      can(regex("^[a-z][a-z0-9]*(-[a-z0-9]+)*$", var.consumer)) &&
      !contains(["perfeng", "perfeng-local"], var.consumer)
    )
    error_message = "Use a non-reserved lowercase consumer slug of 2 to 32 characters."
  }
}

variable "https_port" {
  type        = number
  description = "Reviewed host loopback port for the qualification Gateway."

  validation {
    condition     = var.https_port >= 1024 && var.https_port <= 65535 && floor(var.https_port) == var.https_port
    error_message = "Use an unprivileged TCP port from 1024 through 65535."
  }
}

variable "audit_policy_path" {
  type        = string
  description = "Private path to the exact reviewed audit policy on the Docker host."

  validation {
    condition     = can(regex("^/.+/audit-policy[.][a-f0-9]{64}[.]json$", var.audit_policy_path))
    error_message = "Use the absolute, content-addressed policy path from the registered plan."
  }
}

locals {
  audit_policy = "/etc/kubernetes/qualification-audit-policy.json"
  audit_logs   = "/var/log/qualification-audit"
}

resource "kind_cluster" "baseline" {
  name       = var.cluster_name
  node_image = "kindest/node:v1.35.0@sha256:452d707d4862f52530247495d180205e029056831160e22870e37e3f6c1ac31f"
  # Both kind and its provider wait for Node readiness, which requires Cilium.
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
      "k8s-infrastructure.io/consumer" = var.consumer
      "k8s-infrastructure.io/role"     = "control-plane"
    }

    extra_mounts {
      container_path = local.audit_policy
      host_path      = var.audit_policy_path
      read_only      = true
    }

    kubeadm_config_patches = [yamlencode({
      kind = "ClusterConfiguration"
      apiServer = {
        extraArgs = {
          audit-policy-file   = local.audit_policy
          audit-log-path      = "${local.audit_logs}/audit.log"
          audit-log-format    = "json"
          audit-log-mode      = "blocking-strict"
          audit-log-maxage    = "1"
          audit-log-maxbackup = "4"
          audit-log-maxsize   = "16"
        }
        extraVolumes = [
          {
            name      = "qualification-audit-policy"
            hostPath  = local.audit_policy
            mountPath = local.audit_policy
            pathType  = "File"
            readOnly  = true
          },
          {
            name      = "qualification-audit-log"
            hostPath  = local.audit_logs
            mountPath = local.audit_logs
            pathType  = "DirectoryOrCreate"
          },
        ]
      }
    })]
  }

  node {
    role = "worker"
    labels = {
      "k8s-infrastructure.io/consumer" = var.consumer
      "k8s-infrastructure.io/role"     = "worker"
    }

    extra_port_mappings {
      container_port = 8443
      host_port      = var.https_port
      listen_address = "127.0.0.1"
      protocol       = "TCP"
    }
  }
}
