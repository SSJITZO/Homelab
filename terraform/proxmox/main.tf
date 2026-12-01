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

resource "proxmox_virtual_environment_vm" "test" {
  name      = "tf-test"
  node_name = "pve-media"
  vm_id     = 199

  clone {
    vm_id = 9000 # Ubuntu 24.04 cloud-init template
    full  = true
  }

  agent {
    enabled = true
  }

  cpu {
    cores = 2
    type  = "host"
  }

  memory {
    dedicated = 2048
  }

  disk {
    datastore_id = "local-lvm"
    interface    = "scsi0"
    size         = 20
  }

  network_device {
    bridge = "vmbr0"
  }

  initialization {
    datastore_id = "local-lvm"
    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }
    user_account {
      username = "ops"
      keys     = [var.ssh_public_key]
    }
  }
}

output "ip" {
  value = proxmox_virtual_environment_vm.test.ipv4_addresses
}
