# Security Automation Pipeline (plan)

**Goal:** turn the manual response from the [2026-12-05 incident](../incident-reports/2026-12-05-iot-tv-box-residential-proxy.md) into a pipeline: **detect → collect → enrich → notify → contain**. That response took about an hour: reading IPS logs, identifying the device from switch-port and event-log data, then disabling a switch port. The pipeline should do the same in about a minute, with a person approving the containment step.

*Planned 2026-12-06. Status: not started. Wazuh is the first build (Dec 18–20).*

## Architecture

```
 Suricata (Pi 2, mirror port) ─┐
 UniFi gateway IPS (syslog) ───┤
 CrowdSec (Pis, reverse proxy) ┼──► Wazuh manager (Proxmox VM, Terraform)
 Wazuh agents + FIM + YARA ────┘          │  correlation rules
                                          ▼
                          Python responder (systemd service)
                           ├─ enrich: UniFi API (client, VLAN, switch port)
                           │          CrowdSec CTI (IP reputation)
                           ├─ notify: one phone alert with the context
                           └─ contain on approval: UniFi API
                              (block the client / disable the port), audit log in git
```

## Components and how each one is automated

| # | Component | What it adds | Automation |
|---|---|---|---|
| 1 | **Wazuh** (SIEM/XDR) | Central place for alerts and logs; correlation rules; file integrity monitoring | Server VM built with Terraform; agents installed by Ansible on the Pis, Proxmox and Windows PCs; Suricata `eve.json` and UniFi syslog shipped in; custom rules kept in git |
| 2 | **CrowdSec** | Behaviour-based detection from logs (SSH brute force, HTTP scanning) and community IP reputation | Ansible role for the agent and the nftables firewall bouncer on each Pi, plus the reverse-proxy log collection; decisions forwarded to Wazuh |
| 3 | **Python responder** | Enrichment and one-tap containment | Reuses the UniFi API client from [unifi-backup](../automation/unifi-backup); runs as a hardened systemd service; unit tests with recorded API fixtures; every action logged |
| 4 | **YARA** | File classification | Wazuh FIM sees a new file in a watched path, and a YARA scan runs as an active response; rules versioned in git and tested against known samples |
| 5 | **Velociraptor** (DFIR) | Remote endpoint collection: processes, connections, persistence, Run history | Server VM built with Terraform; clients pushed by Ansible/GPO; saved hunts for the questions asked during the 2026-12-05 incident |

**Not adding:** Snort. It does the same job as Suricata. Snort 3 is the engine in Cisco Firepower, so it's worth knowing for the CCNA, but running both adds nothing.

## Design rules

- **A person approves containment.** The responder proposes the action (port, client, reason). Blocking needs an explicit approval, so a false positive can't take a legitimate device offline.
- **Least privilege.** The responder uses a dedicated UniFi API key, and its secrets live in the service config, never in git.
- **Everything as code.** Terraform for VMs, Ansible for agents, git for Wazuh rules, YARA rules and responder code, and a pull request for every change.
- **Proven, not assumed.** Each stage gets a test event: `testmyids.com` for Suricata, a failed-SSH burst for CrowdSec, the EICAR test file for YARA, and a replay of the 2026-12-05 alerts for the responder.

## Order

1. Wazuh server and agents, Suricata and UniFi logs in (Dec 18–20)
2. CrowdSec on the Pis and the reverse proxy
3. Python responder: enrichment, then notification, then approved containment
4. YARA through Wazuh active response
5. Velociraptor for endpoint investigation
