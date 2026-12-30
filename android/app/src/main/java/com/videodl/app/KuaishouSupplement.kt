package com.videodl.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.LocalSaveableStateRegistry
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONObject

internal class KsLiveCall(val url: String, val text: String, val confirmed: Boolean)

/** 仅这一张卡片、这一次对话。转屏靠 ViewModel 保留，不把接口、JSON 或确认状态写进 Bundle。 */
internal class KuaishouSupplement(val item: VideoItem) {
    private val key = item.key
    private val generation = item.generation
    var text by mutableStateOf("")
        private set
    var problem by mutableStateOf("")
        private set
    var busy by mutableStateOf(false)
        private set
    var target by mutableStateOf<KsLiveCall?>(null)
        private set
    private var rememberChecked by mutableStateOf(false)
    var automatic by mutableStateOf(false)
    var rememberAddress: Boolean
        get() = rememberChecked
        set(value) {
            rememberChecked = value
            if (!value) automatic = false
        }

    fun edit(value: String) {
        target = null
        rememberAddress = false
        val limit = 2 * 1024 * 1024
        val large = value.length > limit || value.length > limit / 3 && value.toByteArray().size > limit
        problem = if (large) "解析结果不能超过 2 MB，请重新粘贴" else ""
        text = if (large) "" else value
    }

    fun review(endpoint: String, share: String, saved: KsAccess = KsAccess()) {
        rememberAddress = endpoint == saved.endpoint
        automatic = rememberAddress && saved.auto
        target = KsLiveCall(share, endpoint, true)
    }

    fun call() = target ?: KsLiveCall(item.url, text.trim(), false)

    fun confirmText(saved: KsAccess): String {
        val dest = target
        return when {
            busy -> if (dest == null) "读取中…" else "查询中…"
            dest == null -> if (text.trimStart().startsWith("https://", true)) "下一步" else "导入"
            automatic && (dest.text != saved.endpoint || !saved.auto) -> "开启并发送"
            rememberAddress && dest.text != saved.endpoint -> if (saved.endpoint.isEmpty()) "记住并发送" else "替换并发送"
            saved.auto && rememberAddress && !automatic -> "关闭自动并发送"
            problem.isNotEmpty() -> "重新发送"
            saved.auto && automatic -> "发送"
            else -> "仅本次发送"
        }
    }

    fun current(items: List<VideoItem>) = item in items && item.key == key &&
        item.generation == generation && item.canCompleteKsLive()

    /** 保留选页、用户手选的档位和历史。旧任务仍用旧 key，单图配乐合成档消失时改选实况。 */
    fun applyResult(r: JSONObject, retain: (String) -> Boolean, release: (String) -> Unit): Int {
        val fresh = r.optString("key")
        if (fresh.isEmpty() || fresh == key || r.optString("video_key") != item.videoKey) return 0
        val images = galleryImages(r)
        val before = item.images
        if (images.size != before.size || images.indices.any { i ->
                images[i].i != before[i].i || before[i].live && !images[i].live
            }) return 0
        val added = images.count { it.live } - before.count { it.live }
        if (added <= 0 || r.optInt("added") != added) return 0
        val options = qualityOptions(r)
        val live = options.indexOfFirst { it.kind == "gallery" && it.save == "图片 + 视频" && !it.compressed }
        if (live < 0 || !retain(fresh)) return 0
        item.key = fresh
        item.images = images
        item.options = options
        item.settle(live, keep = true)
        item.gallery = r.optString("gallery")
        item.notice = r.optString("notice")
        release(key)
        return added
    }

    fun accept(vm: MainViewModel, r: JSONObject): Int {
        val n = bridgeResult { applyResult(r, PyBridge::retain, PyBridge::release) }.getOrDefault(0)
        if (n > 0) {
            item.ksLiveNote = ""
            vm.kept.again(item)
        }
        return n
    }

    fun submit(vm: MainViewModel) {
        val service = vm.ksService
        if (busy || vm.ksSupplement !== this || text.isBlank() || service.busy(item)) return
        fun stale() {
            vm.ksSupplement = null
            vm.toast("原卡片已变化，请重新打开补全实况")
        }
        if (!current(vm.items)) return stale()
        val call = call()
        busy = true
        problem = ""
        fun send() {
            if (vm.ksSupplement !== this) return
            if (!current(vm.items)) return stale()
            service.request(vm, this, { vm.ksSupplement === this },
                { PyBridge.completeKsLive(key, call.url, call.text, call.confirmed) }) { r ->
                busy = false
                when {
                    !current(vm.items) -> stale()
                    r == null -> problem = "补全失败，原解析结果已保留"
                    r.has("error") -> problem = r.optString("error")
                    r.has("endpoint") -> review(r.getString("endpoint"), r.getString("share_url"), service.saved)
                    else -> {
                        val n = accept(vm, r)
                        if (n == 0) problem = "补全结果与这张卡片不符，原解析结果已保留"
                        else {
                            vm.ksSupplement = null
                            vm.toast("已补全 $n 段实况视频")
                        }
                    }
                }
            }
        }
        if (call.confirmed && rememberAddress && (call.text != service.saved.endpoint || service.saved.auto != automatic)) {
            service.save(vm, call.text, automatic) { error ->
                if (error.isEmpty()) send() else {
                    busy = false
                    problem = error
                }
            }
        } else send()
    }
}

@Composable
internal fun KuaishouSupplementDialog(state: KuaishouSupplement, vm: MainViewModel) {
    val target = state.target
    val saved = vm.ksService.saved
    val close = { vm.ksSupplement = null }
    AlertDialog(onDismissRequest = close, containerColor = P.surface,
        title = { Text(if (target == null) "补全实况" else "发送作品链接？", color = P.text) },
        text = {
            val scroll = remember(target, state.problem) { ScrollState(0) }
            Column(Modifier.verticalScroll(scroll), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(state.item.title, color = P.text, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (state.problem.isNotEmpty()) Text(state.problem, color = P.err)
                if (target == null) {
                    if (saved.manualEndpoint.isNotEmpty() && state.text.isBlank()) TextButton(enabled = !state.busy, onClick = {
                        state.edit(saved.manualEndpoint)
                        state.submit(vm)
                    }) { Text(if (saved.manualEndpoint == saved.defaultEndpoint) "使用内置 BugPk（第三方）" else "使用已保存的接口") }
                    Text("也可粘贴解析结果 JSON（最多 2 MB），在本机读取，或填写自选 HTTPS 接口。", color = P.text2)
                    // 长文本只显示计数，不让输入法反复排版整份 JSON，亦不保存输入框内部状态。
                    if (state.text.length > 4096) {
                        Text("已粘贴 ${state.text.length} 个字符", color = P.text)
                        TextButton(onClick = { state.edit("") }, enabled = !state.busy) { Text("清空重填") }
                    } else CompositionLocalProvider(LocalSaveableStateRegistry provides null) {
                        OutlinedTextField(state.text, state::edit, enabled = !state.busy,
                            modifier = Modifier.fillMaxWidth(), minLines = 2, maxLines = 4,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                            placeholder = { Text("解析结果 JSON 或 HTTPS 接口地址") })
                    }
                    Text("接口地址不带参数或凭据。确认后以 GET 方式附加 url 参数。", color = P.text3, fontSize = 13.sp)
                } else {
                    Text("第三方服务会收到以下作品链接和你的 IP，不发送账号或登录凭据。请确认你信任该服务。", color = P.text2)
                    Text("作品链接", color = P.text3)
                    Text(target.url, color = P.text)
                    Text(if (target.text == saved.defaultEndpoint) "内置 BugPk 接口" else "自选接口", color = P.text3)
                    Text(target.text, color = P.text)
                    if (target.text != saved.endpoint) {
                        KsCheck(if (saved.endpoint.isEmpty()) "在本机记住这个接口" else "替换已记住的接口",
                            state.rememberAddress, !state.busy) { state.rememberAddress = it }
                        if (saved.auto && state.rememberAddress && !state.automatic)
                            Text("替换后将关闭自动补全。", color = P.warn)
                    }
                    if (state.rememberAddress) KsAutoChoice(state.automatic, !state.busy) { state.automatic = it }
                }
            }
        },
        dismissButton = {
            TextButton(onClick = { if (target == null || state.busy) close() else state.edit(state.text) }) {
                Text(if (state.busy) "关闭" else if (target == null) "取消" else "返回修改")
            }
        },
        confirmButton = {
            TextButton(enabled = !state.busy && state.text.isNotBlank(), onClick = { state.submit(vm) }) {
                Text(state.confirmText(saved))
            }
        })
}
