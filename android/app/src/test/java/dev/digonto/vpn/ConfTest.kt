package dev.digonto.vpn

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ConfTest {
    private val key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
    private val conf = """
        [Interface]
        PrivateKey = $key
        Address = 10.8.0.5/32
        DNS = 1.1.1.1

        [Peer]
        PublicKey = $key
        Endpoint = vpn.example.com:51820
        AllowedIPs = 10.8.0.0/24
        PersistentKeepalive = 25
    """.trimIndent()

    @Test fun checkOk() {
        val c = Conf.check(conf)
        assertEquals("10.8.0.5/32", c.iface["Address"])
        assertEquals("10.8.0.5/32", Conf.address(conf))
        assertFalse(Conf.full(conf))
    }

    @Test(expected = ConfException::class) fun checkBad() { Conf.check("[Interface]\nAddress = 1.2.3.4") }

    // the same list Python's ipaddress makes for 0.0.0.0/0 minus 192.168.0.0/16
    @Test fun fullAllowedLikeDesktop() {
        assertEquals("0.0.0.0/1, 128.0.0.0/2, 192.0.0.0/9, 192.128.0.0/11, 192.160.0.0/13, 192.169.0.0/16, 192.170.0.0/15, " +
            "192.172.0.0/14, 192.176.0.0/12, 192.192.0.0/10, 193.0.0.0/8, 194.0.0.0/7, 196.0.0.0/6, 200.0.0.0/5, 208.0.0.0/4, " +
            "224.0.0.0/3, ::/0", Conf.fullAllowed())
    }

    @Test fun switchModes() {
        val full = Conf.setMode(conf, true)
        assertTrue(Conf.full(full))
        assertTrue(full.contains("DNS = 1.1.1.1"))
        val split = Conf.setMode(full, false)
        assertFalse(Conf.full(split))
        assertFalse(split.contains("DNS"))
        assertTrue(split.contains("AllowedIPs = 10.8.0.0/24"))
    }

    @Test fun hubOutput() {
        val out = "Device phone\n$conf\n\n█▀▀▀▀▀█ ▄ █▀▀▀▀▀█\n█ ███ █ ▀ █ ███ █"
        assertEquals(conf.trim() + "\n", Conf.fromHubOutput(out))
    }

    @Test fun deviceNames() {
        assertEquals("phone-a21s", Conf.validDevice(" phone-a21s "))
    }

    @Test(expected = ConfException::class) fun badDeviceName() { Conf.validDevice("my phone") }
}
