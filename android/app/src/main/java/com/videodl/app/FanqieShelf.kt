package com.videodl.app

import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

internal class ShelfBook(val url: String, val title: String, val group: String, val cover: String)

internal sealed interface FanqieShelf {
    class Loading : FanqieShelf
    class Failed(val message: String, val login: Boolean = false, val verify: Boolean = false) : FanqieShelf
    class Ready(val books: List<ShelfBook>, val skipped: Int, val account: String) : FanqieShelf
}

internal fun shelfOf(data: JSONObject): FanqieShelf {
    if (data.has("error")) return FanqieShelf.Failed(data.getString("error"), data.optBoolean("login"), data.optBoolean("verify"))
    val rows = data.getJSONArray("books")
    val books = List(rows.length()) { index ->
        val row = rows.getJSONObject(index)
        ShelfBook(row.getString("url"), row.getString("title"), row.optString("group"), row.optString("cover"))
    }
    return FanqieShelf.Ready(books, data.optInt("skipped"), data.getString("account"))
}

internal fun MainViewModel.openFanqieShelf(refresh: Boolean = false) {
    val request = FanqieShelf.Loading()
    fanqieShelf = request
    viewModelScope.launch {
        val result = withContext(Dispatchers.IO) {
            if (!awaitReady()) return@withContext FanqieShelf.Failed(AppInit.ERROR)
            runCatching { shelfOf(PyBridge.fanqieShelf(refresh)) }
                .getOrElse { FanqieShelf.Failed("读取书架失败，请稍后重试") }
        }
        if (fanqieShelf === request) fanqieShelf = result
    }
}

internal fun FanqieShelf.Ready.matchingBooks(query: String, group: String?): List<ShelfBook> {
    val key = query.trim()
    return books.filter {
        (group == null || it.group == group) && (it.title.contains(key, true) || it.group.contains(key, true))
    }
}

internal suspend fun MainViewModel.submitShelf(shelf: FanqieShelf.Ready, selected: Set<String>, download: Boolean) {
    val urls = shelf.books.mapNotNull { it.url.takeIf(selected::contains) }
    if (urls.isEmpty() || fanqieShelf !== shelf) return
    val current = withContext(Dispatchers.IO) {
        runCatching { PyBridge.fanqieShelfCurrent(shelf.account) }.getOrDefault(false)
    }
    if (fanqieShelf !== shelf) return
    if (!current) {
        fanqieShelf = FanqieShelf.Failed("番茄登录已变化，请重新读取书架")
        return
    }
    fanqieShelf = null
    submitUrls(urls, fromCollection = true, autoRes = if (download) 0 else null)
}
