package com.videodl.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.LocalSaveableStateRegistry
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
internal fun KsCheck(label: String, checked: Boolean, enabled: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 46.dp)
        .toggleable(checked, enabled = enabled, role = Role.Checkbox, onValueChange = change),
        verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, onCheckedChange = null, enabled = enabled)
        Text(label, Modifier.padding(start = 10.dp), color = P.text, fontSize = 15.sp)
    }
}

@Composable
internal fun KsAutoChoice(checked: Boolean, enabled: Boolean, change: (Boolean) -> Unit) {
    Column {
        KsCheck("首页解析时自动补全", checked, enabled, change)
        Text("仅在首页主动提交公开快手图集或单图时，才会查询缺少的实况，包括普通静图、批量粘贴和缓存命中。" +
            "第三方服务会收到作品链接和你的 IP，不发送账号或登录凭据。网络暂时异常时最多重试一次。",
            color = if (checked) P.warn else P.text2, fontSize = 13.sp, lineHeight = 19.sp)
    }
}

@Composable
internal fun KsSettingsRow(vm: MainViewModel) {
    val service = vm.ksService
    val saved = service.saved
    var editing by remember { mutableStateOf(false) }
    val summary = when {
        !vm.ready -> "正在读取设置…"
        saved.auto -> "第三方服务 · ${saved.provider} · 首页自动补全"
        saved.endpoint.isNotEmpty() -> "自动补全已关闭 · 手动使用 ${saved.provider}"
        saved.defaultEndpoint.isEmpty() -> "自动补全已关闭"
        else -> "自动补全已关闭，可恢复内置 BugPk"
    }
    SettingsRow(LineIcons.Film, "快手实况补全", summary, onClick = {
        if (vm.ready) editing = true else vm.toast("解析组件正在启动，请稍后再试")
    }) { LIcon(LineIcons.ChevronRight, P.text3, 18.dp) }
    if (editing) KsSettingsDialog(vm) { editing = false }
}

@Composable
internal fun KsSettingsDialog(vm: MainViewModel, dismiss: () -> Unit) {
    val service = vm.ksService
    val saved = service.saved
    var address by remember { mutableStateOf(saved.endpoint) }
    var auto by remember { mutableStateOf(saved.auto) }
    var problem by remember { mutableStateOf("") }
    val builtIn = address.isNotEmpty() && address == saved.defaultEndpoint
    fun save(endpoint: String, enabled: Boolean) {
        service.save(vm, endpoint, enabled) { error ->
            if (error.isEmpty()) dismiss() else problem = error
        }
    }
    val close = { if (!service.saving) dismiss() }
    AlertDialog(onDismissRequest = close, containerColor = P.surface,
        title = { Text("快手实况 · 第三方服务", color = P.text) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                KsAutoChoice(auto, address.isNotBlank() && !service.saving) { auto = it }
                CompositionLocalProvider(LocalSaveableStateRegistry provides null) {
                    OutlinedTextField(address, { text ->
                        auto = false   // 新地址不能沿用以前的自动授权
                        problem = if (text.length > 2048) "接口地址过长" else ""
                        address = text.takeIf { it.length <= 2048 }.orEmpty()
                    }, Modifier.fillMaxWidth(), enabled = !service.saving, maxLines = 3,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, autoCorrectEnabled = false),
                        label = { Text(if (builtIn) "内置 BugPk 接口" else "自选 HTTPS 接口地址") })
                }
                if (problem.isNotEmpty()) Text(problem, color = P.err)
                Text("内置 BugPk 地址会随项目配置更新，完全退出后重新打开生效。自选地址不会自动更改。", color = P.text2,
                    fontSize = 13.sp, lineHeight = 19.sp)
                Text("只在本机记住接口，不要填写参数或凭据。查询时自动附加 url 参数。", color = P.text3,
                    fontSize = 13.sp, lineHeight = 19.sp)
                if (saved.defaultEndpoint.isNotEmpty()) TextButton(enabled = !service.saving && !builtIn, onClick = {
                    address = saved.defaultEndpoint
                    auto = false
                    problem = ""
                }) { Text("恢复内置 BugPk 地址") }
                if (saved.endpoint.isNotEmpty()) TextButton(enabled = !service.saving, onClick = { save("", false) }) {
                    Text("清除接口并关闭自动补全", color = P.err)
                }
            }
        },
        dismissButton = { TextButton(onClick = close, enabled = !service.saving) { Text("取消") } },
        confirmButton = {
            TextButton(onClick = { save(address.trim(), auto) }, enabled = !service.saving && address.isNotBlank()) {
                Text(if (auto) "保存并开启" else if (saved.auto) "保存并关闭自动补全" else "保存")
            }
        })
}
