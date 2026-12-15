package com.videodl.app

import android.content.Context
import android.net.Uri
import org.json.JSONObject

/** 只登记实际保存成功的成品。实况的照片和视频同一序号，动态照片只有一个 URI。 */
data class SavedOutput(val uri: String, val role: String, val format: String, val number: Int, val identity: String) {
    fun json(): JSONObject = JSONObject().put("uri", uri).put("role", role).put("format", format).put("number", number)
        .put("identity", identity)

    fun unchanged(ctx: Context): Boolean = identity.isNotEmpty() &&
        capture(ctx, Uri.parse(uri), role, format, number).identity == identity

    companion object {
        fun from(row: JSONObject) = SavedOutput(row.getString("uri"), row.getString("role"),
            row.getString("format"), row.optInt("number"), row.optString("identity"))

        fun capture(ctx: Context, uri: Uri, role: String, format: String, number: Int = 0): SavedOutput {
            // 记录不全不影响「已保存」，但不能自动上传、回收。
            val identity = runCatching {
                Storage.pathOf(ctx, uri)?.let { PyBridge.outputIdentity(it) }
                    ?: ctx.contentResolver.openInputStream(uri)?.use { Storage.digest(it) }
            }.getOrNull().orEmpty()
            return SavedOutput(uri.toString(), role, format, number, identity)
        }
    }
}

/** 存到一半失败也保留系统已经返回的 URI。用原图序号和类型区分照片、实况视频。 */
internal class GalleryProgress {
    private val saved = mutableMapOf<Pair<Int, String>, SavedOutput>()

    fun save(number: Int, role: String, unchanged: (SavedOutput) -> Boolean, write: () -> SavedOutput): SavedOutput {
        val key = number to role
        // 两次尝试之间可能删过或换过照片。只复用还在的原件，另存时照常让系统处理同名文件。
        saved[key]?.takeIf(unchanged)?.let { return it }
        return write().also { saved[key] = it }
    }
}
