# UniFi config backup and change alerts

A Python job on the monitoring Pi (Pi 4) that reads the UniFi gateway's network and security configuration through its local API every hour, strips the secrets, saves it as sorted JSON in a local git repository, and sends a phone notification when anything changed.

Every change to the network shows up as a git commit with a diff, whoever made it: a firewall policy edited in the UI, a new VLAN, a port forward that appeared, Wi-Fi security downgraded.

## Why

The firewall and VLAN design are the core of this lab ([incident reports](../../incident-reports)), but they lived only inside the gateway's UI. That meant:

- **No history:** after a change, there was no record of what the rule looked like before.
- **No detection:** a policy changed by mistake (or by someone else) would go unnoticed until something broke. Two of the incidents started with a rule in the wrong position.
- **No offline copy:** if the gateway died, the rules would have to be rebuilt from memory.

The gateway's own backups are binary files: they restore a device but can't be read, diffed or reviewed. This job keeps a readable, version-controlled copy instead.

## How it works

```
every hour (systemd timer, Pi 4)
  └─ unifi_backup.py
       1. authenticate     API key (X-API-KEY) or a local view-only admin (cookie + CSRF token)
       2. fetch            networks, firewall zones/policies/groups, port forwards, Wi-Fi, routes, port profiles
       3. clean            redact secrets, drop counters and timestamps, sort records
       4. compare          one JSON file per section in /var/lib/unifi-backup/repo
       5. commit           git commit with a per-file +/- summary
       6. alert            ntfy: "UniFi config CHANGED" with the summary, or "FAILED" on errors
```

| Section | API path (under `/proxy/network`) | What it captures |
|---|---|---|
| `networks` | `/api/s/{site}/rest/networkconf` | VLANs, subnets, DHCP and DNS settings |
| `firewall-zones` | `/v2/api/site/{site}/firewall/zone` | Zone membership (zone-based firewall) |
| `firewall-policies` | `/v2/api/site/{site}/firewall-policies` | Every policy, kept in evaluation order |
| `firewall-rules-legacy` | `/api/s/{site}/rest/firewallrule` | Pre-zone firewall rules, on older firmware |
| `firewall-groups` | `/api/s/{site}/rest/firewallgroup` | Address and port groups |
| `port-forwards` | `/api/s/{site}/rest/portforward` | Should stay empty: this lab has zero port forwards |
| `wifi` | `/api/s/{site}/rest/wlanconf` | SSIDs, security mode, VLAN mapping (passphrases redacted) |
| `static-routes` | `/api/s/{site}/rest/routing` | Static routes |
| `port-profiles` | `/api/s/{site}/rest/portconf` | Switch port profiles (native and tagged VLANs) |

A section the controller doesn't have (HTTP 404) is skipped with a warning, so the same script works across firmware versions. These are the controller's internal endpoints; check each one on the live gateway with `--dry-run` after an update.

## Design decisions

| Decision | Reason |
|---|---|
| **Read-only identity:** an API key, or a dedicated local **view-only** admin | The backup job can never change the network. If its credential leaked, it would expose config but not control |
| **Secrets redacted before anything touches disk** | UniFi marks secret fields with `x_` (`x_passphrase`, `x_secret`); those and names like `password` and `psk` are replaced with `<redacted>`. An empty secret is kept as empty, which shows the setting is unused without revealing anything |
| **Counters and timestamps dropped; records sorted** | Otherwise every run would look like a change. Records sort by `index` and then name, so firewall policies stay in **evaluation order**, the thing that matters for how they behave |
| **Git, not timestamped copies** | `git log` is the change history, `git diff` shows exactly what changed, and `git show <commit>:firewall-policies.json` shows any past state |
| **The backup repo stays private on Pi 4** | It holds the real network layout. Only the tool lives in this public repo |
| **One alert per change, plus one on failure** | A silent backup job is worse than none: if the API or the credential breaks, the job says so |
| **systemd hardening** | The job runs as its own user with no shell, can only write its state folder (`ProtectSystem=strict`), holds no capabilities and can only open IP sockets |
| **Standard library only** | No pip on the Pi; nothing to patch except Python itself |
| **TLS verified by default** | The gateway's self-signed certificate can be exported and pinned with `UNIFI_CA_FILE`. `UNIFI_INSECURE_TLS=true` exists for first setup and is meant to be turned off |

## Setup

1. **Create the read-only credential** on the gateway. Either:
   - an **API key**: UniFi Network → Settings → Control Plane → Integrations, or
   - a **local admin**: UniFi OS → Admins & Users → add a local-access-only admin with the **View Only** role for Network.

   Use the second option if the API key returns 401 on the classic `/api/s/...` endpoints.
2. **Check the API works**, from Pi 4, before installing anything:
   ```bash
   curl -sk -H "X-API-KEY: <key>" https://192.168.10.1/proxy/network/api/s/default/rest/networkconf | head -c 300
   ```
3. **Put the settings in `ansible/host_vars/pi4.yml`** (gitignored). See `pi4.example.yml` for the variables.
4. **Deploy:**
   ```bash
   ansible-playbook unifi-backup.yml -K --limit pi4
   ```
5. **First run by hand**, then check:
   ```bash
   sudo -u unifi-backup /usr/local/bin/unifi_backup.py --config /etc/unifi-backup/unifi-backup.conf --dry-run
   sudo systemctl start unifi-backup.service
   journalctl -u unifi-backup.service -n 20
   sudo -u unifi-backup git -C /var/lib/unifi-backup/repo log --oneline
   ```
   The first run commits a **baseline** and sends "baseline saved".

## Verification

| Test | Expected |
|---|---|
| `--test-alert` | A test notification on the phone |
| Rename a test firewall policy in the UI, then `systemctl start unifi-backup.service` | "UniFi config CHANGED: firewall-policies.json: +1 -1 lines"; `git show` shows the old and new name |
| `grep -r passphrase /var/lib/unifi-backup/repo` | Only `<redacted>` |
| Revoke the API key, run again | "UniFi backup FAILED" alert with the HTTP status |
| Run twice with no change | The second run prints `no change` and sends nothing |

Tests for the script itself use made-up sample data and a fake gateway:

```bash
cd automation/unifi-backup && python3 -m unittest discover -v -s tests
```

## Reading the backup

```bash
cd /var/lib/unifi-backup/repo
git log --oneline                                  # every change, newest first
git show HEAD                                      # the latest change in full
git log -p -- firewall-policies.json               # the history of the firewall policies only
jq '.[] | {index, name, action}' firewall-policies.json      # the policies in evaluation order
jq '.[] | {name, vlan, ip_subnet}' networks.json             # the VLAN plan
jq 'length' port-forwards.json                     # should be 0
```

## Next

- Turn the backup into **checks**: fail when `port-forwards.json` is not empty, when a Wi-Fi network drops to WPA2 or open, or when a "Block" policy moves below an "Allow" that covers it. This is policy-as-code
- Push a redacted copy to a **private** GitHub repo for an off-box history
- Feed the VLAN and IP data into NetBox once it runs on the k3s cluster
