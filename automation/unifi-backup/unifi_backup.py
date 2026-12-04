#!/usr/bin/env python3
"""unifi_backup.py - back up the UniFi gateway's network and security config to git.

Pulls networks (VLANs), firewall zones and policies, port forwards, Wi-Fi
settings, static routes and port profiles from the UniFi gateway's local API.
Removes secrets, writes one sorted JSON file per section, commits the result
to a local git repository and sends a phone notification (ntfy) when anything
changed since the last run.

The point is change detection: a firewall policy edited by hand, a VLAN
added, a port forward that appeared. Every change gets a git commit and a
diff, whoever or whatever made it.

Standard library only (Python 3.9+), so it runs on Raspberry Pi OS with no pip.

Usage:
    unifi_backup.py                     back up, commit, alert on change
    unifi_backup.py --dry-run           fetch and print what would change; write nothing
    unifi_backup.py --test-alert        send a test notification and exit
    unifi_backup.py --config FILE       config file (default /etc/unifi-backup/unifi-backup.conf)

Exit codes: 0 = no change or committed, 1 = error, 2 = config problem.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = "/etc/unifi-backup/unifi-backup.conf"

# Section name -> API path, relative to /proxy/network on a UniFi OS gateway.
# "{site}" is replaced with the site name. A section the controller does not
# have (404) is skipped with a warning, so older or newer firmware still works.
SECTIONS: dict[str, str] = {
    "networks": "/api/s/{site}/rest/networkconf",
    "firewall-zones": "/v2/api/site/{site}/firewall/zone",
    "firewall-policies": "/v2/api/site/{site}/firewall-policies",
    "firewall-rules-legacy": "/api/s/{site}/rest/firewallrule",
    "firewall-groups": "/api/s/{site}/rest/firewallgroup",
    "port-forwards": "/api/s/{site}/rest/portforward",
    "wifi": "/api/s/{site}/rest/wlanconf",
    "static-routes": "/api/s/{site}/rest/routing",
    "port-profiles": "/api/s/{site}/rest/portconf",
}

# UniFi marks secret fields with an "x_" prefix (x_passphrase, x_password,
# x_iapp_key, ...). These names are removed as well, wherever they appear.
SECRET_KEYS = {
    "password", "passphrase", "psk", "secret", "private_key", "preshared_key",
    "radius_secret", "auth_key", "api_key", "token",
}

# Fields that change on their own (counters, timestamps) and would make every
# run look like a change. Removed before comparing.
VOLATILE_KEYS = {
    "last_seen", "uptime", "updated_at", "created_at", "timestamp",
    "rx_bytes", "tx_bytes", "num_sta", "satisfaction",
}

REDACTED = "<redacted>"


# --------------------------------------------------------------------------- config

def load_config(path: str) -> dict[str, str]:
    """Read KEY=value lines. Environment variables with the same name win."""
    cfg: dict[str, str] = {}
    p = Path(path)
    if p.exists():
        for raw in p.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            cfg[key.strip()] = value.strip().strip('"').strip("'")
    for key in list(cfg) + [
        "UNIFI_URL", "UNIFI_SITE", "UNIFI_API_KEY", "UNIFI_USERNAME",
        "UNIFI_PASSWORD", "UNIFI_CA_FILE", "UNIFI_INSECURE_TLS", "BACKUP_DIR",
        "NTFY_URL", "SECTIONS",
    ]:
        if key in os.environ:
            cfg[key] = os.environ[key]
    cfg.setdefault("UNIFI_SITE", "default")
    cfg.setdefault("BACKUP_DIR", "/var/lib/unifi-backup/repo")
    return cfg


def validate_config(cfg: dict[str, str]) -> list[str]:
    problems = []
    if not cfg.get("UNIFI_URL", "").startswith("https://"):
        problems.append("UNIFI_URL must be set and start with https://")
    if not cfg.get("UNIFI_API_KEY") and not (cfg.get("UNIFI_USERNAME") and cfg.get("UNIFI_PASSWORD")):
        problems.append("set UNIFI_API_KEY, or UNIFI_USERNAME and UNIFI_PASSWORD")
    return problems


# --------------------------------------------------------------------------- API client

class UniFiClient:
    """Minimal client for the UniFi OS local API: API-key or username/password login."""

    def __init__(self, cfg: dict[str, str]):
        self.base = cfg["UNIFI_URL"].rstrip("/")
        self.api_key = cfg.get("UNIFI_API_KEY", "")
        self.username = cfg.get("UNIFI_USERNAME", "")
        self.password = cfg.get("UNIFI_PASSWORD", "")
        self.csrf = ""

        ctx = ssl.create_default_context(cafile=cfg.get("UNIFI_CA_FILE") or None)
        if cfg.get("UNIFI_INSECURE_TLS", "").lower() in ("1", "true", "yes"):
            # Lab only: the gateway ships a self-signed certificate. Prefer UNIFI_CA_FILE.
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, Any, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("X-API-KEY", self.api_key)
        if self.csrf:
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self.opener.open(req, timeout=20) as resp:
                raw = resp.read()
                headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, (json.loads(raw) if raw else None), headers
        except urllib.error.HTTPError as err:
            return err.code, None, {}

    def login(self) -> None:
        if self.api_key:
            return
        status, _, headers = self._request(
            "POST", "/api/auth/login",
            {"username": self.username, "password": self.password, "rememberMe": False},
        )
        if status != 200:
            raise RuntimeError(f"login failed (HTTP {status}): check the username and password")
        self.csrf = headers.get("x-csrf-token", "")

    def get(self, path: str) -> tuple[int, Any]:
        status, payload, _ = self._request("GET", "/proxy/network" + path)
        return status, payload


def unwrap(payload: Any) -> Any:
    """Classic endpoints return {"meta": ..., "data": [...]}; v2 endpoints return the list itself."""
    if isinstance(payload, dict) and "data" in payload and "meta" in payload:
        return payload["data"]
    return payload


# --------------------------------------------------------------------------- cleaning

def is_secret(key: str) -> bool:
    k = key.lower()
    return k.startswith("x_") or k in SECRET_KEYS or k.endswith("_password") or k.endswith("_secret")


def clean(obj: Any) -> Any:
    """Redact secrets, drop volatile fields, and sort so the same config always serialises the same way."""
    if isinstance(obj, dict):
        out = {}
        for key in sorted(obj):
            if key in VOLATILE_KEYS:
                continue
            out[key] = REDACTED if is_secret(key) and obj[key] not in ("", None) else clean(obj[key])
        return out
    if isinstance(obj, list):
        items = [clean(x) for x in obj]
        if all(isinstance(x, dict) for x in items):
            items.sort(key=sort_key)
        return items
    return obj


def sort_key(item: dict) -> tuple:
    """Order records by the most human field available, so a reorder in the UI is not a 'change'."""
    index = item.get("index")
    order = f"{index:010d}" if isinstance(index, int) else str(index or "")
    for field in ("name", "_id", "id"):
        if field in item:
            return (order, str(item[field]))
    return (order, json.dumps(item, sort_keys=True))


def render(section_data: Any) -> str:
    return json.dumps(section_data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# --------------------------------------------------------------------------- git + alerts

def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)


def ensure_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "unifi-backup")
        git(repo, "config", "user.email", "unifi-backup@localhost")


def write_sections(repo: Path, sections: dict[str, Any]) -> list[str]:
    """Write each section; return the files whose content changed."""
    changed = []
    for name, data in sections.items():
        target = repo / f"{name}.json"
        text = render(data)
        if not target.exists() or target.read_text() != text:
            target.write_text(text)
            changed.append(target.name)
    return changed


def summarise(repo: Path, changed: list[str]) -> str:
    """One line per changed file: 'firewall-policies.json: +12 -3 lines'."""
    stat = git(repo, "diff", "--cached", "--numstat").stdout.strip().splitlines()
    lines = []
    for row in stat:
        parts = row.split("\t")
        if len(parts) == 3:
            added, removed, name = parts
            lines.append(f"{name}: +{added} -{removed} lines")
    return "\n".join(lines) or "\n".join(changed)


def notify(cfg: dict[str, str], title: str, message: str, priority: str = "default") -> bool:
    url = cfg.get("NTFY_URL", "")
    if not url:
        return False
    req = urllib.request.Request(url, data=message.encode(), method="POST")
    req.add_header("Title", title)
    req.add_header("Priority", priority)
    req.add_header("Tags", "gear")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError):
        return False


# --------------------------------------------------------------------------- main

def fetch_all(client: UniFiClient, cfg: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    wanted = [s.strip() for s in cfg.get("SECTIONS", "").split(",") if s.strip()] or list(SECTIONS)
    site = cfg["UNIFI_SITE"]
    sections: dict[str, Any] = {}
    warnings: list[str] = []
    for name in wanted:
        if name not in SECTIONS:
            warnings.append(f"unknown section '{name}' skipped")
            continue
        status, payload = client.get(SECTIONS[name].format(site=site))
        if status == 200:
            sections[name] = clean(unwrap(payload))
        elif status == 404:
            warnings.append(f"{name}: not on this controller (404), skipped")
        elif status in (401, 403):
            raise RuntimeError(f"{name}: HTTP {status}, the account or API key cannot read it")
        else:
            raise RuntimeError(f"{name}: HTTP {status}")
    if not sections:
        raise RuntimeError("no sections could be read")
    return sections, warnings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--dry-run", action="store_true", help="fetch and compare; write and send nothing")
    ap.add_argument("--test-alert", action="store_true", help="send a test notification and exit")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)

    if args.test_alert:
        ok = notify(cfg, "UniFi backup: test", "Test alert from unifi_backup.py")
        print("test alert sent" if ok else "test alert FAILED (check NTFY_URL)")
        return 0 if ok else 1

    problems = validate_config(cfg)
    if problems:
        for p in problems:
            print(f"config: {p}", file=sys.stderr)
        return 2

    repo = Path(cfg["BACKUP_DIR"])
    try:
        client = UniFiClient(cfg)
        client.login()
        sections, warnings = fetch_all(client, cfg)
    except (RuntimeError, urllib.error.URLError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        if not args.dry_run:
            notify(cfg, "UniFi backup FAILED", str(err), priority="high")
        return 1

    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)

    if args.dry_run:
        for name, data in sections.items():
            target = repo / f"{name}.json"
            state = "unchanged" if target.exists() and target.read_text() == render(data) else "WOULD CHANGE"
            count = len(data) if isinstance(data, list) else 1
            print(f"{name:24} {count:4} records  {state}")
        return 0

    ensure_repo(repo)
    changed = write_sections(repo, sections)
    if not changed:
        print("no change")
        return 0

    git(repo, "add", "-A")
    summary = summarise(repo, changed)
    commit = git(repo, "commit", "-q", "-m", "UniFi config change\n\n" + summary)
    if commit.returncode != 0:
        print(f"error: git commit failed: {commit.stderr.strip()}", file=sys.stderr)
        return 1
    first_run = git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    title = "UniFi backup: baseline saved" if first_run else "UniFi config CHANGED"
    notify(cfg, title, summary, priority="default" if first_run else "high")
    print(f"{title}\n{summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
