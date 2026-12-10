# Remote site: Jellyfin and Pi-hole at a second location through a GL.iNet router

**Date:** 2026-12-10
**Status:** Working. Jellyfin streams at the second location, and every device there uses the homelab Pi-hole for DNS.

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

## Trade-offs

- **If the tunnel or the homelab's internet goes down, DNS at the remote site fails**, and it looks like the internet is down. Fix: switch the router's DNS mode to Automatic. Long-term fix: add the Pi 4 backup Pi-hole as DNS Server 2.
- Pi-hole sees every remote device as one client (the router), so blocking is per site, not per device.
- Each new lookup crosses the tunnel (roughly 10-30 ms). Cached lookups are not affected.

## Problems hit during setup

| Problem | Cause | Fix |
|---|---|---|
| Admin password "incorrect", label key didn't work | The label key is the Wi-Fi password, not the admin password | Log in with the admin password set during first setup |
| Admin page at the router's 192.168.0.x address wouldn't load | That is the router's WAN address; GL.iNet blocks the admin page from the WAN side | Join the router's own Wi-Fi or LAN and use 192.168.8.1 |
| Tailscale **Apply** button greyed out | Nothing had changed; Tailscale was already enabled and connected | Turning on IP Masquerading enabled Apply |

## Next

- **Travel mode:** advertise Pi 1 as an exit node and select it under Custom Exit Node, so all traffic on the road leaves through the homelab.
- **Privacy mode:** a Mullvad exit node through Tailscale, or Tailscale off plus the router's WireGuard client (GL.iNet warns against running Tailscale and a VPN client together).
- **Access policy:** tag the router and replace the allow-all Tailscale policy with grants to only Jellyfin and DNS.
- **Second DNS server:** Pi 4's backup Pi-hole once it is built.
