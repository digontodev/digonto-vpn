"""Digonto VPN - your own private VPN (WireGuard) to the Digonto VPN hub. PySide6 only."""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import digonto_ui as ui
from vpnkit import __version__ as VERSION
from vpnkit import core

APP_NAME = "Digonto VPN"
SLUG = "digonto-vpn"
INK, SOFT, LINE, PINK, AMBER = ui.INK, ui.SOFT, ui.LINE, ui.PINK, ui.AMBER
OK_C, OFF_C, BLUE = "#059669", "#9A8FB0", "#4F46E5"
TYPES = [("pc", "Desktop PC"), ("laptop", "Laptop"), ("tablet", "Tablet"), ("server", "Server"), ("other", "Other")]

QSS = f"""
QWidget#vpnBody {{ background: #F7F4FB; }}
QFrame#card {{ background: white; border: 1px solid {LINE}; border-radius: 16px; }}
QLabel#big {{ font-size: 22px; font-weight: 700; color: {INK}; }}
QLabel#sub {{ color: {SOFT}; font-size: 13px; }}
QLabel#sec {{ color: {SOFT}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
QLabel#val {{ color: {INK}; font-size: 13px; font-weight: 600; }}
QPushButton#seg {{ background: white; border: 1px solid #D9D0E6; padding: 8px 14px; color: {INK}; font-weight: 600; }}
QPushButton#seg:checked {{ background: #FCE4EA; border-color: {PINK}; }}
QPushButton#big {{ border: none; border-radius: 12px; padding: 12px 28px; font-size: 15px; font-weight: 700; color: white;
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #7B2A74, stop:1 #D8456A); }}
QPushButton#big:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #8C3384, stop:1 #E5557A); }}
QPushButton#big[on="true"] {{ background: white; color: {INK}; border: 1px solid #D9D0E6; }}
QPushButton#big:disabled {{ background: #E9E3F0; color: #A79CB8; }}
"""


def shield(state, size=96):
    """the status picture: a shield, green when connected"""
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor({"up": OK_C, "busy": AMBER}.get(state, OFF_C))
    p.setPen(Qt.NoPen)
    halo = QColor(c)
    halo.setAlpha(40)
    p.setBrush(halo)
    p.drawEllipse(QRectF(0, 0, size, size))
    s = size / 100
    path = QPainterPath()
    path.moveTo(50 * s, 16 * s)
    path.lineTo(78 * s, 26 * s)
    path.lineTo(78 * s, 48 * s)
    path.cubicTo(78 * s, 66 * s, 66 * s, 78 * s, 50 * s, 85 * s)
    path.cubicTo(34 * s, 78 * s, 22 * s, 66 * s, 22 * s, 48 * s)
    path.lineTo(22 * s, 26 * s)
    path.closeSubpath()
    p.setBrush(c)
    p.drawPath(path)
    pen = QPen(QColor("white"), 7 * s, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if state == "up":
        p.drawPolyline([QPointF(38 * s, 50 * s), QPointF(47 * s, 59 * s), QPointF(63 * s, 41 * s)])
    else:
        p.drawLine(QPointF(50 * s, 36 * s), QPointF(50 * s, 52 * s))
        p.drawPoint(QPointF(50 * s, 63 * s))
    p.end()
    return pm


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def speed(n):
    n *= 8
    return f"{n / 1e6:.1f} Mbit/s" if n >= 1e6 else f"{n / 1e3:.0f} kbit/s"


def askpass_program():
    """the program SSH starts to ask for the hub password: this app itself (env DIGONTO_ASKPASS=1)"""
    os.environ["DIGONTO_ASKPASS"] = "1"                    # inherited by ssh -> by the askpass child
    if getattr(sys, "frozen", False):
        return sys.executable
    if core.WIN:
        return None                                         # from source on Windows: keys only
    p = os.path.join(core.data_dir(), "askpass.sh")
    with open(p, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.abspath(__file__)}" "$@"\n')
    os.chmod(p, 0o700)
    return p


def askpass_main():
    """started by ssh: ask for the password in a small window, print it, exit"""
    app = QApplication(sys.argv[:1])
    prompt = " ".join(sys.argv[1:]).strip() or "Password"
    yes_no = "(yes/no" in prompt
    if yes_no:
        ok = QMessageBox.question(None, APP_NAME, prompt) == QMessageBox.Yes
        print("yes" if ok else "no")
        return 0 if ok else 1
    t, ok = QInputDialog.getText(None, APP_NAME + " - hub login",
                                 "SSH password for the VPN hub\n(" + prompt.rstrip(": ") + ")", QLineEdit.Password)
    if not ok:
        return 1
    sys.stdout.write(t + "\n")
    sys.stdout.flush()
    del app
    return 0


class Worker(QObject):
    """runs slow things (SSH, nmcli, admin prompts) off the window's thread"""
    done = Signal(object, object, object)                    # callback, result, error

    def run(self, fn, cb):
        def go():
            try:
                self.done.emit(cb, fn(), None)
            except Exception as e:                           # shown to the user, never a crash
                self.done.emit(cb, None, e)
        threading.Thread(target=go, daemon=True).start()


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.icon = ui.app_icon(HERE, SLUG)
        self.setWindowIcon(self.icon)
        ui.fit_window(self, 760, 720)
        self.setMinimumSize(560, 560)
        self.be = core.backend()
        self.settings = core.load_settings()
        self.state = "missing"
        self.busy = False
        self.last = None
        self.home_ok = None
        self.w = Worker()
        self.w.done.connect(lambda cb, r, e: cb(r, e))
        self.build_menu()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.page_start())
        self.stack.addWidget(self.page_main())
        body = QWidget(objectName="vpnBody")
        body.setStyleSheet(QSS)
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(ui.scrolled(self.stack) if hasattr(ui, "scrolled") else self.stack)
        hd = ui.make_header(APP_NAME, "Your own private VPN to your devices and home server", self.icon, self.about)
        ui.wrap_with_header(self, hd, body)
        self.timer = QTimer(self, interval=2000, timeout=self.tick)
        self.refresh()

    # ---------------------------------------------------------------- menu
    def build_menu(self):
        mb = self.menuBar()
        fm = mb.addMenu("VPN")
        fm.addAction(QAction("Connect / disconnect", self, shortcut="Ctrl+Return", triggered=self.toggle))
        fm.addSeparator()
        fm.addAction(QAction("Get from my VPN hub …", self, shortcut="Ctrl+G", triggered=self.from_hub))
        fm.addAction(QAction("Import a .conf file …", self, shortcut="Ctrl+O", triggered=self.import_file))
        fm.addAction(QAction("Paste a config …", self, shortcut="Ctrl+Shift+V", triggered=self.paste))
        fm.addAction(QAction("Devices on the hub …", self, shortcut="Ctrl+D", triggered=self.devices))
        fm.addSeparator()
        fm.addAction(QAction("Remove from this computer …", self, triggered=self.remove))
        fm.addSeparator()
        fm.addAction(QAction("Exit", self, shortcut="Ctrl+Q", triggered=self.close))
        hm = mb.addMenu("Help")
        hm.addAction(QAction("About Digonto VPN", self, triggered=self.about))

    # ---------------------------------------------------------------- pages
    def card(self):
        f = QFrame(objectName="card")
        v = QVBoxLayout(f)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(10)
        return f, v

    def page_start(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(40, 30, 40, 30)
        v.setSpacing(14)
        pic = QLabel(alignment=Qt.AlignCenter)
        pic.setPixmap(shield("down", 110))
        v.addWidget(pic)
        t = QLabel("Set up your private VPN", objectName="big", alignment=Qt.AlignCenter)
        v.addWidget(t)
        s = QLabel("This computer joins your Digonto VPN: it reaches your home server and your other devices from "
                   "anywhere, and can send all its internet through your own server.", objectName="sub",
                   alignment=Qt.AlignCenter, wordWrap=True)
        v.addWidget(s)
        ok, why = self.be.available()
        if not ok:
            warn = QLabel("⚠ " + why, wordWrap=True, alignment=Qt.AlignCenter)
            warn.setStyleSheet("color:#B45309; font-weight:600; padding:8px;")
            v.addWidget(warn)
            if core.WIN:
                b = QPushButton("Get WireGuard for Windows", objectName="dgPlain")
                b.clicked.connect(lambda: ui.open_external("https://www.wireguard.com/install/"))
                v.addWidget(b, 0, Qt.AlignCenter)
        f, cv = self.card()
        for text, sub, fn, pri in (("Get it from my VPN hub", "Logs in to your VPN server over SSH and makes this "
                                    "computer a device (or takes its existing config).", self.from_hub, True),
                                   ("Import a .conf file", "A WireGuard file you downloaded from the VPN panel.",
                                    self.import_file, False),
                                   ("Paste a config", "Copied from the panel or from `digonto-vpn show NAME`.",
                                    self.paste, False)):
            row = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(QLabel(text, objectName="val"))
            col.addWidget(QLabel(sub, objectName="sub", wordWrap=True))
            row.addLayout(col, 1)
            b = QPushButton("Start" if pri else "Choose", objectName="dgPrimary" if pri else "dgPlain")
            b.clicked.connect(fn)
            row.addWidget(b)
            cv.addLayout(row)
        v.addWidget(f)
        v.addStretch(1)
        return w

    def page_main(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(36, 26, 36, 26)
        v.setSpacing(14)
        f, cv = self.card()
        top = QHBoxLayout()
        self.pic = QLabel()
        top.addWidget(self.pic)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.title = QLabel(objectName="big")
        self.subt = QLabel(objectName="sub", wordWrap=True)
        col.addStretch(1)
        col.addWidget(self.title)
        col.addWidget(self.subt)
        col.addStretch(1)
        top.addLayout(col, 1)
        self.btn = QPushButton(objectName="big")
        self.btn.clicked.connect(self.toggle)
        top.addWidget(self.btn, 0, Qt.AlignVCenter)
        cv.addLayout(top)
        self.live = QLabel(objectName="sub")
        cv.addWidget(self.live)
        v.addWidget(f)

        f2, c2 = self.card()
        c2.addWidget(QLabel("THIS COMPUTER", objectName="sec"))
        grid = QFormLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        self.v_addr, self.v_srv, self.v_sys = QLabel(objectName="val"), QLabel(objectName="val"), QLabel(objectName="val")
        for v_ in (self.v_addr, self.v_srv):
            v_.setTextInteractionFlags(Qt.TextSelectableByMouse)
        grid.addRow(QLabel("VPN address", objectName="sub"), self.v_addr)
        grid.addRow(QLabel("VPN hub", objectName="sub"), self.v_srv)
        grid.addRow(QLabel("Handled by", objectName="sub"), self.v_sys)
        c2.addLayout(grid)
        c2.addSpacing(6)
        c2.addWidget(QLabel("WHAT GOES THROUGH THE VPN", objectName="sec"))
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.m_full = QPushButton("All internet", objectName="seg", checkable=True)
        self.m_vpn = QPushButton("Only my devices", objectName="seg", checkable=True)
        self.m_full.setStyleSheet("border-top-left-radius:10px;border-bottom-left-radius:10px;")
        self.m_vpn.setStyleSheet("border-top-right-radius:10px;border-bottom-right-radius:10px;")
        self.m_full.clicked.connect(lambda: self.set_mode(True))
        self.m_vpn.clicked.connect(lambda: self.set_mode(False))
        seg.addWidget(self.m_full)
        seg.addWidget(self.m_vpn)
        seg.addStretch(1)
        c2.addLayout(seg)
        self.m_help = QLabel(objectName="sub", wordWrap=True)
        c2.addWidget(self.m_help)
        self.auto = QCheckBox("Connect when the computer starts")
        self.auto.clicked.connect(self.set_auto)
        c2.addWidget(self.auto)
        v.addWidget(f2)

        f3, c3 = self.card()
        c3.addWidget(QLabel("MORE", objectName="sec"))
        row = QHBoxLayout()
        for text, fn in (("Devices on the hub …", self.devices), ("Get a new config from the hub …", self.from_hub),
                         ("Import …", self.import_file)):
            b = QPushButton(text, objectName="dgPlain")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        c3.addLayout(row)
        v.addWidget(f3)
        v.addStretch(1)
        return w

    # ---------------------------------------------------------------- state
    def refresh(self):
        def get():
            st = self.be.state() if self.be.available()[0] else "missing"
            if st == "missing" and core.current() and not core.WIN and not core.MAC:
                return "down"                                # imported before, but removed from NetworkManager
            return st
        self.w.run(get, self.got_state)

    def got_state(self, st, err):
        if err:
            st = "missing" if not core.current() else "down"
        self.state = st
        have = bool(core.current())
        self.stack.setCurrentIndex(1 if have else 0)
        if not have:
            self.timer.stop()
            return
        self.draw()
        if not self.timer.isActive():
            self.timer.start()

    def draw(self):
        c = core.current()
        i = core.info(c)
        up = self.state == "up"
        self.pic.setPixmap(shield("busy" if self.busy else ("up" if up else "down"), 84))
        self.title.setText("Working …" if self.busy else ("Connected" if up else
                           "Use the WireGuard app" if self.state == "app" else "Not connected"))
        mode = "all internet goes through your VPN" if i["full"] else "only your own devices go through the VPN"
        self.subt.setText(("You are inside your private network – " + mode) if up else
                          ("Switch it on to reach your home server and devices from anywhere."
                           if self.state != "app" else "macOS: switch the tunnel on in the WireGuard app."))
        self.btn.setText("Disconnect" if up else "Connect")
        self.btn.setProperty("on", "true" if up else "false")
        self.btn.style().unpolish(self.btn)
        self.btn.style().polish(self.btn)
        self.btn.setEnabled(not self.busy)
        self.v_addr.setText(i["address"] or "–")
        self.v_srv.setText(i["endpoint"] or "–")
        self.v_sys.setText(self.be.name)
        self.m_full.setChecked(i["full"])
        self.m_vpn.setChecked(not i["full"])
        self.m_help.setText("All internet: websites see your VPN server's address (good on public Wi-Fi). Your home "
                            "network (192.168.x.x) stays direct." if i["full"] else
                            "Only my devices: normal internet stays direct; 10.8.0.x (home server, other devices) "
                            "goes through the VPN.")
        self.auto.setVisible(self.be.can_auto)
        if self.be.can_auto and hasattr(self.be, "auto") and not self.busy:
            try:
                self.auto.setChecked(self.be.auto())
            except core.VpnError:
                pass
        if not up:
            self.live.setText("")

    def tick(self):
        if not self.isVisible() or self.busy:
            return
        self.refresh()
        b = self.be.bytes()
        if self.state == "up":
            txt = ""
            if b:
                if self.last:
                    d = (b[0] - self.last[0]) / 2, (b[1] - self.last[1]) / 2
                    txt = f"↓ {speed(max(d[0], 0))}   ↑ {speed(max(d[1], 0))}   ·   {human(b[0])} in, {human(b[1])} out   ·   "
                self.last = b
            self.w.run(core.home_check, lambda ok, e: self.live.setText(
                txt + ("Home server reachable ✓" if ok else "Home server not reachable right now")))
        else:
            self.last = None

    # ---------------------------------------------------------------- actions
    def do(self, fn, msg_ok=None):
        self.busy = True
        if core.current():
            self.draw()

        def done(r, e):
            self.busy = False
            if e:
                QMessageBox.warning(self, APP_NAME, str(e))
            elif msg_ok:
                ui_toast(self, msg_ok)
            self.refresh()
        self.w.run(fn, done)

    def toggle(self):
        if not core.current():
            return self.from_hub()
        ok, why = self.be.available()
        if not ok:
            return QMessageBox.warning(self, APP_NAME, why)
        if self.state == "up":
            self.do(self.be.down)
        else:
            def up():
                if self.be.state() == "missing":
                    self.be.install(core.current())
                self.be.up()
            self.do(up)

    def use(self, text, what):
        try:
            core.check(text)
        except core.VpnError as e:
            return QMessageBox.warning(self, APP_NAME, str(e))
        core.write_private(core.conf_path(), text)
        ok, why = self.be.available()
        if not ok:
            QMessageBox.information(self, APP_NAME, "Config saved. " + why)
            return self.refresh()
        self.do(lambda: self.be.install(text), what)

    def import_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "WireGuard config", os.path.expanduser("~"), "WireGuard (*.conf);;All files (*)")
        if p:
            try:
                with open(p, encoding="utf-8") as f:
                    self.use(f.read(), "Config imported")
            except (OSError, UnicodeDecodeError) as e:
                QMessageBox.warning(self, APP_NAME, str(e))

    def paste(self):
        d = QDialog(self)
        d.setWindowTitle("Paste a config")
        v = QVBoxLayout(d)
        v.addWidget(QLabel("Paste the whole config, from [Interface] to PersistentKeepalive:"))
        box = QPlainTextEdit()
        box.setFont(QFont("monospace"))
        box.setPlainText(QGuiApplication.clipboard().text() if "[Interface]" in QGuiApplication.clipboard().text() else "")
        v.addWidget(box)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        d.resize(560, 380)
        if d.exec():
            self.use(box.toPlainText().strip() + "\n", "Config saved")

    def hub_form(self, title, need_device=True):
        d = QDialog(self)
        d.setWindowTitle(title)
        v = QVBoxLayout(d)
        info = QLabel("Your VPN hub is the VPS where digonto-vpn-setup.sh runs. This app logs in over SSH (your SSH key, "
                      "or it asks for the password) and runs digonto-vpn there.", wordWrap=True)
        info.setStyleSheet(f"color:{SOFT};")
        v.addWidget(info)
        form = QFormLayout()
        host = QLineEdit(self.settings.get("hub", ""), placeholderText="e.g. 95.135.208.35  or  vpn.example.com")
        user = QLineEdit(self.settings.get("user", "root"))
        form.addRow("Hub address", host)
        form.addRow("SSH user", user)
        dev = typ = full = None
        if need_device:
            dev = QLineEdit(self.settings.get("device", ""))
            typ = QComboBox()
            for k, n in TYPES:
                typ.addItem(n, k)
            typ.setCurrentIndex(1 if any(x in dev.text() for x in ("book", "laptop", "mac")) else 0)
            full = QComboBox()
            full.addItem("All internet through the VPN", True)
            full.addItem("Only my devices through the VPN", False)
            form.addRow("This device's name", dev)
            form.addRow("Type", typ)
            form.addRow("For a new device", full)
        v.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        d.resize(520, 0)
        if not d.exec():
            return None
        self.settings.update(hub=host.text().strip(), user=user.text().strip() or "root")
        if need_device:
            self.settings["device"] = dev.text().strip()
        core.save_settings(self.settings)
        return {"host": host.text().strip(), "user": user.text().strip() or "root",
                "device": dev.text().strip() if dev else "", "type": typ.currentData() if typ else "pc",
                "full": full.currentData() if full else True}

    def from_hub(self):
        f = self.hub_form("Get it from my VPN hub")
        if not f:
            return
        ap = askpass_program()

        def get():
            return core.get_from_hub(f["host"], f["user"], f["device"], f["type"], f["full"], ap)

        def done(r, e):
            self.busy = False
            if e:
                QMessageBox.warning(self, APP_NAME, str(e))
                return self.refresh()
            text, created = r
            self.use(text, ("New device “%s” created on the hub" if created else "Config of “%s” taken from the hub")
                     % f["device"])
        self.busy = True
        self.w.run(get, done)

    def devices(self):
        if not self.settings.get("hub"):
            if not self.hub_form("Devices on the hub", need_device=False):
                return
        ap = askpass_program()

        def done(rows, e):
            if e:
                return QMessageBox.warning(self, APP_NAME, str(e))
            d = QDialog(self)
            d.setWindowTitle("Devices on the hub " + self.settings["hub"])
            v = QVBoxLayout(d)
            t = QTableWidget(len(rows), 6)
            t.setHorizontalHeaderLabels(["Name", "VPN address", "State", "Tunnel", "Last seen", "Down / up"])
            for r, x in enumerate(rows):
                for c, val in enumerate((x["name"], x["ip"], x["state"], "all internet" if x["mode"] == "all" else "only VPN",
                                         x["handshake"], x["traffic"])):
                    it = QTableWidgetItem(val)
                    if c == 2:
                        it.setForeground(QColor(OK_C if val == "online" else OFF_C))
                    t.setItem(r, c, it)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            t.horizontalHeader().setStretchLastSection(True)
            t.verticalHeader().hide()
            t.setEditTriggers(QTableWidget.NoEditTriggers)
            v.addWidget(t)
            note = QLabel("Add, rename or remove devices in the VPN panel (http://10.8.0.1:8080, inside the VPN).")
            note.setStyleSheet(f"color:{SOFT};")
            v.addWidget(note)
            d.resize(760, 380)
            d.exec()
        self.w.run(lambda: core.hub_devices(self.settings["hub"], self.settings.get("user", "root"), ap), done)

    def set_mode(self, full):
        c = core.current()
        if not c or core.info(c)["full"] == full:
            return self.draw()
        self.use(core.set_mode(c, full), "All internet now goes through the VPN" if full else "Only your devices go through the VPN")

    def set_auto(self, on):
        self.do(lambda: self.be.set_auto(on), "Connects at start" if on else "Connects only when you say so")

    def remove(self):
        if not core.current():
            return
        if QMessageBox.question(self, APP_NAME, "Remove the VPN from this computer?\n\nThe device stays on the hub; you "
                                "can get its config again later.") != QMessageBox.Yes:
            return

        def rm():
            try:
                self.be.down()
            except core.VpnError:
                pass
            self.be.remove()
            os.remove(core.conf_path())
        self.do(rm, "Removed from this computer")

    def about(self):
        html = ("<p>Your own private VPN (WireGuard) to the Digonto VPN hub: reach your home server and your devices "
                "from anywhere, and send all internet through your own server when you want.</p>"
                "<p>No account, no tracking: this app talks only to your own VPN hub.</p>")
        fr = getattr(ui, "_dg_frame", None)
        if fr is not None and hasattr(fr, "about_window"):
            fr.about_window(self, APP_NAME, VERSION, html, self.icon)
        else:
            QMessageBox.about(self, f"About {APP_NAME}", f"<h3>{APP_NAME} {VERSION}</h3>" + html)


def ui_toast(win, text):
    t = getattr(win, "_toast_l", None)
    if t is None:
        t = win._toast_l = QLabel(win)
        t.setStyleSheet("background:#2A1241; color:white; padding:8px 16px; border-radius:10px; font-weight:600;")
    t.setText(text)
    t.adjustSize()
    t.move((win.width() - t.width()) // 2, win.height() - t.height() - 28)
    t.show()
    t.raise_()
    QTimer.singleShot(2600, t.hide)


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    if os.environ.get("DIGONTO_ASKPASS") == "1" and len(sys.argv) > 1 and not sys.argv[1].startswith("--"):
        sys.exit(askpass_main())
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv)
    if ui.forward_to_running(SLUG, []):
        os._exit(0)
    ui.setup_app(app, APP_NAME, SLUG, ui.app_icon(HERE, SLUG))
    w = Main()
    w.show()
    ui.serve_single(SLUG, w, lambda p: w)
    rc = app.exec()
    os._exit(rc)


if __name__ == "__main__":
    main()
