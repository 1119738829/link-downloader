package com.videodl.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.net.URLDecoder

internal data class FavoriteLink(val url: String, val title: String, val platform: String, val uploader: String = "",
                                 val folder: Int = 0, val at: Double = 0.0, val cached: Boolean = false)

internal data class FavoriteFolder(val id: Int, val name: String)

internal enum class FavoriteOrder(val label: String) {
    RECENT("最近收藏"), OLDEST("最早收藏"), TITLE("按标题"), PLATFORM("按平台")
}

/** 和历史、下载任务分开。0 是未分类，-1 只在筛选时表示全部。 */
internal class FavoriteBook(data: JSONObject) {
    val folders = listOf(FavoriteFolder(0, "未分类")) + data.getJSONArray("folders").let { rows ->
        List(rows.length()) { rows.getJSONObject(it).run { FavoriteFolder(getInt("id"), getString("name")) } }
    }
    val items = data.getJSONArray("items").let { rows ->
        List(rows.length()) { rows.getJSONObject(it).run {
            FavoriteLink(getString("url"), getString("title"), optString("platform"), optString("uploader"),
                optInt("folder"), optDouble("at", 0.0), optBoolean("cached"))
        } }
    }
    val bytes = data.optLong("bytes")
    val counts = items.groupingBy { it.folder }.eachCount()
    val byId = folders.associateBy { it.id }

    fun filtered(folder: Int, search: String, order: FavoriteOrder = FavoriteOrder.RECENT): List<FavoriteLink> {
        val q = search.trim()
        val rows = if (folder < 0 && q.isEmpty()) items else items.filter { item ->
            (folder < 0 || item.folder == folder) && (q.isEmpty() || item.title.contains(q, true) ||
                item.platform.contains(q, true) || item.uploader.contains(q, true) || item.url.contains(q, true) ||
                byId[item.folder]?.name?.contains(q, true) == true)
        }
        return when (order) {
            FavoriteOrder.RECENT -> rows
            FavoriteOrder.OLDEST -> rows.asReversed()
            FavoriteOrder.TITLE -> rows.sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.title })
            FavoriteOrder.PLATFORM -> rows.sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.platform })
        }
    }

    fun nameError(raw: String, current: Int? = null, title: Boolean = false): String? {
        val text = raw.trim()
        val limit = if (title) 200 else 40
        return when {
            text.isEmpty() -> if (title) "请输入标题" else "请输入分类名"
            text.codePointCount(0, text.length) > limit -> "最多 $limit 个字"
            !title && text in setOf("全部", "未分类") -> "请换一个分类名"
            !title && folders.any { it.id != current && it.name.equals(text, true) } -> "这个分类已经有了"
            else -> null
        }
    }
}

private val telegramHosts = setOf("t.me", "telegram.me", "telegram.dog")
private val username = Regex("[A-Za-z][A-Za-z0-9_]{2,31}")
private val biliFolder = Regex("""^/(?:medialist/(?:detail|play)/|list/)ml(\d+)""", RegexOption.IGNORE_CASE)
private val magnetXt = Regex("""urn:(?:btih:(?:[0-9a-f]{40}|[a-z2-7]{32})|btmh:1220[0-9a-f]{64})""", RegexOption.IGNORE_CASE)
private val nonPrinting = Regex("""[\p{C}\p{Z}]""")

private fun decodeParam(raw: String) = URLDecoder.decode(raw, "UTF-8")
private fun URI.values(key: String) = rawQuery.orEmpty().split('&').mapNotNull {
    if (decodeParam(it.substringBefore('=')).equals(key, true)) decodeParam(it.substringAfter('=', "")) else null
}

/** Tracker、种子源等地址里可能带着用户的私有凭据。只留特征码和显示名。 */
private fun magnetAddress(address: String): String? {
    val parts = mutableListOf<String>()
    var named = false
    for (part in address.substringAfter('?').substringBefore('#').split('&')) {
        val raw = part.substringAfter('=', "")
        when (decodeParam(part.substringBefore('=')).lowercase()) {
            "xt" -> {
                val hash = decodeParam(raw)
                if (hash.all { it.code < 128 } && magnetXt.matches(hash)) parts += "xt=$hash"
            }
            "dn" -> if (!named && decodeParam(raw).let { it.isNotBlank() && !nonPrinting.containsMatchIn(it.replace(" ", "")) }) {
                parts += "dn=$raw"
                named = true
            }
        }
    }
    return if (parts.any { it.startsWith("xt=") }) parts.joinToString("&", "magnet:?") else null
}

/** 即便引擎返回了公开用户名，也不保存邀请链接、私有消息入口或机器人参数。 */
private fun TgShare.publicAddress(uri: URI, host: String): String? {
    val peer = res ?: return null
    if (isDirect || isSaved || link.optBoolean("saved") || link.optLong("channel") != 0L ||
        link.optString("invite").isNotEmpty() || link.optString("start").isNotEmpty() ||
        peer.optString("kind") !in setOf("channel", "group")) return null
    val user = peer.opt("username") as? String ?: return null
    val base = "https://t.me/$user"
    if (!username.matches(user) || !TgModel.isTgUrl(base) || user.equals("joinchat", true)) return null
    val keys = uri.rawQuery.orEmpty().split('&').map { decodeParam(it.substringBefore('=')).lowercase() }
    val parts = if (uri.scheme.equals("tg", true)) {
        if (host != "resolve" || uri.path.isNotEmpty() || uri.port != -1 ||
            keys.any { it != "domain" && it != "post" } || keys.distinct().size != keys.size) return null
        uri.values("domain")
    } else {
        if (host.removePrefix("www.") !in telegramHosts || keys.any { it.startsWith("start") }) return null
        uri.path.trim('/').split('/').let { if (it.first().equals("s", true)) it.drop(1) else it }
    }
    if (!user.equals(parts.firstOrNull(), true) || parts.drop(1).any { (it.toLongOrNull() ?: 0) <= 0 }) return null
    val post = link.optLong("post").takeIf { it > 0 } ?: parts.lastOrNull()?.toLongOrNull()
        ?: uri.values("post").firstOrNull()?.let { it.toLongOrNull()?.takeIf { n -> n > 0 } ?: return null }
    return if (post == null) base else "$base/$post"
}

private fun ResultCard.favoriteAddress(address: String): String? {
    if (address.any { it.isWhitespace() || it.isISOControl() || it == '\\' }) return null
    if (this is PanShare && address.startsWith("magnet:?", true)) return magnetAddress(address)
    val uri = URI(address)
    val host = uri.host?.lowercase()?.trimEnd('.') ?: return null
    if (uri.rawUserInfo != null || '%' in uri.rawAuthority || uri.port !in -1..65535 || uri.port == 0 || host.isEmpty()) return null
    val web = uri.scheme.equals("http", true) || uri.scheme.equals("https", true)
    if (this is TgShare) {
        if (!web && !uri.scheme.equals("tg", true)) return null
        return publicAddress(uri, host)
    }
    if (!web || host.removePrefix("www.") in telegramHosts) return null
    if ((host == "pixiv.net" || host.endsWith(".pixiv.net")) && uri.values("rest").any { it.equals("hide", true) }) return null
    if (host == "bilibili.com" || host.endsWith(".bilibili.com")) {
        val path = uri.path.lowercase()
        if (path.startsWith("/watchlater") || path.startsWith("/list/watchlater")) return null
        val fid = biliFolder.find(path)?.groupValues?.get(1) ?: uri.values("fid").firstOrNull()
        if (this is VideoItem && fid != null && sheet?.sources?.any { it.secret && it.key == "fav:$fid" } == true) return null
    }
    return address
}

/** 只收藏能再次提交的入口。网页解析的临时媒体地址、网盘另填的提取码、私密选集和私聊凭据不往收藏夹送。 */
internal fun ResultCard.favoriteLink(): FavoriteLink? {
    val result = when (this) {
        is VideoItem -> {
            if (state != "ok" && state != "list" || privatePick.isNotEmpty()) return null
            if (sheet?.run { isPrivatePixiv || source == "watchlater" || sources.any { it.secret && it.key == source } } == true) return null
            FavoriteLink(url, title, platform, uploader)
        }
        is PanShare -> {
            if (state != "list") return null
            FavoriteLink(link.optString("url"), title, name)
        }
        is TgShare -> {
            if (state != "list") return null
            FavoriteLink(url, title, "Telegram")
        }
    }
    val address = runCatching { favoriteAddress(result.url) }.getOrNull() ?: return null
    if (address == result.url) return result
    return result.copy(url = address, title = if (result.title == result.url) address else result.title)
}

/**
 * 只查询屏幕上卡片的收藏状态。同一链接可能有好几张卡片，分享参数不同也可能指向同一条收藏。
 * 读写依次完成，避免旧查询把刚点亮的星标又熄掉。所有界面状态在主线程变更。
 */
internal class FavoriteModel(private val scope: CoroutineScope, private val toast: (String) -> Unit,
                             private val io: CoroutineDispatcher = Dispatchers.IO, private val waitMs: Long = 50,
                             private val send: suspend (String) -> String) {
    var book by mutableStateOf<FavoriteBook?>(null)
        private set
    var loadFailed by mutableStateOf(false)
        private set
    var writing by mutableStateOf(false)
        private set
    var editError by mutableStateOf<String?>(null)
        private set
    fun dismissError() { editError = null }
    private val serial = Mutex()
    private val visible = mutableMapOf<String, Int>()
    private val checked = mutableStateMapOf<String, String>()
    private var scheduled = false

    fun marked(url: String) = !checked[url].isNullOrEmpty()

    fun watch(url: String) {
        visible[url] = (visible[url] ?: 0) + 1
        if (url in checked || scheduled) return
        scheduled = true
        scope.launch {
            delay(waitMs)
            serial.withLock {
                scheduled = false
                val missing = visible.keys.filterNot(checked::containsKey)
                if (missing.isNotEmpty()) request(JSONObject().put("op", "check"), missing)
            }
        }
    }

    fun unwatch(url: String) {
        val n = visible[url] ?: return
        if (n > 1) visible[url] = n - 1
        else {
            visible.remove(url)
            checked.remove(url)
        }
    }

    private suspend fun request(command: JSONObject, urls: List<String> = visible.keys.toList(), editing: Boolean = false): Boolean {
        val op = command.getString("op")
        val result = withContext(io) {
            bridgeResult {
                if (urls.isNotEmpty()) command.put("check", JSONArray(urls))
                val reply = JSONObject(send(command.toString()))
                val error = reply.optString("error")
                val data = if (error.isNotEmpty() || op == "check") null else FavoriteBook(reply)
                Triple(error, data, reply.optJSONObject("checked"))
            }.getOrNull()
        }
        if (result == null || result.first.isNotEmpty()) {
            if (op == "list") loadFailed = true
            val message = result?.first ?: "收藏夹操作失败，请稍后重试"
            if (editing) editError = message else toast(message)
            return false
        }
        result.second?.let { book = it; loadFailed = false }
        for (url in urls) if (url in visible) checked[url] = result.third?.optString(url).orEmpty()
        return true
    }

    fun refresh() {
        loadFailed = false
        scope.launch { serial.withLock { request(JSONObject().put("op", "list")) } }
    }

    private fun write(work: suspend () -> Unit) {
        if (writing) return
        writing = true
        scope.launch {
            try { serial.withLock { work() } }
            finally { writing = false }
        }
    }

    fun toggle(item: FavoriteLink) = write {
        // 首次绘制时可能还没查完，先确认实际已存的网址，不能把已有分类的收藏重复加入。
        if (item.url !in checked && !request(JSONObject().put("op", "check"), listOf(item.url))) return@write
        val saved = checked[item.url] ?: return@write
        val cmd = if (saved.isEmpty()) JSONObject().put("op", "add").put("url", item.url)
            .put("title", item.title).put("platform", item.platform).put("uploader", item.uploader)
        else JSONObject().put("op", "remove").put("url", saved)
        if (request(cmd)) toast(if (saved.isEmpty()) "已加入收藏夹" else "已取消收藏")
    }

    fun move(urls: Set<String>, folder: Int, done: () -> Unit) =
        change(JSONObject().put("op", "move").put("urls", JSONArray(urls)).put("folder", folder), "已移动 ${urls.size} 条收藏", done)

    fun remove(urls: Set<String>, done: () -> Unit) =
        change(JSONObject().put("op", "remove").put("urls", JSONArray(urls)), "已取消 ${urls.size} 条收藏", done)

    fun create(name: String, urls: Set<String>, done: () -> Unit) =
        change(JSONObject().put("op", "create").put("name", name.trim()).put("urls", JSONArray(urls)),
            if (urls.isEmpty()) "已新建分类" else "已新建分类并移入 ${urls.size} 条收藏", done)

    fun rename(folder: Int, name: String, done: () -> Unit) =
        change(JSONObject().put("op", "rename").put("folder", folder).put("name", name.trim()), "已修改分类名", done)

    fun delete(folder: Int, done: () -> Unit) =
        change(JSONObject().put("op", "delete").put("folder", folder), "已删除分类，保留其中的收藏", done)

    fun retitle(url: String, title: String, done: () -> Unit) =
        change(JSONObject().put("op", "retitle").put("url", url).put("title", title.trim()), "已修改收藏标题", done)

    fun clear(done: () -> Unit) = change(JSONObject().put("op", "clear"), "已清空收藏夹缓存，保留所有收藏", done)

    private fun change(cmd: JSONObject, message: String, done: () -> Unit) = write {
        if (request(cmd, editing = true)) {
            toast(message)
            done()
        }
    }
}
