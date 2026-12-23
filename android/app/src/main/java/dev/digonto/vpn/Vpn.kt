package dev.digonto.vpn

import android.app.Application
import android.content.Context
import com.jcraft.jsch.ChannelExec
import com.jcraft.jsch.HostKey
import com.jcraft.jsch.HostKeyRepository
import com.jcraft.jsch.JSch
import com.jcraft.jsch.UserInfo
import com.wireguard.android.backend.GoBackend
import com.wireguard.android.backend.Tunnel
import com.wireguard.config.Config
import java.io.File
import java.net.InetSocketAddress
import java.net.Socket
import java.security.MessageDigest
import java.util.Base64

/** the one tunnel, "digonto" */
class DgTunnel : Tunnel {
    @Volatile var state = Tunnel.State.DOWN
    var listener: ((Tunnel.State) -> Unit)? = null
    override fun getName() = "digonto"
    override fun onStateChange(newState: Tunnel.State) { state = newState; listener?.invoke(newState) }
}

object Vpn {
    lateinit var backend: GoBackend
    val tunnel = DgTunnel()
    private lateinit var dir: File

    fun init(ctx: Context) {
        dir = ctx.filesDir
        backend = GoBackend(ctx)
        // "Always-on VPN" in Android's settings starts us without the app: bring the tunnel up with the saved config
        GoBackend.setAlwaysOnCallback { config()?.let { runCatching { up(it) } } }
        if (backend.runningTunnelNames.contains(tunnel.name)) tunnel.state = Tunnel.State.UP
    }

    private val file get() = File(dir, "digonto.conf")
    fun config(): String? = file.takeIf { it.exists() }?.readText()
    fun save(text: String) { Conf.check(text); file.writeText(text); file.setReadable(false, false); file.setReadable(true, true) }
    fun remove() { runCatching { down() }; file.delete() }

    fun up(text: String) { backend.setState(tunnel, Tunnel.State.UP, Config.parse(text.byteInputStream())) }
    fun down() { backend.setState(tunnel, Tunnel.State.DOWN, null) }
    val isUp get() = tunnel.state == Tunnel.State.UP

    data class Stats(val rx: Long, val tx: Long, val handshake: Long)

    fun stats(): Stats? = runCatching {
        val s = backend.getStatistics(tunnel)
        val hs = s.peers().mapNotNull { s.peer(it)?.latestHandshakeEpochMillis }.maxOrNull() ?: 0L
        Stats(s.totalRx(), s.totalTx(), hs)
    }.getOrNull()

    fun reachable(host: String, port: Int, ms: Int = 2000) = runCatching { Socket().use { it.connect(InetSocketAddress(host, port), ms) }; true }.getOrDefault(false)
    fun homeCheck() = reachable(Conf.HOME_ADDR, 443) || reachable(Conf.HOME_ADDR, 80)
}

class App : Application() {
    override fun onCreate() { super.onCreate(); Vpn.init(this) }
}

/** runs `digonto-vpn ...` on the hub over SSH, like the desktop app; the password is only used for this login */
class Hub(private val ctx: Context, hostPort: String, private val user: String, private val password: String?) {
    private val host = hostPort.substringBefore(':').trim()
    private val port = hostPort.substringAfter(':', "22").toIntOrNull() ?: 22
    var askTrust: ((String, Boolean) -> Boolean)? = null

    init {
        if (!Regex("[A-Za-z0-9.\\-]+").matches(host)) throw ConfException("Hub address: an IP address or a name like vpn.example.com")
        if (!Regex("[a-z_][a-z0-9_\\-]*").matches(user)) throw ConfException("SSH user: letters and numbers only")
    }

    private fun prefs() = ctx.getSharedPreferences("hub", Context.MODE_PRIVATE)

    fun run(vararg args: String): Pair<Int, String> {
        val jsch = JSch()
        prefs().getString("key", null)?.let { jsch.addIdentity("digonto-vpn-phone", it.toByteArray(), null, null) }
        jsch.hostKeyRepository = object : HostKeyRepository {
            override fun check(h: String, key: ByteArray): Int {
                val fp = "SHA256:" + Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(key)).trimEnd('=')
                val known = prefs().getString("known:$host:$port", null)
                if (known == fp) return HostKeyRepository.OK
                if (askTrust?.invoke(fp, known != null) != true) return HostKeyRepository.CHANGED
                prefs().edit().putString("known:$host:$port", fp).apply()
                return HostKeyRepository.OK
            }
            override fun add(hostkey: HostKey?, ui: UserInfo?) {}
            override fun remove(host: String?, type: String?) {}
            override fun remove(host: String?, type: String?, key: ByteArray?) {}
            override fun getKnownHostsRepositoryID() = "digonto-vpn"
            override fun getHostKey(): Array<HostKey> = emptyArray()
            override fun getHostKey(host: String?, type: String?): Array<HostKey> = emptyArray()
        }
        val s = jsch.getSession(user, host, port)
        if (!password.isNullOrEmpty()) s.setPassword(password)
        s.setConfig("PreferredAuthentications", "publickey,keyboard-interactive,password")
        try {
            s.connect(12_000)
        } catch (e: Exception) {
            throw ConfException("Could not log in to the hub over SSH: ${e.message}")
        }
        try {
            val ch = s.openChannel("exec") as ChannelExec
            ch.setCommand((listOf("digonto-vpn") + args.map { quote(it) }).joinToString(" "))
            val out = ch.inputStream; val err = ch.errStream
            ch.connect(10_000)
            val text = out.readBytes().toString(Charsets.UTF_8) + err.readBytes().toString(Charsets.UTF_8)
            while (!ch.isClosed) Thread.sleep(50)
            return ch.exitStatus to text
        } finally { s.disconnect() }
    }

    private fun quote(s: String) = if (Regex("[A-Za-z0-9._\\-/=:]+").matches(s)) s else "'" + s.replace("'", "'\"'\"'") + "'"

    /** the config for this phone: the existing one, or a new device on the hub. Returns (config, created?) */
    fun config(device: String, full: Boolean): Pair<String, Boolean> {
        val d = Conf.validDevice(device)
        val (code, out) = run("show", d)
        if (code == 0 && "[Interface]" in out) return Conf.fromHubOutput(out) to false
        if ("no device" !in out) throw ConfException("The hub answered: " + out.trim().take(300))
        val (c2, o2) = if (full) run("add", d, "--type", "phone") else run("add", d, "--type", "phone", "--split")
        if (c2 != 0) throw ConfException("The hub could not add the device: " + o2.trim().take(300))
        return Conf.fromHubOutput(o2) to true
    }

    fun devices(): String {
        val (code, out) = run("list")
        if (code != 0) throw ConfException(out.trim().take(300))
        return out
    }
}
