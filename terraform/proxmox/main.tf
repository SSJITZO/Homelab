terraform {
  required_version = ">= 1.6"
  required_providers {
    proxmox = {
      source = "bpg/proxmox"
    }
  }
}

provider "proxmox" {
  endpoint  = var.pm_endpoint
  api_token = var.pm_api_token
  insecure  = true # self-signed Proxmox certificate; removed once internal certs are in place
}

# One entry per VM. Adding a VM is one more line here.
locals {
  vms = {
    "k3s-1" = { vm_id = 120, cores = 2, memory = 4096, disk = 30, ip = "192.168.20.120/24" }
    "k3s-2" = { vm_id = 121, cores = 2, memory = 4096, disk = 30, ip = "192.168.20.121/24" }
  }
}

resource "proxmox_virtual_environment_vm" "lab" {
  for_each  = local.vms
  name      = each.key
  node_name = "pve-media"
  vm_id     = each.value.vm_id

  clone {
    vm_id = 9000 # Ubuntu 24.04 cloud-init template
    full  = true
  }

  agent {
    enabled = true
  }

  cpu {
    cores = each.value.cores
    type  = "host"
  }

  memory {
    dedicated = each.value.memory
  }

  disk {
    datastore_id = "local-lvm"
    interface    = "scsi0"
    size         = each.value.disk
  }

  network_device {
    bridge = "vmbr0"
  }

  initialization {
    datastore_id = "local-lvm"
    dns {
      servers = ["192.168.10.20"] # Pi-hole
    }
    ip_config {
      ipv4 {
        address = each.value.ip # static: cluster nodes need a fixed address
        gateway = "192.168.20.1"
      }
    }
    user_account {
      username = "ops"
      keys     = [var.ssh_public_key]
    }
  }
}

# Read from code, not the guest agent: once k3s runs, the agent also reports
# pod-network addresses (10.42.x), which made this output drift.
output "vm_ips" {
  value = { for name, vm in local.vms : name => vm.ip }
}
