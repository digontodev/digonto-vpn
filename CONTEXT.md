# CONTEXT – Digonto VPN

> Read this first. It says what this repo is and the rules for working in it.
> Status, version and open work are in [PROJECT_NOTES.md](PROJECT_NOTES.md).

## What it is
**Digonto VPN** – the desktop app for the Digonto VPN (WireGuard). It connects this computer to the **Digonto VPN hub**
(a Debian 13 VPS set up with `digonto-vpn-setup.sh`, network 10.8.0.0/24, hub 10.8.0.1, home server 10.8.0.10).
One of the Digonto (দিগন্ত) programs by Razaur (GitHub org **digontodev**). AGPL-3.0-or-later. In the Digonto Store / DigontoOS.

## Tech
- Python 3.12 + PySide6 (Qt 6). Entry point: `digonto_vpn.py` (window). Engine: `vpnkit/core.py` (standard library only).
- Linux: NetworkManager connection `digonto-vpn` (`nmcli connection import type wireguard`), live bytes from /sys/class/net.
- Windows: `wireguard.exe /installtunnelservice` (service `WireGuardTunnel$digonto-vpn`), started through `runas`.
- macOS: `wg-quick` via `osascript … with administrator privileges`, else the config is opened in the WireGuard app.
- The hub over SSH: `ssh USER@HUB digonto-vpn show|add|list`. Password logins: the app is its own `SSH_ASKPASS`
  (env `DIGONTO_ASKPASS=1` → a password window, `askpass_main()`).
- Config + settings: `~/.config/digonto-vpn/` (Windows `%APPDATA%\Digonto\VPN`, macOS `~/Library/Application Support/Digonto/VPN`), mode 600.
- Debian packages the .deb depends on: libxcb-cursor0, network-manager, wireguard-tools, openssh-client.

## Structure
- `digonto_vpn.py` – window: start page (get from hub / import / paste), status card, mode, devices dialog.
- `vpnkit/core.py` – configs (parse, check, all-internet ↔ only-VPN), hub over SSH, system backends.
- `digonto_ui.py`, `digonto_frame.py` – shared Digonto look (same files in every app).
- `tests/test_core.py` – `python3 -m unittest discover tests`.
- `packaging/`, `.github/workflows/release.yml`, `tools/sync-brand.sh` – same as every Digonto app.

## Build and release
Raise `version` in `digonto-app.json` and `vpnkit/__init__.py`, push, **Actions → Release → Run workflow** with *publish*.

## Rules (keep them)
- The icon comes from `digontodev/digonto-brand` (`source/apps/digonto-vpn.svg`).
- Talks only to the user's own hub. No accounts, no telemetry.
- Never store or log SSH passwords; the private key file stays mode 600.
- "All internet" must keep 192.168.0.0/16 local (same list as the hub's `full_allowed()`).
