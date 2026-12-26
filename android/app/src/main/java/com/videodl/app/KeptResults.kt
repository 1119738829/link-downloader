package com.videodl.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject

/** 存放解析结果的地方。真的在 Python 那边（bridge_results.py → app/result_store.py），单元测试里换成假的 */
internal interface ResultShelf {
    /** (上次摆着的, 上次就没摆出来的)，都是从上到下 */
    fun ids(): Pair<List<String>, List<String>>
    /** 只留这些，按这个先后 */
    fun order(ids: List<String>, rest: List<String>)
    /** 存一张。whole：解析出来的东西也变了，不只是改了选择 */
    fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String)
    fun open(sid: String): JSONObject?
    /** 换了 Pixiv 账号：去掉读到的作品，返回去掉了哪几张 */
    fun dropPixiv(): Set<String>
}

private object PyShelf : ResultShelf {
    private fun names(a: JSONArray) = List(a.length()) { a.getString(it) }
    override fun ids() = PyBridge.keptIds().let { names(it.getJSONArray(0)) to names(it.getJSONArray(1)) }
    override fun order(ids: List<String>, rest: List<String>) = PyBridge.keepOrder(JSONArray(ids).toString(), JSONArray(rest).toString())
    override fun keep(sid: String, head: String, whole: Boolean, key: String, sheet: String) = PyBridge.keepResult(sid, head, whole, key, sheet)
    override fun open(sid: String) = PyBridge.keptOpen(sid)
    override fun dropPixiv() = names(PyBridge.keptDropPixiv()).toSet()
}

/**
 * 解析结果留一份在手机上：划掉后台、重启手机以后，在首页点一下还能接着用，不用从头解析（X-199）。
 * 存什么见 app/result_store.py，什么时候存、怎么摆出来和电脑版 kept_results.py 一样。网盘、Telegram 的卡片不留。
 * 除了读写都在 [io] 上一件一件来，别的都在主线程上。
 */
internal class KeptResults(private val items: MutableList<VideoItem>, private val scope: CoroutineScope,
                           private val nextId: () -> Long, private val fill: (VideoItem, JSONObject) -> Unit,
                           private val remove: (VideoItem) -> Unit, private val say: (String) -> Unit,
                           private val io: CoroutineDispatcher = line, private val shelf: ResultShelf = PyShelf) {
    companion object {
        /** 跟着进程，不跟着界面：界面没了，没写完的接着写 */
        private val line = Dispatchers.IO.limitedParallelism(1)
        private val writer = CoroutineScope(SupervisorJob())
        private var current: KeptResults? = null

        /** 马上要结束进程了（更新内核后重启）：把没写完的写完，最多等 3 秒 */
        fun finish() {
            current?.sync()
            runBlocking { withTimeoutOrNull(3000) { writer.launch(line) {}.join() } }
        }
    }

    /** 一张卡片现在的样子。[small] 常常改（选了哪种清晰度）；[big] 换了，解析出来的东西才要重新存一遍 */
    private class Look(item: VideoItem) {
        val waiting = item.state == "parsing" || item.state == "paused"
        val small = with(item) { listOf(state, autoRes, picked, pick, error, listInfo) }
        val big = with(item) { listOf(key, sheet?.episodes, sheet?.source, sheet?.posts) }
        val at = System.nanoTime()
        fun sameBig(o: Look) = big.indices.all { big[it] === o.big[it] }
    }

    /** 还没摆出来的：上次摆着的、上次就没摆出来的 */
    private var last by mutableStateOf(listOf<String>())
    private var older by mutableStateOf(listOf<String>())
    /** 上次留下来、可以摆出来的有几个。正在摆的时候是 0：不用再点了 */
    val count get() = if (opening) 0 else last.size + older.size

    private var opening by mutableStateOf(false)
    private var job: Job? = null
    private val after = ArrayList<() -> Unit>()
    private val counted = CompletableDeferred<Boolean>()     // 上次的有几个，数好了没有；false = 解析组件没起来
    private val looks = HashMap<String, Look>()              // 每张卡片存的时候是什么样子
    private var order = emptyList<String>() to emptyList<String>()       // 写进去的先后：摆着的、还没摆出来的

    init { current = this }

    // ------------------------------------------------------------ 存

    /** 数一数上次留下来几个，软件准备好之前叫一次。[ok]：解析组件起来了没有 */
    suspend fun load(ok: Boolean) {
        if (ok) withContext(io) { bridgeResult { shelf.ids() }.getOrNull() }?.let { (a, b) ->
            last = a
            older = b
            order = emptyList<String>() to a + b
        }
        counted.complete(ok)
    }

    /** 卡片一有变化就存。一批结果一个个回来时，隔一会儿存一次 */
    suspend fun watch() {
        if (!counted.await()) return
        snapshotFlow { items.map { item -> Look(item).run { small + big } + item.sheet?.reader } }.collect {
            sync()
            delay(200)
        }
    }

    fun sync() {
        if (opening || current !== this || !counted.isCompleted) return      // 上次的正在摆出来：摆好了再看
        val ids = ArrayList<String>()
        for (item in items) {
            if (item.privatePick.isNotEmpty()) continue             // 从 Pixiv 私密收藏里选的：和解析记录一样，不存
            ids += item.sid
            val old = looks[item.sid]
            // 正在重新解析的、列表这次没读成的，存着的还是原来那一份；正在看私密收藏的，等关掉了再存；正在一页页往下读的，几千行，隔 10 秒存一次
            if (old?.waiting == false && (item.state == "parsing" || item.state == "error" && item.sheet != null) || item.sheet?.isPrivatePixiv == true ||
                old != null && item.sheet?.reader != null && System.nanoTime() - old.at < 10_000_000_000) continue
            val now = Look(item)
            val whole = old == null || !now.sameBig(old)
            if (!whole && now.small == old.small) continue
            looks[item.sid] = now
            write(item, whole)
        }
        looks.keys.retainAll(ids.toSet())
        if (ids.isNotEmpty() && last.isNotEmpty()) older = emptyList()      // 没点「回到上次的」，先解析了别的：上次的留着，再上一次的不要了，不然越攒越多
        val now = ids to last + older
        if (now == order) return
        order = now
        writer.launch(io) { bridgeResult { shelf.order(now.first, now.second) } }
    }

    private fun write(item: VideoItem, whole: Boolean) {
        val (sid, head) = item.sid to item.keptHead().toString()
        val key = if (whole) item.key else ""
        val held = PyBridge.retain(key)         // 卡片可能马上就移除了，等着写的这一份自己拿着
        val sheet = item.sheet?.takeIf { whole }?.let { keptSheet(item, it) }
        writer.launch(io) {
            bridgeResult { shelf.keep(sid, head, whole, key, sheet?.invoke()?.toString().orEmpty()) }
            if (held) PyBridge.release(key)
        }
    }

    /** 这张卡片解析出来的东西多读了一些，要重新存一遍（合集点开以后才去读有哪些） */
    fun again(item: VideoItem) {
        if (looks.remove(item.sid) != null) sync()
    }

    /** 界面没了。新开的界面可能已经接管，那就不动它的 */
    fun close() {
        stop()
        sync()
        if (current === this) current = null
    }

    // ------------------------------------------------------------ 摆出来

    /** 把上次留下来的摆成卡片，读好一张接上一张，都在已有的下面。[then]：都摆好以后接着做什么 */
    fun open(then: () -> Unit = {}) {
        after += then
        if (opening) return
        opening = true
        job = scope.launch {
            if (counted.await()) show()
            opening = false
            sync()
            while (after.isNotEmpty()) after.removeAt(0)()
        }
    }

    private suspend fun show() {
        val ids = last + older
        if (ids.isEmpty()) return
        val mine = HashSet<String>()
        var read = 0
        for (sid in ids) {
            var got: JSONObject? = null
            try {
                withContext(io) { got = bridgeResult { shelf.open(sid) }.getOrNull() }
                if (sid !in last && sid !in older) continue         // 正好换了 Pixiv 账号，这一张不要了
                last = last - sid
                older = older - sid
                val card = got ?: continue
                read++
                if (bridgeResult { add(sid, card, mine) }.getOrDefault(false)) mine += sid
            } finally {
                got?.optJSONObject("result")?.let(PyBridge::releaseParsed)
            }
        }
        if (mine.isEmpty()) say(if (read > 0) "上次的都已经在列表里了" else "上次的解析结果读不出来了，要重新解析")
    }

    /** 摆一张。这次又解析过的不重复摆，除非这次没解析成、上次成了 */
    private fun add(sid: String, got: JSONObject, mine: Set<String>): Boolean {
        val head = got.getJSONObject("head")
        val url = head.getString("url")
        val result = got.optJSONObject("result")
        val state = head.getString("state").let { if (it == "error" || result != null) it else "paused" }       // 没存上、换了版本读不出来的：还没解析
        items.firstOrNull { it.url == url && it.sid !in mine }?.let {
            if (state != "ok" && state != "list" || it.state != "error" && it.state != "paused") return false
            remove(it)
        }
        val item = VideoItem(nextId(), url, 0, sid)
        item.reopen(head, state)
        when (state) {
            "ok" -> {
                fill(item, result!!)
                item.pick = head.optJSONArray("pick")?.let { a -> List(a.length()) { a.getInt(it) }.toSet() }
                // 已经解析好的不接着自动下载，只有「等查到更高的再下」的还等着
                item.held = item.autoRes?.let { holdDownload(item.options, item.unseen, it) } == true
                if (!item.held) item.autoRes = null
            }
            "list" -> {
                item.fillList(result!!.getJSONObject("playlist"))
                item.listInfo = head.optString("info")
            }
        }
        PyBridge.retain(item.key)
        item.state = state
        items.add(item)
        looks[sid] = Look(item)
        return true
    }

    /** 清空了，或者界面没了：还没摆出来的不再往外摆，留着下次 */
    fun stop() {
        if (!opening) return
        job?.cancel()
        opening = false
        after.clear()
    }

    /** 换了 Pixiv 账号：上次留下来的也去掉。没解析成的留着，登录好了可以重试 */
    fun dropPixiv() {
        if (last.isEmpty() && older.isEmpty() && !opening) return
        scope.launch {
            val gone = withContext(io) { bridgeResult { shelf.dropPixiv() }.getOrDefault(emptySet()) }
            last = last - gone
            older = older - gone
            items.filter { it.sid in gone }.forEach(remove)         // 正好刚摆出来的
        }
    }
}

/** 一张卡片除了解析出来的东西，还要记住的 */
internal fun VideoItem.keptHead() = JSONObject().apply {
    put("url", url)
    put("state", if (state == "parsing" || state == "paused") "wait" else state)
    put("listed", fromCollection)
    put("playlet", playlet)
    autoRes?.let { put("auto", it) }
    if (picked.isNotEmpty()) put("picked", picked)
    when (state) {
        "ok" -> {
            put("locked", locked)
            pick?.let { put("pick", JSONArray(it.sorted())) }
        }
        "list" -> put("info", listInfo)
        "error" -> {
            for ((k, v) in listOf("error" to error, "body" to errorBody, "act" to act, "site" to loginSite, "help" to help, "latest" to latestError)) put(k, v)
            put("outdated", outdated)
            put("dead", dead)
        }
    }
}

private fun VideoItem.reopen(head: JSONObject, state: String) {
    fromCollection = head.optBoolean("listed")
    playlet = head.optString("playlet")
    autoRes = if (head.has("auto")) head.getInt("auto") else null
    picked = head.optString("picked")
    if (state != "error") return
    error = head.optString("error")
    errorBody = head.optString("body")
    act = head.optString("act")
    loginSite = head.optString("site")
    help = head.optString("help")
    latestError = head.optString("latest")
    outdated = head.optBoolean("outdated")
    dead = head.optBoolean("dead")
}

/** 选集现在的样子：读到第几页、在看哪个来源。作品多的有几千行，返回的这一步在后台做 */
internal fun keptSheet(item: VideoItem, sheet: EpisodeSheet): () -> JSONObject {
    val (rows, source, posts) = Triple(sheet.episodes, sheet.source, sheet.posts)
    val (title, label, info) = Triple(item.title, item.listLabel, item.listInfo)
    return { JSONObject().apply {
        put("entries", entriesJson(rows))
        put("source", source)
        put("posts", posts ?: JSONObject.NULL)
        if (sheet.key.isEmpty()) {          // 播放列表，Python 那边没留：要用的都带上
            for ((k, v) in listOf("kind" to sheet.kind, "title" to title, "label" to label, "summary" to info,
                "platform" to item.platform, "uploader" to item.uploader)) put(k, v)
            put("current", sheet.current)
            put("episodes", sheet.episodeCount)
        }
    } }
}
