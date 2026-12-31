package com.videodl.app

import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import org.json.JSONObject

// 网站要人机验证（X-197）：把拦人的那个真网页在 App 里打开（SiteLoginActivity），由用户自己点一下、拖一下，做完接着来。App 不替人点，也不绕过去。

/** 做完以后结果只放在内存里的网站（app/human_check.py 的 SITES，由两端一致性测试对照）。别的网站和登录一样存下来 */
internal val VERIFY_SITES = listOf(
    DOUYIN.copy(domains = listOf("douyin.com", "iesdouyin.com", "snssdk.com")),
    LoginSite("kuaishou.com", "快手", "https://www.kuaishou.com/", listOf("kuaishou.com", "gifshow.com", "chenzhongtech.com", "kuaishouapp.com")),
)

/** 解析 [url] 时要人机验证的是哪个网站。[key] Python 说的主域名 */
internal fun verifySite(url: String, key: String): LoginSite? = VERIFY_SITES.firstOrNull { it.key == key } ?: loginSiteOfLink(url, key)

/** 下载失败是因为哪个网站要人机验证；是别的原因，返回 null */
internal fun verifyAsked(error: String): LoginSite? = VERIFY_SITES.firstOrNull { "${it.name}要求人机验证" in error }

/** 只打开应用已核对过的书籍页或章节页，不使用错误正文里的外部链接。 */
internal fun fanqieGate(page: String): LoginSite? =
    if (Regex("https://fanqienovel\\.com/(?:page|reader)/[1-9][0-9]{0,19}").matches(page))
        FANQIE.copy(url = page) else null

/** 这个下载停在哪个网站的人机验证上，不是因为这个停的，是 null。重开以后接着下要重新解析一次，那时候才碰到的，停着，原因写在说明里 */
internal val DownloadTask.gate: LoginSite? get() = when (status) {
    TaskStatus.FAILED -> if (fanqieBook) fanqieGate(verificationPage) else verifyAsked(error)
    TaskStatus.PAUSED -> verifyAsked(note)
    else -> null
}

/** 解析结果说要人机验证的：是哪个网页。没解析成的、更高的清晰度没查到的都算，别的是空的 */
internal fun gateOf(r: JSONObject): String = when {
    r.optString("act") == "verify" -> r.optString("page")
    r.optString("unseen") == "verify" -> r.optString("gate")
    else -> ""
}

/** 「再查一次」的结果 [r] 说的，更高的清晰度为什么没查到：verify 要人机验证，timeout 一时没拿到。断网这些没说到清晰度的是空的，照原来的 */
internal fun unseenNow(r: JSONObject): String = if (gateOf(r).isNotEmpty()) "verify" else r.optString("unseen")

/** 登录或导入了 [sites] 以后，这张没解析成的、因为这个网站停住的，要不要跟着重试。停在别的网站的人机验证上的不用：登录了这个，那边照样过不去 */
internal fun VideoItem.afterLogin(sites: Collection<String>) = sites.any(::waitsFor) ||
    state == "ok" && platform == FANQIE.name && (FANQIE.key in sites || FANQIE.name in sites) ||
    state == "error" && !dead && (act != "verify" || loginSite in sites)

/** 网页里登录着的那几条 Cookie（[names]）现在的内容，没登录的是空的。[cookies]：{域名: {名字: 值}} */
internal fun loginValues(cookies: JSONObject, names: List<String>): Set<String> =
    cookies.keys().asSequence().flatMap { d -> names.map { cookies.getJSONObject(d).optString(it) } }.filter { it.isNotEmpty() }.toSet()

/** 每秒看一次网页还停不停在验证上：看到过，又连着两次都没有了，就是做完了。只有一次没有的，多半是网页正在重新打开 */
internal class GateWatch {
    var on = false          // 现在还停着
        private set
    private var seen = false
    private var clear = 0

    /** 返回做完了没有 */
    fun look(gate: Boolean): Boolean {
        on = gate
        seen = seen || gate
        clear = if (gate) 0 else clear + 1
        return seen && clear > 1
    }
}

/** 「去验证」点了做什么（page：记着是哪个网页的就打开它，没有的是空的）。做完了，停在这个网站的验证上的卡片、下载都接着来，再做 [then] */
@Composable
internal fun rememberVerify(vm: MainViewModel, then: () -> Unit = {}): (site: LoginSite, url: String, page: String) -> Unit {
    val ctx = LocalContext.current
    val next by rememberUpdatedState(then)
    val page = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == Activity.RESULT_OK) {
            vm.onVerified(it.data)
            next()
        }
    }
    return { site, url, gate -> page.launch(SiteLoginActivity.verify(ctx, site, url, gate)) }
}

/** 视频是解析好的，点「选集」去读有哪些、点「重新解析」再读一次的时候，网站要人机验证：
 *  [title]、[said] 怎么说的，[page] 拦人的网页，[then] 做完接着做什么 */
internal class StuckCard(val item: VideoItem, val site: LoginSite, val title: String, val said: String, val page: String, val then: () -> Unit)

/** 解析好的卡片上没有「去验证」：在这里问 */
@Composable
internal fun StuckCardDialog(stuck: StuckCard, vm: MainViewModel) {
    val verify = rememberVerify(vm) {
        vm.stuckCard = null
        stuck.then()
    }
    VdAlert(stuck.title, stuck.said, "去验证", onConfirm = { verify(stuck.site, stuck.item.pageUrl, stuck.page) }, onDismiss = { vm.stuckCard = null })
}
