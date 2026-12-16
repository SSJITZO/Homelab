# Home Lab — Self-Hosted Infrastructure & Security Operations Environment

A production home network built from the ground up: enterprise-style VLAN segmentation, a virtualization host, a self-hosted media platform, and a working intrusion detection sensor — built, broken, and fixed by hand.

This repo documents the real build: the architecture, the configs, and the actual incidents encountered and resolved along the way.

---

## Architecture overview

![Network and security architecture: VLANs, zone firewall rules and host firewalls](./diagrams/04-network-security-architecture.png)

**Network core:** UniFi UCG-Fiber gateway → UniFi Pro XG 8 PoE (10G core switch) → UniFi Flex 2.5G PoE (access switch), with six segmented VLANs enforced by zone-based firewall rules.

| VLAN | Purpose | Subnet | Firewall zone |
|---|---|---|---|
| Management | UniFi infrastructure control plane | 192.168.0.0/24 | Internal |
| Trusted | Personal devices, gaming PC/console | 192.168.10.0/24 | Internal |
| Servers | NAS, hypervisor host, app Pis | 192.168.20.0/24 | Internal |
| IoT | Smart home / streaming devices | 192.168.30.0/24 | IoT (custom zone: internet and gateway only) |
| Guest | Reserved — visitor WiFi | 192.168.40.0/24 | Hotspot |
| Lab | Isolated security sandbox | 192.168.50.0/24 | DMZ |

**Compute:** A Proxmox VE 9 hypervisor (KAMRUI Hyper H2 mini PC, 32 GB, 16 threads) dedicated to the lab. Its VMs are built from code with Terraform: today a k3s Kubernetes node (VM 120); next the Wazuh SIEM, Proxmox Backup Server, Windows Server/AD and an isolated attack range. Media runs separately on the NAS, so lab work never interrupts it.

**Storage:** A 4-bay NAS (UGREEN DXP4800 Plus) running Btrfs-on-RAID5. It also hosts the media stack (Jellyfin, Jellyseerr) in Docker next to the files it serves, and is mounted into Proxmox over SMB/CIFS.

**Edge fleet:** Four Raspberry Pi 5 units, each with a single hardened responsibility:

| Device | Role | Status |
|---|---|---|
| Pi 1 | Network-wide DNS filtering (Pi-hole, DNSSEC) + Tailscale subnet router, hardened ([details](./docs/pi1_hardening.md)) | ✅ Live |
| Pi 2 | Intrusion detection sensor (Suricata, 52,985 active signatures, tuned suppressions) + host firewall (nftables); key-only SSH, fail2ban, automatic security updates, pinned DNS | ✅ Live |
| Pi 3 | Self-hosted apps (Vaultwarden) and a log shipper for the SIEM. Hardened baseline done: boots from NVMe, key-only SSH, fail2ban, ufw, automatic updates, Tailscale, Ansible-managed ([build](./docs/pi3_pi4_baseline.md)) | 🟡 Base built, apps next |
| Pi 4 | Observability (Prometheus, Grafana, Uptime Kuma) and a backup Pi-hole. Same hardened baseline as Pi 3, on the Trusted VLAN beside Pi 1 ([build](./docs/pi3_pi4_baseline.md)) | 🟡 Base built, monitoring next |

**Remote access:** Tailscale (WireGuard-based mesh VPN). Pi 1 is the single subnet router for the Trusted and Servers VLANs; Proxmox and Pis 2–4 also run Tailscale directly, without advertising routes. Servers have key expiry disabled. Next: replace the default allow-all access policy with explicit default-deny grants, and turn on device approval. The old WireGuard server (PiVPN) has been removed along with its port forward, so the gateway has **zero port forwards: no inbound ports are open** on the WAN.

---

## What's actually running today

- Multi-VLAN network with a documented, enforced firewall policy (zone-based, least-privilege)
- A verified, alert-generating IDS sensor — see [`incident-reports/`](./incident-reports) for a real detection walkthrough
- Real incident handled end to end: an off-brand Android TV box on the IoT VLAN caught acting as a residential proxy node by the gateway IPS, identified from switch-port and event-log data, and contained remotely within an hour ([report](./incident-reports/2026-12-05-iot-tv-box-residential-proxy.md))
- Contained that untrusted device instead of retiring it: DNS forced through Pi-hole, DNS-over-HTTPS/TLS blocked, Pi-hole threat lists scoped by group, and device-scoped exceptions found with flow logs ([write-up](./docs/iot_untrusted_device_containment.md))
- Found BitTorrent DHT traffic from the NAS by reviewing the IPS's blocked flows; removed the app and set up scheduled virus scans ([report](./incident-reports/2026-12-08-nas-bittorrent-ips.md))
- Self-hosted media platform (Jellyfin) with request management (Jellyseerr), running in Docker on the NAS
- Hypervisor-backed virtualization with NAS-integrated shared storage
- Remote access via a Tailscale subnet router, replacing the original WireGuard server (double-NAT behind the ISP gateway diagnosed and resolved during the move)
- A second site joined to the lab: a GL.iNet router at a remote location gives its devices Jellyfin and Pi-hole DNS through Tailscale, one-way and with no ports opened ([write-up](./docs/remote_site_gl_inet.md))
- A hardened DNS and remote-access host: key-only SSH, fail2ban, automatic security patching, DNSSEC and a default-deny host firewall rolled out behind an automatic rollback timer, each verified with a test ([`docs/pi1_hardening.md`](./docs/pi1_hardening.md))
- Configuration as code with Ansible across all four Pis: idempotent playbooks for the sensor baseline and the fleet-wide maintenance job, with per-host settings in host_vars and secrets kept out of git ([`ansible/`](./ansible))
- Unattended monthly patching on every Pi, staggered by host (DNS server first at 02:00): full upgrade, Pi-hole update where installed, reboot only when required, a per-host post-reboot health check and phone notifications ([`automation/maintenance/`](./automation/maintenance))
- Real-time alert pipeline: Suricata and UniFi IPS alerts pushed to a phone via ntfy, with benign signatures triaged and suppressed in [`docs/suricata_alert_triage.md`](./docs/suricata_alert_triage.md)
- Service health checks every 5 minutes with phone alerts on failure and recovery: two-failure threshold, no repeat alerts, proven by stopping a service on purpose ([`automation/healthcheck/`](./automation/healthcheck))
- Infrastructure as code with Terraform: Proxmox VMs cloned from a cloud-init template by a least-privilege API token, with drift detection and destroy/rebuild verified ([`terraform/proxmox/`](./terraform/proxmox))
- Kubernetes (k3s) on a Terraform-built VM: a 3-replica app behind a Service and Traefik Ingress, with load balancing, self-healing and scaling tested ([`kubernetes/k3s/`](./kubernetes/k3s))

## In progress / roadmap

**December 2026**
- Pi 4: Prometheus, Grafana and Uptime Kuma, plus a backup Pi-hole as the second DNS server
- Proxmox Backup Server with a tested restore
- Wazuh SIEM on a Terraform-built VM, with agents on the Pis and Proxmox
- Reverse proxy with internal TLS on Pi 3, then Vaultwarden behind it
- Hardening: key-only SSH and 2FA on Proxmox, default-deny Tailscale grants, SMART/NVMe disk-health alerts

**2027: network and security automation**
- NetBox on the k3s cluster as the source of truth for VLANs, IPs and devices
- Network config backup: the UniFi config pulled through its API into git on a schedule, with diff alerts
- An FRR routing lab (OSPF/BGP) built by Terraform and configured by Ansible
- Firewall policy as code, with a `plan` on every pull request
- Security automation: a SIEM alert triggers a firewall block through the API
- Hybrid cloud: an AWS VPC built with Terraform, connected back to the lab, with on-prem and cloud policy managed from this repo

Full roadmap and certification plan: [`docs/roadmap.md`](./docs/roadmap.md)

---

## If cloud was involved

How each part of this homelab would be designed in **AWS** and **Azure**: VLANs as VPC/VNet subnets, the zone firewall as security groups, NACLs and NSGs, the Tailscale subnet router as a site-to-site VPN, Pi-hole as Route 53 Resolver, Suricata as Traffic Mirroring or Network Firewall, and the patching and health-check automation as Systems Manager and Azure Update Manager. It includes the cloud labs completed (EC2 Auto Scaling, public/private VPC, site-to-site VPN, S3, Azure RBAC), a cost breakdown, and what I would move to the cloud versus keep on-prem.

→ [`docs/if-cloud-was-involved.md`](./docs/if-cloud-was-involved.md)

---

## Incident reports

Real problems, diagnosed and resolved — not staged tutorials.

- [**2026-11-20 — Pi 3 build: SSH near-lockout (key never installed) and a failing USB boot drive, rebuilt on NVMe**](./incident-reports/2026-11-20-pi3-boot-drive-failure-and-ssh-near-lockout.md)
- [**2026-11-08 — Servers VLAN losing DNS: missing allow, rule-ID ordering, and Pi-hole ignoring routed clients**](./incident-reports/2026-11-08-servers-vlan-dns-failure.md)
- [**2026-11-05 — Remote access to the Servers VLAN failing: duplicate subnet router + a block rule dropping replies**](./incident-reports/2026-11-05-tailscale-subnet-route-conflict.md)
- [**2026-09-27 — Suricata false "no detections" after relocation, root cause: self-referential DNS**](./incident-reports/2026-09-27-suricata-dns-after-move.md)

---

## Diagrams

Current as of December 2026. Each one is in [`diagrams/`](./diagrams).

| Diagram | What it shows |
|---|---|
| [Rack layout](./diagrams/01-rack-layout.png) | The 12U 10-inch rack, unit by unit, plus what sits on and around it |
| [Pi fleet and Proxmox](./diagrams/02-pi-fleet-and-proxmox.png) | All four Raspberry Pis (role, software, network, status) and the Terraform-built VMs |
| [Port map](./diagrams/03-port-map.png) | Every switch and gateway port, with its VLAN profile |
| [Network and security architecture](./diagrams/04-network-security-architecture.png) | VLANs, zone firewall rules and host firewalls |
| [SIEM and log flow](./diagrams/05-siem-log-flow.png) | How each log source will feed the Wazuh SIEM |

![Rack layout](./diagrams/01-rack-layout.png)
![Raspberry Pi fleet and Proxmox](./diagrams/02-pi-fleet-and-proxmox.png)
![Port map](./diagrams/03-port-map.png)
![SIEM and log flow](./diagrams/05-siem-log-flow.png)

---

## Technologies

`Proxmox VE` `UniFi Network` `VLANs & Zone Firewalls` `Tailscale` `WireGuard` `Suricata IDS` `ntfy` `fail2ban` `ufw` `DNSSEC` `nftables` `Pi-hole` `Docker` `Jellyfin` `SMB/CIFS` `Raspberry Pi OS` `Linux Administration` `Bash` `systemd timers` `Ansible` `Jinja2` `Terraform` `cloud-init` `Kubernetes (k3s)` `Traefik`

*(Planned: Wazuh, Proxmox Backup Server, NetBox, Python network automation, FRRouting, Windows Server/AD, AWS)*
