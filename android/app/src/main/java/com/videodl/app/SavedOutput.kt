package com.videodl.app

import org.json.JSONObject

/** 只登记实际保存成功的成品。实况的照片和视频同一序号，动态照片只有一个 URI。 */
data class SavedOutput(val uri: String, val role: String, val format: String, val number: Int = 0) {
    fun json(): JSONObject = JSONObject().put("uri", uri).put("role", role).put("format", format).put("number", number)

    companion object {
        fun from(row: JSONObject) = SavedOutput(row.getString("uri"), row.getString("role"),
            row.getString("format"), row.optInt("number"))
    }
}
