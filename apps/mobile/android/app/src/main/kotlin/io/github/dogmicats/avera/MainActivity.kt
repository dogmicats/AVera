package io.github.dogmicats.avera

import android.app.KeyguardManager
import android.app.PictureInPictureParams
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.PowerManager
import android.util.Rational
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private val channelName = "io.github.dogmicats.avera/playback"
    private var methodChannel: MethodChannel? = null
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
