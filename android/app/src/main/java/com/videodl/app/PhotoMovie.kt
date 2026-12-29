package com.videodl.app

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.ColorSpace
import android.graphics.ImageDecoder
import android.graphics.Paint
import android.graphics.Rect
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMuxer
import java.io.File
import java.nio.ByteBuffer
import java.util.concurrent.CancellationException
import kotlin.math.roundToInt

/** 快手有些作品只有一张照片和一段 AAC。照片只解码、转色一次，音频原样封进 MP4。 */
object PhotoMovie {
    private const val AVC = MediaFormat.MIMETYPE_VIDEO_AVC
    private const val FPS = 4
    private const val YUV = MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible

    /** 在工作线程调用。[out] 是这次任务自己的临时文件。 */
    fun make(image: File, audio: File, out: File, isCancelled: () -> Boolean, onProgress: (Float) -> Unit) {
        cancelIfNeeded(isCancelled)
        check(image.isFile && image.length() > 0) { "合成视频的图片没有下载完整" }
        check(audio.isFile && audio.length() > 0) { "合成视频的音频没有下载完整" }
        val empty = try {
            if (out.exists()) out.isFile && out.length() == 0L else out.createNewFile()
        } catch (e: java.io.IOException) {
            throw IllegalStateException("无法创建视频文件，请检查可用空间", e)
        }
        check(empty) { "无法创建视频文件，已有文件未覆盖" }
        var success = false
        try {
            val duration = duration(audio, isCancelled)
            cancelIfNeeded(isCancelled)
            val picture = try {
                // ImageDecoder 按 EXIF 自动处理旋转和镜像。先按目标尺寸解码，避免在手机上展开整张大图。
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(image)) { decoder, info, _ ->
                    val (w, h) = fit(info.size.width, info.size.height, 1920, 1080)
                    decoder.setTargetSize(w, h)
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                    decoder.setTargetColorSpace(ColorSpace.get(ColorSpace.Named.SRGB))
                }
            } catch (e: Exception) {
                throw IllegalStateException("读不出图片，请重新下载", e)
            }
            try {
                var last: Exception? = null
                var progress = -1f
                for (plan in plans(picture.width, picture.height)) {
                    cancelIfNeeded(isCancelled)
                    try {
                        encode(plan, picture, audio, duration, out, isCancelled) { value ->
                            if (value - progress >= .01f) {
                                progress = value
                                onProgress(value)
                            }
                        }
                        cancelIfNeeded(isCancelled)
                        check(out.length() > 0)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        // 有的硬件声称支持，配置或送帧时才报错。释放以后换系统软件编码器或较小尺寸。
                        last = e
                        continue
                    }
                    onProgress(1f)
                    success = true
                    return
                }
                cancelIfNeeded(isCancelled)
                throw IllegalStateException(if (last == null) "手机没有可用的 H.264 视频编码器"
                    else "图片合成视频失败，请检查可用空间或稍后重试", last)
            } finally {
                picture.recycle()
            }
        } finally {
            if (!success) out.delete()
        }
    }

    private fun cancelIfNeeded(cancelled: () -> Boolean) {
        if (cancelled() || Thread.currentThread().isInterrupted) throw CancellationException("已取消")
    }

    /** 长短边分别受限，竖图不横放，不把小图硬拉到 1080p。 */
    internal fun fit(w: Int, h: Int, long: Int, short: Int): Pair<Int, Int> {
        require(w > 0 && h > 0)
        val k = minOf(1.0, long.toDouble() / maxOf(w, h), short.toDouble() / minOf(w, h))
        return maxOf(1, (w * k).roundToInt()) to maxOf(1, (h * k).roundToInt())
    }

    private data class Plan(val codec: String, val w: Int, val h: Int, val bitrate: Int)

    private fun plans(width: Int, height: Int): List<Plan> {
        val codecs = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.filter {
            it.isEncoder && !it.isAlias && it.supportedTypes.any { type -> type.equals(AVC, true) }
        }.sortedByDescending { it.isHardwareAccelerated }
        val plans = linkedSetOf<Plan>()
        for ((long, short) in listOf(1920 to 1080, 1280 to 720, 854 to 480)) {
            val (w, h) = fit(width, height, long, short)
            for (codec in codecs) {
                val caps = runCatching { codec.getCapabilitiesForType(AVC) }.getOrNull() ?: continue
                if (YUV !in caps.colorFormats) continue
                val vc = caps.videoCapabilities ?: continue
                fun align(n: Int, step: Int, min: Int) = (n.coerceAtLeast(maxOf(min, 128)) + step - 1) / step * step
                val x = align(w, maxOf(2, vc.widthAlignment), vc.supportedWidths.lower)
                val y = align(h, maxOf(2, vc.heightAlignment), vc.supportedHeights.lower)
                if (vc.isSizeSupported(x, y)) plans.add(Plan(codec.name, x, y, vc.bitrateRange.clamp((x * y).coerceAtLeast(256_000))))
            }
        }
        return plans.toList()
    }

    private inline fun <T> withAudio(file: File, block: (MediaExtractor, MediaFormat) -> T): T {
        val ex = MediaExtractor()
        try {
            ex.setDataSource(file.absolutePath)
            for (i in 0 until ex.trackCount) {
                val format = ex.getTrackFormat(i)
                if (format.getString(MediaFormat.KEY_MIME) != MediaFormat.MIMETYPE_AUDIO_AAC) continue
                ex.selectTrack(i)
                return block(ex, format)
            }
            error("没有 AAC 音轨")
        } finally {
            ex.release()
        }
    }

    /** 先核对真实音轨范围，避免音频下载不完整、容器时长异常时生成大段静音。 */
    private fun duration(audio: File, cancelled: () -> Boolean): Long = try {
        withAudio(audio) { ex, format ->
            val frame = 1024_000_000L / format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            val first = ex.sampleTime
            var previous = first
            var lastStep = frame
            check(ex.sampleTrackIndex >= 0)
            do {
                cancelIfNeeded(cancelled)
                check(ex.sampleSize in 1L..262144L && ex.sampleFlags and MediaExtractor.SAMPLE_FLAG_ENCRYPTED == 0)
                val at = ex.sampleTime
                if (at > previous) lastStep = at - previous
                check(at >= previous && lastStep <= 1_000_000L)
                previous = at
            } while (ex.advance())
            val actual = previous - first + lastStep
            val reported = if (format.containsKey(MediaFormat.KEY_DURATION)) format.getLong(MediaFormat.KEY_DURATION) else 0L
            check(actual > 0 && reported <= actual + maxOf(100_000L, lastStep * 2))
            if (reported > previous - first) reported else actual
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        throw IllegalStateException("读不出完整的 AAC 音轨，请重新下载", e)
    }

    /** 最后一帧和其他帧等长，避免短音轨向上取整、多出一截静音。 */
    internal class Timeline(val durationUs: Long) {
        val frames = maxOf(2L, (durationUs * FPS + 999_999) / 1_000_000)
        fun at(index: Long) = index * durationUs / frames
    }

    private fun encode(plan: Plan, picture: Bitmap, audio: File, duration: Long, out: File,
                       cancelled: () -> Boolean, progress: (Float) -> Unit) {
        val (name, w, h, bitrate) = plan
        val frame = photoFrame(picture, w, h, cancelled)
        val codec = MediaCodec.createByCodecName(name)
        try {
            val fmt = MediaFormat.createVideoFormat(AVC, w, h).apply {
                setInteger(MediaFormat.KEY_COLOR_FORMAT, YUV)
                setInteger(MediaFormat.KEY_COLOR_STANDARD, MediaFormat.COLOR_STANDARD_BT601_NTSC)
                setInteger(MediaFormat.KEY_COLOR_RANGE, MediaFormat.COLOR_RANGE_LIMITED)
                setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
                setInteger(MediaFormat.KEY_FRAME_RATE, FPS)
                setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 8)
            }
            codec.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()
            withAudio(audio) { ex, format ->
                val muxer = MediaMuxer(out.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
                try {
                    write(codec, muxer, ex, format, frame, w, h, Timeline(duration), cancelled, progress)
                    muxer.stop()
                } finally {
                    runCatching { muxer.release() }
                }
            }
        } finally {
            runCatching { codec.stop() }
            codec.release()
        }
    }

    private fun write(codec: MediaCodec, mux: MediaMuxer, ex: MediaExtractor, format: MediaFormat,
                      frame: ByteArray, w: Int, h: Int, clock: Timeline, cancelled: () -> Boolean, progress: (Float) -> Unit) {
        val audioTrack = mux.addTrack(format)
        val audioBuffer = ByteBuffer.allocateDirect(262144)
        val audioInfo = MediaCodec.BufferInfo()
        val start = ex.sampleTime
        fun audioUntil(limit: Long) {
            while (ex.sampleTrackIndex >= 0 && ex.sampleTime - start <= limit) {
                cancelIfNeeded(cancelled)
                audioBuffer.clear()
                val size = ex.readSampleData(audioBuffer, 0)
                check(size > 0 && size.toLong() == ex.sampleSize)
                audioInfo.set(0, size, ex.sampleTime - start, MediaCodec.BUFFER_FLAG_KEY_FRAME)
                mux.writeSampleData(audioTrack, audioBuffer, audioInfo)
                if (!ex.advance()) break
            }
        }
        var videoTrack = -1
        val info = MediaCodec.BufferInfo()
        var offered = 0L
        var written = 0L
        var last = System.nanoTime()
        while (true) {
            cancelIfNeeded(cancelled)
            check(System.nanoTime() - last < 12_000_000_000L) { "等待视频编码器超时" }
            if (offered <= clock.frames) {
                val slot = codec.dequeueInputBuffer(5_000)
                if (slot >= 0) {
                    if (offered == clock.frames) {
                        codec.queueInputBuffer(slot, 0, 0, clock.durationUs, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                    } else {
                        val image = checkNotNull(codec.getInputImage(slot))
                        for ((i, plane) in image.planes.withIndex()) {
                            val offset = if (i == 0) 0 else w * h + (i - 1) * (w * h / 4)
                            val factor = if (i == 0) 1 else 2
                            putPlane(plane.buffer, plane.rowStride, plane.pixelStride, frame, offset, w / factor, h / factor)
                        }
                        codec.queueInputBuffer(slot, 0, frame.size, clock.at(offered), 0)
                        progress(offered.toFloat() / clock.frames)
                    }
                    offered++
                    last = System.nanoTime()
                }
            }
            val slot = codec.dequeueOutputBuffer(info, 5_000)
            if (slot == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                videoTrack = mux.addTrack(codec.outputFormat)
                mux.start()
            } else if (slot >= 0) {
                val finished = info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0
                try {
                    if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0) {
                        check(videoTrack >= 0 && written < clock.frames)
                        info.flags = info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME
                        info.presentationTimeUs = clock.at(written++)
                        audioUntil(info.presentationTimeUs)
                        mux.writeSampleData(videoTrack, checkNotNull(codec.getOutputBuffer(slot)), info)
                    }
                } finally {
                    codec.releaseOutputBuffer(slot, false)
                }
                last = System.nanoTime()
                if (finished) break
            }
        }
        check(written == clock.frames)
        audioUntil(Long.MAX_VALUE)
        check(audioInfo.size > 0)
        // MP4 封装器用空的 EOS 样本指定最后一帧的结束时间。
        info.set(0, 0, clock.durationUs, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
        mux.writeSampleData(videoTrack, audioBuffer, info)
        mux.writeSampleData(audioTrack, audioBuffer, info)
    }

    private fun photoFrame(photo: Bitmap, w: Int, h: Int, cancelled: () -> Boolean): ByteArray {
        val scale = minOf(w.toDouble() / photo.width, h.toDouble() / photo.height, 1.0)
        val dw = maxOf(1, (photo.width * scale).roundToInt())
        val dh = maxOf(1, (photo.height * scale).roundToInt())
        val x = (w - dw) / 2
        val y = (h - dh) / 2
        val pixels = IntArray(w * h)
        if (w == photo.width && h == photo.height && !photo.hasAlpha()) {
            photo.getPixels(pixels, 0, w, 0, 0, w, h)
            return yuv420(pixels, w, h, cancelled)
        }
        val canvas = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        try {
            Canvas(canvas).apply {
                drawColor(android.graphics.Color.BLACK)
                drawBitmap(photo, null, Rect(x, y, x + dw, y + dh), Paint(Paint.FILTER_BITMAP_FLAG))
            }
            canvas.getPixels(pixels, 0, w, 0, 0, w, h)
        } finally {
            canvas.recycle()
        }
        return yuv420(pixels, w, h, cancelled)
    }

    /** BT.601 有限范围：每个像素保留亮度，2×2 块的平均颜色生成色度。 */
    internal fun yuv420(pixels: IntArray, w: Int, h: Int, cancelled: () -> Boolean): ByteArray {
        val n = w * h
        val bytes = ByteArray(n * 3 / 2)
        var uv = n
        for (y in 0 until h step 2) {
            cancelIfNeeded(cancelled)
            for (x in 0 until w step 2) {
                var red = 0
                var green = 0
                var blue = 0
                for (j in 0..1) for (i in 0..1) {
                    val k = (y + j) * w + x + i
                    val rgb = pixels[k]
                    val r = rgb shr 16 and 255
                    val g = rgb shr 8 and 255
                    val b = rgb and 255
                    red += r
                    green += g
                    blue += b
                    bytes[k] = (16 + ((66 * r + 129 * g + 25 * b + 128) shr 8)).toByte()
                }
                bytes[uv] = (128 + ((-38 * red - 74 * green + 112 * blue + 512) shr 10)).toByte()
                bytes[uv + n / 4] = (128 + ((112 * red - 94 * green - 18 * blue + 512) shr 10)).toByte()
                uv++
            }
        }
        return bytes
    }

    /** 厂商可能分平面、交错存放 UV，行尾也可能补齐。按系统返回的步长写，不能假设全是 NV12。 */
    internal fun putPlane(buffer: ByteBuffer, stride: Int, pixel: Int, src: ByteArray, offset: Int, w: Int, h: Int) {
        val base = buffer.position()
        if (stride == w && pixel == 1) {
            buffer.put(src, offset, w * h)
            return
        }
        for (y in 0 until h) {
            val at = base + y * stride
            val start = offset + y * w
            if (pixel == 1) {
                buffer.position(at)
                buffer.put(src, start, w)
            } else for (x in 0 until w) buffer.put(at + x * pixel, src[start + x])
        }
    }
}
