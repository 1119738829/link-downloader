package com.videodl.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil3.compose.AsyncImage
import coil3.network.NetworkHeaders
import coil3.network.httpHeaders
import coil3.request.ImageRequest

internal fun isPixivImage(url: String): Boolean {
    if (!url.contains("pximg.net", ignoreCase = true)) return false
    val uri = runCatching { java.net.URI(url) }.getOrNull() ?: return false
    return uri.scheme.equals("https", true) && uri.host?.endsWith(".pximg.net", true) == true &&
        uri.rawAuthority == uri.host && uri.fragment == null
}

/** 预览、选集及任务缩略图沿用 Coil。只给 Pixiv 图床加来源，不传登录 Cookie。 */
@Composable
internal fun previewImage(url: String): Any {
    val context = LocalContext.current
    return remember(context, url) {
        if (!isPixivImage(url)) url else ImageRequest.Builder(context).data(url)
            .httpHeaders(NetworkHeaders.Builder().set("Referer", "https://www.pixiv.net/").build()).build()
    }
}

/*
 * 图文帖：卡片上一排小缩略图（前几张 +「+34」），点一下打开网格，勾选要下载的几张（默认全部）。
 * 网格是 LazyVerticalGrid：滚到哪才加载到哪的缩略图（各平台的小图地址，见 extractors.gallery_info 的 thumb）。
 */

/** 卡片上的一排小缩略图 */
@Composable
fun GalleryStrip(item: VideoItem, onOpen: () -> Unit) {
    val imgs = item.images
    val pick = item.pick
    val label = if (imgs.size == 1) "预览与保存" else if (pick != null) "已选 ${pick.size}/${imgs.size} 张 · 改选" else "选择图片"
    val style = LocalTextStyle.current.copy(fontSize = 13.sp, color = P.accent)
    val measurer = rememberTextMeasurer()
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 10.dp)) {
        // 先给文字留够位置，剩下的放小图（一格 43）：系统字体调大时少放几张，字不能被切掉
        val words = with(LocalDensity.current) { measurer.measure(label, style).size.width.toDp() } + 6.dp
        val cells = ((maxWidth - words) / 43.dp).toInt().coerceIn(2, 6)
        val shown = if (imgs.size <= cells) imgs else imgs.take(cells - 1)
        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).clickable(onClick = onOpen)
            .padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            shown.forEach { g ->
                Box(Modifier.padding(end = 5.dp).size(38.dp).clip(RoundedCornerShape(8.dp)).background(P.subtle)) {
                    AsyncImage(previewImage(g.thumb), null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                    if (pick != null && g.i !in pick) Box(Modifier.fillMaxSize().background(P.bg.copy(alpha = 0.6f)))
                }
            }
            if (imgs.size > shown.size) Box(Modifier.padding(end = 5.dp).size(38.dp).clip(RoundedCornerShape(8.dp)).background(P.subtle),
                contentAlignment = Alignment.Center) {
                Text("+${imgs.size - shown.size}", fontSize = 12.sp, color = P.text2)
            }
            Spacer(Modifier.width(4.dp))
            Text(label, style = style, maxLines = 1, modifier = Modifier.weight(1f))
        }
    }
}

/** 卡片和选图页共用。独立视频从不做图片压缩，动态照片里的静态画面则照常处理。 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun GallerySaveControls(item: VideoItem, pages: Set<Int>?, parts: Set<GalleryPart>,
                                 compressed: Boolean, change: (Set<GalleryPart>, Boolean) -> Unit) {
    val live = item.images.any { it.live }
    val videoOnly = parts == setOf(GalleryPart.VIDEO)
    if (live) {
        FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp), itemVerticalAlignment = Alignment.CenterVertically) {
            Text("存成", fontSize = 13.sp, color = P.text2)
            for (part in GalleryPart.entries) {
                val on = part in parts
                Row(Modifier.clip(RoundedCornerShape(9.dp)).background(if (on) P.tintAccent else P.subtle)
                    .toggleable(on, role = Role.Checkbox) { change(if (it) parts + part else parts - part, compressed) }
                    .padding(horizontal = 8.dp, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(on, onCheckedChange = null, modifier = Modifier.size(18.dp),
                        colors = CheckboxDefaults.colors(checkedColor = P.accent, uncheckedColor = P.text3))
                    Spacer(Modifier.width(5.dp))
                    Text(part.label, fontSize = 13.sp, color = if (on) P.accent else P.text)
                }
            }
        }
    }
    if (!videoOnly && item.options.any { it.kind == "gallery" && it.compressed }) {
        FlowRow(Modifier.padding(top = if (live) 6.dp else 0.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
            itemVerticalAlignment = Alignment.CenterVertically) {
            Text("图片质量", fontSize = 13.sp, color = P.text2)
            Choice(listOf(false to "原图", true to "压缩图"), compressed) { change(parts, it) }
        }
    }
    if (!live) return
    val count = pages?.size ?: item.images.size
    val clips = item.images.count { it.live && (pages == null || it.i in pages) }
    val notes = buildList {
        if (videoOnly && clips > 0) add("只保存 $clips 段实况视频，跳过静图和配乐")
        if (GalleryPart.MOTION in parts) {
            if (clips > 0) add("动态照片可在支持的相册里长按播放。无法合成时，图片和视频分开保存")
            if (count > clips) add("没有实况的 ${count - clips} 张只保存图片")
        }
    }
    if (notes.isNotEmpty()) Text(notes.joinToString("。"), fontSize = 12.sp, color = P.text2, lineHeight = 17.sp,
        modifier = Modifier.padding(top = 6.dp))
}

/** 选图片：全屏网格。单击勾选，长按看大图；「下载选中的 N 张」记下勾选并开始下载 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun GalleryPicker(item: VideoItem, vm: MainViewModel) {
    val imgs = item.images
    val completing = vm.ksService.busy(item)
    var chosen by remember(item) { mutableStateOf(item.pick ?: imgs.map { it.i }.toSet()) }
    var preview by rememberSaveable { mutableStateOf<Int?>(null) }
    val options = item.options
    val initial = remember(item, options) {
        options.getOrNull(galleryChoice(options, item.selected, options.getOrNull(item.selected)?.compressed == true))
    }
    var parts by remember(item, initial) { mutableStateOf(initial?.galleryParts.orEmpty()) }
    var compressed by remember(item, initial) { mutableStateOf(initial?.compressed == true) }
    val save = galleryMode(options, parts, compressed)
    val clips = imgs.count { it.live && it.i in chosen }
    val videoOnly = parts == setOf(GalleryPart.VIDEO)
    val error = item.gallerySelectionError(save, chosen)
    val close = { vm.galleryItem = null }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        BoxWithConstraints(Modifier.fillMaxSize().background(P.bg).statusBarsPadding().navigationBarsPadding()) {
            val controlsHeight = maxHeight * .36f
            Column(Modifier.fillMaxSize()) {
                TopBar(if (imgs.size == 1) "预览与保存" else "选择图片", onBack = close)
                Row(Modifier.padding(horizontal = 14.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    SmallAction("全选") { chosen = imgs.map { it.i }.toSet() }
                    SmallAction("全不选") { chosen = emptySet() }
                    SmallAction("反选") { chosen = imgs.map { it.i }.toSet() - chosen }
                    Spacer(Modifier.weight(1f))
                    Text("已选 ${chosen.size}/${imgs.size}" + if (clips > 0) " · $clips 实况" else "", fontSize = 13.sp, color = P.text2)
                }
                Spacer(Modifier.height(8.dp))
                LazyVerticalGrid(GridCells.Adaptive(104.dp), Modifier.weight(1f).padding(horizontal = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    items(imgs, key = { it.i }) { g ->
                        val on = g.i in chosen
                        Box(Modifier.aspectRatio(1f).clip(RoundedCornerShape(10.dp)).background(P.subtle)
                            .then(if (on) Modifier.border(2.5.dp, P.accent, RoundedCornerShape(10.dp)) else Modifier)
                            .combinedClickable(onClick = { chosen = if (on) chosen - g.i else chosen + g.i },
                                onLongClick = { preview = g.i })) {
                            AsyncImage(previewImage(g.thumb), null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                            if (!on) Box(Modifier.fillMaxSize().background(P.bg.copy(alpha = 0.55f)))
                            Box(Modifier.align(Alignment.TopEnd).padding(6.dp).size(22.dp).clip(CircleShape)
                                .background(if (on) P.accent else Color.Black.copy(alpha = 0.3f))
                                .border(1.5.dp, Color.White, CircleShape), contentAlignment = Alignment.Center) {
                                if (on) LIcon(LineIcons.Check, Color.White, 14.dp)
                            }
                            Badge("%02d".format(g.i), Modifier.align(Alignment.BottomStart))
                            if (g.live) Badge("实况", Modifier.align(Alignment.TopStart))
                        }
                    }
                }
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
                    Column(Modifier.fillMaxWidth().heightIn(max = controlsHeight).verticalScroll(rememberScrollState())) {
                        if (completing) KsCompletionNotice(item, vm)
                        else GallerySaveControls(item, chosen, parts, compressed) { selection, compact ->
                            parts = selection
                            compressed = compact
                        }
                        Text(when {
                            videoOnly -> "勾选带「实况」标记的图片，长按可预览图片"
                            compressed -> "长按看大图。没有压缩版时在手机上压缩，原图更省空间或不适合压缩时保留原图"
                            else -> "单击勾选，长按看大图。只下载勾选的内容，保留原来的序号"
                        }, fontSize = 12.sp, color = P.text3, lineHeight = 17.sp, modifier = Modifier.padding(top = 6.dp))
                    }
                    Spacer(Modifier.height(8.dp))
                    val label = when {
                        completing -> "正在补全实况…"
                        chosen.isEmpty() -> "先勾选图片"
                        save < 0 -> "选择保存方式"
                        error.isNotEmpty() -> "所选图片没有实况视频"
                        videoOnly -> "下载 $clips 段实况视频"
                        else -> "下载选中的 ${chosen.size} 张"
                    }
                    PrimaryButton(label, Modifier.fillMaxWidth(), icon = LineIcons.Download,
                        enabled = !completing && chosen.isNotEmpty() && save >= 0 && error.isEmpty()) {
                        item.pick = if (chosen.size == imgs.size) null else chosen
                        item.choose(save)               // 卡片上选的是「仅音频」时，在这里也是下图片
                        vm.galleryItem = null
                        vm.download(item)
                    }
                }
            }
        }
        preview?.let { i ->
            ImagePreview(imgs, i, chosen, onToggle = { k -> chosen = if (k in chosen) chosen - k else chosen + k },
                onMove = { preview = it }, onClose = { preview = null })
        }
    }
}

@Composable
private fun SmallAction(text: String, onClick: () -> Unit) {
    Text(text, fontSize = 13.sp, color = P.text, modifier = Modifier.clip(CircleShape).border(1.dp, P.borderStrong, CircleShape)
        .clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 6.dp))
}

@Composable
private fun Badge(text: String, modifier: Modifier) {
    Text(text, fontSize = 11.sp, color = Color.White, fontWeight = FontWeight.SemiBold,
        modifier = modifier.padding(6.dp).clip(RoundedCornerShape(5.dp)).background(Color.Black.copy(alpha = 0.45f))
            .padding(horizontal = 5.dp, vertical = 1.dp))
}

/** 看大图：上一张 / 下一张，勾选这张 */
@Composable
private fun ImagePreview(imgs: List<GalleryImage>, i: Int, chosen: Set<Int>, onToggle: (Int) -> Unit, onMove: (Int) -> Unit,
                         onClose: () -> Unit) {
    val k = imgs.indexOfFirst { it.i == i }.coerceAtLeast(0)
    val g = imgs[k]
    BackHandler(onBack = onClose)
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Surface(Modifier.fillMaxSize(), color = Color.Black) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    RoundIcon(LineIcons.X, onClose, size = 44.dp, iconSize = 22.dp, tint = Color.White)
                    Text("第 ${g.i} / ${imgs.size} 张" + if (g.live) " · 有实况视频" else "", color = Color.White, fontSize = 15.sp,
                        modifier = Modifier.weight(1f))
                }
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    AsyncImage(previewImage(g.url), null, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                }
                Row(Modifier.fillMaxWidth().padding(14.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlineButton("上一张", color = Color.White) { if (k > 0) onMove(imgs[k - 1].i) }
                    OutlineButton("下一张", color = Color.White) { if (k < imgs.lastIndex) onMove(imgs[k + 1].i) }
                    Spacer(Modifier.weight(1f))
                    val on = g.i in chosen
                    PrimaryButton(if (on) "取消勾选" else "勾选这张", color = if (on) null else P.accent) { onToggle(g.i) }
                }
            }
        }
    }
}
