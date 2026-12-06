# Roadmap

**Direction:** network and security automation, with cloud. Every network and security change here should end up as code: versioned in git, reviewed in a pull request, applied by a tool, and checked afterwards.

*Updated 2026-12-06.*

## Done

| Area | What's running | Where |
|---|---|---|
| Network | Six VLANs behind a UniFi zone firewall, least-privilege rules evaluated by ID, zero port forwards | [README](../README.md), [incident reports](../incident-reports) |
| Remote access | Tailscale, with Pi 1 as the single subnet router | [2026-11-05 incident](../incident-reports/2026-11-05-tailscale-subnet-route-conflict.md) |
| DNS | Pi-hole v6 with DNSSEC on a hardened Pi 1 (default-deny ufw behind a rollback timer) | [pi1_hardening.md](./pi1_hardening.md) |
| Detection | Suricata IDS on a switch mirror port, alerts to a phone, tuned with scoped suppressions; gateway IPS caught and contained a compromised IoT box | [suricata_alert_triage.md](./suricata_alert_triage.md), [2026-12-05 incident](../incident-reports/2026-12-05-iot-tv-box-residential-proxy.md) |
| Configuration as code | Ansible across all four Pis: baseline and a staggered monthly maintenance job with post-reboot checks | [ansible/](../ansible), [automation/maintenance/](../automation/maintenance) |
| Monitoring | Health checks every 5 minutes with failure and recovery alerts | [automation/healthcheck/](../automation/healthcheck) |
| Pi 3 and Pi 4 | Hardened NVMe baseline, onboarded to Ansible and Tailscale | [pi3_pi4_baseline.md](./pi3_pi4_baseline.md) |
| Infrastructure as code | Terraform builds Proxmox VMs from a cloud-init template with a least-privilege API token; drift detection and destroy/rebuild tested | [terraform/proxmox/](../terraform/proxmox) |
| Containers | Two-node k3s cluster built with Terraform: a 3-replica app behind a Service and Traefik Ingress; load balancing, self-healing and scaling tested; both nodes drained, kernel-patched and rebooted under load; zero failed requests after adding a readiness probe, preStop hook and PodDisruptionBudget to the app and making the Traefik ingress highly available (2 replicas spread across nodes) | [kubernetes/k3s/](../kubernetes/k3s) |

## December 2026

| When | Build |
|---|---|
| Dec 7–8 | Pi 4: backup Pi-hole, then Prometheus, Grafana and Uptime Kuma |
| Dec 16–17 | Proxmox Backup Server, with a restore tested |
| Dec 18–20 | Wazuh SIEM on a Terraform-built VM; agents on the Pis and Proxmox |
| Dec 26–27 | Reverse proxy with internal TLS on Pi 3 |
| Dec 28 | UPS monitoring (NUT) on Pi 4 |
| Dec 29 | Homepage dashboard |

Hardening alongside the builds:
- **Proxmox:** key-only SSH (root by key only) and TOTP 2FA on the web UI
- **Tailscale:** replace the default allow-all policy with explicit default-deny grants; device approval
- **Disk health:** SMART/NVMe checks in the maintenance job, alerting on wear and media errors
- **Docker on Pi 3:** publish only 80/443, because Docker-published ports bypass ufw; no privileged containers, no `docker.sock` mounts

## 2027: network and security automation

1. **Source of truth:** NetBox on the k3s cluster, holding the real VLANs, prefixes, IPs and devices.
2. **Config backup and change detection:** a Python job pulls the UniFi configuration through its API on a schedule, commits it to git and sends the diff as an alert.
3. **Generated configs:** DNS records and the Ansible inventory generated from NetBox instead of edited by hand.
4. **Routing lab:** FRRouting VMs (OSPF, then BGP) built by Terraform, configured by Ansible, with automated checks that the expected routes are present.
5. **Firewall policy as code:** firewall rules managed through the vendor's API or Terraform provider, with a `plan` posted on every pull request.
6. **Security automation pipeline:** Wazuh, CrowdSec, YARA and Velociraptor feeding a Python responder that enriches alerts from the UniFi API and IP reputation, notifies with full context, and contains a device through the firewall API after approval, with an audit trail. See [security_automation_pipeline.md](./security_automation_pipeline.md).
7. **Hybrid cloud:** an AWS VPC (subnets, security groups, routing) built with Terraform and connected back to the lab, with on-prem and cloud policy managed from this repo.

Later: Windows Server and Active Directory, and an isolated attack range (Kali on the laptop, Metasploitable on VLAN 50) for the attack-and-detect loop, once the Proxmox bridge is VLAN-aware.

## Certifications

| Target | Certification | Why |
|---|---|---|
| ~Feb 2027 | AWS Certified Cloud Practitioner | Cloud foundation |
| Spring 2027 | Cisco CCNA (200-301 v2.0) | Routing, switching and network security depth |
| 2027 | Cisco CCNA Automation | Network automation: APIs, Python, configuration management |
| 2027 | AWS Solutions Architect – Associate | Cloud network design (VPCs, routing, security) |
| Later | CompTIA Security+ | Security fundamentals |
