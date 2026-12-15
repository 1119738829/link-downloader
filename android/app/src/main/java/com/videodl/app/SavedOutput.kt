package com.videodl.app

import android.content.Context
import android.net.Uri
import org.json.JSONObject

/** 只登记实际保存成功的成品。实况的照片和视频同一序号，动态照片只有一个 URI。 */
data class SavedOutput(val uri: String, val role: String, val format: String, val number: Int, val identity: String) {
    fun json(): JSONObject = JSONObject().put("uri", uri).put("role", role).put("format", format).put("number", number)
        .put("identity", identity)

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
