package com.videodl.app

import android.app.Application
import android.net.Uri
import android.webkit.CookieManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 主线程只接受当前登录发起的收藏请求。换号、清除登录后丢弃迟到的首屏。 */
internal class FavoriteRequest {
    private var token: Any? = null
    fun begin(): Any = Any().also { token = it }
    fun invalidate() { token = null }
    fun isCurrent(candidate: Any) = token === candidate
}

internal class LoginModel(private val vm: MainViewModel) {
    var bili by mutableStateOf<BiliAccount?>(null)

    var cookieSites by mutableStateOf(listOf<CookieSite>())
    var showCookieManager by mutableStateOf(false)
    var showCookieHelp by mutableStateOf(false)
    val loginStates = mutableStateMapOf<String, LoginState>()      // 每个网站的登录还有没有效（打开「网站登录信息」时问一下网站）
    var checkingLogins by mutableStateOf(false)
    var loginNote by mutableStateOf("")        // 「网站登录信息」里最上面的一句话：导入、登录的结果（vm.toast 会被对话框挡住）

    // ------------------------------------------------------------ 网站登录信息（导入的 cookies）

    fun refreshCookies() {
        vm.viewModelScope.launch(Dispatchers.IO) {
            if (!vm.awaitReady()) return@launch
            val st = runCatching { PyBridge.cookiesStatus() }.getOrNull() ?: return@launch
            withContext(Dispatchers.Main) { cookieSites = parseCookies(st) }
        }
    }

    private var checkAfterSave = false

    /** 带着保存的登录信息问一下每个网站认不认：只看「保存过」的话，早就失效了也看不出来。force：10 分钟内问过的也再问一次 */
    fun checkLogins(force: Boolean = false) {
        loginStates.clear()
        if (checkingLogins) {
            if (force) checkAfterSave = true
            return
        }
        checkingLogins = true
        vm.viewModelScope.launch(Dispatchers.IO) {
            if (!vm.awaitReady { checkingLogins = false }) return@launch
            val r = runCatching { PyBridge.loginsCheck(force) }
                .onFailure { android.util.Log.w("videodl", "检查网站登录失败（${it.javaClass.simpleName}）") }.getOrNull()
            withContext(Dispatchers.Main) {
                if (checkAfterSave) {
                    checkAfterSave = false
                    checkingLogins = false
                    checkLogins(force = true)
                    return@withContext
                }
                r?.keys()?.forEach { k -> r.getJSONObject(k).let { loginStates[k] = LoginState(it.optString("state"), it.optString("text")) } }
                if (loginStates[PIXIV.key]?.state == "bad") vm.clearPixivResults()
                checkingLogins = false
            }
        }
    }

    private var shareEvent = 0L
    var pending by mutableStateOf<SharedLogin?>(null)
        private set

    fun newShare(): Long {
        pending = null
        return ++shareEvent
    }

    fun currentShare(event: Long) = shareEvent == event

    fun showPreview(text: String, preview: JSONObject?) {
        val rows = preview?.optJSONArray("choices")
        if (rows == null || rows.length() == 0) {
            vm.toast("没有可导入的登录信息，请检查导出文件")
            return
        }
        pending = SharedLogin(text, List(rows.length()) { rows.getJSONObject(it) })
    }

    fun finishShare(request: SharedLogin, sites: Set<String>) {
        if (pending !== request) return
        pending = null
        val rows = request.rows.filter { it.getString("site") in sites }
        if (rows.isEmpty()) return
        importResult { PyBridge.cookiesAccept(request.text, org.json.JSONArray(rows).toString()) }
    }

    /** 应用内主动选文件。临时副本彼此隔离，失败也清理。 */
    fun importCookies(uri: Uri) = importResult {
        val app = vm.getApplication<Application>()
        val tmp = java.io.File.createTempFile("import-", ".data", app.cacheDir)
        try {
            app.contentResolver.openInputStream(uri)!!.use { input ->
                tmp.outputStream().use { input.copyTo(it) }
            }
            PyBridge.cookiesImport(tmp.absolutePath)
        } finally {
            tmp.delete()
        }
    }

    private fun importResult(read: () -> JSONObject) {
        vm.viewModelScope.launch(Dispatchers.IO) {
            if (!vm.awaitReady()) return@launch
            val r = runCatching(read).getOrElse { JSONObject().put("error", "登录信息导入失败，请检查文件和可用空间") }
            withContext(Dispatchers.Main) {
                showCookieManager = true        // 结果、每个网站的登录有没有效都写在这里
                if (r.has("error")) {
                    loginNote = r.getString("error")
                    return@withContext
                }
                cookieSites = parseCookies(r)
                val names = r.optJSONArray("imported")?.let { a -> List(a.length()) { a.getString(it) } }.orEmpty()
                if (PIXIV.name in names || PIXIV.key in names) vm.clearPixivResults()
                if (DOUYIN.name in names || DOUYIN.key in names) vm.closeDouyinFavorites()
                if (FANQIE.name in names || FANQIE.key in names) vm.fanqieShelf = null
                retryAfterLogin("已导入 ${if (names.size > 3) "${names.size} 个网站" else names.joinToString("、")} 的登录信息",
                    r.optJSONArray("added")?.let { a -> List(a.length()) { a.getString(it) } }.orEmpty())
                checkLogins(force = true)
            }
        }
    }

    fun clearCookies(site: CookieSite) {
        vm.viewModelScope.launch(Dispatchers.IO) {
            val r = runCatching { PyBridge.cookiesClear(site.site) }.getOrNull()
            withContext(Dispatchers.Main) {
                r?.let { cookieSites = parseCookies(it) }
                if (site.site == PIXIV.key) vm.clearPixivResults()
                if (site.site == DOUYIN.key) vm.closeDouyinFavorites()
                if (site.site == FANQIE.key) vm.fanqieShelf = null
                // App 里网页登录留下的登录状态也清掉（下次登录从头来）
                CookieManager.getInstance().removeAllCookies(null)
                CookieManager.getInstance().flush()
                vm.toast("已清除 ${site.name} 的登录信息")
            }
        }
    }

    /** 在 App 里网页登录好了。said：登录成功没有（SiteLoginActivity 问过网站了） */
    fun onSiteLoggedIn(said: String, site: String) {
        if (site == PIXIV.key) vm.clearPixivResults()
        if (site == DOUYIN.key) vm.closeDouyinFavorites()
        if (site == FANQIE.key) vm.fanqieShelf = null
        refreshCookies()
        loginStates.clear()
        if (checkingLogins) checkAfterSave = true else if (showCookieManager) checkLogins()
        retryAfterLogin(said, listOf(site))
    }

    /** 登录 / 导入好了：之前失败的链接（多半就是因为没登录）自动重新解析。上次的卡片正在摆出来，就等都摆好了再挑 */
    private fun retryAfterLogin(said: String, sites: List<String>) = vm.kept.whenShown {
        val failed = vm.items.filter { it.afterLogin(sites) }
        vm.lookAgain(failed)
        val text = said + if (failed.isNotEmpty()) "，正在重新解析没成的 ${failed.size} 个链接" else ""
        if (showCookieManager) loginNote = text else vm.toast(text)
    }

    // ------------------------------------------------------------ B站登录

    fun refreshBili() {
        vm.viewModelScope.launch(Dispatchers.IO) {
            if (!vm.awaitReady()) return@launch
            val r = runCatching { PyBridge.biliStatus() }.getOrNull() ?: JSONObject()
            val acc = biliAccount(r)
            withContext(Dispatchers.Main) { bili = acc }
            val vip = r.optBoolean("vip")
            if (acc.loggedIn && !r.optBoolean("offline") && vip != vm.prefs.getBoolean("bili_vip", false)) {
                vm.prefs.edit().putBoolean("bili_vip", vip).apply()     // 开通了大会员、到期了：能看的清晰度不一样了，以前解析的不再拿来用
                runCatching { PyBridge.forgetParsed("bilibili.com") }
            }
        }
    }

    /** 启动时没连上 B站（只知道已登录、拿不到名字）：回到前台时再查一次，不用等下次重开 App。 */
    fun refreshBiliIfOffline() {
        val b = bili ?: return
        if (vm.ready && b.loggedIn && b.name.isEmpty()) refreshBili()
    }

    /** 登录成功后：刷新状态，并重新解析列表里的 B站视频（解锁大会员画质）。 */
    fun onBiliLoggedIn() {
        refreshBili()
        vm.kept.whenShown {
            val biliItems = vm.items.filter { it.state != "paused" && !it.again &&       // 先停着的，等用户点继续
                (it.platform.startsWith("B站") || "bilibili.com" in it.url || "b23.tv" in it.url) }
            vm.lookAgain(biliItems, keep = true)
            vm.toast("✓ B站登录成功" + if (biliItems.isNotEmpty()) "，已重新解析 ${biliItems.size} 个 B站视频" else "")
        }
    }

    fun logoutBili() {
        vm.viewModelScope.launch(Dispatchers.IO) {
            runCatching { PyBridge.biliLogout() }
            withContext(Dispatchers.Main) {
                CookieManager.getInstance().removeAllCookies(null)     // 网页登录页里的登录也一起清掉
                CookieManager.getInstance().flush()
                bili = BiliAccount(false)
                vm.toast("已退出 B站登录")
            }
        }
    }
}

internal class SharedLogin(val text: String, val rows: List<JSONObject>)

internal fun looksLikeTorrent(text: String) = text.startsWith("d") && "4:infod" in text

internal fun readSharedText(input: java.io.InputStream): String {
    val out = java.io.ByteArrayOutputStream()
    val buf = ByteArray(16384)
    while (true) {
        val n = input.read(buf)
        if (n < 0) break
        require(n > 0 && out.size() + n <= 4 * 1024 * 1024)
        val before = out.size()
        out.write(buf, 0, n)
        // 部分分享方把种子标成普通文本。按原来的 256 KiB 文件头识别，正文走种子入口。
        if (before < 256 * 1024 && out.size() >= 256 * 1024) {
            val head = out.toString("UTF-8")
            if (looksLikeTorrent(head) && !looksLikeLoginFile(head)) return head
        }
    }
    return out.toString("UTF-8")
}

internal fun looksLikeLoginFile(text: String): Boolean =
    "Netscape HTTP Cookie" in text || text.lineSequence().any {
        val cols = it.removePrefix("#HttpOnly_").split('\t', limit = 8)
        cols.size in 6..7 && '.' in cols[0]
    }
