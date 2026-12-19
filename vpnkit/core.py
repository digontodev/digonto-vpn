"""Digonto VPN - the engine: WireGuard configs, the hub over SSH, connect / disconnect on Linux, Windows and macOS.

Standard library only. The window (digonto_vpn.py) calls these functions; nothing here touches Qt.
  Linux    NetworkManager (nmcli) - the connection is called "digonto-vpn"; no root needed in a desktop session.
  Windows  WireGuard for Windows (wireguard.exe /installtunnelservice) - asks for admin rights once per change.
  macOS    wg-quick from Homebrew (asks for the admin password), else the config is handed to the WireGuard app.
"""
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

NAME = "digonto-vpn"                     # connection / tunnel name on every system
VPN_NET = "10.8.0.0/24"
HUB_ADDR = "10.8.0.1"
HOME_ADDR = "10.8.0.10"                  # digonto-home (the home server) inside the VPN
LOCAL_LANS = ["192.168.0.0/16"]          # stay local even with "all internet" (same rule as the hub)
WIN = sys.platform.startswith("win")
MAC = sys.platform == "darwin"
NOWIN = 0x08000000 if WIN else 0         # CREATE_NO_WINDOW


class VpnError(Exception):
    pass


# ------------------------------------------------------------------ files
def data_dir():
    if WIN:
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Digonto", "VPN")
    elif MAC:
        d = os.path.expanduser("~/Library/Application Support/Digonto/VPN")
    else:
        d = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "digonto-vpn")
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def conf_path():
    return os.path.join(data_dir(), NAME + ".conf")


def settings_path():
    return os.path.join(data_dir(), "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    s.setdefault("hub", "")
    s.setdefault("user", "root")
    s.setdefault("device", socket.gethostname().split(".")[0].lower()[:40])
    return s


def save_settings(s):
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, settings_path())


def write_private(path, text):
    """a file only this user can read (the config holds the private key)"""
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(path + ".tmp", path)


# ------------------------------------------------------------------ configs
KEY_RX = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=$")


def parse(text):
    """WireGuard .conf -> {"interface": {...}, "peers": [{...}]}; keys keep their usual spelling"""
    out, cur = {"interface": {}, "peers": []}, None
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower() == "[interface]":
            cur = out["interface"]
        elif line.lower() == "[peer]":
            cur = {}
            out["peers"].append(cur)
        elif "=" in line and cur is not None:
            k, v = line.split("=", 1)
            cur[k.strip()] = v.strip()
    return out


def check(text):
    """raise VpnError with a clear message when this is not a usable WireGuard config; return the parsed config"""
    c = parse(text)
    i = c["interface"]
    if not i:
        raise VpnError("This is not a WireGuard config (no [Interface] part).")
    if not KEY_RX.match(i.get("PrivateKey", "")):
        raise VpnError("The config has no valid PrivateKey.")
    if not i.get("Address"):
        raise VpnError("The config has no Address.")
    if len(c["peers"]) != 1:
        raise VpnError("The config needs exactly one [Peer] (the Digonto VPN hub).")
    p = c["peers"][0]
    if not KEY_RX.match(p.get("PublicKey", "")):
        raise VpnError("The hub's PublicKey is missing or wrong.")
    if not p.get("Endpoint"):
        raise VpnError("The config has no Endpoint (the hub's internet address).")
    if not p.get("AllowedIPs"):
        raise VpnError("The config has no AllowedIPs.")
    return c


def info(text):
    """what the window shows about a config"""
    c = parse(text)
    i, p = c["interface"], (c["peers"] or [{}])[0]
    allowed = [a.strip() for a in p.get("AllowedIPs", "").split(",") if a.strip()]
    return {"address": i.get("Address", "").split(",")[0].strip(), "endpoint": p.get("Endpoint", ""),
            "dns": i.get("DNS", ""), "full": is_full(allowed), "allowed": allowed, "mtu": i.get("MTU", "")}


def is_full(allowed):
    """True when (nearly) all internet goes through the tunnel"""
    total = 0
    for a in allowed:
        try:
            n = ipaddress.ip_network(a, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            total += n.num_addresses
    return total > 2 ** 31


def full_allowed():
    """everything except the home LANs (they stay local); IPv6 too -> no leak.  Same list as the hub writes."""
    nets = [ipaddress.ip_network("0.0.0.0/0")]
    for lan in LOCAL_LANS:
        ex = ipaddress.ip_network(lan)
        nxt = []
        for n in nets:
            nxt += list(n.address_exclude(ex)) if ex.subnet_of(n) else [n]
        nets = nxt
    return ", ".join(str(n) for n in sorted(nets)) + ", ::/0"


def set_mode(text, full):
    """switch a config between 'all internet' and 'only VPN devices' (AllowedIPs + DNS)"""
    out, section, had_dns = [], "", False
    for raw in text.splitlines():
        s = raw.strip()
        low = s.lower()
        if low in ("[interface]", "[peer]"):
            if section == "interface" and full and not had_dns:
                out.append("DNS = 1.1.1.1, 9.9.9.9")
            section = low[1:-1]
        key = s.split("=", 1)[0].strip().lower() if "=" in s and not s.startswith("#") else ""
        if section == "interface" and key == "dns":
            had_dns = True
            if not full:
                continue
        if section == "peer" and key == "allowedips":
            raw = "AllowedIPs = " + (full_allowed() if full else VPN_NET)
        out.append(raw)
    if section == "interface" and full and not had_dns:
        out.append("DNS = 1.1.1.1, 9.9.9.9")
    return "\n".join(out).rstrip() + "\n"


def from_hub_output(out):
    """the text `digonto-vpn show NAME` prints (config + a QR code in block characters) -> just the config"""
    lines, take = [], False
    for line in out.splitlines():
        if line.strip() == "[Interface]":
            take = True
        if take:
            if line.strip() and not re.match(r"^[#\[A-Za-z]", line.strip()):
                break                                   # the QR code starts
            lines.append(line.rstrip())
            if line.strip().startswith("PersistentKeepalive"):
                break
    text = "\n".join(lines).strip() + "\n"
    check(text)
    return text


def current():
    try:
        with open(conf_path(), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# ------------------------------------------------------------------ the hub over SSH
def ssh_bin():
    s = shutil.which("ssh")
    if not s and WIN:
        p = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "OpenSSH", "ssh.exe")
        s = p if os.path.exists(p) else None
    if not s:
        raise VpnError("SSH is not installed on this computer (Windows: Settings → Optional features → OpenSSH Client).")
    return s


def hub_run(host, user, args, askpass=None, timeout=40):
    """run `digonto-vpn ARGS` on the hub. askpass = program that asks for the password in a window (or None = keys only)"""
    host = host.strip()
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host or "-"):
        raise VpnError("Hub address: an IP address or a name like vpn.example.com")
    if not re.fullmatch(r"[a-z_][a-z0-9_\-]*", user or "-"):
        raise VpnError("SSH user: letters and numbers only")
    port = None
    if host.count(":") == 1:
        host, port = host.split(":")
    cmd = [ssh_bin(), "-o", "ConnectTimeout=12", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=10"]
    if port:
        cmd += ["-p", port]
    env = dict(os.environ)
    if askpass:
        env.update({"SSH_ASKPASS": askpass, "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": env.get("DISPLAY") or ":0"})
        cmd += ["-o", "NumberOfPasswordPrompts=2"]
    else:
        cmd += ["-o", "BatchMode=yes"]
    cmd += [f"{user}@{host}", "digonto-vpn"] + [shlex_quote(a) for a in args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL,
                           creationflags=NOWIN)
    except subprocess.TimeoutExpired:
        raise VpnError("The hub did not answer in time. Is the address right and is the VPS online?")
    if r.returncode == 255:
        msg = (r.stderr or "").strip().splitlines()
        raise VpnError("Could not log in to the hub over SSH.\n" + (msg[-1] if msg else ""))
    return r.returncode, r.stdout, r.stderr


def shlex_quote(s):
    s = str(s)
    return s if re.fullmatch(r"[A-Za-z0-9._\-/=:]+", s) else "'" + s.replace("'", "'\"'\"'") + "'"


def valid_device(name):
    name = (name or "").strip()
    if not name or len(name) > 40 or not re.fullmatch(r"[A-Za-z0-9\-_.]+", name):
        raise VpnError("Device name: letters, numbers, - _ . only (no spaces, max 40)")
    return name


def get_from_hub(host, user, device, typ="pc", full=True, askpass=None):
    """the config for this device: the existing one, or a new device on the hub. Returns (config text, created?)"""
    device = valid_device(device)
    code, out, err = hub_run(host, user, ["show", device], askpass)
    if code == 0 and "[Interface]" in out:
        return from_hub_output(out), False
    if "no device" not in (out + err):
        raise VpnError("The hub answered: " + (err or out).strip()[:300])
    args = ["add", device, "--type", typ] + ([] if full else ["--split"])
    code, out, err = hub_run(host, user, args, askpass)
    if code != 0:
        raise VpnError("The hub could not add the device: " + (err or out).strip()[:300])
    return from_hub_output(out), True


def hub_devices(host, user, askpass=None):
    """`digonto-vpn list` -> list of dicts"""
    code, out, err = hub_run(host, user, ["list"], askpass)
    if code != 0:
        raise VpnError((err or out).strip()[:300])
    return parse_list(out)


def parse_list(out):
    rows = []
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) >= 5 and re.match(r"\d+\.\d+\.\d+\.\d+", f[0]):
            # ADDRESS STATE MODE TYPE NAME LASTHS(2 words or 'never') DOWN / UP ENDPOINT
            rest = f[5:]
            hs = "never" if rest[:1] == ["never"] else " ".join(rest[:2])
            rest = rest[1:] if hs == "never" else rest[2:]
            rows.append({"ip": f[0], "state": f[1], "mode": f[2], "type": f[3], "name": f[4], "handshake": hs,
                         "traffic": " ".join(rest[:5]), "endpoint": rest[5] if len(rest) > 5 else ""})
    return rows


# ------------------------------------------------------------------ the system's VPN (connect / disconnect / status)
class Backend:
    name = ""
    can_auto = False

    def available(self):
        return True, ""

    def install(self, text):
        raise NotImplementedError

    def up(self):
        raise NotImplementedError

    def down(self):
        raise NotImplementedError

    def state(self):
        """'up' | 'down' | 'missing' (not installed in the system yet)"""
        raise NotImplementedError

    def bytes(self):
        return None

    def remove(self):
        pass

    def set_auto(self, on):
        pass


def _run(cmd, timeout=40, inp=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=inp, creationflags=NOWIN)
    except FileNotFoundError:
        raise VpnError(f"{cmd[0]} is not installed")
    except subprocess.TimeoutExpired:
        raise VpnError(f"{os.path.basename(cmd[0])} did not answer in time")
    return r


class NetworkManager(Backend):
    name = "NetworkManager"
    can_auto = True

    def available(self):
        if not shutil.which("nmcli"):
            return False, "NetworkManager (nmcli) is missing: sudo apt install network-manager wireguard-tools"
        return True, ""

    def _nm(self, *a, check=True):
        r = _run(["nmcli"] + list(a))
        if check and r.returncode != 0:
            raise VpnError((r.stderr or r.stdout).strip() or "nmcli failed")
        return r.stdout

    def install(self, text):
        was_up = self.state() == "up"
        auto = self.auto()
        if self.state() != "missing":
            self._nm("connection", "delete", "id", NAME, check=False)
        d = tempfile.mkdtemp(prefix="dgvpn")
        p = os.path.join(d, NAME + ".conf")             # nmcli names the connection after the file
        try:
            write_private(p, text)
            self._nm("connection", "import", "type", "wireguard", "file", p)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        # not up by itself; keep the user's choice for "connect at start"
        self._nm("connection", "modify", "id", NAME, "connection.autoconnect", "yes" if auto else "no")
        if was_up:
            self.up()

    def up(self):
        self._nm("connection", "up", "id", NAME)

    def down(self):
        self._nm("connection", "down", "id", NAME, check=False)

    def state(self):
        out = self._nm("-t", "-f", "NAME,TYPE", "connection", "show", check=False)
        if not any(l.split(":")[0] == NAME for l in out.splitlines()):
            return "missing"
        act = self._nm("-t", "-f", "NAME", "connection", "show", "--active", check=False)
        return "up" if NAME in act.splitlines() else "down"

    def auto(self):
        out = self._nm("-t", "-g", "connection.autoconnect", "connection", "show", "id", NAME, check=False).strip()
        return out == "yes"

    def set_auto(self, on):
        self._nm("connection", "modify", "id", NAME, "connection.autoconnect", "yes" if on else "no")

    def bytes(self):
        b = f"/sys/class/net/{NAME}/statistics/"
        try:
            return int(open(b + "rx_bytes").read()), int(open(b + "tx_bytes").read())
        except (OSError, ValueError):
            return None

    def remove(self):
        self._nm("connection", "delete", "id", NAME, check=False)


class WindowsWG(Backend):
    """WireGuard for Windows runs each tunnel as a Windows service: WireGuardTunnel$digonto-vpn"""
    name = "WireGuard for Windows"
    can_auto = True

    def exe(self):
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", "")):
            p = os.path.join(base, "WireGuard", "wireguard.exe")
            if base and os.path.exists(p):
                return p
        return shutil.which("wireguard.exe")

    def available(self):
        if not self.exe():
            return False, "WireGuard for Windows is not installed. Get it from wireguard.com/install, then come back."
        return True, ""

    def _admin(self, args):
        """run wireguard.exe / sc.exe as administrator (Windows asks once) and wait"""
        import ctypes
        from ctypes import wintypes

        class SEI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                        ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
        e = SEI()
        e.cbSize = ctypes.sizeof(SEI)
        e.fMask = 0x00000040                             # SEE_MASK_NOCLOSEPROCESS
        e.lpVerb = "runas"
        e.lpFile = args[0]
        e.lpParameters = subprocess.list2cmdline(args[1:])
        e.nShow = 0
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(e)):
            raise VpnError("Windows did not allow the change (admin rights were refused).")
        ctypes.windll.kernel32.WaitForSingleObject(e.hProcess, 60000)
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(e.hProcess, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(e.hProcess)
        return code.value

    def _svc(self):
        return "WireGuardTunnel$" + NAME

    def install(self, text):
        write_private(conf_path(), text)
        if self.state() != "missing":
            self._admin([self.exe(), "/uninstalltunnelservice", NAME])
            time.sleep(1.5)
        if self._admin([self.exe(), "/installtunnelservice", conf_path()]) != 0:
            raise VpnError("WireGuard could not install the tunnel.")

    def up(self):
        if self.state() == "missing":
            return self.install(current())
        self._admin(["sc.exe", "start", self._svc()])

    def down(self):
        self._admin(["sc.exe", "stop", self._svc()])

    def state(self):
        r = _run(["sc.exe", "query", self._svc()])
        if r.returncode != 0 or "1060" in r.stdout:
            return "missing"
        return "up" if "RUNNING" in r.stdout or "START_PENDING" in r.stdout else "down"

    def set_auto(self, on):
        self._admin(["sc.exe", "config", self._svc(), "start=", "auto" if on else "demand"])

    def remove(self):
        if self.state() != "missing":
            self._admin([self.exe(), "/uninstalltunnelservice", NAME])


class MacWG(Backend):
    """macOS: wg-quick (brew install wireguard-tools) with the admin password; else hand the file to the WireGuard app"""
    name = "WireGuard (macOS)"

    def wgq(self):
        for p in ("/opt/homebrew/bin/wg-quick", "/usr/local/bin/wg-quick"):
            if os.path.exists(p):
                return p
        return None

    def available(self):
        if self.wgq():
            return True, ""
        if os.path.exists("/Applications/WireGuard.app"):
            return True, "app"
        return False, "Install WireGuard: the WireGuard app from the App Store, or `brew install wireguard-tools`."

    def _sudo(self, sh):
        script = 'do shell script "%s" with administrator privileges' % sh.replace("\\", "\\\\").replace('"', '\\"')
        r = _run(["osascript", "-e", script], timeout=90)
        if r.returncode != 0:
            raise VpnError((r.stderr or "cancelled").strip())
        return r.stdout

    def install(self, text):
        write_private(conf_path(), text)
        if not self.wgq():
            subprocess.Popen(["open", "-a", "WireGuard", conf_path()])
            raise VpnError("The config was handed to the WireGuard app: confirm the import there, then switch it on in "
                           "the WireGuard app (this app can only switch it with `brew install wireguard-tools`).")

    def up(self):
        if not self.wgq():
            subprocess.Popen(["open", "-a", "WireGuard"])
            return
        self._sudo(f"{self.wgq()} up '{conf_path()}'")

    def down(self):
        if self.wgq():
            self._sudo(f"{self.wgq()} down '{conf_path()}'")

    def state(self):
        if not current():
            return "missing"
        if not self.wgq():
            return "app"
        r = _run(["/bin/ps", "-axo", "command"])
        return "up" if f"wireguard-go utun" in r.stdout and os.path.exists(f"/var/run/wireguard/{NAME}.name") else "down"


def backend():
    if WIN:
        return WindowsWG()
    if MAC:
        return MacWG()
    return NetworkManager()


# ------------------------------------------------------------------ checks
def reachable(host, port, timeout=2.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def home_check():
    """is the home server reachable through the VPN? (its HTTPS start page)"""
    return reachable(HOME_ADDR, 443) or reachable(HOME_ADDR, 80)
