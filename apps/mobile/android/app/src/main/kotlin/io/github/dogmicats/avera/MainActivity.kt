package io.github.dogmicats.avera

import android.app.Activity
import android.app.KeyguardManager
import android.app.PictureInPictureParams
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.util.Rational
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private val channelName = "io.github.dogmicats.avera/playback"
    private val storyExportChannelName = "io.github.dogmicats.avera/story_export"
    private val storyExportRequestCode = 41029
    private val storyExportMaxBytes = 12 * 1024 * 1024
    private var methodChannel: MethodChannel? = null
    private var storyExportChannel: MethodChannel? = null
    private var pendingStoryExportResult: MethodChannel.Result? = null
    private var pendingStoryExportBytes: ByteArray? = null
    private var autoPipEnabled: Boolean = false
    private var screenReceiverRegistered: Boolean = false

    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_SCREEN_OFF) {
                methodChannel?.invokeMethod("onScreenOff", null)
            }
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        val ch = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channelName)
        methodChannel = ch
        ch.setMethodCallHandler { call, result ->
            when (call.method) {
                "isScreenOff" -> {
                    val pm = getSystemService(Context.POWER_SERVICE) as? PowerManager
                    val km = getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
                    val off = (pm != null && !pm.isInteractive) || (km != null && km.isKeyguardLocked)
                    result.success(off)
                }
                "isOnWifi" -> {
                    val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                    var wifi = true
                    if (cm != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                        val active = cm.activeNetwork
                        val caps = if (active != null) cm.getNetworkCapabilities(active) else null
                        wifi = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true ||
                               caps?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true
                    }
                    result.success(wifi)
                }
                "setAutoPip" -> {
                    val enabled = call.argument<Boolean>("enabled") ?: false
                    autoPipEnabled = enabled
                    applyAutoPipParams(enabled)
                    result.success(true)
                }
                "enterPip" -> {
                    result.success(enterSystemPip())
                }
                else -> result.notImplemented()
            }
        }
        if (!screenReceiverRegistered) {
            registerReceiver(screenOffReceiver, IntentFilter(Intent.ACTION_SCREEN_OFF))
            screenReceiverRegistered = true
        }
        val exportCh = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, storyExportChannelName)
        storyExportChannel = exportCh
        exportCh.setMethodCallHandler { call, result ->
            if (call.method != "saveHtmlFile") {
                result.notImplemented()
                return@setMethodCallHandler
            }
            handleStoryHtmlExport(
                rawFileName = call.argument<String>("fileName"),
                bytes = call.argument<ByteArray>("bytes"),
                result = result
            )
        }
    }

    private fun handleStoryHtmlExport(
        rawFileName: String?,
        bytes: ByteArray?,
        result: MethodChannel.Result
    ) {
        if (pendingStoryExportResult != null) {
            result.error("BUSY", "导出正在进行中", null)
            return
        }
        if (bytes == null || bytes.isEmpty() || bytes.size > storyExportMaxBytes) {
            result.error("INVALID_ARGS", "导出文件内容无效", null)
            return
        }
        val safeName = sanitizeExportFileName(rawFileName)
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "text/html"
            putExtra(Intent.EXTRA_TITLE, safeName)
        }
        pendingStoryExportResult = result
        pendingStoryExportBytes = bytes
        try {
            @Suppress("DEPRECATION")
            startActivityForResult(intent, storyExportRequestCode)
        } catch (_: Throwable) {
            pendingStoryExportResult = null
            pendingStoryExportBytes = null
            result.error("NO_ACTIVITY", "无法打开系统文件保存器", null)
        }
    }

    private fun sanitizeExportFileName(raw: String?): String {
        val base = (raw ?: "")
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .replace(Regex("[\\x00-\\x1F\\x7F<>:\"/\\\\|?*]"), "_")
            .replace("..", "_")
            .trim()
            .trim('.')
        if (base.isEmpty()) return "avera-story.html"
        val ensured = if (base.lowercase().endsWith(".html")) base else "$base.html"
        return if (ensured.length <= 96) ensured else "${ensured.take(91)}.html"
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode != storyExportRequestCode) {
            super.onActivityResult(requestCode, resultCode, data)
            return
        }
        val result = pendingStoryExportResult
        val bytes = pendingStoryExportBytes
        pendingStoryExportResult = null
        pendingStoryExportBytes = null
        if (result == null) return
        val uri: Uri? = if (resultCode == Activity.RESULT_OK) data?.data else null
        if (uri == null || bytes == null) {
            result.success("cancelled")
            return
        }
        if (uri.scheme != "content") {
            result.error("IO_ERROR", "请在系统文件选择器里选择保存位置", null)
            return
        }
        Thread {
            try {
                val stream = try {
                    contentResolver.openOutputStream(uri, "wt")
                } catch (_: Throwable) {
                    null
                } ?: contentResolver.openOutputStream(uri)
                if (stream == null) {
                    runOnUiThread { result.error("IO_ERROR", "无法打开所选文件", null) }
                    return@Thread
                }
                stream.use { os ->
                    os.write(bytes)
                    os.flush()
                }
                runOnUiThread { result.success("saved") }
            } catch (_: Throwable) {
                runOnUiThread { result.error("IO_ERROR", "写入所选文件失败", null) }
            }
        }.start()
    }

    private fun applyAutoPipParams(enabled: Boolean) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                val builder = PictureInPictureParams.Builder()
                    .setAspectRatio(Rational(16, 9))
                    .setAutoEnterEnabled(enabled)
                setPictureInPictureParams(builder.build())
            } catch (_: Throwable) {
            }
        }
    }

    private fun enterSystemPip(): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            return try {
                val params = PictureInPictureParams.Builder()
                    .setAspectRatio(Rational(16, 9))
                    .build()
                enterPictureInPictureMode(params)
            } catch (_: Throwable) {
                false
            }
        }
        return false
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (autoPipEnabled && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
            enterSystemPip()
        }
    }

    override fun onDestroy() {
        pendingStoryExportResult = null
        pendingStoryExportBytes = null
        if (screenReceiverRegistered) {
            try {
                unregisterReceiver(screenOffReceiver)
            } catch (_: Throwable) {
            }
            screenReceiverRegistered = false
        }
        super.onDestroy()
    }
}
