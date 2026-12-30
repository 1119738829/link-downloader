package com.videodl.app

import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.zIndex
import kotlin.math.roundToInt

@Composable
internal fun FileNamingRows(vm: MainViewModel) {
    var edit by rememberSaveable { mutableStateOf(false) }
    var folders by remember { mutableStateOf(false) }
    val rules = vm.nameRules
    SettingsRow(LineIcons.Edit, "文件命名格式", rules.sample(), onClick = { edit = true }) {
        LIcon(LineIcons.ChevronRight, P.text3, 18.dp)
    }
    val example = when (rules.group) {
        1 -> "示例　B站 / 视频文件"
        2 -> "示例　B站 / 作者名 / 视频文件"
        else -> "不另建平台或作者文件夹"
    }
    SettingsRow(LineIcons.Folder, "自动分文件夹", example, subtitleIsTip = true,
        onClick = { folders = true }) {
        DropChoice(FILE_GROUPS, rules.group, folders, { folders = false }) {
            vm.changeNameRules(rules.copy(group = it))
        }
    }
    if (edit) NamingDialog(rules, close = { edit = false }) {
        vm.changeNameRules(it)
        edit = false
    }
}

@Composable
private fun NamingDialog(original: FileNaming, close: () -> Unit, save: (FileNaming) -> Unit) {
    var draft by rememberSaveable { mutableStateOf(original.encoded) }
    var custom by rememberSaveable { mutableStateOf("") }
    val rules = remember(draft) { FileNaming.read(draft) }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.widthIn(max = 480.dp).heightIn(max = 780.dp).fillMaxWidth(.92f).fillMaxHeight(.92f),
            shape = RoundedCornerShape(24.dp), color = P.surface) {
            Column(Modifier.padding(horizontal = 20.dp, vertical = 12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("文件命名格式", Modifier.weight(1f), color = P.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                    val preset = when {
                        !rules.legacy -> "旧版格式"
                        custom.isEmpty() -> "只用标题"
                        else -> "恢复组合"
                    }
                    TextButton(onClick = {
                        if (rules.legacy) draft = custom.ifEmpty { FileNaming(group = rules.group).encoded }
                        else {
                            custom = draft.takeUnless { rules.order == listOf("title") }.orEmpty()
                            draft = FileNaming.OLD.copy(group = rules.group).encoded
                        }
                    }) { Text(preset, color = P.accent) }
                }
                Column(Modifier.fillMaxWidth().background(P.subtle, RoundedCornerShape(12.dp)).padding(12.dp)) {
                    Text(if (rules.legacy) "命名示例 · 旧版格式" else "命名示例", color = P.text3, fontSize = 12.sp)
                    Text(rules.sample(), color = P.text, fontSize = 15.sp, lineHeight = 21.sp, maxLines = 3,
                        overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 4.dp))
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(vertical = 8.dp)) {
                    Text("至少选一项。缺项自动跳过，全缺时用标题。只影响新任务。",
                        fontSize = 13.sp, lineHeight = 18.sp, color = P.text3)
                    FILE_FIELDS.forEach { (id, label) ->
                        val on = id in rules.order
                        val enabled = !on || rules.order.size > 1
                        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp)
                            .toggleable(value = on, enabled = enabled, role = Role.Switch) {
                                draft = rules.toggle(id).encoded
                            }, verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(label, color = P.text, fontSize = 15.sp)
                                if (id == "episode") Text("普通合集和播放列表没有集号时，按原顺序编号",
                                    color = P.text3, fontSize = 12.sp, lineHeight = 17.sp)
                            }
                            Switch(on, onCheckedChange = null, enabled = enabled)
                        }
                    }
                    HorizontalDivider(color = P.border)
                    Text("组合排序 · 已开启 ${rules.order.size} 项", color = P.text, fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(top = 14.dp, bottom = 4.dp))
                    Text(if (rules.order.size > 1) "长按拖动，或点箭头调整顺序" else "开启两项以上就能调整顺序",
                        color = P.text3, fontSize = 13.sp)
                    NameOrder(rules) { draft = it.encoded }
                }
                Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlineButton("取消", Modifier.weight(1f).heightIn(min = 40.dp), onClick = close)
                    PrimaryButton("保存", Modifier.weight(1f)) { save(rules) }
                }
            }
        }
    }
}

/** 在列表上接收长按，换位以后手指所在的坐标系不跟着换。上下箭头也支持读屏和单手操作。 */
@Composable
private fun NameOrder(rules: FileNaming, update: (FileNaming) -> Unit) {
    val latest by rememberUpdatedState(rules)
    val count = rules.order.size
    val height = with(LocalDensity.current) { maxOf(48.dp, 20.sp.toDp() + 20.dp) }
    val step = with(LocalDensity.current) { height.toPx() }
    var dragging by remember(count) { mutableStateOf("") }
    var offset by remember(count) { mutableFloatStateOf(0f) }
    Column(Modifier.fillMaxWidth().pointerInput(count, step) {
        if (count < 2) return@pointerInput
        var start = 0
        var origin = 0f
        detectDragGesturesAfterLongPress(
            onDragStart = {
                start = (it.y / step).toInt().coerceIn(0, count - 1)
                dragging = latest.order[start]
                origin = it.y
                offset = 0f
            },
            onDragCancel = { dragging = "" },
            onDragEnd = { dragging = "" },
        ) { change, _ ->
            change.consume()
            val y = (start * step + change.position.y - origin).coerceIn(0f, (count - 1) * step)
            val to = (y / step).roundToInt()
            val from = latest.order.indexOf(dragging)
            if (from >= 0 && from != to) update(latest.move(from, to))
            offset = y - to * step
        }
    }) {
        rules.order.forEachIndexed { index, field ->
            val label = FILE_FIELDS.getValue(field)
            val active = dragging == field
            Row(Modifier.fillMaxWidth().height(height).zIndex(if (active) 1f else 0f)
                .offset { IntOffset(0, if (active) offset.roundToInt() else 0) }
                .background(if (active) P.subtle else Color.Transparent, RoundedCornerShape(10.dp)),
                verticalAlignment = Alignment.CenterVertically) {
                if (count > 1) LIcon(LineIcons.Menu, P.text3, 18.dp)
                Text("${index + 1}  $label", Modifier.weight(1f).padding(start = 8.dp), fontSize = 15.sp,
                    color = if (active) P.accent else P.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (count > 1) {
                    IconButton(onClick = { update(rules.move(index, index - 1)) }, enabled = index > 0) {
                        Icon(LineIcons.ArrowUp, "上移$label", tint = if (index > 0) P.text else P.text4)
                    }
                    IconButton(onClick = { update(rules.move(index, index + 1)) }, enabled = index < count - 1) {
                        Icon(LineIcons.ArrowDown, "下移$label", tint = if (index < count - 1) P.text else P.text4)
                    }
                }
            }
        }
    }
}
