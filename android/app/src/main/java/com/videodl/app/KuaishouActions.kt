package com.videodl.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.net.toUri
import java.net.URI

internal fun VideoItem.canCompleteKsLive() = state == "ok" && platform == "快手" && images.any { !it.live }

internal fun VideoItem.showKuaishouWorkLink() = canCompleteKsLive() && notice.startsWith("快手分享页")

/** 卡片下方已经单列说明，标题旁只显示张数。历史与详情仍保留原摘要。 */
internal fun VideoItem.cardGallerySummary() =
    if (showKuaishouWorkLink()) gallery.removeSuffix(" · 网页未提供实况视频") else gallery

private val shortPath = Regex("/(?:s/)?[A-Za-z0-9_-]+/?")
private val workPath = Regex("/(?:f|short-video)/[A-Za-z0-9_-]+/?")
private val mobilePath = Regex("/fw/(?:photo|long-video)/[A-Za-z0-9_-]+/?")

// 这里只决定输入框下方是否显示提示。实际是否查询仍由首页批次、当前卡片和共享设置共同决定。
private val sharedWork = Regex("""https://(?:v\.kuaishou(?:app)?\.com/|(?:www\.)?kuaishou\.com/(?:f|short-video)/|(?:v\.m\.chenzhongtech\.com|[mc]\.kuaishou\.com|m\.gifshow\.com)/fw/photo/)[A-Za-z0-9_-]+""")

internal fun KsAccess.showAutoHint(text: String) = auto && sharedWork.containsMatchIn(text)

/** 原短链在系统里有机会直接打开快手。只接收解析器支持的 HTTPS 作品地址，其他来源尝试作品页。 */
internal fun kuaishouWorkUrl(original: String, page: String): String? =
    listOf(original, page).firstOrNull { link ->
        val uri = runCatching { URI(link) }.getOrNull() ?: return@firstOrNull false
        val host = uri.host?.lowercase() ?: return@firstOrNull false
        if (!uri.scheme.equals("https", true) || uri.rawUserInfo != null || uri.port !in listOf(-1, 443)) return@firstOrNull false
        val path = uri.rawPath ?: return@firstOrNull false
        when {
            host == "v.kuaishou.com" || host == "v.kuaishouapp.com" -> shortPath.matches(path)
            host == "kuaishou.com" || host == "www.kuaishou.com" -> workPath.matches(path)
            host.endsWith(".gifshow.com") || host.endsWith(".chenzhongtech.com") ||
                host.endsWith(".kuaishou.com") -> mobilePath.matches(path)
            else -> false
        }
    }

/** 没有外部接收方，或接收方已卸载时才复制。系统选择器中也不列出本应用。 */
internal fun openKuaishouOrCopy(self: String, packages: List<String>, open: (excludeSelf: Boolean) -> Unit,
                              copy: () -> Unit): String? {
    if (packages.any { it != self } && runCatching { open(self in packages) }.isSuccess) return null
    return if (runCatching(copy).isSuccess) "无法直接打开，已复制快手作品链接" else "无法打开或复制快手作品链接"
}

internal fun openKuaishouWork(ctx: Context, item: VideoItem, vm: MainViewModel) {
    val url = kuaishouWorkUrl(item.url, item.pageUrl) ?: return vm.toast("没有找到快手作品链接")
    val view = Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
    val targets = runCatching {
        ctx.packageManager.queryIntentActivities(view, PackageManager.MATCH_DEFAULT_ONLY)
            .map { ComponentName(it.activityInfo.packageName, it.activityInfo.name) }
    }.getOrNull().orEmpty()
    openKuaishouOrCopy(ctx.packageName, targets.map { it.packageName }, { excludeSelf ->
        val intent = if (!excludeSelf) view else Intent.createChooser(view, null).putExtra(Intent.EXTRA_EXCLUDE_COMPONENTS,
            targets.filter { it.packageName == ctx.packageName }.toTypedArray())
        ctx.startActivity(intent)
    }, {
        ctx.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("快手作品", url))
    })?.let(vm::toast)
}
