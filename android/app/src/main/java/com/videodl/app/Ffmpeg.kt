package com.videodl.app

import android.content.Context
import android.util.Log
import java.io.File
import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit

/**
 * 随包的 FFmpeg（libffmpeg.so，其实是个可执行文件，和网盘引擎一样装在 nativeLibraryDir；怎么编的见 tools/android_ffmpeg）。
 * 只用来换封装，不重新编码：把 HLS 下到的 TS 装成 MP4、把分开下载的画面和声音合成一个文件、从视频里取出声音。
 *
 * 系统的 MediaExtractor 每取一帧都要跨进程问一次，两小时 2.7 GB 的视频转一遍要六七分钟；FFmpeg 在自己的进程里读写，十几秒。
 *
 * 它办不成（安装包里没有这个文件、格式不认识、中途出错）就返回 false，调用的地方（[Muxer]）改用系统的办法，和以前一样。
 */
object Ffmpeg {
    private const val TAG = "videodl"
    @Volatile private var exe: File? = null

    fun attach(ctx: Context) {
        exe = File(ctx.applicationInfo.nativeLibraryDir, "libffmpeg.so").takeIf { it.isFile }
    }

    /** 画面和声音各一个文件，合成一个。webm：VP9 + Opus 装成 WebM */
    fun merge(video: File, audio: File, out: File, webm: Boolean, isCancelled: () -> Boolean): Boolean {
        val codec = videoCodec(video) ?: return false
        return run(listOf("-i", video.path, "-i", audio.path, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy") +
            container(codec, webm), out, isCancelled)
    }

    /** 一个文件里的画面和声音原样装进 MP4（没有声音也行）。audioOnly：只要声音，装成 M4A */
    fun remux(input: File, out: File, audioOnly: Boolean, isCancelled: () -> Boolean): Boolean {
        val streams = probe(input) ?: return false
        if (audioOnly) {
            // 只取 AAC：别的声音装进 M4A 不少手机放不了，交给系统的办法去说「暂不支持」
            if (audioCodec(streams) != "aac") return false
            return run(listOf("-i", input.path, "-vn", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", "-f", "ipod"),
                out, isCancelled)
        }
        val codec = videoCodec(streams) ?: return false
        return run(listOf("-i", input.path, "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy") + container(codec, false),
            out, isCancelled)
    }

    /**
     * faststart：索引放到文件开头，传到别处边下边放、相册里生成缩略图都不用先读到文件末尾。
     * H.265 标成 hvc1：系统的 MediaMuxer 一直是这么标的，苹果的设备和一些播放器只认这个，不认 FFmpeg 默认的 hev1。
     */
    private fun container(videoCodec: String, webm: Boolean) =
        if (webm) listOf("-f", "webm")
        else (if (videoCodec == "hevc") listOf("-tag:v", "hvc1") else emptyList()) + listOf("-movflags", "+faststart", "-f", "mp4")

    private fun videoCodec(file: File) = probe(file)?.let(::videoCodec)

    /** [probe] 的结果里第一条画面是什么编码（h264、hevc、vp9…）；没有画面是 null */
    internal fun videoCodec(streams: String) = Regex("""Stream #0:\d+[^\n]*?: Video: (\w+)""").find(streams)?.groupValues?.get(1)

    internal fun audioCodec(streams: String) = Regex("""Stream #0:\d+[^\n]*?: Audio: (\w+)""").find(streams)?.groupValues?.get(1)

    /** FFmpeg 认出来的各条轨道（它打印的原话）；用不了 FFmpeg 或者它不认识这个文件是 null */
    private fun probe(file: File): String? {
        val bin = exe ?: return null
        return runCatching {
            val p = ProcessBuilder(bin.path, "-hide_banner", "-nostdin", "-i", file.path).redirectErrorStream(true).start()
            try {
                val text = p.inputStream.bufferedReader().use { it.readText() }       // 没给输出文件：打印完轨道就退出
                p.waitFor()
                text.takeIf { "Stream #0:" in it }
            } finally {
                p.destroy()
            }
        }.onFailure { Log.w(TAG, "FFmpeg 启动不了", it) }.getOrNull()
    }

    /** 办成了返回 true。没办成：删掉写了一半的 [out]，返回 false。取消：抛 CancellationException（[out] 由调用方删掉） */
    private fun run(args: List<String>, out: File, isCancelled: () -> Boolean): Boolean {
        val bin = exe ?: return false
        val log = File(out.path + ".fflog")          // 它说的话存到文件里：不及时读走的话，话一多它会卡住等
        val began = System.currentTimeMillis()
        val proc = try {
            ProcessBuilder(listOf(bin.path, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-y") + args + out.path)
                .redirectErrorStream(true).redirectOutput(log).start()
        } catch (e: Exception) {
            Log.w(TAG, "FFmpeg 启动不了", e)
            log.delete()
            return false
        }
        try {
            while (!proc.waitFor(200, TimeUnit.MILLISECONDS)) {
                if (isCancelled()) throw CancellationException("已取消")
            }
            if (isCancelled()) throw CancellationException("已取消")
            val ok = proc.exitValue() == 0 && out.length() > 0
            if (!ok) {
                Log.w(TAG, "FFmpeg 没办成（${proc.exitValue()}），改用系统的办法：" + runCatching { log.readText().takeLast(600) }.getOrDefault(""))
                out.delete()
            } else {
                Log.i(TAG, "FFmpeg 换封装 ${out.length() shr 20} MB，用时 ${System.currentTimeMillis() - began} 毫秒")
            }
            return ok
        } finally {
            if (proc.isAlive) {              // 取消了，或者等的时候线程被打断
                proc.destroyForcibly()
                runCatching { proc.waitFor(5, TimeUnit.SECONDS) }
            }
            log.delete()
        }
    }
}
