# Terraform on Proxmox: VMs from code

Terraform builds Proxmox VMs from a text file instead of the web UI. One `terraform apply` clones the Ubuntu 24.04 cloud-init template, sizes the VM, injects the login user and SSH key, boots it and reports its IP. The same command run again changes nothing. A change made by hand shows up as drift. `terraform destroy` followed by `terraform apply` rebuilds the VM identically in about two minutes.

The first build was a throwaway test VM (199 `tf-test`), used for the verification below. The code now manages the lab VMs as a map with `for_each`. Adding a VM is one more line in `locals.vms`. The first entry is **VM 120 `k3s-1`**, the Kubernetes node ([`kubernetes/k3s/`](../../kubernetes/k3s)).

## How it fits together

```
laptop (WSL)                          Proxmox VE 9.2 (pve-media)
terraform plan / apply  ──HTTPS:8006──▶  API, authenticated by an API token
  main.tf, variables.tf                   │
  terraform.tfvars (gitignored)           ├─ clone template 9000 → VM 199
  terraform.tfstate (gitignored)          ├─ CPU 2 / RAM 2 GB / disk 20 GB on local-lvm
                                          ├─ cloud-init: user ops + SSH key, DHCP
                                          └─ QEMU guest agent reports the IP back
```

- **Provider:** [bpg/proxmox](https://registry.terraform.io/providers/bpg/proxmox/latest). It translates the HCL into Proxmox API calls.
- **Template 9000:** an Ubuntu 24.04 cloud image with `qemu-guest-agent` baked in. Its first-boot `apt upgrade` is disabled (`ciupgrade 0`) so builds stay fast and predictable. Patching is Ansible's job.

## Access model: a least-privilege service account

Terraform never uses `root` or a person's account. It has its own user, with no password, that can only authenticate with an API token.

```bash
pveum user add terraform@pve --comment "Terraform automation"
pveum role add TerraformRole --privs "VM.Allocate VM.Audit VM.Clone VM.Config.CDROM VM.Config.CPU VM.Config.Cloudinit VM.Config.Disk VM.Config.HWType VM.Config.Memory VM.Config.Network VM.Config.Options VM.GuestAgent.Audit VM.PowerMgmt Datastore.AllocateSpace Datastore.Audit Pool.Audit Sys.Audit SDN.Use"
pveum acl modify / --users terraform@pve --roles TerraformRole
pveum user token add terraform@pve tf --privsep 0
pveum user token permissions terraform@pve tf   # verify the effective permissions
```

| Can | Cannot |
|---|---|
| Clone, create, resize, start and stop VMs | Manage users, roles or tokens |
| Allocate disk space on storage | Change the firewall or host settings (`Sys.Modify`) |
| Attach VMs to the network bridge | Reboot or shut down the host |

If the token leaked, the damage would be limited to VMs. It couldn't be used to lock out the admin or take over the host. The token secret lives in a password manager and in a `chmod 600` tfvars file that is never committed.

> On Proxmox VE 8, `VM.GuestAgent.Audit` doesn't exist yet; use `VM.Monitor` instead.

## Files

| File | Purpose | In git? |
|---|---|---|
| `main.tf` | Provider settings and the VM resource | ✅ |
| `variables.tf` | Variable declarations; the token is marked `sensitive` so it's never printed | ✅ |
| `terraform.tfvars.example` | Template for the real values | ✅ |
| `.gitignore` | Keeps state, tfvars and provider plugins out of git | ✅ |
| `terraform.tfvars` | Real endpoint, token and public key | ❌ never |
| `terraform.tfstate` | Terraform's record of what it built | ❌ never |

## Run it

```bash
cp terraform.tfvars.example terraform.tfvars && nano terraform.tfvars && chmod 600 terraform.tfvars
terraform init        # download the provider, write the lock file
terraform fmt         # tidy formatting
terraform validate    # syntax and type check, offline
terraform plan        # preview: + create, ~ change, - destroy
terraform apply       # build (asks for "yes")
```

Before the first run, test the token with the same call Terraform makes:

```bash
curl -k -H 'Authorization: PVEAPIToken=terraform@pve!tf=<secret>' https://<proxmox-ip>:8006/api2/json/version
```

Use single quotes: in double quotes bash treats `!` as history expansion. Clear the history afterwards with `history -c`.

## Verification

### 1. Built from code, reachable with the injected key

The VM came up with the `ops` user and the laptop's public key from cloud-init, on a DHCP address on the Servers VLAN. No manual setup was done inside the VM.

![SSH into the Terraform-built VM](evidence/04-ssh-into-terraform-vm.png)

### 2. Drift detection

A manual change, simulating someone editing the VM outside Terraform:

![qm set 199 --memory 4096 run by hand on the Proxmox host](evidence/03a-manual-change-qm-set.png)

The next `terraform plan` caught it and proposed putting the RAM back to the value in code (`4096 -> 2048`). The code is the source of truth, not the last person who clicked.

![terraform plan showing the memory drift](evidence/03b-terraform-plan-detects-drift.png)

The same screenshot also shows the token's effective permissions: the TerraformRole set, propagated (`*`) down the tree, and nothing else.

### 3. Destroy and rebuild

`terraform destroy` removed only what this project created; template 9000 and everything else were untouched. The open SSH session was cut ("closed by remote host"). `terraform apply` then rebuilt the VM. The rebuilt VM generated a new SSH host key, so the laptop's saved key for that IP had to be cleared with `ssh-keygen -R <ip>`. That warning is SSH working as intended: a different machine is answering at a known address.

## Troubleshooting log

| Symptom | Cause | Fix |
|---|---|---|
| `terraform apply` → `error cloning VM: received an HTTP 401 response - Reason: Authentication failed!` | The token in `terraform.tfvars` didn't match the one that worked in the curl test. The tfvars file had been typed separately. | Checked the token's shape without printing the secret (length 53, starts with `terraform@pve!tf=`, no spaces), re-entered it from the password manager, applied again. |

![401 authentication failure](evidence/02-error-401-token-typo.png)

The layered test made the fault easy to isolate. The curl test proved the token and the network path to port 8006. So a 401 from Terraform could only mean the copy Terraform was using. A permission gap would have been a `403`, and a network problem would have been a timeout.

## What I'd say about it

- **Declarative:** the file describes what should exist, and Terraform works out the API calls.
- **Idempotent:** re-running `apply` on a matching VM does nothing.
- **Drift:** manual changes show up in `plan`, and `apply` reverts them.
- **Secrets:** a least-privilege token, a `sensitive` variable, tfvars and state kept out of git.
- **Repeatable:** destroy and rebuild gives an identical VM in about two minutes.

## From one test VM to a VM map (`for_each`)

`tf-test` was a single hard-coded resource. The lab VMs are now one resource with `for_each` over a map:

```hcl
locals {
  vms = {
    "k3s-1" = { vm_id = 120, cores = 2, memory = 4096, disk = 30, ip = "192.168.20.120/24" }
  }
}
```

- The plan for that change was `1 to add, 0 to change, 1 to destroy`: the new `lab["k3s-1"]` was created and the old `test` resource (tf-test) was destroyed, because it was no longer in the code. That's why every plan gets read before `apply`.
- k3s-1 gets a **static IP** and Pi-hole DNS through cloud-init. A cluster node's address can't change under its certificates and Ingress.
- The output used to read IPs from the guest agent. Once k3s was running, the agent also reported the pod network (`10.42.0.x`), so `plan` kept showing output drift. The output now reads the IP from `locals`, and `plan` is clean.

## Next

- VM 110 Wazuh (4 vCPU / 8 GB) as one more entry in `locals.vms`
- Hand off from Terraform to Ansible for configuration (Terraform outputs the IP, Ansible patches and hardens)
- Replace `insecure = true` once the internal certificates from the reverse proxy work are in place
- Remote state with locking once more than one machine runs Terraform
