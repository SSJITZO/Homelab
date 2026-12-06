# Kubernetes (k3s) on a Terraform-built VM

A two-node Kubernetes cluster on Proxmox VMs 120 `k3s-1` (control plane) and 121 `k3s-2` (worker), both built by Terraform from code ([`terraform/proxmox/`](../../terraform/proxmox)). On it: a 3-replica demo app behind a Service and an Ingress. Load balancing, self-healing, scaling and **zero-downtime node maintenance** are each tested and captured.

**Why k3s:** it's a certified Kubernetes distribution packaged as one binary. It fits a 2 vCPU / 4 GB VM and still ships the parts a real cluster has: CoreDNS, the Traefik Ingress controller, metrics-server and a storage provisioner. The `kubectl` workflow and the YAML are the same as on any other Kubernetes.

## How it fits together

```
Terraform (laptop, WSL) ──▶ Proxmox API ──▶ VM 120 k3s-1  192.168.20.120  k3s server (control plane, also runs pods)
                                          └▶ VM 121 k3s-2  192.168.20.121  k3s agent (worker)
                                             both static IPs on the Servers VLAN, k3s v1.37.2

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

## Two nodes and zero-downtime maintenance

### Adding the worker

One more line in `locals.vms` (`"k3s-2" = { vm_id = 121, ... }`); `terraform plan` showed **1 to add, 0 to change, 0 to destroy**. The new VM joined as an agent with the same pinned version:

```bash
# on k3s-1: the join secret (never printed in notes or screenshots)
sudo cat /var/lib/rancher/k3s/server/node-token
# on k3s-2: read the token without echoing it or saving it to history
read -s K3S_TOKEN && export K3S_TOKEN
curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=v1.37.2+k3s1 K3S_URL=https://192.168.20.120:6443 sh -
```

![k3s-agent installed and running on k3s-2](evidence/06-worker-join-k3s-agent.png)

Both nodes `Ready`. Running pods don't move when a node joins, so a `kubectl rollout restart` let the scheduler spread them: two on k3s-2 (pod network `10.42.1.x`), one on k3s-1 (`10.42.0.x`).

![two Ready nodes, pods spread after a rolling restart](evidence/07-two-nodes-pods-spread.png)

### Test 1: drain, patch and reboot a node under load

A loop sent two requests a second through the Ingress and printed each HTTP status while k3s-2 was drained, upgraded (kernel 6.8.0-147 → 6.8.0-155), rebooted and uncordoned:

```bash
while true; do curl -s -o /dev/null -w "%{http_code} " http://192.168.20.120/; sleep 0.5; done
kubectl drain k3s-2 --ignore-daemonsets --delete-emptydir-data
sudo apt update && sudo apt full-upgrade -y && sudo reboot      # on k3s-2
kubectl uncordon k3s-2
```

![drain, then k3s-2 back on the new kernel](evidence/09-drain-and-kernel-patch.png)

**Result: two `504 Gateway Timeout` out of several hundred requests**, one during the drain and one during the rolling restart afterwards.

![first run: two 504s](evidence/08-first-drain-two-504s.png)

**Cause:** when a pod is evicted, it starts shutting down at the same moment its endpoint is removed from the Service. For a fraction of a second Traefik still routed a request to the terminating pod, got no answer, and returned 504.

### The fix

```bash
kubectl patch deployment hello --type=json -p='[
 {"op":"add","path":"/spec/template/spec/containers/0/readinessProbe","value":{"httpGet":{"path":"/","port":80},"periodSeconds":2}},
 {"op":"add","path":"/spec/template/spec/containers/0/lifecycle","value":{"preStop":{"exec":{"command":["sleep","5"]}}}}
]'
```

| Setting | What it does |
|---|---|
| **readinessProbe** | Kubernetes checks `/` every 2 s, and only pods that answer receive traffic. New pods get none until their first check passes. |
| **preStop `sleep 5`** | A pod told to stop keeps serving for 5 s while its endpoint is removed from Traefik, so no request lands on a pod that's already gone. |
| **PodDisruptionBudget** `minAvailable: 2` | A drain may never take the app below 2 running pods. It waits for a replacement to be Ready before evicting the next one. |

All three are now in [`hello.yaml`](./hello.yaml).

![probe and preStop applied and verified](evidence/10-readiness-probe-prestop-patch.png)

### Test 2: the same drain and restart, retested

The PDB visibly held the drain: evicting the second pod right away would have left one running, so it was refused and retried 5 s later, after its replacement was Ready.

![drain held by the PodDisruptionBudget](evidence/11-drain-held-by-pdb.png)

**Result: every request returned 200** (several hundred requests through the drain, the uncordon and a rolling restart).

![retest: zero errors](evidence/12-retest-zero-errors.png)

| Run | Probe / preStop / PDB | Errors |
|---|---|---|
| Test 1 | none | 2 × 504 (drain, rolling restart) |
| Test 2 | all three | 0 |

**Lesson:** "the Deployment keeps 3 replicas" isn't the same as zero downtime. Graceful removal (preStop), health-gated traffic (readiness) and a disruption budget are what make maintenance invisible, and a load test during the change is what proves it.

## Patching the control plane, and the ingress single point of failure

### Draining and rebooting k3s-1 (the control plane)

k3s-1 was now the node behind on its kernel (151 vs 155). Before the drain it was running more than the app: **Traefik** (the only ingress pod), CoreDNS, metrics-server and the storage provisioner. The drain moved all of them to k3s-2; only the `svclb-traefik` DaemonSet pod stayed.

![control-plane drain: system pods moved to k3s-2](evidence/13-control-plane-drain.png)

The traffic loop ran from the laptop against **k3s-2's address** (every node answers on port 80), since .120 disappears while k3s-1 reboots. While k3s-1 was down the Kubernetes API was unavailable, but the worker kept serving: **every request during the reboot returned 200**. Workers don't need the control plane to keep running what they already have.

**But two requests failed (`000`) during the drain itself**, when the single Traefik pod was evicted and restarted on k3s-2. The app was redundant; the ingress in front of it wasn't.

![two 000s while Traefik moved; 200s through the reboot](evidence/14-control-plane-reboot-loop-two-000.png)

### Making Traefik highly available

k3s installs Traefik from a bundled Helm chart, so `kubectl scale` would be undone on the next restart. The change goes into a **HelmChartConfig** ([`traefik-config.yaml`](./traefik-config.yaml)), placed in `/var/lib/rancher/k3s/server/manifests/` on k3s-1, which k3s applies automatically:

| Setting | Why |
|---|---|
| `replicas: 2` | No single front door |
| PodDisruptionBudget `minAvailable: 1` | A drain never takes both copies down |
| `topologySpreadConstraints` on `kubernetes.io/hostname` | One copy per node; otherwise draining the node holding both still drops traffic |
| preStop `sleep 5` | Same race as the app: keep serving while the endpoint is removed |
| `matchLabelKeys: [pod-template-hash]` | Count only the current revision's pods when spreading (see below) |

It took three iterations, each found by testing:

1. **Two replicas, but both on k3s-1.** The spread rule only applies at scheduling time, and k3s-2 was cordoned when the new pods were created. A `rollout restart` with both nodes schedulable spread them.

   ![two replicas on the same node](evidence/15-traefik-two-replicas-same-node.png)

2. **Spread across nodes, but a drain still dropped two requests.** The evicted Traefik pod shut down immediately while node network rules still sent it traffic. Added the preStop delay.

   ![drain with spread replicas but no preStop: two 000s](evidence/16-traefik-drain-without-prestop.png)

3. **The preStop rollout put both new replicas on k3s-2.** During a rolling update the spread rule counted the old pods (one per node) as well as the new ones, so the scheduler saw the nodes as balanced and placed both new pods together. Adding `matchLabelKeys: [pod-template-hash]` makes it count only pods of the same revision. The next rollout ended with one replica per node.

   ![rollout gotcha: both new replicas on k3s-2](evidence/17-rollout-both-replicas-on-k3s-2.png)

   The rendered Deployment didn't show `matchLabelKeys` afterwards, so placement is verified after every Traefik rollout: `kubectl -n kube-system get pods -l app.kubernetes.io/name=traefik -o wide`.

### Final test

Traefik on both nodes; drain k3s-2 under the traffic loop. Only `traefik-7d67b59c7b-lcd5g` (the k3s-2 copy) was evicted; the k3s-1 copy kept serving.

![one replica per node, drain evicts the k3s-2 copy](evidence/18-traefik-spread-and-drain.png)

**Every request returned 200.**

![final drain: zero errors](evidence/19-final-drain-zero-errors.png)

### All runs

| # | Change under test | Setup | Errors |
|---|---|---|---|
| 1 | Drain k3s-2 | App: 3 replicas only | 2 × 504 |
| 2 | Drain k3s-2 | + readiness probe, preStop, PDB on the app | 0 |
| 3 | Drain + reboot k3s-1 (control plane) | Traefik: 1 replica | 2 × 000 when Traefik moved; 0 during the reboot |
| 4 | Drain k3s-2 | Traefik: 2 replicas spread, no preStop | 2 × 000 |
| 5 | Traefik rollout | Spread counted old pods | both replicas on one node (fixed with `matchLabelKeys`) |
| 6 | Drain k3s-2 | Traefik: 2 replicas spread + preStop + PDB | **0** |

**Lesson:** high availability has to cover every hop on the request path, not just the app. A load test during each change is what found the ingress gap, the shutdown race and the rollout gotcha.

## Notes

- **Static IP from Terraform:** a cluster node's address is baked into its certificate and the Ingress endpoint, so it can't change with DHCP.
- **No OS release upgrades on the node:** a jump to a new Ubuntu release is done by building a new VM from a newer template, not with `do-release-upgrade` in place.
- `kubectl` runs on k3s-1, where the API server and the kubeconfig are. On the agent it fails with `localhost:8080 ... connection refused`, because there's no API server there.
- `kubectl scale` was used for the demo. Day to day, `replicas` changes in the YAML and gets re-applied, so the file stays the source of truth.

## Next

- `kubectl` from the laptop (copy the kubeconfig, point it at 192.168.20.120)
- A real workload with persistent storage (`local-path` volume), and its manifests kept here
- A liveness probe, and three control-plane nodes so the API survives a server reboot
- Rollback practice with `kubectl rollout undo`
- Log shipping to the Wazuh SIEM once it's up
