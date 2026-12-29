package com.videodl.app

// 一条链接可能拆出多张卡。仍逐卡重试，提示按原链接计数。
internal fun submittedUrls(fresh: List<String>, again: List<String>) = (fresh + again).distinct().size

/** accepted 是本批真正接收的链接数，包含已从缓存读出来的。省去为零的部分。 */
internal fun submissionMessage(accepted: Int, cached: Int, existing: Int = 0, missing: Int = 0, selection: Boolean = false): String {
    if (accepted == 0 && missing == 0 && !selection) return "这些链接已经在列表里了"
    val parts = mutableListOf<String>()
    when {
        cached > 0 && cached == accepted -> parts += "已从缓存恢复 $cached 条"
        cached > 0 -> parts += "缓存恢复 $cached 条，正在解析 ${accepted - cached} 条"
        accepted > 0 -> parts += "开始解析 $accepted 个链接"
    }
    if (existing > 0) parts += if (selection) "重复或已有 $existing 条" else "已有 $existing 条"
    if (missing > 0) parts += "未识别 $missing 条"
    return parts.joinToString("，").ifEmpty { "这些链接已经在列表里了" }
}

internal fun missingLinkMessage(hinted: Boolean, alive: Boolean, error: String, noLink: String): String =
    if (hinted && !alive) error.ifEmpty { "解析组件还没启动好，请稍后再试" } else noLink

internal fun websiteLoginSummary(sites: List<CookieSite>, states: Map<String, LoginState>): String {
    val groups = sites.groupBy { site ->
        when (states[site.site]?.state) {
            "bad" -> "登录已失效"
            "ok" -> "登录有效"
            else -> if (site.expired) "已过期" else "已保存，未确认"
        }
    }
    // 小屏只显示一部分时，优先让用户看到需要处理的网站。
    return listOf("登录已失效", "已过期", "已保存，未确认", "登录有效").mapNotNull { status ->
        groups[status]?.let { it.joinToString("、") { site -> site.name } + " " + status }
    }.joinToString(" · ")
}
