# Digonto VPN

Your own private VPN (WireGuard) to your **Digonto VPN hub**: reach your home server and your other devices from
anywhere, and send all internet through your own server when you want (public Wi-Fi).

- **Get it from my VPN hub** – logs in to your VPN server over SSH (your key, or it asks for the password) and runs
  `digonto-vpn show NAME` / `digonto-vpn add NAME` there. No copying files by hand.
- Or import a `.conf` file / paste a config from the VPN panel.
- One big Connect button, live speed, "home server reachable" check.
- **All internet** or **Only my devices** – switch any time.
- Connect when the computer starts.
- Devices on the hub: who is online, last seen, traffic.

| System | Handled by |
|---|---|
| DigontoOS / Debian / Ubuntu | NetworkManager (`nmcli`), no root needed |
| Windows 10/11 | [WireGuard for Windows](https://www.wireguard.com/install/) (asks for admin rights per change) |
| macOS 13+ | `wg-quick` from Homebrew (asks for your password) or the WireGuard app |

The hub itself is set up with `digonto-vpn-setup.sh` on a small Debian 13 VPS (panel at http://10.8.0.1:8080, inside the VPN).

Part of the [Digonto](https://digonto.dev) programs – free and open source (AGPL-3.0-or-later). No account, no tracking.
