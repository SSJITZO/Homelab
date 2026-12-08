# Incident Report: BitTorrent Traffic from the NAS Flagged by the IPS

**Date:** 2026-12-08
**Affected system:** NAS (Servers VLAN, 192.168.20.22)
**Severity:** Low (unwanted application; no malware indicators)
**Status:** Resolved

## Summary

While reviewing the UniFi **Flows → Blocked** view, I found the gateway IPS blocking outbound BitTorrent DHT traffic from the NAS. The source was a qBittorrent app installed on the NAS. I stopped and uninstalled it, then ran a virus scan and scheduled a weekly one.

## Detection

| Field | Value |
|---|---|
| Signature | `ET P2P BitTorrent DHT ping request` (SID 2008581) |
| Policy | IPS, P2P category; risk "Concerning" |
| Flow | NAS :6888 → an external peer :6881, UDP, outgoing |
| Action | Blocked |

DHT is how BitTorrent clients find peers without a tracker; 6881 and 6888 are standard BitTorrent ports.

## Response

1. Identified the app (qBittorrent) and stopped its container.
2. Uninstalled the app, then cleaned up its download and config folders.
3. Installed the NAS's ClamAV-based security app. Updated the definitions, ran a custom scan of the download and container folders, and scheduled a weekly full scan (quarantine on detection, notifications on).
4. Monitored the IPS log for further P2P traffic from the NAS.

## Why it mattered

A torrent client announces the home's public IP to every peer it talks to, the same exposure found with the streaming box two days earlier. The IPS showed only P2P signatures from the NAS, with no malware or proxy indicators, so this was the application behaving as designed rather than a compromise. The scan confirms the files.

## Lessons

- **Review blocked traffic on a schedule, not only alerts.** This was found by reading the Blocked view.
- **If a downloader is needed, isolate it.** Run it behind a VPN container so peers never see the home IP.
- **Add rollback.** Next step: scheduled NAS snapshots, so encrypted or deleted files can be rolled back.
