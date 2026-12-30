package com.videodl.app

import android.app.Application
import android.content.Context
import android.net.Uri
import android.os.PowerManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.asImageBitmap
import androidx.core.content.edit
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** 「批量解析间隔」最多几秒，0 = 自动。和电脑版 config.MAX_PARSE_GAP 一样 */
internal const val MAX_PARSE_GAP = 30
internal fun savedGap(value: Int) = value.coerceIn(0, MAX_PARSE_GAP)

/** 「解析结果留多久」，几分钟，0 = 不留。和电脑版 config.KEEP_PARSED 一样 */
internal val KEEP_PARSED = mapOf(0 to "不留", 5 to "5 分钟", 60 to "1 小时", 1440 to "1 天（默认）", 4320 to "3 天", 10080 to "7 天")
internal const val USUAL_KEEP = 1440
internal fun savedKeep(value: Int) = value.takeIf { it in KEEP_PARSED } ?: USUAL_KEEP

internal class SettingsModel(private val vm: MainViewModel) {
    var wantSubs by mutableStateOf(true)
    var wantCover by mutableStateOf(false)
    var preferMp3 by mutableStateOf(vm.prefs.getBoolean("prefer_mp3", false))
        private set
    var wantAudioOnly by mutableStateOf(false)       // 仅音频：解析出来默认选声音
    var defaultRes by mutableIntStateOf(savedResolution(vm.prefs.getInt("default_resolution", 0)))
        private set
    var saveData by mutableStateOf(vm.prefs.getBoolean("save_data", false))
        private set
    var wantDanmaku by mutableStateOf(false)
    var danmakuFps by mutableStateOf(60)
    var danmakuArea by mutableStateOf(75)            // 弹幕显示范围：画面高度的百分之几
    var danmakuHevc by mutableStateOf(false)         // 弹幕版编码：手机的 H.264 编码器跑不了时允许改用 H.265
    var danmakuPreferFps by mutableStateOf(false)    // 分辨率和 120 帧不能兼得时：保持 120 帧（降分辨率）

    /** 后台下载是否已经不受电池优化限制 */
    var bgUnrestricted by mutableStateOf(true)
    var askBattery by mutableStateOf(false)

    /** 外观：system 跟随系统 / light / dark */
    var themeMode by mutableStateOf("system")
    var darkOled by mutableStateOf(false)            // 深色时用纯黑（OLED）
    var fontScale by mutableStateOf(100)            // 整体字号（%，在系统字号的基础上）
    var sideFontScale by mutableStateOf(100)        // 侧边栏字号（%，在整体字号的基础上）
    var fontNames by mutableStateOf(mapOf("latin" to "", "serif" to ""))    // 导入的字体的文件名；空 = 默认
    /** 首页问候语里的称呼 */
    var nickname by mutableStateOf("")
    var greeting by mutableStateOf("")
    private var greetSlot = ""
    /** 用户头像（圆形，圆外透明）；没设置就是 null */
    var avatar by mutableStateOf<androidx.compose.ui.graphics.ImageBitmap?>(null)
    /** 正在编辑的头像（不为 null 时显示编辑页） */
    var avatarEdit by mutableStateOf<AvatarEdit?>(null)

    /** 显示功能说明（设置 → 个人与外观）：关掉后解释功能的小字不显示 */
    var showTips by mutableStateOf(true)

    /** 编码偏好：compat 兼容优先 / quality 体积优先 / best 画质优先 / 指定编码（MainViewModel.CODECS 里的） */
    var codecPref by mutableStateOf("compat")
    var showHdr by mutableStateOf(true)                        // 列出 HDR / 杜比视界版本
    var connections by mutableStateOf(8)                       // 直链多连接下载：每个文件的连接数
    var parseGap by mutableIntStateOf(savedGap(vm.prefs.getInt("parse_gap", 0)))     // 一次解析很多个时平均隔几秒一个，0 = 自动
        private set
    var keepParsed by mutableIntStateOf(savedKeep(vm.prefs.getInt("keep_parsed", USUAL_KEEP)))
        private set

    fun changeShowTips(on: Boolean) {
        showTips = on
        vm.prefs.edit().putBoolean("show_tips", on).apply()
    }

    /** 设置「用移动数据时」：ask 暂停并询问 / continue 照常下载 / wifi 只用 Wi-Fi（见 NetGuard） */
    fun chooseMeteredMode(m: String) {
        NetGuard.changeMode(m)
        vm.prefs.edit().putString("metered_mode", m).apply()
    }

    // ------------------------------------------------------------ 外观 / 问候语

    fun changeTheme(mode: String) {
        themeMode = mode
        vm.prefs.edit().putString("theme", mode).apply()
    }

    // ------------------------------------------------------------ 字号、字体（设置 → 个人与外观）

    fun changeFontScale(v: Int) {
        fontScale = v.coerceIn(80, 160)
        vm.prefs.edit().putInt("font_scale", fontScale).apply()
    }

    fun changeSideFontScale(v: Int) {
        sideFontScale = v.coerceIn(80, 160)
        vm.prefs.edit().putInt("side_font_scale", sideFontScale).apply()
    }

    /** 导入字体文件（.ttf / .otf）：复制到 App 私有目录，检查是有效字体后立即用上 */
    fun importFont(kind: String, uri: Uri) {
        val app = vm.getApplication<Application>()
        vm.viewModelScope.launch(Dispatchers.IO) {
            val name = runCatching {
                app.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
                    ?.use { if (it.moveToFirst()) it.getString(0) else null }
            }.getOrNull() ?: "自选字体"
            val tmp = java.io.File(app.cacheDir, "font_import")
            val ok = runCatching {
                app.contentResolver.openInputStream(uri)!!.use { input -> tmp.outputStream().use { input.copyTo(it) } }
                AppFonts.fromFile(tmp) != null
            }.getOrDefault(false)
            if (ok) tmp.copyTo(AppFonts.file(app, kind), overwrite = true)
            tmp.delete()
            withContext(Dispatchers.Main) {
                if (!ok) { vm.toast("这不是可用的字体文件（请选 .ttf 或 .otf）"); return@withContext }
                vm.prefs.edit().putString("font_${kind}_name", name).apply()
                fontNames = fontNames + (kind to name)
                AppFonts.apply(app)
                vm.toast("已换成「$name」")
            }
        }
    }

    fun resetFont(kind: String) {
        val app = vm.getApplication<Application>()
        AppFonts.file(app, kind).delete()
        vm.prefs.edit().remove("font_${kind}_name").apply()
        fontNames = fontNames + (kind to "")
        AppFonts.apply(app)
        vm.toast("已恢复默认字体")
    }

    /** 深色时用纯黑（OLED） */
    fun changeOled(on: Boolean) {
        darkOled = on
        vm.prefs.edit().putBoolean("dark_oled", on).apply()
    }

    fun changeNickname(name: String) {
        nickname = name.trim().take(20)
        vm.prefs.edit().putString("nickname", nickname).apply()
        newGreeting()
    }

    // ------------------------------------------------------------ 头像

    /** 从相册选好的图片 → 打开编辑页框选 */
    fun openAvatarImage(uri: Uri) {
        vm.viewModelScope.launch(Dispatchers.IO) {
            val bmp = AvatarStore.decode(vm.getApplication(), uri)
            withContext(Dispatchers.Main) {
                if (bmp == null) vm.toast("打不开这张图片") else avatarEdit = AvatarEdit(bmp, null, true)
            }
        }
    }

    /** 用上次的原图重新调整位置 */
    fun adjustAvatar() {
        vm.viewModelScope.launch(Dispatchers.IO) {
            val e = AvatarStore.loadSaved(vm.getApplication())
            withContext(Dispatchers.Main) { if (e == null) vm.toast("找不到原图，请重新选择图片") else avatarEdit = e }
        }
    }

    fun saveAvatar(result: android.graphics.Bitmap, state: CropState, source: android.graphics.Bitmap?) {
        avatarEdit = null
        avatar = result.asImageBitmap()
        vm.viewModelScope.launch(Dispatchers.IO) {
            val ok = runCatching { AvatarStore.save(vm.getApplication(), result, state, source) }
                .onFailure { android.util.Log.w("videodl", "保存头像失败", it) }.isSuccess
            withContext(Dispatchers.Main) { vm.toast(if (ok) "头像已更新" else "保存头像失败") }
        }
    }

    fun removeAvatar() {
        avatar = null
        vm.viewModelScope.launch(Dispatchers.IO) { AvatarStore.remove(vm.getApplication()) }
        vm.toast("已移除头像")
    }

    fun newGreeting() {
        greetSlot = Greetings.slot()
        greeting = Greetings.pick(nickname)
    }

    /** 回到首页或切回本 App 时：时段变了（下午 → 晚上、过了零点）就换一句问候语 */
    fun refreshGreeting(force: Boolean = false) {
        if (force || greetSlot != Greetings.slot()) newGreeting()
    }

    val appVersion: String by lazy {
        runCatching { vm.getApplication<Application>().packageManager.getPackageInfo(vm.getApplication<Application>().packageName, 0).versionName }
            .getOrNull() ?: "?"
    }

    fun toggleSubs(on: Boolean) {
        wantSubs = on
        DownloadRepo.wantSubs = on
        vm.prefs.edit().putBoolean("want_subs", on).apply()
    }

    fun toggleCover(on: Boolean) {
        wantCover = on
        DownloadRepo.wantCover = on
        vm.prefs.edit().putBoolean("want_cover", on).apply()
    }

    internal val repicks = Repicks(vm.items)

    /** 也改当前视频卡片。已加入下载的任务用的是加入时的选项。 */
    fun chooseDefaultRes(value: Int) {
        val res = savedResolution(value)
        if (res == defaultRes) return
        defaultRes = res
        vm.prefs.edit { putInt("default_resolution", res) }
        repicks.resolution(res, saveData)
    }

    fun chooseSaveData(on: Boolean) {
        if (on == saveData) return
        saveData = on
        vm.prefs.edit { putBoolean("save_data", on) }
        repicks.resolution(defaultRes, on)
    }

    var novelEpub by mutableStateOf(vm.prefs.getBoolean("novel_epub", false))        // Pixiv 小说默认选 EPUB，不然选 TXT

    /** 已经在列表里的小说跟着换 */
    fun toggleNovelEpub(on: Boolean) {
        novelEpub = on
        vm.prefs.edit { putBoolean("novel_epub", on) }
        repicks.novels(on)
    }

    fun toggleAudioOnly(on: Boolean) {
        wantAudioOnly = on
        vm.prefs.edit().putBoolean("audio_only", on).apply()
        repicks.audioOnly(on, defaultRes, saveData, preferMp3)
    }

    fun toggleMp3(on: Boolean) {
        preferMp3 = on
        vm.prefs.edit { putBoolean("prefer_mp3", on) }
        if (wantAudioOnly) repicks.audioOnly(true, defaultRes, saveData, preferMp3)
    }

    // ------------------------------------------------------------ 保存位置（设置 → 下载）

    fun loadNameRules(fresh: Boolean) {
        val saved = vm.prefs.getString("filename_rules", null)
        val rules = FileNaming.read(saved, fresh)
        if (saved == null) changeNameRules(rules) else DownloadRepo.nameRules = rules
    }

    fun changeNameRules(rules: FileNaming) {
        vm.prefs.edit { putString("filename_rules", rules.encoded) }
        DownloadRepo.nameRules = rules
    }

    var saveLocation by mutableStateOf(vm.prefs.getString("save_location", "download") ?: "download")
    var saveTreeLabel by mutableStateOf("")      // 自己选的文件夹（给用户看）；空 = 没选或者授权没了
    var saveHide by mutableStateOf(vm.prefs.getBoolean("save_hide", false))

    /** 进设置页、回到 App 时刷新：自选文件夹被删了 / 授权没了的话，界面上提示重新选（下载会先存到默认位置） */
    fun refreshSaveLocation() {
        val app = vm.getApplication<Application>()
        saveLocation = Storage.location(app)
        val s = vm.prefs.getString("save_tree", "").orEmpty()
        saveTreeLabel = if (s.isNotEmpty() && Storage.tree(app) != null) Storage.treeLabel(Uri.parse(s)) else ""
    }

    fun chooseSaveLocation(loc: String) {
        vm.prefs.edit().putString("save_location", loc).apply()
        refreshSaveLocation()
        vm.toast("以后下载的视频存到${Storage.describe(vm.getApplication())}")
    }

    fun onSaveTreePicked(uri: Uri) {
        val app = vm.getApplication<Application>()
        val ok = runCatching { Storage.chooseTree(app, uri) }.onFailure { android.util.Log.w("videodl", "选文件夹失败", it) }.isSuccess
        refreshSaveLocation()
        vm.toast(if (ok && saveTreeLabel.isNotEmpty()) "以后下载的视频、图片、字幕存到「$saveTreeLabel」"
              else "没能使用这个文件夹，换一个试试（「下载」「Movies」「DCIM」等文件夹里新建一个都可以）")
    }

    fun toggleSaveHide(on: Boolean) {
        saveHide = on
        vm.prefs.edit().putBoolean("save_hide", on).apply()
        vm.viewModelScope.launch(Dispatchers.IO) { Storage.applyHide(vm.getApplication()) }
    }

    fun toggleShowHdr(on: Boolean) {
        showHdr = on
        vm.prefs.edit().putBoolean("show_hdr", on).apply()
        vm.viewModelScope.launch(Dispatchers.IO) { if (vm.awaitReady()) runCatching { PyBridge.setShowHdr(on) } }
        vm.toast(if (on) "之后解析的视频会列出 HDR / 杜比视界版本" else "之后解析的视频只列出普通（SDR）版本")
    }

    fun chooseParseGap(seconds: Int) {
        val gap = savedGap(seconds)
        if (gap == parseGap) return
        parseGap = gap
        vm.prefs.edit { putInt("parse_gap", gap) }
        vm.viewModelScope.launch(Dispatchers.IO) { if (vm.awaitReady()) runCatching { PyBridge.setParseGap(gap) } }
    }

    fun chooseKeepParsed(minutes: Int) {
        keepParsed = savedKeep(minutes)
        vm.prefs.edit { putInt("keep_parsed", keepParsed) }
        vm.viewModelScope.launch(Dispatchers.IO) { if (vm.awaitReady()) runCatching { PyBridge.setKeepParsed(keepParsed) } }
    }

    fun clearParsed() = vm.bridgeJob("没有清空成，请检查手机剩余空间后重试") {
        PyBridge.forgetParsed("")
        withContext(Dispatchers.Main) { vm.toast("✓ 已清空普通解析缓存。收藏夹缓存和首页卡片保留") }
    }

    fun chooseConnections(n: Int) {
        connections = n.coerceIn(1, 32)
        vm.prefs.edit().putInt("connections", connections).apply()
        vm.viewModelScope.launch(Dispatchers.IO) { if (vm.awaitReady()) runCatching { PyBridge.setConnections(connections) } }
    }

    fun chooseCodecPref(pref: String) {
        codecPref = pref
        vm.prefs.edit().putString("codec_pref", pref).apply()
        vm.viewModelScope.launch(Dispatchers.IO) { if (vm.awaitReady()) runCatching { PyBridge.setCodecPref(pref) } }
        vm.toast(when (pref) {
            "quality" -> "体积优先：之后解析的视频优先选 AV1 / H.265，同画质文件更小"
            "best" -> "画质优先：之后解析的视频同一清晰度选码率最高的"
            in MainViewModel.CODECS -> "之后解析的视频优先选 ${MainViewModel.CODECS[pref]}"
            else -> "兼容优先：之后解析的视频优先选 H.264，任何播放器都能放"
        })
    }

    fun chooseDanmakuFps(fps: Int) {
        danmakuFps = fps
        DownloadRepo.danmakuFps = fps
        vm.prefs.edit().putInt("danmaku_fps", fps).apply()
        vm.toast(if (fps == 120) "弹幕 120 帧：高刷屏上更顺滑，文件更大、生成更久" else "弹幕 60 帧")
    }

    fun chooseDanmakuArea(area: Int) {
        danmakuArea = area
        DownloadRepo.danmakuArea = area
        vm.prefs.edit().putInt("danmaku_area", area).apply()
        vm.toast("弹幕显示范围改成 ${MainViewModel.DANMAKU_AREAS[area]}，以后生成的弹幕版按这个来")
    }

    fun chooseDanmakuHevc(on: Boolean) {
        danmakuHevc = on
        DownloadRepo.danmakuHevc = on
        vm.prefs.edit().putBoolean("danmaku_hevc", on).apply()
        vm.toast(if (on) "弹幕版：手机的 H.264 编码器跑不了时改用 H.265" else "弹幕版只用 H.264，任何设备都能放")
    }

    fun chooseDanmakuPreferFps(on: Boolean) {
        danmakuPreferFps = on
        DownloadRepo.danmakuPreferFps = on
        vm.prefs.edit().putBoolean("danmaku_prefer_fps", on).apply()
        vm.toast(if (on) "手机编不了原分辨率的 120 帧时：保持 120 帧，降低分辨率" else "手机编不了原分辨率的 120 帧时：保持分辨率，降为 60 帧")
    }

    private val danmakuHints = HashMap<String, String>()

    /**
     * 选了 120 帧弹幕、清晰度又很高时，提前说这台手机会怎么处理（不要等生成完才说）。
     * 手机的 H.264 编码器普遍只到 4K 60 帧。没有要提醒的返回空。要查编码器的能力，别在界面线程里调用。
     */
    fun danmakuHint(item: VideoItem): String {
        if (!wantDanmaku || !item.danmaku || danmakuFps <= 60) return ""
        val o = item.options.getOrNull(item.selected) ?: return ""
        if (o.kind != "video" || o.res < 1440) return ""
        val key = "${o.res}/$danmakuFps/$danmakuHevc/$danmakuPreferFps"
        return synchronized(danmakuHints) {
            danmakuHints.getOrPut(key) {
                runCatching {
                    val w = o.res * 16 / 9 / 2 * 2          // 按横屏 16:9 估计
                    val plan = DanmakuGl.plan(w, o.res, danmakuFps, danmakuHevc, danmakuPreferFps)
                    plan?.note ?: "这台手机的编码器编不了 ${DanmakuGl.resLabel(o.res)} 的高帧率，弹幕会按视频原帧率生成"
                }.getOrDefault("")
            }
        }
    }

    fun toggleDanmaku(on: Boolean) {
        wantDanmaku = on
        DownloadRepo.wantDanmaku = on
        vm.prefs.edit().putBoolean("want_danmaku", on).apply()
        vm.toast(if (on) "B站视频将只下载弹幕版（下载完会在手机上生成，需要等一会儿）" else "将只下载原视频")
    }

    // ------------------------------------------------------------ 后台不限速

    fun refreshBattery() {
        val pm = vm.getApplication<Application>().getSystemService(Context.POWER_SERVICE) as PowerManager
        bgUnrestricted = pm.isIgnoringBatteryOptimizations(vm.getApplication<Application>().packageName)
    }

    /** 第一次下载时提醒一次：允许后台运行，锁屏后才不会被系统限速 */
    fun maybeAskBattery() {
        refreshBattery()
        if (!bgUnrestricted && !vm.prefs.getBoolean("asked_battery", false)) {
            vm.prefs.edit().putBoolean("asked_battery", true).apply()
            askBattery = true
        }
    }
}
