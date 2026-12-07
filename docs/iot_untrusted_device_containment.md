# Containing an Untrusted IoT Device

**Date:** 2026-12-07
**Device:** the off-brand Android TV box from the [2026-12-05 incident](../incident-reports/2026-12-05-iot-tv-box-residential-proxy.md)
**Goal:** the household wanted to keep using the box. It can't be cleaned (the malware is likely in the firmware), so instead of retiring it, I contained it: keep its streaming app working while giving it as little reach and as little room to hide as possible.

## Starting point

- The box sits on the **IoT VLAN** (192.168.30.0/24), wired to core switch port 6. The IoT zone can reach the internet, Pi-hole and Jellyfin, and nothing else internal.
- The gateway IPS (Notify and Block) had flagged it on 2026-12-05 for proxy-node traffic to cloud addresses.
- Back in November it was already seen doing **encrypted DNS to a public resolver** to get around Pi-hole.

## What I built

### 1. Physical and Wi-Fi containment
- **Wired only.** Its Wi-Fi radio is rejected by MAC filter on the access point, so it can't join the Management network over Wi-Fi.
- **Port 6 pinned to IoT.** When the port was re-enabled it first came up on **Management** for 51 minutes before being moved to IoT. The port profile is now saved as IoT, so a disable/enable can't put it back on Management.

### 2. Force DNS through Pi-hole
| Policy | Zone pair | Match | Action |
|---|---|---|---|
| IoT DNS to Pi-hole | IoT → Internal | 192.168.10.20, port 53, TCP/UDP | Allow (+ return) |
| IoT DNS bypass | IoT → External | ports 53, 853 (DNS, DNS-over-TLS) | Block (New + Invalid) |
| IoT DoH resolvers | IoT → External | port 443 to a list of 13 public resolvers (Alibaba, Google, Cloudflare, Quad9, OpenDNS, Chinese public DNS) | Block (New + Invalid) |
| IoT DNS to gateway | IoT → Gateway | port 53 | Block (New + Invalid) |

Plus the IoT network's DHCP now hands out **Pi-hole as the only DNS server** (it had been "Auto", which meant the gateway).

### 3. Pi-hole filtering, scoped by group
- New group **`iot-strict`**, with client `192.168.30.0/24` moved into it.
- Added HaGeZi lists (Adblock format, Pi-hole v6 parses it natively):

| List | Entries | Applied to |
|---|---|---|
| Pro (ads, tracking, telemetry) | 216,637 | Default + iot-strict |
| Threat Intelligence Feeds (malware, phishing, C2) | 802,884 | Default + iot-strict |
| DoH/VPN/Tor/Proxy bypass | 15,533 | **iot-strict only** (on Default it could break Tailscale) |

Gravity went from about 80,600 to **1,076,658 unique domains**.

### 4. The IPS stays on
The IPS still covers IoT in Notify and Block mode and keeps blocking the proxy-node connections.

## Troubleshooting: getting the streaming app back

Containment broke the box's live TV app. Each step was found with evidence, not guessing:

| # | Symptom | Evidence | Cause | Fix |
|---|---|---|---|---|
| 1 | No DNS queries from the box in Pi-hole | Pi-hole query log empty for its IP; IPS log showed it talking to the gateway | **Stale DHCP lease**: it got its lease (24 h) before DHCP DNS was switched to Pi-hole, so it kept asking the gateway, which was now blocked | Power-cycled the box → new lease → its queries appeared in Pi-hole immediately |
| 2 | App stuck on "Time Calibration" | Pi-hole showed Google services resolving, telemetry blocked (Tencent Bugly, Crashlytics), but **no lookups for the app's servers** | The app doesn't use the system DNS | — |
| 3 | Pausing one DNS rule at a time didn't help | Pausing all three made it work | The app needs **more than one** DNS route at once | — |
| 4 | Which routes? | **Flow log → Blocked**: all 298 blocked flows were the box → 1.1.1.1, 8.8.8.8 and 223.5.5.5 on 443 (DNS-over-HTTPS), three at a time on every retry; the All Flows view also showed plain DNS straight to a **root server** (its own recursive resolver) | The app resolves via DoH to three public resolvers, plus its own resolver on port 53 | Two **device-scoped** exceptions above the blocks: this box only, DNS 53/853 to anywhere, and HTTPS 443 to the resolver list |
| 5 | Still stuck after adding the exceptions | The policy table showed the DNS exception's **Action = Block** | Configuration mistake: the "allow" rule was created as a block | Changed it to Allow → the app loaded |

## What the box actually does

With the app working, the flow log showed **why** it's dangerous: the live TV app streams **peer-to-peer (SopCast)**. It connected to dozens of residential IPs, downloading the stream from other viewers and uploading to them, and it was the busiest client on the network that day (about 25,000 flows). Live TV from this box can't work without it relaying traffic for strangers.

## Final state

```
Box        → its own DNS (53/853) and DoH (443 to 13 resolvers)   ✓ exception, this device only
Other IoT  → any DNS except Pi-hole                               ✗ blocked
All IoT    → Pi-hole (ads/telemetry/threat lists)                 ✓
All IoT    → internal networks other than Pi-hole and Jellyfin    ✗ blocked (IoT zone)
Box        → proxy-node traffic                                   ✗ blocked by the IPS
Box        → P2P live TV                                          allowed: residual risk, watched weekly
```

**Residual risk, accepted by the household:** the box relays P2P traffic and could still reach things the IPS doesn't recognise. Its DNS for the streaming app is invisible to Pi-hole. Monitoring: weekly upload check on its client page, IPS alerts to my phone; optional upload cap with a traffic rule.

## Lessons

1. **DHCP changes don't apply until the lease renews.** After changing DHCP DNS, bounce the clients (or wait out the lease) before judging the result.
2. **Pausing rules one at a time misses combined dependencies.** When "all off" works and each single change doesn't, the app needs several paths. Read the flow log instead of guessing.
3. **The flow log is the decisive tool.** The Blocked view named the exact policy, destination and port in one screen.
4. **Check the rule table after creating a rule.** A rule named "Allow" can still be set to Block; the Action column is what counts.
5. **Exceptions should be device-scoped.** The box got exactly what its app needs, and every other IoT device stays forced through Pi-hole.
6. **Some devices can't be made safe, only contained.** This one is a P2P relay by design; containment limits the damage, it doesn't remove the risk.
