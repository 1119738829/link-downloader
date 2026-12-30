package com.videodl.app

import androidx.compose.runtime.*
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 每次保存都换一个实例，即使关闭再打开同一个接口，旧批次也不会复活。 */
internal class KsAccess(val endpoint: String = "", val auto: Boolean = false, val defaultEndpoint: String = "") {
    val builtIn get() = endpoint.isNotEmpty() && endpoint == defaultEndpoint
    val provider get() = if (builtIn) "BugPk" else "自选接口"
    val manualEndpoint get() = endpoint.ifEmpty { defaultEndpoint }
}

internal class KsHomeBatch(val access: KsAccess) {
    val endpoint get() = access.endpoint
    private val asked = mutableSetOf<String>()

    /** 同一批的短链、长链接或缓存命中可能指向同一作品。只在主线程分配。 */
    fun claim(item: VideoItem) = item.canCompleteKsLive() && item.privatePick.isEmpty() && !item.fromCollection &&
        item.videoKey.isNotBlank() && kuaishouWorkUrl(item.url, "") != null && asked.add(item.videoKey)
}

internal class KsService {
    private val unloaded = KsAccess()
    private var initial: KsAccess? = null
    var saved by mutableStateOf(unloaded)
        private set
    var saving by mutableStateOf(false)
        private set
    private val requests = mutableStateMapOf<String, Boolean>()

    fun loaded(r: JSONObject) {
        // 启用状态、已清除和内置地址的更新均由共享设置决定。读取失败时不猜测用户的选择。
        fun url(key: String) = (r.opt(key) as? String)?.takeIf { it.startsWith("https://") }.orEmpty()
        val address = url("endpoint")
        val next = KsAccess(address, address.isNotEmpty() && !r.has("error") && r.opt("auto") == true,
            url("defaultEndpoint"))
        initial = if (saved === unloaded) next else null
        saved = next
    }

    /** 刚启动就点粘贴的请求只适用首次读取的设置。期间改过配置便不能追溯开启。 */
    fun homeBatch(coldStart: Boolean = false) =
        if (saved.auto && !saving && (!coldStart || saved === initial)) KsHomeBatch(saved) else null
    fun active(batch: KsHomeBatch) = !saving && saved === batch.access && saved.auto
    fun busy(item: VideoItem) = item.videoKey in requests
    fun pending(items: List<VideoItem>) = items.count { it.state == "ok" && busy(it) }
    fun begin(id: String) = requests.put(id, true) == null
    fun finish(id: String) { requests.remove(id) }

    fun save(vm: MainViewModel, endpoint: String, auto: Boolean, done: (String) -> Unit) {
        if (saving) return done("正在保存，请稍后重试")
        saving = true
        vm.viewModelScope.launch {
            val r = withContext(Dispatchers.IO) { bridgeResult { PyBridge.saveKsSettings(endpoint, auto) }.getOrNull() }
            val problem = r?.optString("error") ?: "无法保存快手实况设置，原设置未变"
            if (problem.isEmpty() && r != null) loaded(r)
            saving = false
            done(problem)
        }
    }

    /** 手动、自动共用同一把锁，同一作品的请求没有结束之前，不再查询一次。 */
    fun request(vm: MainViewModel, state: KuaishouSupplement, valid: () -> Boolean,
                work: (KsStop) -> JSONObject, done: (JSONObject?) -> Unit) {
        val id = state.item.videoKey
        val key = state.item.key
        if (!begin(id)) return done(null)
        if (!PyBridge.retain(key)) {
            finish(id)
            return done(null)
        }
        vm.viewModelScope.launch {
            var result: JSONObject? = null
            try {
                val stop = KsStop { !isActive || !valid() || !state.current(vm.items) }
                withContext(Dispatchers.IO) {
                    if (!stop.stopped()) result = bridgeResult { work(stop) }.getOrNull()
                }
                if (valid()) done(result)
            } finally {
                result?.let(PyBridge::releaseParsed)
                finish(id)
            }
        }.invokeOnCompletion { PyBridge.release(key) }
    }

    fun automatic(vm: MainViewModel, item: VideoItem, batch: KsHomeBatch) {
        if (!active(batch) || !batch.claim(item) || busy(item) || vm.ksSupplement?.item?.videoKey == item.videoKey) return
        val state = KuaishouSupplement(item)
        val key = item.key
        request(vm, state, { active(batch) }, { PyBridge.autoKsLive(key, item.url, batch.endpoint, it) }) { r ->
            if (!state.current(vm.items)) return@request
            val failure = "自动补全未成功，请手动重试。"
            item.ksLiveNote = when {
                r == null -> failure
                !r.has("key") -> r.optString("note")
                state.accept(vm, r) == 0 -> failure
                else -> ""
            }
        }
    }
}
