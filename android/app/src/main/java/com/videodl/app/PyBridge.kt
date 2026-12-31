package com.videodl.app

import android.content.Context
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** 解析要多等一会儿时（YouTube 拦了一下，自动再试），Python 叫一声：把这句话显示在卡片上。返回 false：卡片已经移除了，不用再试 */
interface ParseNote {
    fun stopped(): Boolean
    fun show(text: String): Boolean
}

fun interface KsStop {
    fun stopped(): Boolean
}

/** 调用 Python 端（android_bridge.py → 复用电脑版的解析核心）。 */
object PyBridge {
    private val bridge by lazy { Python.getInstance().getModule("android_bridge") }
    @Volatile var initialized = false
        private set
    private val module get() = if (initialized) bridge else error(AppInit.ERROR)

    fun init(ctx: Context) {
        if (initialized) return
        synchronized(this) {
            if (!initialized) {
                val module = bridge
                // SecureStore：登录信息（B站、网站 cookies）用 Android Keystore 里的密钥加密保存
                module.callAttr("init", ctx.filesDir.absolutePath, ctx.cacheDir.absolutePath, SecureStore)
                JsEngine.attach(ctx)
                MediaCaps.attach(ctx)
                module.callAttr("set_media_caps", MediaCaps)    // 这台手机能合并 / 播放哪些编码（YouTube 2K、4K）
                module.callAttr("set_js_engine", JsEngine)      // YouTube 的 JS 验证交给系统 V8
                module.callAttr("set_page_fetcher", PageFetcher(ctx.applicationContext))    // 抖音实况图
                initialized = true
            }
        }
    }

    /** 后台预先加载 yt-dlp（第一次解析就不用等了），返回用了几秒 */
    fun preload(): Double = module.callAttr("preload").toDouble()

    internal fun favorites(request: String): String = module.callAttr("favorites", request).toString()

    /** 要单独排队慢慢解析的链接（抖音：请求得太快会被要求人机验证） */
    fun needsQueue(url: String): Boolean = module.callAttr("needs_queue", url).toBoolean()

    /** 一起加进来的这些链接，各自怎么解析（app/pacing.py）。[reuse]：哪几个可以用以前留着的结果：[[第几个, 要不要所属的合集, 是不是解析完就下载], …] */
    internal fun planBatch(urls: List<String>, reuse: JSONArray): List<Place> {
        val rows = JSONArray(module.callAttr("plan_batch", JSONArray(urls).toString(), reuse.toString()).toString())
        return List(rows.length()) { i -> rows.getJSONArray(i).let { Place(it.getString(0), it.getInt(1), it.getString(2), it.getInt(3)) } }
    }

    /** 队里轮到这个链接了：还要等几秒，0 = 现在就开始。busy：这一队里正在解析的有几个 */
    fun turn(url: String, site: String, many: Int, busy: Int): Double = module.callAttr("turn", url, site, many, busy).toDouble()

    /** 用户自己点了再试这几个：里面有抖音的，前面碰到人机验证歇着的就不接着歇 */
    fun tryNow(urls: List<String>, resuming: List<String>) {
        module.callAttr("try_now", JSONArray(urls).toString(), JSONArray(resuming).toString())
    }

    /** 换了网络：在原来那个网络上要人机验证、歇着的都不算数了 */
    fun moved() { module.callAttr("moved") }

    /** 网站正要人机验证，这几个里哪些照样解析得出来：信息手里已经有了的 */
    fun atHand(urls: List<String>): Set<String> =
        JSONArray(module.callAttr("at_hand", JSONArray(urls).toString()).toString()).let { a -> List(a.length()) { a.getString(it) }.toSet() }

    /** probe=false：从选集加入的视频，不用再查一遍所属合集。more：后面还有别的要解析 */
    fun parse(url: String, probe: Boolean, playlet: String, privatePick: String, more: Boolean, note: ParseNote): JSONObject =
        JSONObject(module.callAttr("parse", url, probe, note, playlet, privatePick, more).toString())

    /** 以前解析过、结果还留着的，直接拿来用，不问网站（app/parse_cache.py，X-204）。和 [parse] 给的一样，用完要 [releaseParsed]。
     *  [fresh]：视频地址也得没过期。返回 null：正好没有了、读不出来，要照常去解析 */
    fun recall(url: String, probe: Boolean, fresh: Boolean, playlet: String): JSONObject? =
        module.callAttr("recall", url, probe, fresh, playlet).toString().takeIf { it.isNotEmpty() }?.let(::JSONObject)
    /** 留着的不要了：只要 [site] 这个网站的，空的是全部 */
    fun forgetParsed(site: String) { module.callAttr("forget_parsed", site) }

    // 解析结果留在手机上（KeptResults.kt）
    fun keptIds() = JSONArray(module.callAttr("kept_ids", true).toString())
    fun keepOrder(ids: String, rest: String): Boolean = module.callAttr("keep_order", ids, rest).toBoolean()
    fun keepResult(sid: String, head: String, whole: Boolean, key: String, sheet: String): Boolean =
        module.callAttr("keep_result", sid, head, whole, key, sheet).toBoolean()
    /** {head, result?}。result 和 [parse] 给的一样，用完要 [releaseParsed] */
    fun keptOpen(sid: String): JSONObject? = module.callAttr("kept_open", sid).toString().takeIf { it.isNotEmpty() }?.let(::JSONObject)
    fun keptDropPixiv() = JSONArray(module.callAttr("kept_drop_pixiv").toString())
    fun keptLeave() { module.callAttr("kept_leave") }

    fun directMedia(key: String, choice: String): String = module.callAttr("direct_media_url", key, choice).toString()

    fun retain(key: String) = key.isNotEmpty() &&
        bridgeResult { module.callAttr("retain_result", key).toBoolean() }.getOrDefault(false)

    fun release(key: String) {
        if (key.isNotEmpty()) bridgeResult { module.callAttr("release_result", key) }
    }

    /** 归还解析调用本身持有的份额，包括界面关掉、去重后没显示的那些。 */
    fun releaseParsed(r: JSONObject) {
        release(r.optString("key"))
        r.optJSONObject("playlist")?.let { release(it.optString("key")) }
        r.optJSONArray("videos")?.let { a ->
            for (i in 0 until a.length()) release(a.getJSONObject(i).optString("key"))
        }
    }

    fun collectionEntries(key: String): JSONObject = JSONObject(module.callAttr("collection_entries", key).toString())

    fun completeKsLive(key: String, url: String, text: String, confirmed: Boolean): JSONObject =
        JSONObject(module.callAttr("complete_ks_live", key, url, text, confirmed).toString())

    fun ksSettings(): JSONObject = JSONObject(module.callAttr("ks_settings").toString())
    fun saveKsSettings(endpoint: String, auto: Boolean): JSONObject =
        JSONObject(module.callAttr("ks_settings", endpoint, auto).toString())
    fun autoKsLive(key: String, url: String, endpoint: String, stop: KsStop): JSONObject =
        JSONObject(module.callAttr("auto_ks_live", key, url, endpoint, stop).toString())

    /** B站 列表（UP 主主页 / 收藏夹…）的选集面板换来源：{entries, source} 或 {error} */
    fun collectionMore(key: String, source: String, cursor: String, urls: String): JSONObject =
        JSONObject(module.callAttr("collection_more", key, source, cursor, urls).toString())

    fun acceptSources(key: String, source: String, items: JSONArray): List<EpisodeSource> =
        episodeSources(JSONArray(module.callAttr("accept_sources", key, source, items.toString()).toString()))

    fun acceptSeriesPage(key: String, source: String, previous: Int, result: JSONObject) =
        module.callAttr("accept_series_page", key, source, previous, result.toString()).toBoolean()

    fun collectionSwitch(key: String, source: String): JSONObject =
        JSONObject(module.callAttr("collection_switch", key, source).toString())

    fun verifyPrivatePixiv(key: String, source: String): JSONObject =
        JSONObject(module.callAttr("pixiv_verify_private", key, source).toString())

    /** 我的 B站 收藏夹（要登录）：{playlist} 或 {error} */
    fun biliFavorites(): JSONObject = JSONObject(module.callAttr("bili_favorites").toString())
    fun importKsCatalog(text: String): JSONObject = JSONObject(module.callAttr("import_ks_catalog", text).toString())
    fun douyinFavorites(): JSONObject = JSONObject(module.callAttr("douyin_favorites").toString())
    fun fanqieShelf(refresh: Boolean): JSONObject = JSONObject(module.callAttr("fanqie_shelf", refresh).toString())
    fun fanqieShelfCurrent(account: String): Boolean = module.callAttr("fanqie_shelf_current", account).toBoolean()
    fun verifyDouyinFavorites(key: String): JSONObject = JSONObject(module.callAttr("verify_douyin_favorites", key).toString())

    /** 新手帮助（app/help_guide.py，和电脑版共用）：{qq, qq_text, tour, usage, faq}，每条是 [标题, 正文] */
    fun helpJson(): JSONObject = JSONObject(module.callAttr("help_json").toString())

    /** pick：图文帖只下这几张（「1,3,7」）；空 = 全部 */
    fun download(key: String, choice: String, outDir: String, cb: DownloadCallback, wantSubs: Boolean, pick: String = ""): JSONObject =
        JSONObject(module.callAttr("download", key, choice, outDir, cb, wantSubs, pick).toString())

    fun tagMp3(key: String, path: String): String = module.callAttr("tag_mp3", key, path).toString()

    internal fun extractMotionVideo(source: String, destination: String): JSONObject =
        JSONObject(module.callAttr("extract_motion_video", source, destination).toString())

    fun videoResumeToken(key: String, choice: String): String =
        module.callAttr("video_resume_token", key, choice).toString()

    fun videoResume(token: String, outDir: String, cb: DownloadCallback): JSONObject =
        JSONObject(module.callAttr("video_resume", token, outDir, cb).toString())

    /** 只下载其中一段的准备（见 android_bridge.clip_prepare、Clip.kt） */
    fun clipPrepare(key: String, choice: String, start: Double, end: Double, outDir: String, cb: DownloadCallback): JSONObject =
        JSONObject(module.callAttr("clip_prepare", key, choice, start, end, outDir, cb).toString())

    /** 网上文件的 [start, end) 这一块 */
    fun clipRead(id: Int, start: Long, end: Long): ByteArray =
        module.callAttr("clip_read", id, start, end).toJava(ByteArray::class.java)

    fun clipClose(id: Int) { module.callAttr("clip_close", id) }

    /** clipRead 出的错：{error, whole}；没出错返回 null */
    fun clipError(id: Int): JSONObject? = module.callAttr("clip_error", id).toString().ifEmpty { null }?.let { JSONObject(it) }

    /** 抓评论区并导出到 outRoot（见 android_bridge.comments_fetch） */
    fun commentsFetch(url: String, opts: String, outRoot: String, cb: CommentCallback, ytKey: String = ""): JSONObject =
        JSONObject(module.callAttr("comments_fetch", url, opts, outRoot, cb, ytKey).toString())

    /** 「去验证」：拦人的是哪个网页（page），在网页里跑什么看得出还停在验证上（look）。见 [VERIFY_SITES] */
    fun verifyStart(site: String, url: String, page: String): JSONObject = JSONObject(module.callAttr("verify_start", site, url, page).toString())

    /** 用户自己在网页（page）里做完了人机验证。cookies：{域名: {名字: 值}}，只放在内存里。什么都没有接到（网页没打开）的，返回 {error} */
    fun verified(site: String, cookies: String, page: String): JSONObject = JSONObject(module.callAttr("verified", site, cookies, page).toString())
    /** 「再查一次」还是没查到，原来的结果留着：记下这一次说的是为什么（[page] 要人机验证的是哪个网页），返回卡片上换上的那句话 */
    fun markUnseen(key: String, why: String, page: String): String = module.callAttr("mark_unseen", key, why, page).toString()

    /** 下载封面原图到 outDir：{path, ext} 或 {error} */
    fun cover(key: String, outDir: String, cb: DownloadCallback? = null): JSONObject =
        JSONObject(module.callAttr("cover", key, outDir, cb).toString())

    /** 弹幕版（start、end：只要其中一段的弹幕，时间从 0 开始；area：显示范围，画面高度的百分之几）：下载弹幕并排好位置：{xml, layout, count} 或 {error} */
    fun danmakuPrepare(key: String, choice: String, outDir: String, start: Double, end: Double, area: Int,
                       cb: DownloadCallback?): JSONObject =
        JSONObject(module.callAttr("danmaku_prepare", key, choice, outDir, start, end, area, cb).toString())

    // ---------------------------------------------------------- 下载历史
    fun historyAdd(key: String, choice: String, uri: String, size: Long, outputs: List<SavedOutput>, suffix: String = "") =
        module.callAttr("history_add", key, choice, uri, size, suffix, JSONArray(outputs.map { it.json() }).toString()).toLong()

    /** 图文存成什么名字：标题一样的别的作品用过 [name] 了，就换成「标题 (2)」（见 bridge_history.gallery_name） */
    fun galleryName(key: String, name: String): String = module.callAttr("gallery_name", key, name).toString()

    fun historyItem(id: Long) = module.callAttr("history_item", id).toString()
        .takeUnless { it.isEmpty() || it == "null" }?.let { JSONObject(it) }

    fun outputIdentity(path: String): String = module.callAttr("output_identity", path).toString()

    fun historyOutputs(rowId: Long): List<SavedOutput>? {
        val raw = module.callAttr("history_outputs", rowId).toString()
        if (raw == "null") return null
        val rows = JSONArray(raw)
        return List(rows.length()) { SavedOutput.from(rows.getJSONObject(it)) }
    }

    /** section：-1 = 全部，其它 = 某个分区 */
    fun historyList(search: String = "", section: Long = -1, limit: Int = HISTORY_PAGE_SIZE): JSONArray =
        JSONArray(module.callAttr("history_list", search, section, limit).toString())
    fun historyDelete(id: Long) { module.callAttr("history_delete", id) }
    /** 详细信息：{rows: [[名称, 内容, 种类]], texts: 能单独复制的 [[叫什么, 内容]]}。media：从文件里读出来的；where：文件在哪（给人看的） */
    fun historyDetails(id: Long, media: String, where: String): JSONObject =
        JSONObject(module.callAttr("history_details", id, media, where).toString())
    /** 解析好、还没下载的：同上。解析结果已经不在了，返回空的 */
    fun parsedDetails(key: String, url: String): JSONObject = JSONObject(module.callAttr("parsed_details", key, url).toString())
    /** 批量操作只读编号和原始链接，包含列表里没有显示出来的记录。 */
    internal fun historyTargets(scope: HistoryScope): JSONArray =
        JSONArray(module.callAttr("history_targets", scope.mode, scope.kind, scope.section, scope.query).toString())

    internal fun historyFilePlan(plan: HistoryDeletion): JSONObject {
        require(plan.scope.downloads && plan.deleteFiles)
        return JSONObject(module.callAttr("history_file_plan", plan.scope.section, plan.scope.query, JSONArray(plan.ids).toString()).toString())
    }

    fun removeEmptyAlbum(folder: String, work: String) = module.callAttr("remove_empty_album", folder, work).toBoolean()

    internal fun historyDeleteSelected(plan: HistoryDeletion, selected: Set<Long> = plan.ids): Set<Long> {
        val scope = plan.scope
        if (selected.isEmpty()) return emptySet()
        require(plan.ids.containsAll(selected))
        val ids = JSONArray(selected).toString()
        val result = module.callAttr("history_delete_selected", scope.mode, scope.kind, scope.section, scope.query, ids)
        return plan.removed(JSONArray(result.toString()))
    }

    // ---------------------------------------------------------- 分区（和电脑版共用）
    fun sections(): JSONArray = JSONArray(module.callAttr("history_sections").toString())
    fun sectionCreate(name: String, icon: String, kind: String = "video"): Long =
        module.callAttr("section_create", name, icon, kind).toLong()

    // ---------------------------------------------------------- 解析记录（历史记录页、网盘分区）
    fun parseAdd(kind: String, pkey: String, title: String, platform: String, uploader: String, url: String, info: String,
                 count: Int, size: Long): Long =
        module.callAttr("parse_add", kind, pkey, title, platform, uploader, url, info, count, size).toLong()
    /** kind：空 = 全部，"video" / "pan"；section：-1 = 不限 */
    fun parseList(search: String = "", kind: String = "", section: Long = -1, limit: Int = HISTORY_PAGE_SIZE): JSONArray =
        JSONArray(module.callAttr("parse_list", search, kind, section, limit).toString())
    fun parseCounts(): JSONObject = JSONObject(module.callAttr("parse_counts").toString())
    fun parseRename(id: Long, title: String) { module.callAttr("parse_rename", id, title) }
    fun parseMove(id: Long, sectionId: Long) { module.callAttr("parse_move", id, sectionId) }
    fun parseDelete(id: Long) { module.callAttr("parse_delete", id) }
    fun sectionUpdate(id: Long, name: String, icon: String) { module.callAttr("section_update", id, name, icon) }
    fun sectionDelete(id: Long) { module.callAttr("section_delete", id) }
    fun sectionHidden(id: Long, hidden: Boolean) { module.callAttr("section_hidden", id, hidden) }
    /** sectionId < 0 = 移出分区 */
    fun historyMove(id: Long, sectionId: Long) { module.callAttr("history_move", id, sectionId) }
    fun historyRename(id: Long, title: String) { module.callAttr("history_rename", id, title) }

    // ---------------------------------------------------------- 网站登录信息（导入的 cookies）
    fun cookiesPreview(text: String) = JSONObject(module.callAttr("cookies_preview", text).toString())
    fun cookiesAccept(text: String, chosen: String) = JSONObject(module.callAttr("cookies_accept", text, chosen).toString())
    fun cookiesImport(path: String): JSONObject = JSONObject(module.callAttr("cookies_import", path).toString())
    fun cookiesStatus(): JSONObject = JSONObject(module.callAttr("cookies_status").toString())
    fun cookiesClear(site: String = ""): JSONObject = JSONObject(module.callAttr("cookies_clear", site).toString())
    /** App 里网页登录后保存这个网站的 Cookie（cookiesJson：{域名: {名字: 值}}）。返回 cookiesStatus 或 {error} */
    fun saveSiteCookies(site: String, cookiesJson: String): JSONObject =
        JSONObject(module.callAttr("site_cookies_save", site, cookiesJson).toString())
    /** 每个保存过登录信息的网站，登录还有没有效（会联网问网站）：{文件名: {state, text}}。force：10 分钟内问过的也再问一次 */
    fun loginsCheck(force: Boolean): JSONObject = JSONObject(module.callAttr("logins_check", force).toString())
    /** 刚登录完 / 刚导入：登录成功没有（会联网）。{state: ok 有效 / bad 没登录上 / saved 没法确认, text, offline} */
    fun loginTest(site: String): JSONObject = JSONObject(module.callAttr("login_test", site).toString())

    // ---------------------------------------------------------- B站登录
    /** 保存 App 内网页登录得到的 cookies，返回账号状态 JSON 字符串。 */
    fun saveBiliCookies(cookieHeader: String): String = module.callAttr("save_bilibili_cookies", cookieHeader).toString()

    /** 扫码登录（长效）：生成二维码图片到 pngPath。 */
    fun qrStart(pngPath: String): JSONObject = JSONObject(module.callAttr("qr_start", pngPath).toString())
    fun qrPoll(): JSONObject = JSONObject(module.callAttr("qr_poll").toString())
    fun biliStatus(): JSONObject = JSONObject(module.callAttr("bili_status").toString())
    fun biliLogout(): JSONObject = JSONObject(module.callAttr("bili_logout").toString())

    // 解析内核在线更新 / 软件新版本（android_bridge.py 末尾）
    fun coreInfo(): JSONObject = JSONObject(module.callAttr("core_info").toString())
    /** channel：stable 稳定版 / nightly 预览版 */
    fun coreUpdate(channel: String, onProgress: (Float) -> Unit): JSONObject =
        JSONObject(module.callAttr("core_update", ProgressCallback(onProgress), channel).toString())
    /** 只查有没有新内核，不下载：{ok, latest, newer} */
    fun coreLatest(channel: String): JSONObject = JSONObject(module.callAttr("core_latest", channel).toString())
    fun coreReset(): JSONObject = JSONObject(module.callAttr("core_reset").toString())
    fun appCheck(current: String): JSONObject = JSONObject(module.callAttr("app_check", current).toString())
    /** 下载新版安装包到 dir 并核对：{path} 或 {error, cancelled, bad}。rel：appCheck 的原文；mirror=false：只从 GitHub 下 */
    fun appDownload(rel: String, dir: String, cb: DownloadCallback, mirror: Boolean): JSONObject =
        JSONObject(module.callAttr("app_download", rel, dir, cb, mirror).toString())

    fun setCodecPref(pref: String) { module.callAttr("set_codec_pref", pref) }
    fun setShowHdr(on: Boolean) { module.callAttr("set_show_hdr", on) }
    /** 直链多连接下载：每个文件同时用几条连接（1–32） */
    fun setConnections(n: Int) { module.callAttr("set_connections", n) }
    fun setParseGap(seconds: Int) { module.callAttr("set_parse_gap", seconds) }
    fun setKeepParsed(minutes: Int) { module.callAttr("set_keep_parsed", minutes) }

    /** 迅雷链接、只有特征码的磁力先还原成普通链接 */
    fun unwrapLinks(text: String): String = module.callAttr("unwrap_links", text).toString()
    /** 没找到能解析的链接时的说明（电驴、FTP），没有要说的返回空的 */
    fun noLinkReason(text: String): String = module.callAttr("no_link_reason", text).toString()

    fun extractUrls(text: String): List<String> {
        val arr = JSONArray(module.callAttr("extract_urls", text).toString())
        return List(arr.length()) { arr.getString(it) }
    }
}

/** 内核更新的下载进度（0~1）。 */
@Suppress("FunctionName")
class ProgressCallback(private val onProgress: (Float) -> Unit) {
    fun on_progress(p: Double) = onProgress(p.toFloat())
}

/** Python 下载时回调：汇报进度、询问是否取消（方法名要和 Python 端一致）。 */
@Suppress("FunctionName")
class DownloadCallback(private val onProgress: (Long, Long, Long, String) -> Unit) {
    @Volatile var cancelled = false
    /** 加在阶段说明前面（「先下整个视频 · 视频 1/2」） */
    @Volatile var prefix = ""

    fun on_progress(done: Long, total: Long, speed: Long, stage: String) =
        onProgress(done, total, speed, listOf(prefix, stage).filter { it.isNotEmpty() }.joinToString(" · "))

    /** 只下载一段时：连不上、正在重试（「连接断开，正在重试（2/10）」），显示在哪由 Clip 定 */
    @Volatile var onRetry: ((String) -> Unit)? = null
    fun on_retry(text: String) { onRetry?.invoke(text) }

    fun remux_motion(src: String, dest: String): Boolean =
        Ffmpeg.remux(File(src), File(dest), audioOnly = false, isCancelled = ::is_cancelled)

    fun is_cancelled(): Boolean = cancelled
}
