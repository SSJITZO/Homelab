# Remote site: Jellyfin and Pi-hole at a second location through a GL.iNet router

**Date:** 2026-12-10
**Status:** Working. Jellyfin streams at the second location, every device there uses the homelab Pi-hole for DNS, and all other internet traffic leaves through a commercial VPN (Proton VPN) at the same time.

## Goal

Devices at a second location (an apartment, later hotels) should:

1. Stream from Jellyfin on the homelab NAS without installing anything on each device. TVs and streaming boxes often can't run Tailscale.
2. Use the homelab Pi-hole for ad and tracker blocking.

And it should do this without opening any inbound ports at either site.

## Design

A GL.iNet travel router (firmware v4.10.3) sits at the second location and joins the existing Tailscale tailnet. It is a **client of the homelab, not a peer**: traffic only starts from the remote side.

```
TV / laptop (192.168.8.x)
   -> GL.iNet router (IP masquerading: rewrites the source to its own tailnet address)
   -> Tailscale tunnel
   -> Pi 1 (subnet router for 192.168.10.0/24 and 192.168.20.0/24, SNAT)
   -> NAS: Jellyfin (Servers VLAN)   |   Pi 1 itself: Pi-hole DNS (Trusted VLAN)
```

| Decision | Why |
|---|---|
| **Advertise LAN Subnets: off** | Jellyfin only needs one-way access (the client asks, the stream comes back on the same connection). Advertising the remote LAN would expose it to the whole tailnet while the access policy is still allow-all. |
| **IP Masquerading: on** | Tailscale only accepts packets from a node's own tailnet address or its approved subnets. With the LAN not advertised, the remote 192.168.8.x addresses would be dropped. Masquerading rewrites them to the router's tailnet address. |
| **Advertise WAN Subnets: off** | It would expose whatever network the router is plugged into (an apartment or hotel network). |
| **Exit node: off** | Only homelab traffic uses the tunnel. Normal internet traffic leaves the remote site directly. Travel mode (exit node through Pi 1) is a later option. |
| **No port forwards** | Both sites keep zero inbound ports. The tunnel is outbound-only WireGuard through Tailscale. |

## Router settings

**APPLICATIONS -> Tailscale**

| Setting | Value |
|---|---|
| Enable | On (bound to the tailnet) |
| Custom Exit Node / Run Exit Node | Off |
| Advertise WAN Subnets / Advertise LAN Subnets | Off |
| IP Masquerading | **On** |

**NETWORK -> DNS**

| Setting | Value | Why |
|---|---|---|
| Mode | Manual DNS | Sends every lookup to one chosen server |
| DNS Server 1 | 192.168.10.20 (Pi 1 Pi-hole) | Reached through the tunnel |
| DNS Servers 2-4 | Blank | The router spreads lookups across all listed servers, so a public server here would let lookups skip Pi-hole |
| Override DNS Settings of All Clients | On | Devices with hard-coded DNS (8.8.8.8 etc.) are forced through Pi-hole too |
| Allow Custom DNS to Override VPN DNS | On | Tailscale does not swap in its own DNS |
| DNS Rebinding Attack Protection | Off | It would block answers that point at private addresses, which internal names will need |

**Jellyfin (NAS):** Dashboard -> Networking -> LAN Networks includes `192.168.0.0/16`. The streams arrive from Pi 1's address, and this keeps Jellyfin treating them as local (no remote bitrate limits).

## Verification

From a laptop on the GL.iNet's Wi-Fi:

```
> nslookup doubleclick.net
Server:  console.gl-inet.com
Address: 192.168.8.1
Name:    doubleclick.net
Address: 0.0.0.0          <- blocked by Pi-hole through the tunnel

> nslookup google.com
Non-authoritative answer:
Addresses: 172.253.124.101 ...   <- normal sites still resolve
```

- The Pi-hole query log shows the lookups coming from the router's tailnet address.
- `http://<NAS IP>:43199` opens Jellyfin from the remote site, with the laptop's own Tailscale client off, so the router is doing the routing.

## Privacy: Proton VPN alongside Tailscale (split tunnel)

Goal: normal internet traffic leaves through Proton VPN, while homelab traffic (Jellyfin, Pi-hole) keeps using Tailscale. GL.iNet warns that Tailscale and a VPN client can conflict, so the two are separated by destination.

**Proton side:** a WireGuard configuration generated for the "Router" platform (NetShield: malware, ads and trackers; NAT-PMP port forwarding off; Moderate NAT off; VPN Accelerator on). The config file holds the WireGuard private key, so it is kept in a password manager, never in notes or git.

**Router side:** VPN -> VPN Client Profile (WireGuard, configuration file), then VPN Dashboard -> Add VPN Tunnel:

| Step | Setting | Why |
|---|---|---|
| From | All Clients | Every device behind the router is covered |
| To | **Exclude** Specified Domain / IP List: `192.168.10.0/24`, `192.168.20.0/24`, `100.64.0.0/10` | The homelab VLANs and the Tailscale range bypass Proton and use Tailscale; everything else goes through Proton |
| Block Non-VPN Traffic | Off for now | It could also block the Tailscale path |

The "Specified" and "Exclude" tabs share one address list. Only the selected tab decides how it is used, and "Specified" would do the opposite (only homelab traffic into Proton, which breaks Jellyfin and DNS).

### Verification

| Test | Result | Meaning |
|---|---|---|
| `Invoke-RestMethod ipinfo.io` | Atlanta, a datacenter provider | Websites see the Proton exit |
| `tracert -d 1.1.1.1` | Hop 2 = `10.2.0.1` | Internet traffic enters Proton's tunnel |
| `tracert -d <NAS IP>` | Hop 2 = Pi 1's tailnet address, then the UniFi gateway, then the NAS (about 5 ms) | Homelab traffic uses Tailscale |
| `nslookup doubleclick.net` | `0.0.0.0` | Pi-hole still blocks |
| dnsleaktest.com | Only Quad9 resolvers (hosted by i3D.net, Atlanta) | No DNS leak |

## Finding: DNS leak through a second network adapter

The first leak test showed **AT&T's DNS resolvers** even though the browser's public IP was Proton's. Steps to find the cause:

1. **Was the homelab ISP intercepting DNS?** From Pi 1, `dig +short txt o-o.myaddr.l.google.com @9.9.9.9` and `@1.1.1.1` returned Quad9 and Cloudflare addresses. This Google name answers with the address of the resolver that asked it, so Pi 1's lookups were reaching the chosen upstream with no interception.
2. **Was the laptop's system DNS path clean?** `nslookup -type=txt o-o.myaddr.l.google.com` and `Resolve-DnsName` both returned Quad9, so laptop -> router -> Pi-hole -> Quad9 worked.
3. **Root cause:** `Get-DnsClientServerAddress` showed **two adapters with DNS**: Ethernet (the GL.iNet router) and Wi-Fi (still joined to another network whose gateway forwards to the ISP's resolvers). Windows can send a lookup out every connected adapter and use the fastest answer, so some browser lookups bypassed Pi-hole and the VPN. The default route still used Ethernet, so only DNS leaked.
4. **Fix:** Wi-Fi off while using the router, `ipconfig /flushdns`, retest: Quad9 only.

Also changed: Pi-hole's upstream from "Quad9 (filtered, ECS, DNSSEC)" to "Quad9 (filtered, DNSSEC)". ECS (EDNS Client Subnet) passes part of the client's address to authoritative servers, which reduces privacy.

**Lesson:** a VPN protects the routes it owns. A multi-homed client can leak DNS around it, so a leak test belongs in every VPN change, and "connected to the VPN" is not proof on its own.

## Trade-offs

- **If the tunnel or the homelab's internet goes down, DNS at the remote site fails**, and it looks like the internet is down. Fix: switch the router's DNS mode to Automatic. Long-term fix: add the Pi 4 backup Pi-hole as DNS Server 2.
- Pi-hole sees every remote device as one client (the router), so blocking is per site, not per device.
- Each new lookup crosses the tunnel (roughly 10-30 ms). Cached lookups are not affected.
- DNS does not go through Proton: Pi-hole looks names up from the homelab's connection (to Quad9). Browsing is private from the remote ISP; the lookups are visible to Quad9.

## Problems hit during setup

| Problem | Cause | Fix |
|---|---|---|
| Admin password "incorrect", label key didn't work | The label key is the Wi-Fi password, not the admin password | Log in with the admin password set during first setup |
| Admin page at the router's 192.168.0.x address wouldn't load | That is the router's WAN address; GL.iNet blocks the admin page from the WAN side | Join the router's own Wi-Fi or LAN and use 192.168.8.1 |
| Tailscale **Apply** button greyed out | Nothing had changed; Tailscale was already enabled and connected | Turning on IP Masquerading enabled Apply |

## Next

- **Travel mode:** advertise Pi 1 as an exit node and select it under Custom Exit Node, so all traffic on the road leaves through the homelab.
- **Kill switch:** test Block Non-VPN Traffic with the exclusions in place.
- **Encrypted upstream DNS:** dnscrypt-proxy on Pi 1, so Pi-hole's lookups to Quad9 are encrypted from the ISP.
- **Tailscale on the router is out of date** (1.92.5, flagged for a security update). GL.iNet bundles it with the firmware, so the admin-console update fails; check for newer firmware first.
- **Access policy:** tag the router and replace the allow-all Tailscale policy with grants to only Jellyfin and DNS.
- **Second DNS server:** Pi 4's backup Pi-hole once it is built.
