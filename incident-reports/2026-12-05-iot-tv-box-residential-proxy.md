# Incident Report: Off-Brand Android TV Box Acting as a Residential Proxy Node

**Date:** 2026-12-05
**Affected system:** An off-brand Android TV streaming box (IoT VLAN, 192.168.30.0/24, wired to the core switch)
**Severity:** Medium (a compromised device on the network; contained by VLAN segmentation and the gateway IPS; no evidence of lateral movement or credential theft)
**Status:** Contained. The household kept the device; it now runs under containment (see the remediation table).

## Summary

The UniFi gateway's IPS started pushing "Threat Detected and Blocked" alerts to my phone. Every alert involved one client that UniFi labelled **"Windows PC"**, talking to three addresses in an Oracle Cloud range. The signature was a macOS adware rule, so my first read was a false positive. Forty minutes later, the same client made DNS lookups that tripped a **ClickFix-domain** rule and a **.su TLD** rule, and I escalated it to "treat as compromised".

The device turned out not to be a PC at all. The event log showed an **off-brand Android TV box disconnecting from the same switch port** in the same minute the "Windows PC" appeared. The box had reconnected with a different MAC address, and UniFi fingerprinted it wrong. Its behaviour matches the **BADBOX 2.0 / residential proxy** pattern the FBI warned about in June 2025: cheap, uncertified Android TV boxes, often with the malware in the firmware, that sell the home's internet connection as a proxy exit node. The ClickFix and .su lookups were **other people's traffic passing through the box**, not someone at home running a malicious command.

I contained it by disabling the switch port about an hour after the first alert.

## Detection

| Source | What it showed |
|---|---|
| ntfy push from the UniFi alert forwarder | "Threat Detected and Blocked", severity 7, category Security |
| UniFi Threat Management log | `ET MALWARE MacOS/Adload Proxy Node Response` (Malware and Trojans), every 2–5 minutes, in both directions |
| UniFi Threat Management log | `ET MALWARE Observed DNS Query to ClickFix Domain` (high) and `ET DNS Query for .su TLD (Soviet Union) Often Malware Related` |
| UniFi client list | "Windows PC", vendor **Microsoft Corp.**, IoT VLAN, core switch port 6 |
| UniFi event log | Android TV box **disconnected from the IoT VLAN on port 6** at 15:24:21, after 2h40m connected (90 MB up, 6 GB down) |

## Timeline (America/Chicago)

| Time | Action | Result |
|---|---|---|
| 15:22 | First IPS hit: proxy-node signature, client ↔ three cloud addresses (one /16 belongs to AS31898, Oracle Cloud) | Blocked by the IPS. It repeats every 2–5 minutes |
| 15:24 | The TV box disconnects from port 6. A "Windows PC" appears on port 6 | (Seen later in the event log) |
| 15:33–15:47 | Phone alerts arrive | Triage started |
| ~15:50 | Checked Threat Management settings | IPS on in Notify and Block mode, signatures updated the same day, no exclusions |
| ~16:00 | Read the signatures, flow directions and remote addresses | Working theory: **a false positive** (a macOS rule firing on a "Windows" host, cloud addresses). No port forwards exist, so the client had to be starting the connections |
| 16:05 | Same client: ClickFix-domain and .su DNS queries | **Escalated to "treat as compromised".** ClickFix is a fake-CAPTCHA lure that tricks users into pasting a command into Win+R |
| 16:07–16:11 | Checked a Windows laptop with `Get-DnsClientCache`, `Get-NetTCPConnection` and Resource Monitor | Nothing found. The laptop was on a different network (10.0.0.0/24, remote), so it was **the wrong machine**. Lesson: confirm the device's identity before collecting evidence on a host |
| 16:16 | UniFi client list | The flagged client is on the **IoT VLAN**, wired to core switch **port 6**, vendor Microsoft Corp. (not a normal NIC maker) |
| 16:18 | **Disabled switch port 6** remotely | Contained. Last IPS hit 16:15 |
| 16:31 | Read the UniFi event log for port 6 | **Root cause found:** the Android TV box left port 6 at 15:24 and the "Windows PC" took its place |

## Root cause

An off-brand, uncertified Android TV streaming box was acting as a **residential proxy node**. Evidence:

- **Same port, same minute.** The box disconnected from port 6 at 15:24:21. The "Windows PC" appeared on port 6 and the alerts began in the same window. The "Microsoft Corp." vendor never fit a physical PC, because a real PC shows its NIC maker (Intel, Realtek and so on).
- **The signature describes a role, not an OS.** "Adload Proxy Node Response" matches the protocol a proxy exit node uses to talk to its controller. The rule was written for Mac adware, but the behaviour is the same on any device doing the job.
- **The DNS lookups fit proxy traffic.** A proxy node resolves whatever its customers request. ClickFix-domain and .su lookups on a box that nobody was browsing on are other people's traffic.
- **A known pattern.** In June 2025 the FBI warned (PSA I-060525-PSA) that cheap, uncertified Android TV boxes are being pulled into the BADBOX 2.0 botnet and residential proxy services. The malware is often in the firmware, so a factory reset may not remove it.

## Why the impact was limited

- **VLAN segmentation.** The box was on the IoT VLAN, which is set up to be blocked from the Trusted, Servers, Lab and Management networks. A re-check of that policy is listed below. The IPS log shows no attempts by the box to reach internal hosts.
- **The IPS was in block mode**, so the flows it recognised were dropped, not just logged.
- **Alerts reached a phone**, so the response started within minutes, not whenever someone next opened the dashboard.

**Exposure:** the house's public IP was very likely being used as a proxy for an unknown amount of time before the signature first matched. That traffic would appear to come from the house.

## Containment and remediation

| Step | Status |
|---|---|
| Disable core switch port 6 remotely | Done (16:18) |
| Retire the TV box, or contain it | **Contained instead of retired** (household decision, 2026-12-07): see [Containing an Untrusted IoT Device](../docs/iot_untrusted_device_containment.md) |
| Block the box's Wi-Fi radio so it can't join another network | Done (MAC filter on the access point) |
| Verify IoT → Internal = Block in the zone policy | Done: IoT → Internal is Block All except Pi-hole DNS and Jellyfin |
| Force IoT DNS through Pi-hole and block DNS bypass | Done (2026-12-07) |
| Search the IPS log for any other client hitting the same signatures or addresses | Pending |
| Check the house for other off-brand Android streaming boxes | Pending |

## Lessons learned

1. **Check the device's identity before collecting evidence on a host.** I spent ten minutes checking a laptop that wasn't on the network. The client page (VLAN, switch port, vendor) would have shown that first.
2. **A device's fingerprint label is a guess.** "Windows PC" was wrong. The switch port and the event log showed what was actually plugged in.
3. **A false-positive verdict is provisional.** The first signature looked like noise, and I said so. The second signature changed the verdict, and I escalated rather than defending the first call.
4. **Cheap IoT belongs on an isolated VLAN by default.** This is the case the IoT VLAN was built for, and it worked.

## Related findings from the same logs

- **NAS → Pi 1 packets blocked by the Servers → Trusted policy.** Correction (2026-12-07): these were not DNS (a Servers → Pi-hole DNS allow already exists). They came from the NAS admin page (port 9999) replying to Pi 1, the Tailscale subnet router, after the connection had closed, so the firewall marked them Invalid and dropped them. Harmless.
- **Several consumer devices are on the Management VLAN** (a game console, a TV, a phone). They belong on IoT or Trusted.

## Skills demonstrated

IPS alert triage (signature, direction, flow pattern), escalation on new evidence, asset identification from switch-port and event-log data, remote containment, threat-intel correlation (BADBOX 2.0 / residential proxies), and validation of network segmentation as a control.
