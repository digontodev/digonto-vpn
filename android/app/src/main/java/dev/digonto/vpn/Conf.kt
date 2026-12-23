package dev.digonto.vpn

/** WireGuard config helpers, the same rules as the desktop app (vpnkit/core.py). Plain Kotlin: unit-tested. */
class ConfException(msg: String) : Exception(msg)

object Conf {
    const val VPN_NET = "10.8.0.0/24"
    const val HUB_ADDR = "10.8.0.1"
    const val HOME_ADDR = "10.8.0.10"
    val LOCAL_LANS = listOf("192.168.0.0/16")          // stay local even with "all internet" (same rule as the hub)
    private val KEY_RX = Regex("^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw480]=$")

    data class Parsed(val iface: Map<String, String>, val peers: List<Map<String, String>>)

    fun parse(text: String): Parsed {
        val iface = LinkedHashMap<String, String>(); val peers = ArrayList<LinkedHashMap<String, String>>()
        var cur: LinkedHashMap<String, String>? = null
        for (raw in text.lines()) {
            val line = raw.substringBefore('#').trim()
            if (line.isEmpty()) continue
            when {
                line.equals("[interface]", true) -> cur = iface
                line.equals("[peer]", true) -> { cur = LinkedHashMap(); peers.add(cur) }
                '=' in line && cur != null -> cur[line.substringBefore('=').trim()] = line.substringAfter('=').trim()
            }
        }
        return Parsed(iface, peers)
    }

    fun check(text: String): Parsed {
        val c = parse(text)
        val i = c.iface
        if (i.isEmpty()) throw ConfException("This is not a WireGuard config (no [Interface] part).")
        if (!KEY_RX.matches(i["PrivateKey"] ?: "")) throw ConfException("The config has no valid PrivateKey.")
        if (i["Address"].isNullOrBlank()) throw ConfException("The config has no Address.")
        if (c.peers.size != 1) throw ConfException("The config needs exactly one [Peer] (the Digonto VPN hub).")
        val p = c.peers[0]
        if (!KEY_RX.matches(p["PublicKey"] ?: "")) throw ConfException("The hub's PublicKey is missing or wrong.")
        if (p["Endpoint"].isNullOrBlank()) throw ConfException("The config has no Endpoint (the hub's internet address).")
        if (p["AllowedIPs"].isNullOrBlank()) throw ConfException("The config has no AllowedIPs.")
        return c
    }

    private fun ip(s: String): Long = s.split('.').fold(0L) { a, b -> (a shl 8) or (b.toLong() and 255) }
    private fun ipStr(v: Long) = "${v shr 24 and 255}.${v shr 16 and 255}.${v shr 8 and 255}.${v and 255}"

    /** true when (nearly) all internet goes through the tunnel */
    fun isFull(allowed: List<String>): Boolean {
        var total = 0L
        for (a in allowed) {
            val s = a.trim(); if (':' in s || '.' !in s) continue
            val bits = s.substringAfter('/', "32").toIntOrNull() ?: continue
            total += 1L shl (32 - bits)
        }
        return total > (1L shl 31)
    }

    /** everything except the home LANs (they stay local); IPv6 too, so nothing leaks. Same list as the hub writes. */
    fun fullAllowed(): String {
        var nets = listOf(0L to 0)                 // (network, prefix)
        for (lan in LOCAL_LANS) {
            val ex = ip(lan.substringBefore('/')) to lan.substringAfter('/').toInt()
            val next = ArrayList<Pair<Long, Int>>()
            for (n in nets) next += exclude(n, ex)
            nets = next
        }
        return nets.sortedWith(compareBy({ it.first }, { it.second })).joinToString(", ") { "${ipStr(it.first)}/${it.second}" } + ", ::/0"
    }

    private fun contains(n: Pair<Long, Int>, x: Pair<Long, Int>): Boolean {
        if (x.second < n.second) return false
        val mask = if (n.second == 0) 0L else (0xFFFFFFFFL shl (32 - n.second)) and 0xFFFFFFFFL
        return (x.first and mask) == n.first
    }

    /** like Python's ip_network.address_exclude */
    private fun exclude(n: Pair<Long, Int>, ex: Pair<Long, Int>): List<Pair<Long, Int>> {
        if (!contains(n, ex)) return listOf(n)
        if (n == ex) return emptyList()
        val out = ArrayList<Pair<Long, Int>>()
        var cur = n
        while (cur.second < ex.second) {
            val p = cur.second + 1
            val a = cur.first to p
            val b = (cur.first or (1L shl (32 - p))) to p
            if (contains(a, ex)) { out.add(b); cur = a } else { out.add(a); cur = b }
        }
        return out
    }

    /** switch between "all internet" and "only my VPN devices" (AllowedIPs + DNS) */
    fun setMode(text: String, full: Boolean): String {
        val out = ArrayList<String>(); var section = ""; var hadDns = false
        for (r in text.lines()) {
            var raw = r
            val s = raw.trim(); val low = s.lowercase()
            if (low == "[interface]" || low == "[peer]") {
                if (section == "interface" && full && !hadDns) out.add("DNS = 1.1.1.1, 9.9.9.9")
                section = low.trim('[', ']')
            }
            val key = if ('=' in s && !s.startsWith("#")) s.substringBefore('=').trim().lowercase() else ""
            if (section == "interface" && key == "dns") { hadDns = true; if (!full) continue }
            if (section == "peer" && key == "allowedips") raw = "AllowedIPs = " + (if (full) fullAllowed() else VPN_NET)
            out.add(raw)
        }
        if (section == "interface" && full && !hadDns) out.add("DNS = 1.1.1.1, 9.9.9.9")
        return out.joinToString("\n").trimEnd() + "\n"
    }

    /** what `digonto-vpn show NAME` prints on the hub (config + a QR code in block characters) -> just the config */
    fun fromHubOutput(out: String): String {
        val lines = ArrayList<String>(); var take = false
        for (line in out.lines()) {
            if (line.trim() == "[Interface]") take = true
            if (take) {
                val t = line.trim()
                if (t.isNotEmpty() && !Regex("^[#\\[A-Za-z]").containsMatchIn(t)) break
                lines.add(line.trimEnd())
                if (t.startsWith("PersistentKeepalive")) break
            }
        }
        val text = lines.joinToString("\n").trim() + "\n"
        check(text)
        return text
    }

    fun address(text: String) = parse(text).iface["Address"]?.substringBefore(',')?.trim() ?: ""
    fun endpoint(text: String) = parse(text).peers.firstOrNull()?.get("Endpoint") ?: ""
    fun full(text: String) = isFull((parse(text).peers.firstOrNull()?.get("AllowedIPs") ?: "").split(','))

    fun validDevice(name: String): String {
        val n = name.trim()
        if (n.isEmpty() || n.length > 40 || !Regex("[A-Za-z0-9\\-_.]+").matches(n)) throw ConfException("Device name: letters, numbers, - _ . only (no spaces, max 40)")
        return n
    }
}
