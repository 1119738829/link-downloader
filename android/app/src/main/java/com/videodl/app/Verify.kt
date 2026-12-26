package com.videodl.app

import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext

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

/** 「去验证」点了做什么。做完了，停在这个网站的验证上的卡片、下载都接着来，再做 [then] */
@Composable
internal fun rememberVerify(vm: MainViewModel, then: () -> Unit = {}): (site: LoginSite, url: String) -> Unit {
    val ctx = LocalContext.current
    val next by rememberUpdatedState(then)
    val page = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == Activity.RESULT_OK) {
            vm.onVerified(it.data)
            next()
        }
    }
    return { site, url -> page.launch(SiteLoginActivity.verify(ctx, site, url)) }
}
