package io.github.dogmicats.avera

import android.app.Activity
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.StatFs
import android.util.Log
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.Executors
import java.util.zip.ZipFile

/** The OS owns the destination picker. No installation permission, file path or URL from the server. */
internal class PhoneUpdate(private val activity: Activity, messenger: BinaryMessenger) {
    private companion object {
        const val REQUEST = 41030
        const val PACKAGE = "io.github.dogmicats.avera"
        const val MIME = "application/vnd.android.package-archive"
        val HEX = Regex("[0-9a-f]{64}")
        val VERSION = Regex("[0-9][a-zA-Z0-9.+_-]{0,79}")
    }

    private class Slot(
        val id: String, val file: File, val size: Long, val hash: String,
        val version: String, val code: Long, val signer: String, val expires: Long
    ) {
        @Volatile var checked = false
        var destination: Uri? = null
        fun valid() = expires > System.currentTimeMillis() / 1000
    }

    private val channel = MethodChannel(messenger, "$PACKAGE/phone_update")
    private val io = Executors.newSingleThreadExecutor()
    private val scratch = File(activity.cacheDir, "phone-release")
    @Volatile private var active: Slot? = null
    private var picker: Pair<Slot, MethodChannel.Result>? = null
    private val manager = activity.packageManager

    init {
        channel.setMethodCallHandler(::handle)
        // Only our own UUID-named cache entries, including a killed download.
        io.execute {
            scratch.listFiles()?.filter {
                Regex("[0-9a-f-]{36}\\.apk").matches(it.name) && it.isFile && it != active?.file
            }?.forEach { clear(it) }
        }
    }

    private fun clear(file: File) {
        if (!file.delete() && file.exists()) Log.w("AVera", "Phone update cache cleanup deferred")
    }

    private fun hash(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    @Suppress("DEPRECATION")
    private fun flags() = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
                          else PackageManager.GET_SIGNATURES

    @Suppress("DEPRECATION")
    private fun signer(info: PackageInfo): String {
        val signatures = if (Build.VERSION.SDK_INT >= 28) info.signingInfo?.apkContentsSigners else info.signatures
        val one = requireNotNull(signatures?.singleOrNull())
        return hash(MessageDigest.getInstance("SHA-256").digest(one.toByteArray()))
    }

    @Suppress("DEPRECATION")
    private fun build(info: PackageInfo) = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode
                                          else info.versionCode.toLong()

    @Suppress("DEPRECATION")
    private fun installed() = manager.getPackageInfo(activity.packageName, flags())

    private fun describe(): Map<String, Any> {
        val current = installed()
        return mapOf(
            "version" to requireNotNull(current.versionName), "code" to build(current),
            "package" to current.packageName, "signer" to signer(current),
            "sdk" to Build.VERSION.SDK_INT, "abis" to Build.SUPPORTED_ABIS.toList()
        )
    }

    private fun prepare(call: MethodCall): Map<String, String> {
        require(active == null && picker == null)
        val id = UUID.randomUUID().toString()
        val size = call.argument<Number>("size")!!.toLong()
        require(size in 1L..(512L shl 20))
        if ((!scratch.isDirectory && !scratch.mkdir()) ||
            StatFs(activity.cacheDir.path).availableBytes < size + (8L shl 20)) throw IOException()
        val slot = Slot(id, File(scratch, "$id.apk"), size, call.argument<String>("sha256")!!,
            call.argument<String>("version")!!, call.argument<Number>("code")!!.toLong(),
            call.argument<String>("signer")!!, call.argument<Number>("expires")!!.toLong())
        val app = installed()
        require(slot.valid() && VERSION.matches(slot.version) && HEX.matches(slot.hash) &&
            app.packageName == PACKAGE && signer(app) == slot.signer && build(app) < slot.code)
        require(slot.file.createNewFile())
        active = slot
        return mapOf("id" to id, "path" to slot.file.path)
    }

    private fun verifyBytes(item: Slot, input: InputStream) {
        val digester = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(128 * 1024)
        var read = 0L
        while (true) {
            require(active === item)
            val n = input.read(buf)
            if (n < 0) break
            require(n > 0 && read + n <= item.size)
            digester.update(buf, 0, n)
            read += n
        }
        require(read == item.size && hash(digester.digest()) == item.hash)
    }

    @Suppress("DEPRECATION")
    private fun verify(item: Slot) {
        require(active === item && item.valid() && item.file.isFile && item.file.length() == item.size)
        item.file.inputStream().use { verifyBytes(item, it) }
        val info = requireNotNull(manager.getPackageArchiveInfo(item.file.path, flags()))
        val app = installed()
        require(info.packageName == PACKAGE && app.packageName == PACKAGE &&
            info.versionName == item.version && build(info) == item.code && build(info) > build(app) &&
            signer(info) == item.signer && signer(app) == item.signer)
        if (Build.VERSION.SDK_INT >= 24) require(requireNotNull(info.applicationInfo).minSdkVersion <= Build.VERSION.SDK_INT)
        ZipFile(item.file).use { archive ->
            require(Build.SUPPORTED_ABIS.any { abi ->
                archive.getEntry("lib/$abi/libapp.so") != null && archive.getEntry("lib/$abi/libflutter.so") != null
            })
        }
        require(active === item && item.valid())
        item.checked = true
    }

    @Suppress("DEPRECATION")
    private fun choose(item: Slot, reply: MethodChannel.Result) {
        require(item.checked && item.valid() && picker == null)
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = MIME
            putExtra(Intent.EXTRA_LOCAL_ONLY, true)
            putExtra(Intent.EXTRA_TITLE, "AVera-${item.version}-${item.code}.apk")
        }
        picker = item to reply
        try {
            activity.startActivityForResult(intent, REQUEST)
        } catch (_: RuntimeException) {
            picker = null
            reply.error("picker", null, null)
        }
    }

    fun result(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        if (requestCode != REQUEST) return false
        val (item, reply) = picker ?: return true
        picker = null
        val uri = data?.data
        when {
            resultCode == Activity.RESULT_CANCELED || item !== active -> reply.success(false)
            resultCode != Activity.RESULT_OK || uri == null || uri.scheme != "content" ->
                reply.error("picker", null, null)
            else -> {
                item.destination = uri
                reply.success(true)
            }
        }
        return true
    }

    private fun publish(item: Slot, uri: Uri) {
        require(active === item && item.checked && item.valid())
        // The destination is picked after verification. Revalidate after returning from the picker.
        item.file.inputStream().use { verifyBytes(item, it) }
        val resolver = activity.contentResolver
        val output = resolver.openOutputStream(uri, "wt") ?: throw IOException()
        output.use { out ->
            item.file.inputStream().use { input ->
                val buffer = ByteArray(128 * 1024)
                var total = 0L
                while (true) {
                    require(active === item)
                    val n = input.read(buffer)
                    if (n < 0) break
                    require(n > 0 && total + n <= item.size)
                    out.write(buffer, 0, n)
                    total += n
                }
                require(total == item.size)
            }
        }
        (resolver.openInputStream(uri) ?: throw IOException()).use { verifyBytes(item, it) }
    }

    private fun work(result: MethodChannel.Result, copying: Boolean = false, action: () -> Unit) {
        io.execute {
            val code = try {
                action()
                null
            } catch (_: IOException) {
                "storage"
            } catch (_: SecurityException) {
                "storage"
            } catch (_: Exception) {
                "invalid"
            }
            activity.runOnUiThread {
                if (code == null) result.success(null) else result.error(if (copying) "copy" else code, null, null)
            }
        }
    }

    private fun handle(call: MethodCall, reply: MethodChannel.Result) {
        try {
            when (call.method) {
                "installed" -> reply.success(describe())
                "prepare" -> if (active != null || picker != null) reply.error("busy", null, null)
                             else reply.success(prepare(call))
                "discard" -> {
                    val item = active
                    if (item != null && item.id == call.argument<String>("id")) {
                        active = null
                        io.execute { clear(item.file) }
                    }
                    reply.success(null)
                }
                "verify", "choose", "publish" -> {
                    val item = requireNotNull(active)
                    require(item.id == call.argument<String>("id"))
                    when (call.method) {
                        "verify" -> work(reply) { verify(item) }
                        "choose" -> choose(item, reply)
                        else -> {
                            val target = requireNotNull(item.destination)
                            item.destination = null
                            work(reply, copying = true) { publish(item, target) }
                        }
                    }
                }
                else -> reply.notImplemented()
            }
        } catch (_: IOException) {
            reply.error("storage", null, null)
        } catch (_: Exception) {
            reply.error("invalid", null, null)
        }
    }

    fun close() {
        channel.setMethodCallHandler(null)
        picker?.second?.success(false)
        picker = null
        val item = active
        active = null
        if (item != null) io.execute { clear(item.file) }
        io.shutdown()
    }
}
