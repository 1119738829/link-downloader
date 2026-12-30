package com.videodl.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextIndent
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import org.json.JSONArray
import org.json.JSONObject

/*
 * 新手帮助（设置 →「新手帮助」、左上角菜单 →「新手帮助」）和第一次打开时的引导。
 * 文字在电脑版的 app/help_guide.py 里（电脑版、手机版、使用文档/新手帮助.md 共用一份），通过 Python 桥读出来。
 */

/** help_guide 里的一条：标题 + 正文 */
internal data class HelpEntry(val title: String, val text: String, val preview: String = "")

private fun entries(a: JSONArray?): List<HelpEntry> =
    if (a == null) emptyList() else (0 until a.length()).map { HelpEntry(a.getJSONArray(it).getString(0), a.getJSONArray(it).getString(1)) }

/** 帮助页里的几组：组名 + 条目（help_guide.groups） */
private fun groups(h: JSONObject): List<Pair<String, List<HelpEntry>>> =
    h.optJSONArray("groups")?.let { a -> List(a.length()) { a.getJSONArray(it).let { g -> g.getString(0) to entries(g.getJSONArray(1)) } } }.orEmpty()

/** 先列出标题包含全部关键词的条目。其余命中只摘录相关的一行，点开再看全文。 */
internal fun searchHelp(groups: List<Pair<String, List<HelpEntry>>>, query: String): List<Pair<String, List<HelpEntry>>> {
    val words = query.lowercase().split(Regex("[\\s\\p{Z}]+")).filter { it.isNotBlank() }
    if (words.isEmpty()) return groups
    val titles = mutableListOf<HelpEntry>()
    val bodies = mutableListOf<HelpEntry>()
    for ((_, entries) in groups) for (e in entries) {
        val title = e.title.lowercase()
        val rest = words.filterNot { it in title }
        if (rest.isEmpty()) {
            titles += e
            continue
        }
        val text = e.text.replace("**", "")
        val lower = text.lowercase()
        if (!rest.all { it in lower }) continue
        val match = text.lineSequence().firstOrNull { rest.first() in it.lowercase() } ?: continue
        bodies += e.copy(preview = helpExcerpt(match.trim().removePrefix("· "), rest.first()))
    }
    return listOf("标题匹配" to titles, "正文匹配" to bodies).filter { it.second.isNotEmpty() }
}

private fun helpExcerpt(line: String, word: String): String {
    val pos = line.lowercase().indexOf(word).coerceAtLeast(0)
    val start = line.lastIndexOf('。', pos - 1) + 1
    val end = line.indexOf('。', pos + word.length)
    val sentence = line.substring(start, if (end < 0) line.length else end + 1)
    if (sentence.length <= 60) return sentence
    val left = (pos - start - 16).coerceIn(0, sentence.length - 60)
    return (if (left > 0) "…" else "") + sentence.substring(left, left + 60) +
        (if (left + 60 < sentence.length) "…" else "")
}

fun copyQq(ctx: Context, vm: MainViewModel) {
    val qq = vm.help?.optString("qq")?.ifEmpty { null } ?: QQ_GROUP
    (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("QQ", qq))
    vm.toast("已复制 QQ 群号 $qq，打开 QQ →「加好友 / 群」里粘贴搜索")
}

const val QQ_GROUP = "1139904997"
private val NUMBERED = Regex("^\\d+\\. ")

/** 一段正文：每行一段，「· 」开头的是列表项，**粗体** */
@Composable
private fun HelpBody(text: String, size: Int = 14) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        text.split('\n').forEach { line ->
            val indent = if (line.startsWith("   ")) 18.dp else 0.dp
            // 「· 」「1. 」开头的：换行后的字和第一行的字对齐
            val hang = if (line.startsWith("· ")) 0.62f else if (NUMBERED.containsMatchIn(line)) 1.15f else 0f
            Text(richText(line.trimStart()), fontSize = size.sp, color = P.text2, lineHeight = (size * 1.5f).sp,
                style = LocalTextStyle.current.copy(textIndent = TextIndent(restLine = (size * hang).sp)), modifier = Modifier.padding(start = indent))
        }
    }
}

/** 帮助的内容（放在设置页或单独的帮助页里，外面负责滚动） */
@Composable
fun HelpContent(vm: MainViewModel) {
    val ctx = LocalContext.current
    val focus = LocalFocusManager.current
    LaunchedEffect(Unit) { vm.loadHelp() }
    val h = vm.help
    var query by rememberSaveable { mutableStateOf("") }
    var open by rememberSaveable { mutableStateOf(setOf<String>()) }
    var searchOpen by rememberSaveable(query) { mutableStateOf(setOf<String>()) }
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Surface(shape = RoundedCornerShape(18.dp), color = P.subtle) {
            Column(Modifier.padding(16.dp)) {
                Text((h?.optString("qq_text")?.ifEmpty { null } ?: "还有问题？加 QQ 交流群 $QQ_GROUP，和其他用户、作者一起交流") + "。",
                    fontSize = 14.sp, color = P.text2, lineHeight = 21.sp)
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    PrimaryButton("复制群号", icon = LineIcons.Copy) { copyQq(ctx, vm) }
                    OutlineButton("再看一遍新手引导") { vm.openTour() }
                }
            }
        }
        SearchField(query, { query = it }, "搜索帮助：登录、VPN、字幕、找不到文件…", Modifier.fillMaxWidth())
        if (h == null) {
            Text("正在读取帮助…", fontSize = 14.sp, color = P.text3, modifier = Modifier.padding(6.dp))
            return@Column
        }
        val entries = remember(h) { groups(h) }
        val results = remember(entries, query) { searchHelp(entries, query) }
        val expandedTitles = if (query.isBlank()) open else searchOpen
        for ((title, list) in results) {
            SettingsGroup(title) {
                list.forEachIndexed { i, e ->
                    val expanded = e.title in expandedTitles
                    Column(Modifier.fillMaxWidth().clickable {
                        focus.clearFocus()
                        val next = if (expanded) expandedTitles - e.title else expandedTitles + e.title
                        if (query.isBlank()) open = next else searchOpen = next
                    }.padding(horizontal = 16.dp, vertical = 13.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(e.title, fontSize = 16.sp, color = P.text, lineHeight = 22.sp,
                                fontWeight = if (expanded) FontWeight.SemiBold else FontWeight.Normal, modifier = Modifier.weight(1f))
                            Spacer(Modifier.width(8.dp))
                            LIcon(if (expanded) LineIcons.ChevronDown else LineIcons.ChevronRight, P.text3, 18.dp)
                        }
                        if (expanded) {
                            Spacer(Modifier.height(8.dp))
                            HelpBody(e.text)
                        } else if (e.preview.isNotEmpty()) {
                            Spacer(Modifier.height(4.dp))
                            Text(e.preview, fontSize = 14.sp, color = P.text2, lineHeight = 21.sp)
                        }
                    }
                    if (i < list.lastIndex) Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp).height(1.dp).background(P.border))
                }
            }
        }
        if (results.isEmpty()) Text("没有找到相关的帮助。换个词试试，或者加 QQ 群 $QQ_GROUP 问问。", fontSize = 14.sp, color = P.text3,
            lineHeight = 21.sp, modifier = Modifier.padding(6.dp))
    }
}

/** 解析失败的卡片上点「看详细步骤」：只显示对应的那一条，看完关掉还在原来的地方 */
@Composable
fun HelpEntryDialog(title: String, vm: MainViewModel, openAll: () -> Unit) {
    LaunchedEffect(Unit) { vm.loadHelp() }
    val h = vm.help
    val text = h?.let { groups(it).flatMap { g -> g.second }.firstOrNull { e -> e.title == title }?.text }
    AlertDialog(onDismissRequest = { vm.helpTitle = "" }, containerColor = P.surface, shape = RoundedCornerShape(22.dp),
        title = { Text(title, color = P.text, fontSize = 18.sp, lineHeight = 25.sp) },
        text = { Column(Modifier.verticalScroll(rememberScrollState())) { HelpBody(text ?: "正在读取帮助…") } },
        confirmButton = { TextButton(onClick = { vm.helpTitle = "" }) { Text("知道了", color = P.accent) } },
        dismissButton = { TextButton(onClick = { vm.helpTitle = ""; openAll() }) { Text("所有帮助", color = P.text2) } })
}

/** 单独的帮助页（左上角菜单 →「新手帮助」） */
@Composable
fun HelpScreen(vm: MainViewModel, back: () -> Unit) {
    Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
        TopBar("新手帮助", onBack = back)
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 6.dp)) {
            HelpContent(vm)
            Spacer(Modifier.height(24.dp))
        }
    }
}

/** 第一次打开时的引导：4 页，可以跳过；设置 →「新手帮助」里能再看 */
@Composable
fun TourDialog(vm: MainViewModel) {
    val pages = entries(vm.help?.optJSONArray("tour"))
    if (pages.isEmpty()) return
    var i by rememberSaveable { mutableIntStateOf(0) }
    val last = i == pages.lastIndex
    Dialog(onDismissRequest = { vm.finishTour() }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxWidth(0.92f), shape = RoundedCornerShape(24.dp), color = P.surface) {
            Column(Modifier.padding(start = 22.dp, end = 22.dp, top = 20.dp, bottom = 14.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Spark(22.dp)
                    Spacer(Modifier.width(8.dp))
                    Text("新手引导", fontSize = 13.sp, color = P.text3, modifier = Modifier.weight(1f))
                    // 第几页：小圆点
                    pages.indices.forEach { k ->
                        Box(Modifier.padding(start = 5.dp).size(if (k == i) 8.dp else 6.dp).clip(CircleShape)
                            .background(if (k == i) P.accent else P.borderStrong))
                    }
                }
                Spacer(Modifier.height(14.dp))
                Text(pages[i].title, fontFamily = Serif, fontSize = 23.sp, lineHeight = 31.sp, color = P.text)
                Spacer(Modifier.height(12.dp))
                // weight：横屏、字体很大时地方不够，缩的是这一段（能滑动），按钮始终看得见。每一页都从头看起
                Column(Modifier.weight(1f, fill = false).heightIn(max = (LocalConfiguration.current.screenHeightDp * 0.6f).dp)
                    .verticalScroll(key(i) { rememberScrollState() })) {
                    HelpBody(pages[i].text, 15)
                }
                Spacer(Modifier.height(16.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (!last) TextButton(onClick = { vm.finishTour() }) { Text("跳过", color = P.text3) }
                    Spacer(Modifier.weight(1f))
                    if (i > 0) TextButton(onClick = { i-- }) { Text("上一步", color = P.text2) }
                    Spacer(Modifier.width(4.dp))
                    PrimaryButton(if (last) "开始使用" else "下一步") { if (last) vm.finishTour() else i++ }
                }
            }
        }
    }
}
