package com.videodl.app

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import coil3.compose.AsyncImage
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import org.json.JSONObject

// ================================================================ 选集

@Composable
internal fun AuthorAvatar(name: String, url: String, size: Dp) {
    Box(Modifier.size(size).clip(CircleShape).background(P.tintAccent), contentAlignment = Alignment.Center) {
        var failed by remember(url) { mutableStateOf(false) }
        if (url.isBlank() || failed) {
            Text(name.take(1), fontSize = (size.value * 0.4f).sp, color = P.accent, fontWeight = FontWeight.SemiBold)
        } else {
            AsyncImage(previewImage(url), "作者头像", contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(), onError = { failed = true })
        }
    }
}

@Composable
internal fun EpisodeDialog(sheet: EpisodeSheet, vm: MainViewModel) {
    // 勾选按链接记，连同它在哪个来源里：B站 主页 / 收藏夹换来源后，之前勾的还在（一起加入解析）
    // 进入或离开私密收藏时重新勾选，避免将另一份列表中不可见的作品一起加入。
    val privateSource = sheet.source.takeIf { sheet.isPrivatePixiv }
    val picked = remember(sheet, privateSource) { mutableStateMapOf<String, Pair<String, Episode>>() }
    var search by remember(sheet, if (sheet.hasOpus || sheet.isPixiv || sheet.isProfile || sheet.myDouyin) sheet.source else "") { mutableStateOf("") }
    var autoDl by remember(sheet, privateSource) { mutableStateOf(!sheet.isPrivatePixiv && !sheet.myDouyin && !sheet.localCatalog) }
    var res by remember(sheet) { mutableIntStateOf(vm.defaultRes) }
    var sourceMenu by remember(sheet, sheet.rowKind) { mutableStateOf(false) }
    var lastFolder by remember(sheet) { mutableStateOf("") }
    val trackInfo = sheet.myDouyin && sheet.rowKind == "音乐"
    val choices = sheet.options
    val known = remember(sheet) {
        vm.items.filterNot { sheet.isPixiv && it.canReloadPixiv(fromList = true) }.map { it.url }.toSet()
    }
    val episodes = sheet.episodes
    val displayedSource = sheet.source
    // 搜索：标题或所在那一集的标题（合集里的分P）对上就显示
    val visible = remember(episodes, search) {
        val key = search.trim()
        if (key.isEmpty()) episodes else episodes.filter {
            it.title.contains(key, true) || it.subtitle.contains(key, true) || it.group.contains(key, true) || it.episode.contains(key, true)
        }
    }
    val groupSize = remember(episodes) { episodes.filter { it.group.isNotEmpty() }.groupingBy { it.no }.eachCount() }
    val count = picked.size
    val listState = remember(sheet, sheet.source) {
        // 打开时滚到当前这一集附近（合集里有分P时，前面还有几行集标题）
        val heads = (0..minOf(sheet.current, episodes.lastIndex)).count { k ->
            episodes[k].group.isNotEmpty() && (k == 0 || episodes[k - 1].no != episodes[k].no || episodes[k - 1].group.isEmpty())
        }
        val cur = episodes.getOrNull(sheet.current)
        // 当前是某一集的前几个分P：把这一集的标题那行也露出来
        LazyListState(maxOf(0, if (cur != null && cur.group.isNotEmpty() && cur.p in 1..4) sheet.current + heads - cur.p
                               else sheet.current + heads - 2))
    }
    fun ok(e: Episode) = !sheet.switching && e.url !in known && e.index != sheet.current && !e.off
    fun set(e: Episode, on: Boolean) { if (on) picked[e.url] = sheet.source to e else picked.remove(e.url) }
    // 上面那个表不记先后：按列表里的顺序排好再加入（不然解析出来、下载的顺序是乱的）
    fun inOrder() = sheet.sources.map { it.key }.let { keys ->
        picked.values.sortedWith(compareBy({ keys.indexOf(it.first) }, { it.second.index })).map { it.second }
    }

    // 主页读到一半要人机验证：那个网页已经停了，做完也接不上，得重新读
    val verify = rememberVerify(vm) {
        // 写进读到的那一份里，关掉再打开还是这句，不会又叫人点已经没有了的按钮
        sheet.posts = JSONObject(sheet.posts?.toString() ?: "{}").apply {
            remove("verify")
            put("note", "验证做好了。前面读到的可以先勾选下载；要接着往下读，点卡片上的「重新解析」")
        }
        sheet.postMessage = ""
    }
    Dialog(onDismissRequest = { vm.episodeSheet = null }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(P.bg).systemBarsPadding().padding(horizontal = 14.dp)) {
            val namedSeries = sheet.title.isNotBlank() && sheet.kind in listOf("短剧", "合集")
            val heading = when {
                sheet.myDouyin -> "我的抖音收藏夹"
                sheet.isPixiv || sheet.isProfile -> "选择作品"
                namedSeries -> sheet.title
                else -> "选集"
            }
            TopBar(if (count > 0) "$heading · 已选 $count" else heading, { vm.episodeSheet = null })
            val grouped = sheet.episodeCount > 0 && episodes.any { it.group.isNotEmpty() }
            if (sheet.isProfile) {
                Row(Modifier.padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    AuthorAvatar(sheet.title, sheet.avatar, 38.dp)
                    Column(Modifier.weight(1f).padding(start = 10.dp)) {
                        Text(sheet.title, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = P.text,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(sheet.summary(), fontSize = 12.sp, color = P.text3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            } else if (sheet.myDouyin && sheet.sources.size > 1) {
                Row(Modifier.fillMaxWidth().padding(top = 4.dp).horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    sheet.personalTabs.forEach { (category, rows) ->
                        SmallChip(category, selected = category == sheet.rowKind) {
                            if (sheet.rowKind == "收藏夹") lastFolder = sheet.source
                            val target = rows.firstOrNull { it.key == lastFolder } ?: rows.first()
                            if (sheet.rowKind != category) vm.switchSource(sheet, target.key)
                        }
                    }
                }
                if (sheet.rowKind == "收藏夹" && choices.size == 1) {
                    Text(choices.first().label, color = P.text2, fontSize = 14.sp, modifier = Modifier.padding(6.dp))
                }
            } else {
                val title = when {
                    sheet.myDouyin -> sheet.activeSource?.label ?: "全部收藏"
                    namedSeries -> sheet.kind
                    else -> "${sheet.kind}：${sheet.title.ifEmpty { "未命名" }}"
                }
                Text(title + when {
                    sheet.sources.size > 1 || sheet.isPosts -> ""
                    grouped -> "（${sheet.episodeCount} 集，展开分P后共 ${episodes.size} 个）"
                    sheet.episodeCount > episodes.size -> "（已列出 ${episodes.size} / ${sheet.episodeCount} 集）"
                    else -> "（共 ${episodes.size} 个）"
                }, fontSize = 13.sp, color = P.text3, maxLines = 2, modifier = Modifier.padding(horizontal = 6.dp))
            }
            if (sheet.note.isNotBlank() && sheet.note != sheet.posts?.optString("note")) Text(sheet.note, color = P.text2, fontSize = 13.sp, modifier = Modifier.padding(horizontal = 6.dp))
            paidPart(episodes).ifEmpty { null }?.let {
                Text(if (sheet.isKuaishou) "${it}是付费内容，无法下载" else "${it}是付费内容，软件下不了，付费、看广告解锁以后也只能在抖音里看", fontSize = 13.sp, color = P.text2, modifier = Modifier.padding(start = 6.dp, end = 6.dp, top = 4.dp))
            }
            if (choices.size > 1) Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                val cur = sheet.activeSource
                Row(Modifier.weight(1f).clip(RoundedCornerShape(14.dp)).background(P.surface)
                    .border(1.dp, P.border, RoundedCornerShape(14.dp)).clickable(enabled = !sheet.switching) { sourceMenu = true }
                    .padding(horizontal = 12.dp, vertical = 11.dp), verticalAlignment = Alignment.CenterVertically) {
                    LIcon(LineIcons.List, P.text3, 18.dp)
                    Spacer(Modifier.width(10.dp))
                    Text(when {
                        sheet.switching -> "正在读取…"
                        sheet.isPosts -> cur?.label ?: "选择列表" // 下方单独显示已读数量，后续还可翻页
                        else -> (cur?.label ?: "选择列表") + "（${episodes.size} 个）"
                    },
                        fontSize = 15.sp, color = P.text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                    LIcon(LineIcons.ChevronDown, P.text3, 18.dp)
                }
                if (sheet.hasOpus && !sheet.switching) {
                    val target = if (sheet.isOpus) "up:" else "opus:"
                    sheet.sources.firstOrNull { it.key.startsWith(target) }?.let { other ->
                        Spacer(Modifier.width(8.dp))
                        SmallChip(if (sheet.isOpus) "投稿视频" else "图文投稿") { vm.switchSource(sheet, other.key) }
                    }
                }
                DropdownMenu(sourceMenu, { sourceMenu = false }, containerColor = P.surface, shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.heightIn(max = 520.dp)) {
                    choices.forEach { s ->
                        DropdownMenuItem(text = { Text(s.label + if (s.count > 0) "（${s.count}）" else "", Modifier.padding(vertical = 7.dp),
                            fontSize = 14.sp, color = P.text) },
                            trailingIcon = { if (s.key == sheet.source) LIcon(LineIcons.Check, P.accent, 18.dp) },
                            onClick = { sourceMenu = false; vm.switchSource(sheet, s.key) })
                    }
                }
            }
            sheet.posts?.takeIf { sheet.isPosts && !sheet.switching }?.let { page ->
                val total = sheet.progressTotal
                val message = sheet.postMessage.ifEmpty { page.optString("note") }
                    .ifEmpty { if (trackInfo) "仅展示曲目信息" else "" }
                Row(Modifier.padding(top = 6.dp).horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("已读 ${episodes.size}" + (if (total > 0) " / $total" else ""), fontSize = 13.sp, color = P.text2)
                    if (sheet.reader != null) {
                        SmallChip("停止读取") { sheet.stopReading(); sheet.postMessage = "已停止" }
                    } else if (page.optInt("next") > 0) {
                        val retry = page.optInt("next") == 1
                        if (sheet.isKuaishouSeries && !retry) {
                            SmallChip("快速查找") { vm.readPosts(sheet, PostReadMode.QUICK) }
                        } else {
                            SmallChip(if (retry) "重试" else "继续读") { vm.readPosts(sheet, PostReadMode.PAGE) }
                        }
                        if (!retry) SmallChip("读取剩余全部") { vm.readPosts(sheet, PostReadMode.ALL) }
                    } else if (page.optString("verify").isNotEmpty()) SmallChip("去验证") { verify(VERIFY_SITES.first { it.key == if (sheet.isKuaishou) "kuaishou.com" else "douyin.com" }, "", page.optString("verify")) }
                }
                if (message.isNotEmpty()) Text(message, fontSize = 12.sp, color = P.text3)
            }
            Row(Modifier.padding(vertical = 10.dp).fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(P.surface)
                .border(1.dp, P.border, RoundedCornerShape(14.dp)).padding(horizontal = 12.dp, vertical = 11.dp),
                verticalAlignment = Alignment.CenterVertically) {
                LIcon(LineIcons.Search, P.text3, 19.dp)
                Spacer(Modifier.width(10.dp))
                BasicTextField(search, { search = it }, singleLine = true, textStyle = TextStyle(fontFamily = Sans, fontSize = 15.sp, color = P.text),
                    cursorBrush = SolidColor(P.accent), modifier = Modifier.weight(1f),
                    decorationBox = { inner -> Box {
                        if (search.isEmpty()) Text(if (trackInfo) "搜索曲名或作者…" else if (sheet.isOpus) "搜索图文标题或摘要…" else "搜索标题…", color = P.text4, fontSize = 15.sp)
                        inner()
                    } })
                if (search.isNotEmpty()) RoundIcon(LineIcons.X, { search = "" }, size = 24.dp, iconSize = 16.dp,
                    modifier = Modifier.semantics { contentDescription = "清空搜索" })
            }
            if (!trackInfo) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                SmallChip("全选") { visible.forEach { if (ok(it)) set(it, true) } }
                SmallChip("全不选") { visible.forEach { if (ok(it)) set(it, false) } }
                SmallChip("反选") { visible.forEach { if (ok(it)) set(it, it.url !in picked) } }
                if (sheet.canSelectFollowing) SmallChip("当前之后") { visible.forEach { if (ok(it)) set(it, it.index > sheet.current) } }
            }
            LazyColumn(Modifier.weight(1f).padding(vertical = 6.dp), state = listState) {
                if (episodes.isEmpty() && search.isBlank() && !sheet.switching && sheet.posts?.optString("note").isNullOrEmpty()) item {
                    Text("这个列表暂时没有可查看的作品", color = P.text3, fontSize = 14.sp, modifier = Modifier.padding(12.dp))
                }
                if (visible.isEmpty() && search.isNotBlank()) item {
                    Text("没有匹配的标题", color = P.text3, fontSize = 14.sp, modifier = Modifier.padding(12.dp))
                }
                visible.forEachIndexed { k, e ->
                // B站 合集里有分P的那一集：先放一行集标题，点一下整集勾选 / 取消
                if (e.group.isNotEmpty() && (k == 0 || visible[k - 1].no != e.no || visible[k - 1].group.isEmpty())) {
                    item(key = "${sheet.source}:g${e.no}") {
                        val kids = visible.filter { it.no == e.no && it.group.isNotEmpty() && ok(it) }
                        val all = kids.isNotEmpty() && kids.all { it.url in picked }
                        Row(Modifier.fillMaxWidth().padding(top = 8.dp).clip(RoundedCornerShape(12.dp))
                            .clickable(enabled = kids.isNotEmpty()) { kids.forEach { set(it, !all) } }
                            .padding(horizontal = 6.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text("${e.no}. ${e.group}", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = P.text,
                                maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                            Text(" ${groupSize[e.no] ?: 0} 个分P · " + if (all) "取消" else "全选", fontSize = 12.sp, color = P.accent)
                        }
                    }
                }
                item(key = "${sheet.source}:${e.index}") {
                    val have = e.url in known || e.index == sheet.current
                    val on = e.url in picked
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
                        .background(if (on) P.tintAccent else Color.Transparent)
                        .clickable(enabled = ok(e)) { set(e, !on) }
                        .padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        if (e.group.isNotEmpty()) Spacer(Modifier.width(14.dp))           // 分P：缩进一点，看得出属于上面那一集
                        if (!e.metadataOnly) Checkbox(checked = on, onCheckedChange = { set(e, it) }, enabled = ok(e))
                        else Spacer(Modifier.width(8.dp))
                        if (!sheet.myDouyin && e.thumbnail.isNotBlank()) AsyncImage(previewImage(e.thumbnail), null, contentScale = ContentScale.Crop,
                            modifier = Modifier.padding(end = 8.dp).size(44.dp, 52.dp).clip(RoundedCornerShape(6.dp)))
                        Column(Modifier.weight(1f)) {
                            Text(e.rowTitle(sheet.rowKind),
                                fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis,
                                color = if (have || e.off && !e.metadataOnly) P.text3 else P.text)
                            val type = when {
                                sheet.isPixiv -> null
                                sheet.myDouyin && sheet.rowKind in setOf("音乐", "合集", "短剧") -> sheet.rowKind
                                e.image -> "图文"
                                sheet.isProfile || sheet.myDouyin -> "视频"
                                else -> null
                            }
                            val meta = listOfNotNull(if (e.paid) "付费" else null, type, e.subtitle.ifEmpty { null },
                                e.date.ifEmpty { null }, fmtDuration(e.duration).ifEmpty { null },
                                if (e.index == sheet.current) "▶ 当前" else null, if (e.url in known) "已在列表里" else null,
                                if (e.invalid) "已失效" else null)
                            if (meta.isNotEmpty()) Text(meta.joinToString(" · "), fontSize = 12.sp, color = P.text3)
                        }
                    }
                }
                }
            }
            if (!trackInfo || count > 0) CardBox(Modifier.padding(bottom = 10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("解析完自动下载", fontSize = 15.sp, color = P.text, modifier = Modifier.weight(1f))
                    Switch(checked = autoDl, onCheckedChange = { autoDl = it }, enabled = !sheet.switching)
                }
                val picturesOnly = sheet.hasOpus && (if (picked.isEmpty()) sheet.isOpus else picked.values.all { it.second.image })
                if (autoDl && !picturesOnly && !sheet.isPixiv) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    VIDEO_RESOLUTIONS.forEach { (v, name) ->
                        Text(name, fontSize = 13.sp, color = if (res == v) P.accent else P.text2,
                            modifier = Modifier.clip(CircleShape)
                                .background(if (res == v) P.tintAccent else Color.Transparent)
                                .border(1.dp, if (res == v) P.accent.copy(alpha = 0.4f) else P.borderStrong, CircleShape)
                                .clickable { res = v }.padding(horizontal = 12.dp, vertical = 6.dp))
                    }
                }
                Spacer(Modifier.height(10.dp))
                val action = when {
                    count == 0 -> if (sheet.isProfile || sheet.myDouyin || sheet.hasOpus || sheet.isPixiv) "请先勾选作品" else "请先勾选视频"
                    autoDl -> "解析并下载（$count）"
                    else -> "加入解析（$count）"
                }
                PrimaryButton(action,
                    Modifier.fillMaxWidth(), enabled = count > 0 && !sheet.switching) {
                    if (vm.episodeSheet === sheet && displayedSource == sheet.source && !sheet.switching) {
                        vm.addEpisodes(inOrder(), autoDl, res)
                    }
                }
            }
        }
    }
}

private val partTitle = Regex("""^P[0-9]+(?=\s|$)""")

internal fun Episode.rowTitle(kind: String): String = when {
    group.isNotEmpty() || kind == "分P" && partTitle.containsMatchIn(title) -> title
    kind == "短剧" && (no <= 0 || episode.isEmpty()) -> title
    episode.isNotEmpty() -> episodeHeading(title, episode)
    else -> "${if (no > 0) no else index + 1}. $title"
}

@Composable
private fun SmallChip(text: String, selected: Boolean = false, onClick: () -> Unit) {
    Text(text, fontSize = 13.sp, color = if (selected) P.accent else P.text2, modifier = Modifier.clip(CircleShape)
        .background(if (selected) P.tintAccent else Color.Transparent)
        .border(1.dp, if (selected) P.accent.copy(alpha = 0.4f) else P.borderStrong, CircleShape)
        .clickable(onClick = onClick).padding(horizontal = 11.dp, vertical = 5.dp))
}
