package com.videodl.app

import android.app.Application
import android.content.Context
import android.net.Uri
import android.os.SystemClock
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicLong

class MainViewModel(app: Application) : AndroidViewModel(app) {
    companion object {
        /** 编码偏好里能单独指定的编码（和解析核心 core/quality.py 的 CODEC_PREFS 一致） */
        val CODECS = linkedMapOf("h264" to "H.264", "h265" to "H.265", "av1" to "AV1", "vp9" to "VP9")
        /** 弹幕显示范围：画面高度的百分之几（和电脑版 config.py 的 DANMAKU_AREAS 一致） */
        val DANMAKU_AREAS = linkedMapOf(10 to "10%", 25 to "1/4", 50 to "半屏", 75 to "3/4", 100 to "全屏")
    }

    internal val prefs = app.getSharedPreferences("settings", Context.MODE_PRIVATE)
    val items = mutableStateListOf<VideoItem>()
    val tasks get() = DownloadRepo.tasks

    internal val favorites = FavoriteModel(viewModelScope, ::toast) { request ->
        check(awaitReady())
        PyBridge.favorites(request)
    }
    internal val historyModel = HistoryModel(this)
    internal val motionImport = MotionImport(this)
    val history get() = historyModel.history
    var historySearch by historyModel::historySearch
    var historyMode by historyModel::historyMode
        private set
    var historyKind by historyModel::historyKind
        private set
    var historySection by historyModel::historySection
    var sections by historyModel::sections
        private set
    val parses get() = historyModel.parses
    var counts by historyModel::counts
        private set
    val recent get() = historyModel.recent
    val searchResults get() = historyModel.searchResults
    val searchParses get() = historyModel.searchParses
    var searchQuery by historyModel::searchQuery
    var renaming by historyModel::renaming
    var detailsOf by historyModel::detailsOf
    var moving by historyModel::moving
    var renamingParse by historyModel::renamingParse
    var movingParse by historyModel::movingParse
    var sectionEditor by historyModel::sectionEditor
    fun loadHistory() = historyModel.loadHistory()
    fun search(q: String) = historyModel.search(q)
    fun afterParseRecorded() = historyModel.afterParseRecorded()
    fun showSection(id: Long) = historyModel.showSection(id)
    fun filterKind(kind: String) = historyModel.filterKind(kind)
    fun showDownloads() = historyModel.showDownloads()
    fun deleteHistory(rec: HistoryRecord) = historyModel.deleteHistory(rec)
    fun renameRecord(rec: HistoryRecord, title: String) = historyModel.renameRecord(rec, title)
    fun moveRecord(rec: HistoryRecord, sectionId: Long) = historyModel.moveRecord(rec, sectionId)
    fun reparse(url: String, renew: Boolean = false) = historyModel.reparse(url, renew)
    fun renameParse(rec: ParseRecord, title: String) = historyModel.renameParse(rec, title)
    fun moveParse(rec: ParseRecord, sectionId: Long) = historyModel.moveParse(rec, sectionId)
    fun deleteParse(rec: ParseRecord) = historyModel.deleteParse(rec)
    fun createSection(name: String, icon: String, moveIn: HistoryRecord? = null, kind: String = "video", moveParse: ParseRecord? = null) = historyModel.createSection(name, icon, moveIn, kind, moveParse)
    fun updateSection(s: Section, name: String, icon: String) = historyModel.updateSection(s, name, icon)
    fun hideSection(s: Section, hidden: Boolean = true) = historyModel.hideSection(s, hidden)
    fun deleteSection(s: Section) = historyModel.deleteSection(s)
    fun uriExists(uri: String): Boolean = historyModel.uriExists(uri)

    var message by mutableStateOf("")
    var ready by mutableStateOf(false)

    internal val loginModel = LoginModel(this)
    var bili by loginModel::bili
    var cookieSites by loginModel::cookieSites
        private set
    var showCookieManager by loginModel::showCookieManager
    var showCookieHelp by loginModel::showCookieHelp
    val loginStates get() = loginModel.loginStates
    var checkingLogins by loginModel::checkingLogins
    var loginNote by loginModel::loginNote
    fun refreshCookies() = loginModel.refreshCookies()
    fun checkLogins(force: Boolean = false) = loginModel.checkLogins(force)
    fun importCookies(uri: Uri) = loginModel.importCookies(uri)
    fun clearCookies(site: CookieSite) = loginModel.clearCookies(site)
    fun onSiteLoggedIn(data: android.content.Intent?) = loginModel.onSiteLoggedIn(
        data?.getStringExtra(SiteLoginActivity.RESULT_SAID) ?: "登录信息已保存", data?.getStringExtra("key").orEmpty())

    /** 用户自己做完了人机验证：停在这个网站的验证上的卡片、下载都接着来 */
    fun onVerified(data: android.content.Intent?) {
        val key = data?.getStringExtra("key").orEmpty()
        if (key == "douyin.com") closeDouyinFavorites()
        if (key == FANQIE.key) fanqieShelf = null
        stops.verified(key)
        kept.whenShown {
            val cards = items.filter { it.afterVerify(key) }
            val stuck = tasks.filter { it.gate?.key == key }
            lookAgain(cards)
            stuck.forEach { if (it.status == TaskStatus.PAUSED) resumeTask(it) else retry(it) }
            loginModel.refreshCookies()
            toast(if (cards.size + stuck.size > 0) "验证做好了，正在接着来" else "验证做好了")
        }
    }

    fun refreshBili() = loginModel.refreshBili()
    fun refreshBiliIfOffline() = loginModel.refreshBiliIfOffline()
    fun onBiliLoggedIn() = loginModel.onBiliLoggedIn()
    fun logoutBili() = loginModel.logoutBili()

    private var shownSheet by mutableStateOf<EpisodeSheet?>(null)
    var episodeSheet: EpisodeSheet?
        get() = shownSheet
        set(value) {
            value?.let { PyBridge.retain(it.key) }
            shownSheet?.let {
                val wasPrivate = it.isPrivatePixiv
                it.dismiss()
                if (wasPrivate) updateListInfo(it)
                PyBridge.release(it.key)
            }
            value?.showSeriesProgress()
            shownSheet = value
        }
    var loadingEpisodes by mutableStateOf(false)
    internal var fanqieShelf by mutableStateOf<FanqieShelf?>(null)
    /** 解析好的卡片，再去读时碰到了人机验证 */
    internal var stuckCard by mutableStateOf<StuckCard?>(null)
    var duplicate by mutableStateOf<Pair<VideoItem, HistoryHit>?>(null)
    /** 正在选「只下一段」的视频 */
    var clipItem by mutableStateOf<VideoItem?>(null)

    private val settingsModel = SettingsModel(this)
    var wantSubs by settingsModel::wantSubs
        private set
    var wantCover by settingsModel::wantCover
        private set
    val preferMp3 get() = settingsModel.preferMp3
    fun toggleMp3(on: Boolean) = settingsModel.toggleMp3(on)
    var wantAudioOnly by settingsModel::wantAudioOnly
        private set
    val defaultRes get() = settingsModel.defaultRes
    fun chooseDefaultRes(value: Int) = settingsModel.chooseDefaultRes(value)
    val saveData get() = settingsModel.saveData
    fun chooseSaveData(on: Boolean) = settingsModel.chooseSaveData(on)
    var wantDanmaku by settingsModel::wantDanmaku
    var danmakuFps by settingsModel::danmakuFps
        private set
    var danmakuArea by settingsModel::danmakuArea
        private set
    var danmakuHevc by settingsModel::danmakuHevc
        private set
    var danmakuPreferFps by settingsModel::danmakuPreferFps
        private set
    var bgUnrestricted by settingsModel::bgUnrestricted
        private set
    var askBattery by settingsModel::askBattery
    var themeMode by settingsModel::themeMode
        private set
    var darkOled by settingsModel::darkOled
        private set
    var fontScale by settingsModel::fontScale
        private set
    var sideFontScale by settingsModel::sideFontScale
        private set
    var fontNames by settingsModel::fontNames
        private set
    var nickname by settingsModel::nickname
        private set
    var greeting by settingsModel::greeting
        private set
    var avatar by settingsModel::avatar
        private set
    var avatarEdit by settingsModel::avatarEdit
    var showTips by settingsModel::showTips
        private set
    var codecPref by settingsModel::codecPref
        private set
    var showHdr by settingsModel::showHdr
        private set
    var connections by settingsModel::connections
        private set
    val parseGap get() = settingsModel.parseGap
    val keepParsed get() = settingsModel.keepParsed
    val novelEpub get() = settingsModel.novelEpub
    fun changeShowTips(on: Boolean) = settingsModel.changeShowTips(on)
    fun chooseMeteredMode(m: String) = settingsModel.chooseMeteredMode(m)
    fun changeTheme(mode: String) = settingsModel.changeTheme(mode)
    fun changeFontScale(v: Int) = settingsModel.changeFontScale(v)
    fun changeSideFontScale(v: Int) = settingsModel.changeSideFontScale(v)
    fun importFont(kind: String, uri: Uri) = settingsModel.importFont(kind, uri)
    fun resetFont(kind: String) = settingsModel.resetFont(kind)
    fun changeOled(on: Boolean) = settingsModel.changeOled(on)
    fun changeNickname(name: String) = settingsModel.changeNickname(name)
    fun openAvatarImage(uri: Uri) = settingsModel.openAvatarImage(uri)
    fun adjustAvatar() = settingsModel.adjustAvatar()
    fun saveAvatar(result: android.graphics.Bitmap, state: CropState, source: android.graphics.Bitmap?) = settingsModel.saveAvatar(result, state, source)
    fun removeAvatar() = settingsModel.removeAvatar()
    fun refreshGreeting(force: Boolean = false) = settingsModel.refreshGreeting(force)
    val appVersion get() = settingsModel.appVersion
    fun toggleSubs(on: Boolean) = settingsModel.toggleSubs(on)
    fun toggleCover(on: Boolean) = settingsModel.toggleCover(on)
    fun toggleAudioOnly(on: Boolean) = settingsModel.toggleAudioOnly(on)
    internal val nameRules get() = DownloadRepo.nameRules
    internal fun changeNameRules(rules: FileNaming) = settingsModel.changeNameRules(rules)
    var saveLocation by settingsModel::saveLocation
    var saveTreeLabel by settingsModel::saveTreeLabel
    var saveHide by settingsModel::saveHide
    fun refreshSaveLocation() = settingsModel.refreshSaveLocation()
    fun chooseSaveLocation(loc: String) = settingsModel.chooseSaveLocation(loc)
    fun onSaveTreePicked(uri: Uri) = settingsModel.onSaveTreePicked(uri)
    fun toggleSaveHide(on: Boolean) = settingsModel.toggleSaveHide(on)
    fun toggleShowHdr(on: Boolean) = settingsModel.toggleShowHdr(on)
    fun chooseConnections(n: Int) = settingsModel.chooseConnections(n)
    fun chooseParseGap(seconds: Int) = settingsModel.chooseParseGap(seconds)
    fun chooseKeepParsed(minutes: Int) = settingsModel.chooseKeepParsed(minutes)
    fun clearParsed() = settingsModel.clearParsed()
    fun toggleNovelEpub(on: Boolean) = settingsModel.toggleNovelEpub(on)
    fun chooseCodecPref(pref: String) = settingsModel.chooseCodecPref(pref)
    fun chooseDanmakuFps(fps: Int) = settingsModel.chooseDanmakuFps(fps)
    fun chooseDanmakuArea(area: Int) = settingsModel.chooseDanmakuArea(area)
    fun chooseDanmakuHevc(on: Boolean) = settingsModel.chooseDanmakuHevc(on)
    fun chooseDanmakuPreferFps(on: Boolean) = settingsModel.chooseDanmakuPreferFps(on)
    fun danmakuHint(item: VideoItem): String = settingsModel.danmakuHint(item)
    fun toggleDanmaku(on: Boolean) = settingsModel.toggleDanmaku(on)
    fun refreshBattery() = settingsModel.refreshBattery()
    fun maybeAskBattery() = settingsModel.maybeAskBattery()

    /** 正在查看的弹幕版详情（说明 + 诊断信息） */
    var diagText by mutableStateOf<String?>(null)

    /** 正在预览封面的视频 */
    var coverItem by mutableStateOf<VideoItem?>(null)

    /** 正在看「详细信息」的视频（解析好、还没下载的） */
    var detailsItem by mutableStateOf<VideoItem?>(null)

    /** 每次提示 +1（同一句话连着出现也能再弹一次） */
    var toastSeq by mutableIntStateOf(0)
        private set

    private val updatesModel = CoreUpdateModel(this)
    var coreInfo by updatesModel::coreInfo
        private set
    var coreBusy by updatesModel::coreBusy
        private set
    var coreProgress by updatesModel::coreProgress
        private set
    var coreStatus by updatesModel::coreStatus
        private set
    var autoCoreUpdate by updatesModel::autoCoreUpdate
        private set
    var coreChannel by updatesModel::coreChannel
        private set
    var coreNew by updatesModel::coreNew
        private set
    var checkAppUpdate by updatesModel::checkAppUpdate
        private set
    var appRelease by updatesModel::appRelease
        private set
    var appCheckBusy by updatesModel::appCheckBusy
        private set
    var appCheckStatus by updatesModel::appCheckStatus
        private set
    var showAppUpdate by updatesModel::showAppUpdate
    var appBannerHidden by updatesModel::appBannerHidden
    fun refreshCore() = updatesModel.refreshCore()
    val corePending get() = updatesModel.corePending
    fun updateCore(manual: Boolean = true) = updatesModel.updateCore(manual)
    fun resetCore() = updatesModel.resetCore()
    fun changeCoreChannel(channel: String) = updatesModel.changeCoreChannel(channel)
    fun updateCoreAndRetry(restart: () -> Unit) = updatesModel.updateCoreAndRetry(restart)
    fun changeAutoCoreUpdate(on: Boolean) = updatesModel.changeAutoCoreUpdate(on)
    val canRestart get() = updatesModel.canRestart
    fun checkApp(manual: Boolean = true) = updatesModel.checkApp(manual)
    fun skipAppVersion() = updatesModel.skipAppVersion()
    fun startUpdate(rel: AppRelease) = updatesModel.startUpdate(rel)
    val appBanner get() = updatesModel.appBanner
    fun changeCheckAppUpdate(on: Boolean) = updatesModel.changeCheckAppUpdate(on)

    private val ids = AtomicLong(1)
    private val notifyUi: (String) -> Unit = ::toast
    private val networkChanged: () -> Unit = ::onNetworkChanged
    val cloud = (app as LinkApplication).cloud              // 谷歌云盘备份
    private val parseSlots = Semaphore(3)
    private val slowSlots = Semaphore(2)        // 抖音单独排队：别的网站不用陪着等
    /** 上次的解析结果。划掉后台、重启手机以后还能接着用 */
    internal val kept = KeptResults(items, viewModelScope, ids::getAndIncrement,
        { item, r -> item.fill(r, emptySet(), ::uriExists) { defaultQuality(item, it) }; settingsModel.repicks.follow(item) }, ::remove, ::toast)

    // 新手帮助（文字在 app/help_guide.py）；第一次装好打开时弹 4 页引导，只出现一次
    var help by mutableStateOf<JSONObject?>(null)
    var showTour by mutableStateOf(false)
    var galleryItem by mutableStateOf<VideoItem?>(null)     // 正在选图片的图文帖
    internal var ksSupplement by mutableStateOf<KuaishouSupplement?>(null)
    internal val ksService = KsService()
    var showQrScanner by mutableStateOf(false)               // 扫二维码界面
    // 首次显示引导前旋转屏幕或重开，可能已经写过默认命名规则。
    private val freshInstall = prefs.all.keys.none { it != "filename_rules" }

    fun loadHelp() {
        if (help != null) return
        viewModelScope.launch(Dispatchers.IO) {
            val h = runCatching { PyBridge.helpJson() }.getOrNull()
            withContext(Dispatchers.Main) { if (h != null) help = h }
        }
    }

    /** 正在看帮助里的哪一条（从解析失败的卡片点开的），空 = 没有 */
    var helpTitle by mutableStateOf("")

    fun openTour() { loadHelp(); showTour = true }

    fun finishTour() {
        showTour = false
        prefs.edit().putBoolean("tour_done", true).apply()
    }

    init {
        wantSubs = prefs.getBoolean("want_subs", true)
        wantCover = prefs.getBoolean("want_cover", false)
        wantAudioOnly = prefs.getBoolean("audio_only", false)
        wantDanmaku = prefs.getBoolean("want_danmaku", false)
        danmakuFps = prefs.getInt("danmaku_fps", 60).let { if (it == 120) 120 else 60 }
        danmakuArea = prefs.getInt("danmaku_area", 75).let { if (it in DANMAKU_AREAS) it else 75 }
        danmakuHevc = prefs.getBoolean("danmaku_hevc", false)
        danmakuPreferFps = prefs.getBoolean("danmaku_prefer_fps", false)
        themeMode = prefs.getString("theme", "system") ?: "system"
        darkOled = prefs.getBoolean("dark_oled", false)
        fontScale = prefs.getInt("font_scale", 100)
        sideFontScale = prefs.getInt("side_font_scale", 100)
        fontNames = mapOf("latin" to (prefs.getString("font_latin_name", "") ?: ""), "serif" to (prefs.getString("font_serif_name", "") ?: ""))
        AppFonts.apply(app)
        nickname = prefs.getString("nickname", "") ?: ""
        codecPref = prefs.getString("codec_pref", null)?.takeIf { it == "quality" || it == "best" || it in CODECS } ?: "compat"
        showHdr = prefs.getBoolean("show_hdr", true)
        connections = prefs.getInt("connections", 8).coerceIn(1, 32)
        autoCoreUpdate = prefs.getBoolean("auto_core_update", true)
        coreChannel = if (prefs.getString("core_channel", "stable") == "nightly") "nightly" else "stable"
        showTips = prefs.getBoolean("show_tips", true)
        checkAppUpdate = prefs.getBoolean("check_app_update", true)
        settingsModel.newGreeting()
        DownloadRepo.attach(app)
        settingsModel.loadNameRules(freshInstall)
        DownloadRepo.wantSubs = wantSubs
        DownloadRepo.wantCover = wantCover
        DownloadRepo.wantDanmaku = wantDanmaku
        DownloadRepo.danmakuFps = danmakuFps
        DownloadRepo.danmakuArea = danmakuArea
        DownloadRepo.danmakuHevc = danmakuHevc
        DownloadRepo.danmakuPreferFps = danmakuPreferFps
        refreshBattery()
        cloud.onMessage = notifyUi
        DownloadRepo.onMessage = notifyUi
        DownloadRepo.onDone = { task -> onDownloaded(task) }
        DownloadRepo.waiting = { items.count { it.state == "parsing" && (it.autoRes != null || !lines.idle) } }
        DownloadRepo.comments = { commentJob?.takeIf { it.running } }
        // 流量保护：换到移动数据时暂停下载（设置 → 后台与网站登录 →「用移动数据时」）
        NetGuard.changeMode(prefs.getString("metered_mode", "ask").let { if (it == "continue" || it == "wifi") it else "ask" })
        NetGuard.onMessage = notifyUi
        NetGuard.onMoved = networkChanged
        NetGuard.attach(app)
        AppUpdate.attach(app)
        AppUpdate.onMessage = notifyUi
        appRelease = AppUpdate.release              // 上次下好、还没装的新版本
        viewModelScope.launch(Dispatchers.IO) {
            val a = runCatching { AvatarStore.load(app) }.getOrNull()
            withContext(Dispatchers.Main) { avatar = a }
        }
        viewModelScope.launch { kept.watch() }
        viewModelScope.launch(Dispatchers.IO) {
            if (!AppInit.ensure(app).await()) {
                withContext(Dispatchers.Main) {
                    kept.load(false)
                    ready = true       // 停止启动动画，等候的操作也要结束
                    toast(AppInit.ERROR)
                }
                return@launch
            }
            android.util.Log.i("VDStart", "python ready ${android.os.SystemClock.elapsedRealtime() -
                android.os.Process.getStartElapsedRealtime()} ms after process start")
            runCatching { PyBridge.setCodecPref(codecPref) }
            runCatching { PyBridge.setShowHdr(showHdr) }
            runCatching { PyBridge.setConnections(connections) }
            runCatching { PyBridge.setParseGap(parseGap) }
            runCatching { PyBridge.setKeepParsed(keepParsed) }
            val ks = bridgeResult { PyBridge.ksSettings() }.getOrNull()
            DownloadRepo.restore()
            cloud.start()
            withContext(Dispatchers.Main) {
                ksService.loaded(ks ?: JSONObject())
                kept.load(true)
                ready = true
            }
            if (freshInstall && !prefs.getBoolean("tour_done", false)) withContext(Dispatchers.Main) { openTour() }
            else if (!prefs.contains("tour_done")) prefs.edit().putBoolean("tour_done", true).apply()   // 从旧版升级：不弹引导
            refreshBili()
            refreshCookies()
            loadHistory()
            refreshCore()
            updatesModel.resumeRetry()
            runCatching { android.util.Log.i("VDStart", "yt-dlp preloaded in ${PyBridge.preload()} s") }   // 第一次解析不用再等加载
            delay(4000)                      // 不和启动时的其他事情抢网络
            if (checkAppUpdate) withContext(Dispatchers.Main) { checkApp(manual = false) }
            if (autoCoreUpdate && updatesModel.onUnmeteredNetwork() &&
                System.currentTimeMillis() - prefs.getLong("core_checked_at", 0) > 20 * 3600_000L) {
                withContext(Dispatchers.Main) { updateCore(manual = false) }
            }
        }
    }

    /** 恢复旧任务还要联网校验内容，继续遵循流量保护。 */
    fun resumeTask(task: DownloadTask) = DownloadRepo.resume(task, byUser = task.parseKey.isNotEmpty())
    fun restartTask(task: DownloadTask) = DownloadRepo.resume(task, restart = true)
    fun pauseTask(task: DownloadTask) = DownloadRepo.pause(task)
    fun pauseVideos() { tasks.toList().forEach { DownloadRepo.pause(it) } }
    fun resumeVideos() {
        // 批量继续不等于用户同意用流量。流量保护仍会在下载实际开始前逐条检查。
        tasks.reversed().filter { it.canResume }.forEach { DownloadRepo.resume(it) }
    }

    /** 还没解析完、说好解析完自动下载的有几个 */
    val waitingCount get() = items.count { it.toDownload }

    /** 没查到更高的清晰度，先没自动下载的有几个 */
    val heldCount get() = items.count { it.onHold }

    /** 「全部取消」。failed：失败的也一起清掉 */
    fun cancelVideos(failed: Boolean) {
        val n = waitingCount + heldCount
        items.forEach { it.autoRes = null; it.held = false }        // 没解析成功的也算：以后点「重试」只解析，不下载
        toast("已取消 ${DownloadRepo.cancelAll(failed) + n} 个任务")
    }

    override fun onCleared() {
        episodeSheet = null
        commentJob?.let { stopComments(it) }        // 界面没了，结果没有地方放：别在后台占着，再打开就抓不了
        kept.close()
        clearVideos()
        pan.detach()
        // 新窗口可能先一步接管，旧窗口只能移除自己登记的回调。
        if (DownloadRepo.onMessage === notifyUi) {
            DownloadRepo.onMessage = null
            DownloadRepo.onDone = null
            DownloadRepo.waiting = { 0 }
            DownloadRepo.comments = { null }
        }
        if (NetGuard.onMessage === notifyUi) NetGuard.onMessage = null
        if (NetGuard.onMoved === networkChanged) NetGuard.onMoved = null
        if (AppUpdate.onMessage === notifyUi) AppUpdate.onMessage = null
        if (cloud.onMessage === notifyUi) {
            cloud.onMessage = null
            cloud.showGuide = false
        }
        super.onCleared()
    }

    fun toast(text: String) { message = text; toastSeq++ }

    /** 已经弹完了：清掉，不然转屏（界面重建）后又弹一次 */
    fun toastShown(seq: Int) { if (seq == toastSeq) message = "" }

    /** 登录文本只读一次。确认框使用同一份内容，不把文件或网址存入可恢复状态。[seen]：见 [submitAgain] */
    fun handleSharedFile(uri: Uri, mime: String? = null, seen: Boolean = false) {
        val event = loginModel.newShare()
        viewModelScope.launch(Dispatchers.IO) {
            val resolver = getApplication<Application>().contentResolver
            val type = mime ?: runCatching { resolver.getType(uri) }.getOrNull()
            if (uri.scheme == "content" && type.equals("application/x-bittorrent", ignoreCase = true)) {
                withContext(Dispatchers.Main) {
                    if (loginModel.currentShare(event)) openTorrentFile(uri)
                }
                return@launch
            }
            val text = runCatching {
                require(uri.scheme == "content")
                resolver.openInputStream(uri)!!.use(::readSharedText)
            }.getOrNull()
            val login = text != null && looksLikeLoginFile(text)
            val preview = if (login && awaitReady()) runCatching { PyBridge.cookiesPreview(text!!) }.getOrNull() else null
            withContext(Dispatchers.Main) {
                if (!loginModel.currentShare(event)) return@withContext
                when {
                    text.isNullOrBlank() -> toast("无法读取文件，请选用 4 MB 以内的文本")
                    login -> loginModel.showPreview(text, preview)
                    looksLikeTorrent(text) -> openTorrentFile(uri)
                    else -> submitInput(text, seen = seen)
                }
            }
        }
    }

    // ------------------------------------------------------------ 二维码（网盘分享海报、截图）

    /** 识别相册里一张图片的二维码（扫码界面「从相册选图片」、相册里「分享 → 识别二维码」） */
    fun scanQrImage(uri: Uri, seen: Boolean = false) {
        toast("正在识别图片里的二维码…")
        viewModelScope.launch(Dispatchers.IO) {
            val r = runCatching { QrCodes.fromUri(getApplication(), uri) }
            withContext(Dispatchers.Main) {
                r.onSuccess { onQrTexts(it, seen) }.onFailure {
                    android.util.Log.w("videodl", "识别二维码失败", it)
                    toast("打不开这张图片，换一张试试")
                }
            }
        }
    }

    /** 认出来的二维码：是链接就照常解析（解析时会提示「开始解析 N 个链接」），不是就说明一下 */
    fun onQrTexts(texts: List<String>, seen: Boolean = false) {
        val (links, msg) = QrCodes.explain(texts)
        if (links.isNotEmpty()) submitInput(links, seen = seen) else toast(msg)
    }

    /** 打开种子文件（.torrent）：复制到 App 缓存目录，把路径交给网盘引擎（引擎认「一整行是种子文件路径」） */
    fun openTorrentFile(uri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            val app = getApplication<Application>()
            val resolver = app.contentResolver
            var size: Long? = null
            val name = runCatching {
                if (uri.scheme == "file") {
                    size = uri.path?.let { File(it).length() }
                    return@runCatching uri.lastPathSegment
                }
                val columns = arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
                resolver.query(uri, columns, null, null, null)?.use {
                    if (!it.moveToFirst()) return@use null
                    val bytes = it.getColumnIndex(OpenableColumns.SIZE)
                    if (bytes >= 0 && !it.isNull(bytes)) size = it.getLong(bytes)
                    val title = it.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (title >= 0) it.getString(title) else null
                }
            }.getOrNull()?.substringBeforeLast('.')?.let { Storage.safeName(it, 60) } ?: "torrent"
            try {
                importTorrent(File(app.cacheDir, "torrents"), name, size, { resolver.openInputStream(uri)!! }, submit = ::submit)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    toast(if (e is TorrentTooLarge) "种子文件不能超过 $TORRENT_LIMIT_MIB MiB" else "没能读取这个种子文件")
                }
            }
        }
    }

    // ------------------------------------------------------------ 下载直链

    private var directRequest = 0

    fun copyDirect(item: VideoItem, copy: (String) -> Unit) {
        val option = item.options.getOrNull(item.selected)?.takeIf { it.direct } ?: return
        val key = item.key
        val serial = ++directRequest
        toast("正在核对公开直链…")
        viewModelScope.launch {
            val url = withContext(Dispatchers.IO) {
                runCatching { PyBridge.directMedia(key, option.choice) }.getOrDefault("")
            }
            if (serial != directRequest || item !in items || item.state != "ok" ||
                key != item.key || item.options.getOrNull(item.selected) !== option) return@launch
            if (url.isEmpty()) toast("无法确认这个地址能直接下载，未复制")
            else if (runCatching { copy(url) }.isSuccess) toast("已复制当前清晰度的下载直链")
            else toast("复制失败，请重试")
        }
    }

    // ------------------------------------------------------------ 封面

    fun saveCoverNow(item: VideoItem) {
        val key = item.key
        if (!PyBridge.retain(key)) return
        val naming = nameRules
        val platform = item.platform
        val episode = item.episode
        viewModelScope.launch(Dispatchers.IO) {
            val work = File(getApplication<Application>().cacheDir, "cover_${java.util.UUID.randomUUID()}")
            val cover = DownloadRepo.saveCover(key, work, naming, platform, episode = episode)
            work.deleteRecursively()
            withContext(Dispatchers.Main) {
                toast(if (cover != null) "✓ 封面已保存到" + cover.where else "保存封面失败，请稍后重试")
            }
        }.invokeOnCompletion { PyBridge.release(key) }
    }

    internal suspend fun awaitReady(onError: () -> Unit = {}): Boolean {
        while (!ready) delay(100)
        if (AppInit.ensure(getApplication()).await()) return true
        withContext(Dispatchers.Main) { onError(); toast(AppInit.ERROR) }
        return false
    }

    internal fun bridgeJob(error: String = "历史记录操作失败，请检查手机剩余空间后重试", block: suspend () -> Unit) {
        viewModelScope.launch(Dispatchers.IO) {
            if (!awaitReady()) return@launch
            bridgeResult { block() }.onFailure { withContext(Dispatchers.Main) { toast(error) } }
        }
    }

    // ------------------------------------------------------------ 解析

    /** 从输入框 / 分享过来的文字里提取链接并解析：网盘分享交给网盘引擎，Telegram 频道交给 Telegram 部分（同一个引擎），
     *  其余的交给视频解析。[renew] 见 [submitUrls] */
    fun submit(raw: String, renew: Boolean = false) = submitInput(raw, renew = renew)

    /** 仅首页点击输入框的提交、粘贴按钮。入队前取授权，分享、历史、收藏、恢复均不带。 */
    internal fun submitHome(raw: String) {
        if (ready) return submitInput(raw, home = ksService.homeBatch())
        viewModelScope.launch {
            if (awaitReady()) submitInput(raw, home = ksService.homeBatch(coldStart = true))
        }
    }

    internal fun openFavorite(url: String, renew: Boolean) {
        if (renew || items.none { it.url == url && it.state == "ok" }) return submit(url, renew)
        // 首页有旧卡片时也按点击当时的缓存判断。用户可能刚清理过，或者停在收藏夹时链接过期。
        bridgeJob("打开收藏失败，请重试") {
            val request = JSONObject().put("op", "cached").put("url", url)
            val cached = JSONObject(PyBridge.favorites(request.toString())).optBoolean("cached")
            withContext(Dispatchers.Main) { submit(url, renew = !cached) }
        }
    }

    /** 软件在后台被系统关掉过、重新打开，还是上次分享来的那段文字、那个文件：视频上次就解析过了，结果留着（没有了是用户自己移除的）；
     *  网盘、Telegram 的卡片不留，要再打开一次 */
    fun submitAgain(raw: String) = submitInput(raw, seen = true)

    internal fun submitHistory(urls: List<String>) {
        val unique = urls.distinct()
        submitInput(unique.joinToString("\n"), urls.size, unique.size)
    }

    private fun submitInput(raw: String, selected: Int = 0, unique: Int = 0, seen: Boolean = false,
                            renew: Boolean = false, home: KsHomeBatch? = null) {
        bridgeJob("识别链接失败，请重新打开软件后再试") {
            val text = PyBridge.unwrapLinks(raw)
            val urls0 = PyBridge.extractUrls(text)
            val urls = if (seen) emptyList() else urls0.filter { !PanModel.isPanUrl(it) && !TgModel.isTgUrl(it) }
            val hasPan = PanModel.hasPanLink(text)
            val hasTg = TgModel.hasTgLink(text)
            if (hasPan || hasTg) {
                withContext(Dispatchers.Main) { PanEngine.retryIfNeeded() }
                // 刚打开 App（尤其是刚更新完第一次打开）时引擎可能还在启动：最多等 20 秒
                var waited = 0
                while (!PanEngine.alive && PanEngine.error.isEmpty() && waited++ < 200) delay(100)
            }
            val shares = if (hasPan) PanEngine.detect(text) else emptyList()
            // 引擎还没起来时也先放一张卡片（打不开会显示「重试」），不要把分享过来的链接丢掉
            val tgLinks = if (hasTg) tg.detect(text).ifEmpty { tg.fallbackLinks(urls0) } else emptyList()
            val noLink = if (urls.isEmpty() && shares.isEmpty()) PyBridge.noLinkReason(text).ifEmpty { "没有识别到链接" } else ""
            withContext(Dispatchers.Main) {
                if (urls.isEmpty() && shares.isEmpty() && tgLinks.isEmpty()) {
                    if (!seen) toast(if (selected > 0) "选中 $selected 条，未能识别或解析，请检查链接和解析组件"
                          else missingLinkMessage(hasPan || hasTg, PanEngine.alive, PanEngine.error, noLink))
                    return@withContext
                }
                homeRequest = true
                if (selected > 0) fresh = false     // 历史批量重解析追加到已有结果
                if (fresh) {        // 新的一批：清掉之前的解析结果（下载不受影响）
                    clearVideos()
                    pan.clear()
                    tg.clear()
                    fresh = false
                }
                val batch = ++batchNo          // 一次粘贴的算同一批
                val np = pan.addShares(shares, batch, renew) + tg.addLinks(tgLinks, batch, renew)
                val total = urls.size + shares.size + tgLinks.size
                fun report(nv: Int, cached: Int) {
                    toast(submissionMessage(nv + np, cached, selected - unique + total - nv - np,
                        (unique - total).coerceAtLeast(0), selected > 0))
                }
                if (urls.isNotEmpty()) submitUrls(urls, batch = batch, renew = renew, report = ::report, home = home) else report(0, 0)
                showBatch(batch) { c ->
                    when (c) {
                        is VideoItem -> c.url in urls
                        is PanShare -> shares.any { PanModel.linkKey(it) == c.key }
                        is TgShare -> tgLinks.any { TgModel.linkKey(it) == c.key }
                    }
                }
            }
        }
    }

    private var batchNo = 0

    /** 解析结果从上到下：后加的一批在最上面（和电脑版一样），同一批里先 Telegram、再网盘、再视频。
     *  三种各自的列表都是新的在前，所以按批次稳定排序就行 */
    val cards: List<ResultCard> get() = (tg.shares + pan.shares + items).sortedByDescending { it.batch }

    /** 解析结果要滚到哪张卡片，滚完由界面清掉。只在用户加链接时设一次：一次加很多个、登录后自动重新解析时页面不会乱跳 */
    var reveal by mutableStateOf<ResultCard?>(null)

    /** 让界面滚到刚加进来的第一张卡片；一张都没加（都已经在列表里）时滚到已经有的那张 */
    private fun showBatch(batch: Int, already: (ResultCard) -> Boolean) {
        val all = cards
        reveal = all.firstOrNull { it.batch == batch } ?: all.firstOrNull(already)
    }

    /** 返回开始解析的个数：新加的，加上以前没解析成功、这次又粘贴的。
     *  [renew]：用户点的是「重新解析」，不用以前留着的结果，已经在列表里的也再读一次 */
    internal fun submitUrls(urls: List<String>, fromCollection: Boolean = false, autoRes: Int? = null, quiet: Boolean = false,
                            batch: Int = ++batchNo, episodes: Map<String, Episode> = emptyMap(), privatePick: String = "", note: String = "",
                            renew: Boolean = false, report: ((Int, Int) -> Unit)? = null, home: KsHomeBatch? = null): Int {
        if (fresh && urls.isNotEmpty()) {       // 新的一批：清掉之前的解析结果（下载不受影响）
            clearVideos()
            pan.clear()
            tg.clear()
            fresh = false
        }
        val known = items.map { it.url }.toSet()
        val fresh = urls.distinct().filter { it !in known }
        // 上次没解析成功的又粘贴一次（登录好了、开了代理再分享过来）：重新解析，不是只说一句「已经在列表里了」。
        // 主页和列表也是：从头再读，看看有没有新的
        val asked = urls.toSet()
        fun shelfDownload(item: VideoItem) = fromCollection && autoRes != null && item.url.startsWith("https://fanqienovel.com/page/")
        val again = items.filter { it.url in asked && (it.state in setOf("error", "paused", "list") ||
            it.canReloadPixiv(fromCollection) || it.state == "ok" && shelfDownload(it)) }
        val anew = if (renew) items.filter { it.url in asked && it.state == "ok" && it.privatePick == privatePick } - again.toSet() else emptyList()
        again.forEach {
            if (it.state != "ok") it.keepForNow()
            if (shelfDownload(it)) it.picked = ""
            it.setOrigin(fromCollection, episodes[it.url], privatePick, autoRes)
        }
        // 新解析的放在最上面；一次加入多个时保持原来的先后顺序
        val added = fresh.mapIndexed { i, url ->
            VideoItem(ids.getAndIncrement(), url, batch).also {
                it.setOrigin(fromCollection, episodes[url], privatePick, autoRes)
                items.add(i, it)
            }
        }
        val n = submittedUrls(fresh, (again + anew).map { it.url })
        val seq = toastSeq
        val reuse = if (renew || privatePick.isNotEmpty()) emptyList() else
            added + again.filter { it.state == "ok" && shelfDownload(it) }
        fun announce(hits: Int) {
            if (quiet || seq != toastSeq || batch != batchNo) return
            if (report != null) report(n, hits)
            else if (n > 0 && autoRes != null) toast("已加入 $n 个作品，解析完自动下载$note")
            else toast("${submissionMessage(n, hits)}$note")
        }
        if (reuse.isEmpty()) announce(0)
        parseAll(again + added, again, reuse, if (reuse.isEmpty()) null else ::announce, home)
        if (anew.isNotEmpty()) lookAgain(anew, keep = true)
        showBatch(batch) { it is VideoItem && it.url in asked }
        return n
    }

    private val lines = ParseLines(viewModelScope) { url, site, many, busy ->
        withContext(Dispatchers.IO) { runCatching { PyBridge.turn(url, site, many, busy) }.getOrDefault(0.0) }
    }

    /** 一起解析这些卡片。同一个网站的多了，排成一队慢慢来（见 ParseLines）。[again]：里面用户自己要再试一次的，不是新加的。
     *  [reuse]：这几个以前解析过、结果还留着的话，直接拿来用，不去问网站，也不排队（X-204） */
    private fun parseAll(list: List<VideoItem>, again: List<VideoItem> = emptyList(), reuse: List<VideoItem> = emptyList(),
                         onCache: ((Int) -> Unit)? = null, home: KsHomeBatch? = null) {
        val at = stops.again(again)
        val going = stops.going(list)
        val resuming = again.filter { (it.state == "paused" || it.again || it.stop != null) && it.site !in going }.map { it.url }
        val runs = list.map { Triple(it, startParsing(it), it.privatePick) }
        val may = JSONArray(reuse.map { JSONArray(listOf(list.indexOf(it), !it.fromCollection, it.autoRes != null)) })
        viewModelScope.launch(Dispatchers.IO) {
            if (again.isNotEmpty()) runCatching { PyBridge.tryNow(again.map { it.url }, resuming) }
            val plan = runCatching { PyBridge.planBatch(list.map { it.url }, may) }.getOrDefault(emptyList()).toMutableList()
            val (kept, rest) = runs.indices.partition { (plan.getOrNull(it)?.kept ?: 0) > 0 }
            val returning = again.toSet()
            withContext(Dispatchers.Main) {
                for ((i, place) in plan.withIndex()) {
                    val item = list[i]
                    item.site = place.site
                    plan[i] = lines.rejoin(place, item in returning && place.site in going)
                }
                stops.again(again, at)                  // 重开以后才摆出来的，这时候才知道是哪个网站的
                stops.begin(list, going, at)
                for (i in kept) runs[i].let { (item, generation) -> if (generation == item.generation) item.recalling = true }
                if (kept.isEmpty()) onCache?.invoke(0)
            }
            suspend fun ask(i: Int) {
                val (item, generation, privatePick) = runs[i]
                val place = plan.getOrNull(i)
                if (place == null || place.line.isEmpty()) launch {
                    val slow = runCatching { PyBridge.needsQueue(item.url) }.getOrDefault(false)
                    if (slow) withContext(Dispatchers.Main) { if (generation == item.generation) item.waiting = true }
                    (if (slow) slowSlots else parseSlots).withPermit { parseNow(item, generation, privatePick, false, home) }
                } else withContext(Dispatchers.Main) {
                    lines.add(place.line, ParseLines.Job(item.url, place.many, { item in items && generation == item.generation },
                        { if (generation == item.generation) item.note = it }) { parseNow(item, generation, privatePick, true, home) })
                }
            }
            if (kept.isNotEmpty()) launch {
                // 索引里有不等于能用。过期或读取失败的照常解析，不算进命中数。
                var hits = 0
                var changed = false
                for (i in kept) when (recall(runs[i].first, runs[i].second, plan[i].kept == 2, home)) {
                    true -> hits++
                    false -> ask(i)
                    null -> changed = true
                }
                withContext(Dispatchers.Main) {
                    if (!changed) onCache?.invoke(hits)
                    if (hits < kept.size) DownloadService.keepRunning(getApplication())
                }
            }
            rest.forEach { ask(it) }
            withContext(Dispatchers.Main) { DownloadService.keepRunning(getApplication()) }      // 排着队的，锁屏、切走以后也接着来
        }
    }

    /** true 已读出，false 转到正常解析，null 表示用户已移除或重试，不再报这一批的数。 */
    private suspend fun recall(item: VideoItem, generation: Int, fresh: Boolean, home: KsHomeBatch?): Boolean? {
        val r = bridgeResult { PyBridge.recall(item.url, !item.fromCollection, fresh, item.playlet) }.getOrNull()
        try {
            return withContext(Dispatchers.Main) {
                if (item !in items || generation != item.generation) return@withContext null
                item.recalling = false
                if (r != null) applyParse(item, r, home = home)
                r != null
            }
        } finally {
            r?.let(PyBridge::releaseParsed)
        }
    }

    fun parse(item: VideoItem) = parseAll(listOf(item))

    /** 用户自己点了再试一次：前面碰到人机验证歇着的，不接着歇；重试的是要验证的那一张，因为它停住的也一起接着来。
     *  原来有结果、只是没查全清晰度的（[keep]：解析好的都算），这次没查成就留着原来的 */
    fun lookAgain(list: List<VideoItem>, keep: Boolean = false) = kept.whenShown {
        val all = list.withStopped(items)
        all.forEach { it.keepForNow(keep) }
        parseAll(all, all)
    }

    val queuedCount get() = items.count { it.canPause && !it.begun }
    val pausableCount get() = items.count { it.canPause }
    val pausedCount get() = items.count { it.state == "paused" || it.again }

    /** 暂停解析：排着队的和正在解析的一起停。换好网络、改好间隔再继续 */
    fun pauseParsing(only: VideoItem? = null) {
        if (only == null) items.forEach { it.pause() } else only.pause()
        lines.wake()
    }
    /** 接着解析先停着的。[busy]：只要因为这个网站说太频繁停住的 */
    fun resumeParsing(busy: String = "") = kept.whenShown { lookAgain(items.toGoOn(busy)) }

    private val stops = ParseStops(items)
    internal val stopped get() = items.stopped()

    private fun onNetworkChanged() {
        stops.moved()
        lines.wake()
        if (pausedCount > 0) toast("网络已切换，可以点「继续解析」了")
    }

    /** 解析的结果 [r] 说网站要人机验证、太频繁：后面排着的都先停着。返回停住了几个，null = [item] 自己也算先停着 */
    private fun stopRest(item: VideoItem, r: JSONObject, atHand: Set<String>): Int? {
        if (!r.has("error")) return 0.also { if (r.optDouble("cached", 0.0) == 0.0) stops.ok(item) }      // 用留着的结果，没有问过网站
        val level = r.optInt("stop")
        val head = r.getString("error")
        val why = if (level == 2) Stop(head, item.site, true, item.url, r.optString("page")) else Stop(head, item.site, false)
        return stops.failed(item, level, why, atHand).also { if (level > 0) tellStopped(item.site) }
    }

    private fun tellStopped(site: String) = stops.tell(site) { said, news ->
        if (news) toast(said)                           // 人可能在「下载」页，也可能往下翻着
        Notifier.parseStopped(getApplication(), site, said, news)
    }

    /** 点了通知「解析先停住了」：回到解析结果的最上面，那里写着怎么办。软件被系统收走过的，把当时的摆出来 */
    fun showStopped() {
        if (items.isEmpty()) kept.open(older = false)
        backToResults()
        homeRequest = true
        reveal = cards.firstOrNull()
    }

    /** 卡片回到「正在解析」，返回这是第几次解析 */
    private fun startParsing(item: VideoItem): Int {
        if (!item.keepOld) releaseCard(item)
        item.removedDuringParse = emptySet()
        item.begun = false
        item.recalling = false
        item.state = "parsing"
        item.error = ""
        item.errorBody = ""
        item.ksLiveNote = ""
        item.outdated = false
        item.act = ""
        item.dead = false
        item.note = ""
        item.waiting = false
        stops.start(item)
        return ++item.generation
    }

    private suspend fun parseNow(item: VideoItem, generation: Int, privatePick: String, more: Boolean,
                                 home: KsHomeBatch?) = withContext(Dispatchers.IO) {
        val wanted = withContext(Dispatchers.Main) {        // 排队时卡片已经移除、先停着了、又重新解析了
            (item in items && generation == item.generation).also {
                if (it) {
                    stops.sent(item)
                    item.waiting = false
                }
            }
        }
        if (!wanted) return@withContext
        val note = object : ParseNote {
            override fun stopped() = generation != item.generation
            override fun show(text: String): Boolean {
                if (stopped()) return false
                viewModelScope.launch {
                    if (!stopped() && item.state == "parsing") item.note = text
                }
                return true
            }
        }
        val r = runCatching { PyBridge.parse(item.url, !item.fromCollection, item.playlet, privatePick, more, note) }
            .getOrElse { JSONObject().put("error", it.message ?: "解析出错") }
        val atHand = if (r.optInt("stop") == 0) emptySet() else {           // 后面的要先停着了，哪些不用停
            val urls = withContext(Dispatchers.Main) { items.filter { it.state == "parsing" }.map { it.url } }
            runCatching { PyBridge.atHand(urls) }.getOrDefault(emptySet())
        }
        try {
            withContext(Dispatchers.Main) {
                if (item !in items || generation != item.generation) return@withContext
                if (privatePick.isNotEmpty() && r.optBoolean("login_changed")) {
                    clearPixivResults()
                    toast(r.optString("error"))
                } else applyParse(item, r, atHand = atHand, home = home)
            }
        } finally {
            PyBridge.releaseParsed(r)
        }
    }

    /** 没解析成功的卡片（视频、网盘、Telegram）有几张 */
    val failedCount get() = items.count { it.state == "error" && !it.dead } + pan.shares.count { it.state == "error" } +
        tg.shares.count { it.state == "error" }

    /** 抖音的原片更清楚、这次没查到的有几张 */
    val unseenCount get() = items.count { it.state == "ok" && it.canRetry }

    val retryCount get() = items.count { it.retrying } + pan.shares.count { it.state == "opening" && it.retry } +
        tg.shares.count { it.state == "opening" && it.retry }

    /** 没解析成功的、没查全清晰度的，全部重新解析一遍（忘了开 VPN、断网、被网站限制时，不用一张张点） */
    fun retryFailed() = kept.whenShown {
        if (retryCount > 0) return@whenShown
        lookAgain(items.filter { it.canRetry })
        pan.shares.filter { it.state == "error" }.forEach { pan.open(it) }
        tg.shares.filter { it.state == "error" }.forEach { tg.open(it) }
    }

    /** 「再查一次」还是没查到，原来的结果留着：为什么没查到，照这一次说的（[why]，见 [unseenNow]）。要人机验证的旁边才有「去验证」 */
    private fun markUnseen(item: VideoItem, why: String, page: String) {
        val key = item.key
        viewModelScope.launch(Dispatchers.IO) {
            val said = runCatching { PyBridge.markUnseen(key, why, page) }.getOrDefault("")
            withContext(Dispatchers.Main) {
                if (said.isEmpty() || item.key != key) return@withContext
                item.unseen = why
                item.gate = page
                item.notice = said
                kept.again(item)
            }
        }
    }

    private fun applyParse(item: VideoItem, got: JSONObject, removed: Set<Long> = item.removedDuringParse,
                           atHand: Set<String> = emptySet(), home: KsHomeBatch? = null) {
        item.removedDuringParse = emptySet()
        val mine = if (item.keepOld) item.videoKey else ""
        val r = item.sheet?.takeIf { item.keepOld }?.orBlocked(got) ?: got
        if (stops.early(item, r.optInt("stop"))) {
            if (stops.join(item)) tellStopped(item.site) else parse(item)
            return
        }
        val rest = stopRest(item, r, atHand)
        if (rest == null) {
            if (item.state == "ok") markUnseen(item, "verify", gateOf(r))
            return
        }
        if (item.keepOld && item.sheet != null) {
            item.keepOld = false
            if (!r.has("error")) releaseCard(item)      // 没读成的，卡片上还能点「用原来的列表」
        } else if (item.keepOld) {
            item.keepOld = false
            val less = gotLess(item.options, r, showHdr)
            if (less || r.has("error")) {
                item.state = "ok"
                val said = if (less) "这次还是没查到更高的清晰度，原来的结果留着" else lookedInVain(r.getString("error"), r.optInt("stop"), rest, items.any { it.waitsFor(item.site) })
                // 原来就查全了的，卡片上没有「去验证」，在这里问。后面排着的也停住了的，上面已经写着怎么办
                val site = if (said.isEmpty() || r.optString("act") != "verify" || item.unseen.isNotEmpty()) null else verifySite(item.url, r.optString("site"))
                val run = item.generation
                if (site != null) stuckCard = StuckCard(item, site, "这次没查成", r.getString("error"), r.optString("page")) {
                    if (item in items && item.generation == run) lookAgain(listOf(item), keep = true)
                } else if (said.isNotEmpty()) toast(said)
                unseenNow(r).takeIf { it.isNotEmpty() }?.let { markUnseen(item, it, gateOf(r)) }
                return
            }
            releaseCard(item)
        }
        if (r.has("videos")) {
            // 一个链接里有好几个视频（一条推文里的几个视频 / 动图等）：和电脑版一样，第一个填进这张卡片，
            // 其余的各一张卡片接在它后面
            val arr = r.getJSONArray("videos")
            val results = pickVideos(List(arr.length()) { arr.getJSONObject(it) }, items.filter { it !== item }.map { it.videoKey }.toSet(), mine)
            val autoRes = item.autoRes
            if (results.isEmpty()) {
                items.remove(item)
                toast("这些视频已经在列表里了")
            } else {
                applyParse(item, results[0], removed)
                var at = items.indexOf(item)
                // 解析期间这张卡片被移除了：其余的也不加
                if (at >= 0) for (extra in results.drop(1)) {
                    val v = VideoItem(ids.getAndIncrement(), item.url, item.batch).also {
                        it.fromCollection = item.fromCollection
                        it.episode = item.episode
                        it.autoRes = autoRes
                    }
                    items.add(++at, v)
                    applyParse(v, extra, removed)
                }
                if (results.size > 1 && at >= 0) toast("这个链接里有 ${results.size} 个视频")
            }
            // 同时还有只给了地址、要再解析的（很少见）：照旧弹出选集
            r.optJSONObject("playlist")?.let { episodeSheet = sheetOf(it) }
            return
        }
        if (r.has("playlist")) {
            // 粘贴的是 B站 主页 / 收藏夹 / 播放列表：卡片留着当「列表卡片」（点「选择视频」随时再打开选集），
            // 先弹出选集。Python 那边记了一条解析记录（历史记录里点一下就能重新打开）
            item.fillList(r.getJSONObject("playlist"))
            PyBridge.retain(item.key)
            item.state = "list"
            episodeSheet = item.sheet
            afterParseRecorded()
            return
        }
        if (r.has("error")) {
            // 卡片上是给用户看的说法，网站原来的报错写进日志（只在手机本地），出问题时好查
            android.util.Log.w("videodl", "解析失败：${r.optString("raw").ifEmpty { r.optString("error") }}\n${r.optString("log")}")
            item.outdated = r.optBoolean("outdated")
            item.act = r.optString("act")
            item.loginSite = r.optString("site")
            item.gate = r.optString("page")
            item.dead = r.optBoolean("dead")
            item.errorBody = r.optString("body")
            item.help = r.optString("help")
            item.latestError = r.optString("latest_error")
            item.error = if (updatesModel.coreUpToDate && coreNew.isEmpty() && item.latestError.isNotEmpty()) item.latestError
                         else r.getString("error")
            item.state = "error"
            if (item.outdated) updatesModel.checkCoreOnFailure()
            return
        }
        item.fill(r, removed, ::uriExists) { defaultQuality(item, it) }
        PyBridge.retain(item.key)
        item.state = "ok"
        if (item.privatePick.isEmpty()) afterParseRecorded()
        if (home != null) ksService.automatic(this, item, home)
        item.held = item.autoRes?.let { holdDownload(item.options, item.unseen, it) } == true
        if (item.autoRes != null && !item.held) {
            item.useAuto()
            if (item.history.none { it.quality == effectiveTag(item) }) startDownload(item)
        }
    }

    private fun defaultQuality(item: VideoItem, opts: List<QualityOpt>) =
        pickDefaultQuality(opts, defaultRes, wantAudioOnly, item.autoRes, novelEpub, saveData, preferMp3)

    private fun releaseCard(item: VideoItem) {
        PyBridge.release(item.key)
        item.key = ""
        item.sheet = null
    }

    private fun clearVideos() {
        kept.stop()
        items.forEach { it.generation++; releaseCard(it) }
        items.clear()
        lines.wake()
    }

    /** 登录变更时丢弃旧账号的结果和未返回的请求，正在下载的任务有独立的会话核对。 */
    internal fun clearPixivResults() {
        // 网络请求已结束但还在逐页写入相册的任务，也要在下一页保存前停下。
        tasks.filter { it.platform == "Pixiv" && it.cancellable }.forEach(::cancel)
        if (episodeSheet?.isPixiv == true) episodeSheet = null
        if (galleryItem?.platform == "Pixiv") galleryItem = null
        if (detailsItem?.platform == "Pixiv") detailsItem = null
        if (duplicate?.first?.platform == "Pixiv") duplicate = null
        // 选集失败项可能还带着自动下载，不能跟着「登录后重试」转到另一个账号。
        items.filter { it.privatePick.isNotEmpty() || it.platform == "Pixiv" ||
            (it.state == "parsing" || it.state == "paused" || it.fromCollection || it.autoRes != null) &&
            loginSiteOfLink(it.url)?.key == PIXIV.key }.forEach { remove(it) }
        kept.dropPixiv()
        viewModelScope.launch(Dispatchers.IO) { runCatching { PyBridge.forgetParsed(PIXIV.key) } }
    }

    fun remove(item: VideoItem) {
        if (items.remove(item)) {
            item.generation++
            lines.wake()
            releaseCard(item)
        }
        if (items.isEmpty() && pan.shares.isEmpty() && tg.shares.isEmpty()) { fresh = false; refreshGreeting(force = true) }
    }

    fun clearItems() {
        clearVideos()
        pan.clear()
        tg.clear()
        fresh = false
        refreshGreeting(force = true)
    }

    /** 点了「解析新链接」：回到首页（问候语）。之前的结果先留着，首页上可以点回去；在首页解析新链接时才清掉。 */
    var fresh by mutableStateOf(false)
        private set

    fun newSession() {
        if (items.isNotEmpty() || pan.shares.isNotEmpty() || tg.shares.isNotEmpty()) fresh = true
        refreshGreeting(force = true)
    }

    fun backToResults() { fresh = false }
    fun openKept() {
        fresh = false
        kept.open()
    }

    /** 正在看解析结果，不是首页的问候语 */
    val showingResults get() = !fresh && (items.isNotEmpty() || pan.shares.isNotEmpty() || tg.shares.isNotEmpty())

    // ------------------------------------------------------------ 合集 / 选集

    /** 列表卡片的「选择视频」：再打开一次选集。重新解析没成的，接着用原来读到的 */
    fun openList(item: VideoItem) {
        val sheet = item.sheet ?: return
        item.state = "list"
        episodeSheet = sheet
        if (sheet.isPixiv && sheet.source.isEmpty()) {
            sheet.sources.firstOrNull { !it.key.endsWith(":private") }?.let { switchSource(sheet, it.key) }
        }
    }

    fun openCollection(item: VideoItem) {
        if (loadingEpisodes) return
        val key = item.key
        if (!PyBridge.retain(key)) return
        loadingEpisodes = true
        val slow = viewModelScope.launch {
            if (item.collection?.count != -1) delay(500)        // 早先解析的，要去看看有没有新的几集：平时一下就好，慢了才说
            toast("正在获取视频列表…")
        }
        viewModelScope.launch(Dispatchers.IO) {
            val r = runCatching { PyBridge.collectionEntries(key) }.getOrElse { JSONObject().put("error", it.message) }
            withContext(Dispatchers.Main) {
                slow.cancel()
                loadingEpisodes = false
                if (item !in items || item.key != key) return@withContext           // 读的时候卡片移除了、又重新解析了：不再弹出来
                val site = verifySite("", r.optString("site"))
                if (site != null) stuckCard = StuckCard(item, site, "选集没有读出来", r.getString("error"), r.optString("page")) { openCollection(item) }
                else if (r.has("error")) toast("获取列表失败：${r.optString("error")}") else {
                    episodeSheet = sheetOf(r)
                    if (item.collection?.count == -1) kept.again(item)       // 点开才去读的：读好了一起留着
                }
            }
        }.invokeOnCompletion { PyBridge.release(key) }
    }

    private fun updateListInfo(sheet: EpisodeSheet) {
        items.firstOrNull { it.sheet === sheet }?.listInfo = sheet.summary()
    }

    private val favoriteRequest = FavoriteRequest()

    internal fun closeDouyinFavorites() {
        favoriteRequest.invalidate()
        if (episodeSheet?.myDouyin == true) episodeSheet = null
    }

    private fun invalidateListLogin(sheet: EpisodeSheet, result: JSONObject): Boolean {
        if (!result.optBoolean("login_changed")) return false
        when {
            sheet.isPixiv -> clearPixivResults()
            sheet.myDouyin -> closeDouyinFavorites()
            else -> return false
        }
        toast(result.optString("error"))
        return true
    }

    /** 选集面板里换来源。视频和图文分别记进度，关闭后过期的请求不能覆盖重开的列表。 */
    fun switchSource(sheet: EpisodeSheet, key: String) {
        if (episodeSheet !== sheet || sheet.switching || key == sheet.source || sheet.key.isEmpty()) return
        sheet.stopReading()
        sheet.postMessage = ""
        if (!sheet.myDouyin && sheet.restorePosts(key)) {
            updateListInfo(sheet)
            return
        }
        val token = Any()
        sheet.loading = token
        val resume = sheet.myDouyin && key in sheet.pages
        viewModelScope.launch(Dispatchers.IO) {
            val r = runCatching {
                if (resume) PyBridge.verifyDouyinFavorites(sheet.key) else PyBridge.collectionSwitch(sheet.key, key)
            }.getOrElse { JSONObject().put("error", "暂时无法读取这个列表，请重试") }
            withContext(Dispatchers.Main) {
                if (episodeSheet !== sheet || sheet.loading !== token) return@withContext
                sheet.loading = null
                if (invalidateListLogin(sheet, r)) return@withContext
                if (r.has("error")) { toast("读取列表失败：${r.optString("error")}"); return@withContext }
                if (resume) {
                    if (r.optBoolean("ok")) sheet.restorePosts(key) else closeDouyinFavorites()
                    return@withContext
                }
                if (sheet.isProfile) r.optJSONArray("resolved")?.let {
                    val sources = PyBridge.acceptSources(sheet.key, key, it)
                    if (sources.isNotEmpty()) sheet.sources = sources
                }
                sheet.selectSource(key, episodesOf(r.optJSONArray("entries") ?: JSONArray()), r.optJSONObject("posts"))
                sheet.note = r.optString("note")
                updateListInfo(sheet)
            }
        }
    }

    /** 一次只读一页。离开选集、换来源或停止后，正在返回的这一页不再写入。 */
    internal fun readPosts(sheet: EpisodeSheet, mode: PostReadMode) {
        if (episodeSheet !== sheet || sheet.reader != null || sheet.switching || !sheet.isPosts) return
        if (mode == PostReadMode.QUICK && !sheet.isKuaishouSeries) return
        val started = SystemClock.elapsedRealtime()
        val source = sheet.source
        var seriesChanged = false
        sheet.postMessage = ""
        val job = viewModelScope.launch(start = kotlinx.coroutines.CoroutineStart.LAZY) {
            try {
                do {
                    val cursor = sheet.posts ?: break
                    if (cursor.optInt("next") <= 0) break
                    val rows = sheet.episodes
                    val (result, more) = withContext(Dispatchers.IO) {
                        val r = PyBridge.collectionMore(sheet.key, source, cursor.toString(), rows.joinToString("\n") { it.seenKey })
                        r to (r.optJSONArray("entries")?.let { episodesOf(it, rows.size) } ?: emptyList())
                    }
                    if (episodeSheet !== sheet || sheet.source != source || sheet.reader !== coroutineContext[kotlinx.coroutines.Job]) break
                    if (invalidateListLogin(sheet, result)) break
                    if (result.has("error")) {
                        sheet.postMessage = result.optString("error")
                        if (sheet.isKuaishouSeries && sheet.postMessage.isBlank()) sheet.postMessage = "读取失败，请重试"
                        break
                    }
                    val state = result.getJSONObject("posts")
                    if (sheet.isProfile) (state.remove("sources") as? JSONArray)?.takeIf { it.length() > 0 }?.let {
                        val found = PyBridge.acceptSources(sheet.key, source, it)
                        if (found.isNotEmpty()) sheet.sources = found
                    }
                    if (sheet.isKuaishouSeries) {
                        val previous = cursor.getInt("next")
                        val accepted = sheet.acceptSeriesPage(previous, state) {
                            PyBridge.acceptSeriesPage(sheet.key, source, previous, result)
                        }
                        if (!accepted) break
                        if (!sheet.isProfile) seriesChanged = true
                    }
                    if (sheet.isKuaishou) sheet.note = state.optString("note")
                    sheet.episodes = rows + more
                    sheet.posts = state
                    updateListInfo(sheet)
                    if (mode == PostReadMode.PAGE || state.optInt("next") == 0 || (sheet.isOpus && more.isEmpty())) break
                    if (sheet.pauseQuickSearch(mode, SystemClock.elapsedRealtime() - started)) break
                    if ((sheet.isKuaishou || sheet.isDouyin) && state.optInt("next") <= cursor.optInt("next")) break
                    // Pixiv 的某页可能全是同一系列的后续章节。只要翻页位置向前就继续。
                    if (sheet.isPixiv && state.optInt("offset") <= cursor.optInt("offset")) break
                    delay(sheet.postDelayMillis)
                } while (true)
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (_: Exception) {
                sheet.postMessage = "读取失败，请重试"
            } finally {
                if (sheet.reader === coroutineContext[kotlinx.coroutines.Job]) sheet.reader = null
                if (seriesChanged) items.firstOrNull { it.key == sheet.key }?.let { kept.again(it) }
            }
        }
        sheet.reader = job
        job.start()
    }

    fun importKsCatalog(uri: Uri) {
        if (loadingEpisodes || episodeSheet != null) return
        loadingEpisodes = true
        viewModelScope.launch(Dispatchers.IO) {
            if (!awaitReady { loadingEpisodes = false }) return@launch
            val r = runCatching {
                require(uri.scheme == "content")
                val text = getApplication<Application>().contentResolver.openInputStream(uri)!!.use(::readSharedText)
                PyBridge.importKsCatalog(text)
            }.getOrElse { JSONObject().put("error", "无法读取快手选集清单，请选择有效的文本文件") }
            try {
                withContext(Dispatchers.Main) {
                    loadingEpisodes = false
                    val list = r.optJSONObject("playlist")
                    if (list == null) toast(r.optString("error"))
                    else if (episodeSheet == null) episodeSheet = sheetOf(list)
                }
            } finally {
                PyBridge.releaseParsed(r)
            }
        }
    }

    fun openFavorites(douyin: Boolean) {
        if (loadingEpisodes) return
        loadingEpisodes = true
        val token = if (douyin) favoriteRequest.begin() else null
        toast(if (douyin) "正在读取我的抖音收藏夹…" else "正在读取 B站 收藏夹…")
        viewModelScope.launch(Dispatchers.IO) {
            if (!awaitReady { loadingEpisodes = false }) return@launch
            val r = runCatching { if (douyin) PyBridge.douyinFavorites() else PyBridge.biliFavorites() }
                .getOrElse { JSONObject().put("error", "请检查网站登录后重试") }
            try {
                withContext(Dispatchers.Main) {
                    loadingEpisodes = false
                    if (token != null && !favoriteRequest.isCurrent(token)) return@withContext
                    val p = r.optJSONObject("playlist")
                    if (p == null) toast("读取收藏夹失败：${r.optString("error")}") else episodeSheet = sheetOf(p)
                }
            } finally {
                PyBridge.releaseParsed(r)
            }
        }
    }

    fun addEpisodes(selected: List<Episode>, autoDownload: Boolean, res: Int) {
        val sheet = episodeSheet ?: return
        if (sheet.switching || selected.isEmpty() || selected.any { it.off }) return
        fun submit(ticket: String) {
            episodeSheet = null
            submitUrls(selected.map { it.url }, fromCollection = true, autoRes = if (autoDownload) res else null,
                episodes = selected.associateBy { it.url }, privatePick = ticket,
                note = paidPart(sheet.episodes).let { if (it.isEmpty()) "" else "。${it}是付费内容，跳过了" })
        }
        if (!sheet.isPrivatePixiv && !sheet.myDouyin) {
            if (selected.none { it.privatePixiv }) submit("")
            return
        }
        if (sheet.isPrivatePixiv && !sheet.canSubmitPrivate(selected)) return
        sheet.stopReading()
        val token = Any()
        val source = sheet.source
        sheet.loading = token
        viewModelScope.launch(Dispatchers.IO) {
            val result = runCatching {
                if (sheet.myDouyin) PyBridge.verifyDouyinFavorites(sheet.key) else PyBridge.verifyPrivatePixiv(sheet.key, source)
            }.getOrElse { JSONObject().put("error", "未能确认登录账号，请重试") }
            withContext(Dispatchers.Main) {
                if (episodeSheet !== sheet || sheet.loading !== token) return@withContext
                sheet.loading = null
                if (sheet.myDouyin) {
                    if (result.optBoolean("ok") && sheet.source == source && selected.none { it.privatePixiv }) {
                        submit("")
                    } else {
                        episodeSheet = null
                        toast(result.optString("error", "抖音登录已变化，请重新打开收藏夹"))
                    }
                    return@withContext
                }
                if (invalidateListLogin(sheet, result)) return@withContext
                val ticket = result.optString("ticket")
                if (result.has("error") || ticket.isBlank() || sheet.source != source || !sheet.canSubmitPrivate(selected)) {
                    toast(result.optString("error", "私密收藏已变化，请重新选择"))
                    return@withContext
                }
                submit(ticket)
            }
        }
    }

    // ------------------------------------------------------------ 下载

    fun download(item: VideoItem) {
        if (item.state != "ok") return
        if (ksService.busy(item)) return toast("正在补全实况，请稍后再下载")
        item.gallerySelectionError().takeIf { it.isNotEmpty() }?.let { return toast(it) }
        val tag = effectiveTag(item)
        // 下载过：先问一下（图文只选了几张时不问：用户就是要补下这几张）
        val hit = if (item.pick != null && item.gallery.isNotEmpty()) null else item.history.firstOrNull { it.quality == tag }
        if (hit != null) { duplicate = item to hit; return }
        if (!startDownload(item)) { toast("未重复添加，请查看下载列表"); return }
        toast(if (DownloadRepo.willBurn(item, item.selected)) "✓ 已加入下载，下载完会生成弹幕版，进度在通知栏"
              else "✓ 已加入下载，可以切到别的 App，进度在通知栏")
        maybeAskBattery()
    }

    /** 只下载 [from, to) 秒这一段 */
    fun downloadClip(item: VideoItem, from: Double, to: Double) {
        item.clip = from to to
        if (!DownloadRepo.enqueue(item, item.selected, from to to)) { toast("未重复添加，请查看下载列表"); return }
        toast("✓ 已加入下载：${Clip.clock(from)} ～ ${Clip.clock(to)}")
        maybeAskBattery()
    }

    /** 全部下载：按每张卡片选好的清晰度，跳过已经在下载或下载过的 */
    fun downloadAll() {
        if (ksService.pending(items) > 0) return toast("还有作品正在补全实况，请稍后再全部下载")
        var n = 0
        var skipped = 0
        var noLive = 0
        // 网盘分享：还没下载过、不用先登录的，按勾选的文件下载
        pan.shares.filter { it.readyForBatch }
            .forEach { pan.download(it); n++ }
        // Telegram 频道：按勾选的文件下载（已经点过下载的不重复）
        tg.shares.filter { it.readyForBatch }
            .forEach { tg.download(it); n++ }
        items.filter { it.state == "ok" }.forEach { item ->
            val busy = tasks.any { it.coversBatch(item) }
            when {
                busy -> {}
                item.gallerySelectionError().isNotEmpty() -> noLive++
                item.history.any { it.quality == effectiveTag(item) } -> skipped++
                else -> if (startDownload(item)) n++
            }
        }
        val message = when {
            n > 0 -> "✓ 已加入 $n 个下载" + if (skipped > 0) "，跳过 $skipped 个下载过的" else ""
            noLive > 0 -> "没有可下载的结果"
            skipped > 0 -> "这 $skipped 个作品都下载过了（单独点「下载」可以重新下载）"
            pan.shares.any { it.state == "list" && (it.note.isNotEmpty() || it.stageBlocked) } -> "请先按网盘卡片上的提示登录"
            else -> "没有可下载的结果"
        }
        toast(message + if (noLive > 0) "。另有 $noLive 个图集的所选页没有实况视频，已跳过" else "")
        if (n > 0) maybeAskBattery()
    }

    /** 历史记录里的清晰度：弹幕版带后缀，和原视频分开判断「下载过没有」 */
    fun effectiveTag(item: VideoItem): String =
        item.options[item.selected].tag + if (DownloadRepo.willBurn(item, item.selected)) DownloadTask.DANMAKU_SUFFIX else ""

    fun startDownload(item: VideoItem): Boolean {
        if (ksService.busy(item) || item.gallerySelectionError().isNotEmpty()) return false
        item.autoRes = null         // 等着查更清楚的，用户说就下现在这个：查到了也不再自动下
        item.held = false
        return DownloadRepo.enqueue(item, item.selected)
    }

    fun retry(task: DownloadTask) = DownloadRepo.retry(task)
    fun cancel(task: DownloadTask) = DownloadRepo.cancel(task)
    fun removeTask(task: DownloadTask) = DownloadRepo.remove(task)

    private fun onDownloaded(task: DownloadTask) {
        val uri = task.savedUri?.toString() ?: return
        val q = showTag(task.savedTag) + if (task.burned) DownloadTask.DANMAKU_SUFFIX else ""
        // 第一次下到字幕：说一下怎么显示，以后不再提（每次都提醒会烦人）
        if (task.subCount > 0 && !prefs.getBoolean("sub_hint_shown", false)) {
            prefs.edit().putBoolean("sub_hint_shown", true).apply()
            task.subHint = true
        }
        items.filter {
            if (task.videoKey.isNotEmpty()) it.videoKey == task.videoKey
            else task.source.isNotEmpty() && VideoJob.source(it.videoKey, task.option.choice) == task.source
        }.forEach { item ->
            if (item.follow(task)) kept.again(item)
            val hit = HistoryHit(q, uri, System.currentTimeMillis() / 1000.0, task.historyId)
            item.history = listOf(hit) + item.history.filter { it.quality != q }
        }
        loadHistory()
    }

    /** 网盘分享、网盘下载、网盘账号（引擎在这里启动） */
    val pan = PanModel(this, app)
    val tg = TgModel(this, app)            // Telegram 频道 / 群组（和网盘共用引擎）
    init { pan.reconnect() }

    /** 让界面回到首页（停在别的页面时从别的 App 分享链接过来、从设置里选好「我的 Telegram 对话」之后）。界面切过去后改回 false */
    var homeRequest by mutableStateOf(false)
    /** 打开本 App 的那个分享已经处理过了 */
    var shareTaken = false

    /** 从「我的 Telegram 对话」里选的：放进首页（和粘贴链接一样） */
    fun openTelegramLinks(links: List<org.json.JSONObject>) {
        if (fresh) {
            clearVideos()
            pan.clear()
            tg.clear()
            fresh = false
        }
        val batch = ++batchNo
        val n = tg.addLinks(links, batch)
        showBatch(batch) { c -> c is TgShare && links.any { TgModel.linkKey(it) == c.key } }
        homeRequest = true
        if (n == 0) toast("已经在解析列表里了")
    }

    private val commentModel = CommentModel(this)
    var commentJob by commentModel::commentJob
        private set
    var ytApiKey by commentModel::ytApiKey
        private set
    fun changeYtApiKey(key: String) = commentModel.changeYtApiKey(key)
    fun commentOptsFor(job: CommentJob) = commentModel.optsFor(job)
    fun openComments(url: String, title: String, count: Int = 0) = commentModel.openComments(url, title, count)
    fun closeComments() = commentModel.closeComments()
    fun stopComments(job: CommentJob) = commentModel.stopComments(job)
    fun startComments(job: CommentJob, opts: CommentOpts) = commentModel.startComments(job, opts)

}
