import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vpnkit import core

K = "aGVsbG8gd29ybGQgdGhpcyBpcyBhIHRlc3Qga2V5IDE="   # 44 chars, valid shape
CONF = f"""[Interface]
# Digonto VPN - main-pc (all internet)
PrivateKey = {K}
Address = 10.8.0.20/24
MTU = 1380
DNS = 1.1.1.1, 9.9.9.9

[Peer]
PublicKey = {K}
PresharedKey = {K}
Endpoint = 95.135.208.35:51820
AllowedIPs = {core.full_allowed()}
PersistentKeepalive = 25
"""
HUB_OUT = "added main-pc = 10.8.0.20\n\n" + CONF + "\n\u2588\u2588\u2580\u2580\u2580\u2588 \u2584\u2584\n\u2588 \u2588\u2588\u2588 \u2588\n"
LIST = """ADDRESS        STATE     MODE TYPE    NAME                 LAST HANDSHAKE    DOWN/UP              ENDPOINT
10.8.0.10      online    vpn  server  digonto-home         2026-12-19 16:40  1.2 GB / 300.0 MB    84.1.2.3:51820
10.8.0.30      offline   all  phone   phone                never             0 B / 0 B
"""


class T(unittest.TestCase):
    def test_check_and_info(self):
        core.check(CONF)
        i = core.info(CONF)
        self.assertEqual(i["address"], "10.8.0.20/24")
        self.assertTrue(i["full"])
        self.assertEqual(i["endpoint"], "95.135.208.35:51820")

    def test_bad(self):
        for bad in ("", "hello", CONF.replace("Endpoint", "X"), CONF.replace(K, "short", 1)):
            with self.assertRaises(core.VpnError):
                core.check(bad)

    def test_mode(self):
        s = core.set_mode(CONF, False)
        self.assertFalse(core.info(s)["full"])
        self.assertIn("AllowedIPs = 10.8.0.0/24", s)
        self.assertNotIn("DNS", s)
        f = core.set_mode(s, True)
        self.assertTrue(core.info(f)["full"])
        self.assertEqual(f.count("DNS ="), 1)
        self.assertLess(f.index("DNS ="), f.index("[Peer]"))
        core.check(f)

    def test_hub_output(self):
        c = core.from_hub_output(HUB_OUT)
        self.assertTrue(c.startswith("[Interface]"))
        self.assertTrue(c.strip().endswith("PersistentKeepalive = 25"))
        self.assertNotIn("\u2588", c)

    def test_list(self):
        rows = core.parse_list(LIST)
        self.assertEqual([r["name"] for r in rows], ["digonto-home", "phone"])
        self.assertEqual(rows[0]["state"], "online")
        self.assertEqual(rows[0]["handshake"], "2026-12-19 16:40")
        self.assertEqual(rows[0]["traffic"], "1.2 GB / 300.0 MB")
        self.assertEqual(rows[0]["endpoint"], "84.1.2.3:51820")
        self.assertEqual(rows[1]["handshake"], "never")

    def test_names(self):
        self.assertEqual(core.valid_device("main-pc"), "main-pc")
        for bad in ("", "a b", "x" * 41, "a;rm"):
            with self.assertRaises(core.VpnError):
                core.valid_device(bad)


if __name__ == "__main__":
    unittest.main()
