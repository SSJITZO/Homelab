# Kubernetes (k3s) on a Terraform-built VM

A single-node Kubernetes cluster running on Proxmox VM 120 `k3s-1`, which Terraform builds from code ([`terraform/proxmox/`](../../terraform/proxmox)). On it: a 3-replica demo app behind a Service and an Ingress, with load balancing, self-healing and scaling each tested and captured.

**Why k3s:** it's a certified Kubernetes distribution packaged as one binary. It fits a 2 vCPU / 4 GB VM and still ships the parts a real cluster has: CoreDNS, the Traefik Ingress controller, metrics-server and a storage provisioner. The `kubectl` workflow and the YAML are the same as on any other Kubernetes.

## How it fits together

```
Terraform (laptop, WSL) ──▶ Proxmox API ──▶ VM 120 k3s-1  192.168.20.120 (static, Servers VLAN)
                                               └─ k3s v1.37.2  (control plane + worker on one node)

client ──HTTP :80──▶ Traefik (Ingress) ──▶ Service "hello" ──▶ pod 1 / pod 2 / pod 3
```

| Layer | Tool | What it owns |
|---|---|---|
| Infrastructure | Terraform | The VM: CPU, RAM, disk, static IP, login key |
| Platform | k3s | The cluster: API server, scheduler, networking, Ingress |
| Application | `hello.yaml` | The desired state: 3 replicas, a stable Service, a routing rule |

## Install

On the VM after Terraform built it:

```bash
sudo apt update && sudo apt -y full-upgrade
[ -f /var/run/reboot-required ] && sudo reboot

curl -sfL https://get.k3s.io -o k3s-install.sh   # download first, read it, then run it
head -40 k3s-install.sh
sudo sh k3s-install.sh

mkdir -p ~/.kube
sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config  # kubeconfig = cluster admin credential
sudo chown ops:ops ~/.kube/config && chmod 600 ~/.kube/config
echo 'export KUBECONFIG=~/.kube/config' >> ~/.bashrc && source ~/.bashrc

kubectl get nodes
kubectl get pods -A
```

- The installer is saved and read before it runs, instead of being piped from `curl` straight into a root shell.
- The kubeconfig grants full control of the cluster, so it's treated like a password: owner-only permissions, never committed.

![k3s-1 Ready, system pods running](evidence/02-k3s-node-ready-system-pods.png)

`helm-install-*` pods ending as `Completed` are one-time setup jobs. The Traefik job restarted once on first boot because it ran before its CRDs existed, then succeeded.

The VM itself, from `terraform apply`:

![terraform apply creating k3s-1](evidence/01-terraform-apply-k3s-vm.png)

## The app ([`hello.yaml`](./hello.yaml))

| Object | Job |
|---|---|
| **Deployment** | Keep 3 copies of the app running. CPU and memory **requests** tell the scheduler what each pod needs; **limits** cap what it can take. |
| **Service** | One stable address for a changing set of pods, found by label (`app: hello`), with traffic load-balanced across them. |
| **Ingress** | A routing rule for Traefik: HTTP to `/` goes to the `hello` Service. |

```bash
kubectl apply -f hello.yaml
kubectl get pods -o wide
```

## Verification

### Load balancing, and traffic following a replacement pod

From the laptop, six requests through the Ingress. The image replies with the pod that served it. All three pods answer in turn (top). After a pod was deleted, its replacement `t7xfb` takes its share with no config change (bottom).

![load balancing before and after the pod replacement](evidence/03-load-balancing-before-after.png)

### Self-healing

```bash
kubectl get pods -w                                                 # session 1: watch
kubectl delete $(kubectl get pods -l app=hello -o name | head -1)   # session 2: kill one
```

The Deployment created the replacement (`t7xfb`, `Pending`) at the same moment the old pod (`85s87`) began `Terminating`. It was `Running` within seconds, and the old pod shut down cleanly (`Completed`). Kubernetes keeps reconciling the actual state toward the desired `replicas: 3`.

![pod deleted and replaced](evidence/04-self-healing-delete-pod.png)

### Scaling and resource use

```bash
kubectl scale deployment hello --replicas=5   # 2 new pods start
kubectl scale deployment hello --replicas=3   # back to 3
kubectl top pods
kubectl top node
```

Each pod uses about 3 MiB of RAM. The whole node, including the control plane, sits at 1% CPU and 883 MiB (22%) of its 4 GB.

![scale to 5 and back, kubectl top](evidence/05-scale-and-resource-usage.png)

## Notes

- **Static IP from Terraform:** a cluster node's address is baked into its certificate and the Ingress endpoint, so it can't change with DHCP.
- **No OS release upgrades on the node:** a jump to a new Ubuntu release is done by building a new VM from a newer template, not with `do-release-upgrade` in place.
- `kubectl scale` was used for the demo. Day to day, `replicas` changes in the YAML and gets re-applied, so the file stays the source of truth.

## Next

- `kubectl` from the laptop (copy the kubeconfig, point it at 192.168.20.120)
- A real workload with persistent storage (`local-path` volume), and its manifests kept here
- A second node from Terraform (one more entry in `locals.vms`) joined as a worker
- Liveness and readiness probes, and a rolling update with `kubectl rollout`
- Log shipping to the Wazuh SIEM once it's up
