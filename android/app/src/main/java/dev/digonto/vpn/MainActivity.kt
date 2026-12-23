package dev.digonto.vpn

import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.VpnService
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.CountDownLatch

/** one big Connect button for your own Digonto VPN hub */
class MainActivity : AppCompatActivity() {

    private lateinit var body: LinearLayout
    private var ticker: Job? = null
    private var busy = false

    private val askVpn = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (VpnService.prepare(this) == null) connect() else Toast.makeText(this, "Android did not allow the VPN", Toast.LENGTH_LONG).show()
    }

    private val importFile = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri ?: return@registerForActivityResult
        useConfig(contentResolver.openInputStream(uri)?.use { String(it.readBytes()) } ?: "")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header("Digonto VPN", "Your own private VPN", null)
        headerAction(bar, "⋯") { more() }
        root.addView(bar)
        val scroll = ScrollView(this)
        body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(18), dp(16), dp(18), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        if (savedInstanceState == null) Splash.show(this, "Digonto VPN")
        Vpn.tunnel.listener = { runOnUiThread { draw() } }
    }

    override fun onResume() { super.onResume(); draw() }
    override fun onPause() { super.onPause(); ticker?.cancel() }

    private fun draw() {
        ticker?.cancel()
        body.removeAllViews()
        val conf = Vpn.config()
        if (conf == null) setup() else main(conf)
    }

    // ---------------------------------------------------------------- first time: get a config
    private fun setup() {
        body.addView(TextView(this).apply {
            text = "Get this phone's VPN config from your Digonto VPN hub. The app logs in to the hub over SSH and runs " +
                "digonto-vpn show / add there - no copying files by hand."
            textSize = 14f; setTextColor(Dg.INK); setLineSpacing(0f, 1.15f)
        })
        val p = getSharedPreferences("hub", MODE_PRIVATE)
        body.addView(label("Hub address (the VPS)"))
        val host = field("vpn.example.com or 1.2.3.4", p.getString("host", "") ?: "")
        body.addView(host)
        body.addView(label("SSH user"))
        val user = field("root", p.getString("user", "root") ?: "root")
        body.addView(user)
        body.addView(label("Password (used once, not saved)"))
        val pw = field("", password = true)
        body.addView(pw)
        body.addView(label("Name of this phone on the hub"))
        val dev = field("phone", p.getString("device", "phone") ?: "phone")
        body.addView(dev)
        val status = TextView(this).apply { textSize = 13f; setTextColor(Dg.ACCENT); setPadding(dp(2), dp(8), 0, 0) }
        body.addView(status)
        body.addView(mainButton("Get it from my VPN hub") {
            p.edit().putString("host", host.text.toString().trim()).putString("user", user.text.toString().trim())
                .putString("device", dev.text.toString().trim()).apply()
            status.setTextColor(Dg.SOFT); status.text = "Logging in to the hub…"
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) {
                    runCatching {
                        val hub = Hub(this@MainActivity, host.text.toString(), user.text.toString().trim(), pw.text.toString())
                        hub.askTrust = { fp, changed -> askTrust(host.text.toString(), fp, changed) }
                        hub.config(dev.text.toString(), full = true)
                    }
                }
                r.onSuccess { (text, created) ->
                    pw.setText("")
                    useConfig(text)
                    Toast.makeText(this@MainActivity, if (created) "This phone was added on the hub" else "Config loaded from the hub", Toast.LENGTH_LONG).show()
                }.onFailure { status.setTextColor(Dg.ACCENT); status.text = it.message }
            }
        }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(14) })
        body.addView(label("Or"))
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(plainButton("Import .conf file") { importFile.launch(arrayOf("*/*")) }, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginEnd = dp(8) })
        row.addView(plainButton("Paste config") { paste() }, LinearLayout.LayoutParams(0, WRAP, 1f))
        body.addView(row)
    }

    private fun askTrust(host: String, fp: String, changed: Boolean): Boolean {
        val latch = CountDownLatch(1); var ok = false
        runOnUiThread {
            AlertDialog.Builder(this).setTitle(if (changed) "The hub's SSH key has CHANGED" else "First login to the hub")
                .setMessage("$host\n$fp\n\n" + if (changed) "Only go on if you reinstalled the VPS." else "Trust this server?")
                .setPositiveButton("Trust") { _, _ -> ok = true; latch.countDown() }
                .setNegativeButton("Cancel") { _, _ -> latch.countDown() }
                .setOnCancelListener { latch.countDown() }.show()
        }
        latch.await()
        return ok
    }

    private fun paste() {
        val clip = (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager).primaryClip?.getItemAt(0)?.coerceToText(this)?.toString() ?: ""
        val f = field("[Interface] …", clip, lines = 8)
        AlertDialog.Builder(this).setTitle("Paste config").setView(FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
            .setPositiveButton("Use") { _, _ -> useConfig(f.text.toString()) }.setNegativeButton("Cancel", null).show()
    }

    private fun useConfig(text: String) {
        val t = text.replace("\r\n", "\n").trim() + "\n"
        try { Vpn.save(t); draw() } catch (e: Exception) {
            AlertDialog.Builder(this).setTitle("Not a usable config").setMessage(e.message).setPositiveButton("OK", null).show()
        }
    }

    // ---------------------------------------------------------------- connected / ready
    private fun main(conf: String) {
        val up = Vpn.isUp
        val big = TextView(this).apply {
            text = if (busy) "…" else if (up) "Connected" else "Connect"
            textSize = 22f; setTypeface(typeface, Typeface.BOLD); gravity = Gravity.CENTER
            setTextColor(if (up) Color.WHITE else Dg.DEEP)
            background = if (up) GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(0xFF1E9E7A.toInt(), 0xFF137A5D.toInt())).apply { shape = GradientDrawable.OVAL }
                         else GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { shape = GradientDrawable.OVAL }
            elevation = dpf(6f)
            setOnClickListener { if (busy) return@setOnClickListener; if (Vpn.isUp) disconnect() else start() }
        }
        body.addView(FrameLayout(this).apply {
            addView(big, FrameLayout.LayoutParams(dp(200), dp(200), Gravity.CENTER))
            setPadding(0, dp(10), 0, dp(10))
        }, LinearLayout.LayoutParams(MATCH, dp(240)))
        val hint = TextView(this).apply {
            text = if (up) "Tap to disconnect" else "Tap to connect"
            textSize = 13f; setTextColor(Dg.SOFT); gravity = Gravity.CENTER
        }
        body.addView(hint)

        // mode
        val full = Conf.full(conf)
        body.addView(label("What goes through the VPN"))
        val modes = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        fun chip(t: String, on: Boolean, go: () -> Unit) = TextView(this).apply {
            text = t; textSize = 14f; gravity = Gravity.CENTER; setPadding(dp(10), dp(10), dp(10), dp(10))
            setTextColor(if (on) Dg.DEEP else Dg.INK)
            background = if (on) GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { cornerRadius = dpf(16f) }
                         else GradientDrawable().apply { cornerRadius = dpf(16f); setColor(Color.WHITE); setStroke(dp(1), Dg.LINE) }
            setOnClickListener { go() }
        }
        modes.addView(chip("All internet", full) { setMode(conf, true) }, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginEnd = dp(8) })
        modes.addView(chip("Only my devices", !full) { setMode(conf, false) }, LinearLayout.LayoutParams(0, WRAP, 1f))
        body.addView(modes)
        body.addView(TextView(this).apply {
            text = if (full) "Everything goes through your own server - good on public Wi-Fi. Your home network (192.168.x.x) stays local."
                   else "Only your VPN devices (10.8.0.x) go through the VPN; the rest of the internet goes the normal way."
            textSize = 12f; setTextColor(Dg.SOFT); setPadding(dp(2), dp(6), 0, 0)
        })

        // details
        body.addView(label("This phone"))
        val info = TextView(this).apply { textSize = 14f; setTextColor(Dg.INK); typeface = Typeface.MONOSPACE; setLineSpacing(0f, 1.2f) }
        body.addView(info)
        val base = "Address   ${Conf.address(conf)}\nHub       ${Conf.endpoint(conf)}"
        info.text = base
        if (up) ticker = lifecycleScope.launch {
            var home: Boolean? = null; var n = 0
            while (isActive) {
                val s = withContext(Dispatchers.IO) { Vpn.stats() }
                if (n % 5 == 0) home = withContext(Dispatchers.IO) { Vpn.homeCheck() }
                n++
                val hs = s?.handshake?.takeIf { it > 0 }?.let { "${(System.currentTimeMillis() - it) / 1000} s ago" } ?: "not yet"
                info.text = base + "\nDown      ${size(s?.rx ?: 0)}\nUp        ${size(s?.tx ?: 0)}\nHandshake $hs" +
                    "\nHome      " + when (home) { true -> "reachable ✓"; false -> "not reachable"; null -> "checking…" }
                delay(1000)
            }
        }
        body.addView(TextView(this).apply {
            text = "Tip: Android Settings › Network › VPN › Digonto VPN › Always-on keeps it connected after a restart."
            textSize = 12f; setTextColor(Dg.SOFT); setPadding(dp(2), dp(14), 0, 0)
            setOnClickListener { runCatching { startActivity(Intent(Settings.ACTION_VPN_SETTINGS)) } }
        })
    }

    private fun size(b: Long) = when {
        b >= 1L shl 30 -> "%.2f GB".format(b / 1073741824.0)
        b >= 1L shl 20 -> "%.1f MB".format(b / 1048576.0)
        b >= 1024 -> "%.0f KB".format(b / 1024.0)
        else -> "$b B"
    }

    private fun start() {
        val i = VpnService.prepare(this)
        if (i != null) askVpn.launch(i) else connect()
    }

    private fun connect() {
        val conf = Vpn.config() ?: return
        busy = true; draw()
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { Vpn.up(conf) } }
            busy = false
            r.onFailure { AlertDialog.Builder(this@MainActivity).setTitle("Could not connect").setMessage(it.message ?: it.toString()).setPositiveButton("OK", null).show() }
            draw()
        }
    }

    private fun disconnect() {
        busy = true; draw()
        lifecycleScope.launch { withContext(Dispatchers.IO) { runCatching { Vpn.down() } }; busy = false; draw() }
    }

    private fun setMode(conf: String, full: Boolean) {
        if (Conf.full(conf) == full) return
        val t = Conf.setMode(conf, full)
        Vpn.save(t)
        if (Vpn.isUp) connect() else draw()
    }

    private fun more() {
        val has = Vpn.config() != null
        val items = if (has) arrayOf("Show config", "Devices on the hub", "Replace config", "Remove config") else arrayOf("Import .conf file", "Paste config")
        AlertDialog.Builder(this).setItems(items) { _, w ->
            if (!has) { if (w == 0) importFile.launch(arrayOf("*/*")) else paste(); return@setItems }
            when (w) {
                0 -> AlertDialog.Builder(this).setTitle("Config (keep it secret)").setMessage(Vpn.config()!!.replace(Regex("PrivateKey = .*"), "PrivateKey = (hidden)"))
                    .setPositiveButton("OK", null).show()
                1 -> devices()
                2 -> AlertDialog.Builder(this).setItems(arrayOf("Import .conf file", "Paste config", "Get it from my hub again")) { _, x ->
                    when (x) { 0 -> importFile.launch(arrayOf("*/*")); 1 -> paste(); 2 -> { Vpn.remove(); draw() } }
                }.show()
                3 -> AlertDialog.Builder(this).setMessage("Remove the VPN config from this phone? The device stays on the hub.")
                    .setPositiveButton("Remove") { _, _ -> lifecycleScope.launch { withContext(Dispatchers.IO) { Vpn.remove() }; draw() } }
                    .setNegativeButton("Cancel", null).show()
            }
        }.show()
    }

    private fun devices() {
        val p = getSharedPreferences("hub", MODE_PRIVATE)
        val host = p.getString("host", "") ?: ""
        if (host.isEmpty()) { Toast.makeText(this, "Get the config from the hub once to see its devices", Toast.LENGTH_LONG).show(); return }
        val pw = field("Hub password", password = true)
        AlertDialog.Builder(this).setTitle("Log in to $host").setView(FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(pw) })
            .setPositiveButton("Show") { _, _ ->
                lifecycleScope.launch {
                    val r = withContext(Dispatchers.IO) {
                        runCatching {
                            val hub = Hub(this@MainActivity, host, p.getString("user", "root") ?: "root", pw.text.toString())
                            hub.askTrust = { fp, ch -> askTrust(host, fp, ch) }
                            hub.devices()
                        }
                    }
                    val msg = r.getOrElse { it.message ?: "Error" }
                    AlertDialog.Builder(this@MainActivity).setTitle("Devices on the hub")
                        .setView(ScrollView(this@MainActivity).apply {
                            addView(TextView(this@MainActivity).apply { text = msg; typeface = Typeface.MONOSPACE; textSize = 10f; setPadding(dp(16), dp(10), dp(16), dp(10)); setHorizontallyScrolling(true) })
                        }).setPositiveButton("OK", null).show()
                }
            }.setNegativeButton("Cancel", null).show()
    }
}
