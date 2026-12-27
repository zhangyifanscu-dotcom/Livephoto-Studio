package com.livephoto.studio

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import androidx.exifinterface.media.ExifInterface
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

enum class Aspect(val title: String, val ratio: Float?) {
    ORIGINAL("原比例", null), THREE_FOUR("3:4", 3f/4), SQUARE("1:1", 1f),
    FOUR_FIVE("4:5", 4f/5), VERTICAL("9:16", 9f/16)
}

enum class Quality(val title: String, val limit: Int, val bitrate: Int) {
    HIGH("高质量", 3840, 32_000_000), BALANCED("均衡", 2560, 15_000_000),
    COMPAT("兼容优先", 1920, 8_000_000)
}

data class Dimensions(val width: Int, val height: Int) {
    val ratio get() = width.toFloat() / height

    fun crop(aspect: Aspect, limit: Int): Dimensions {
        val r = aspect.ratio ?: ratio
        val w = min(width.toFloat(), height * r)
        val h = min(height.toFloat(), width / r)
        val scale = min(1f, limit / max(w, h))
        fun even(value: Float) = (value * scale / 2).roundToInt().coerceAtLeast(1) * 2
        return Dimensions(even(w), even(h))
    }

    // Fit the complete encoder surface within the preset, including the 1080px reverse limit.
    fun videoLayout(aspect: Aspect, limit: Int, frame: CoverFrame): FrameLayout {
        require(limit >= 8)
        fun at(edge: Int): FrameLayout {
            val size = crop(aspect, edge)
            return computeFrameLayout(size.width, size.height, frame)
        }
        var layout = at(limit)
        val longest = max(layout.outW, layout.outH)
        if (longest <= limit) return layout
        var edge = max(layout.innerW, layout.innerH) * limit / longest
        // Rounding the three insets and the crop to even pixels can overshoot by a few pixels.
        do {
            layout = at(edge)
            edge -= 2
        } while (max(layout.outW, layout.outH) > limit)
        return layout
    }
}

data class Video(val uri: Uri, val duration: Long, val size: Dimensions, val rotation: Int,
                 val audio: Boolean, val name: String)
data class Project(
    val video: Video,
    val clip: Clip = ClipRangeMath.initial(video.duration),
    val aspect: Aspect = Aspect.ORIGINAL,
    val quality: Quality = Quality.BALANCED,
    val mute: Boolean = false,
    val audioFade: Boolean = false,
    val motionEffect: MotionEffect = MotionEffect.NORMAL,
    val coverFilter: CoverFilter = CoverFilter.NONE,
    val coverFrame: CoverFrame = CoverFrame.NONE,
    val frameCaption: String = "",
    val applyFrameToVideo: Boolean = true,
    val applyFilterToVideo: Boolean = true,
    val custom: Uri? = null,
    val mode: ExportMode = ExportMode.HUAWEI_HARMONY,
    private val encoderLayout: FrameLayout? = null
) {
    val videoFrame = if (applyFrameToVideo) coverFrame else CoverFrame.NONE
    val videoFilter = if (applyFilterToVideo) coverFilter else CoverFilter.NONE
    val videoLayout = encoderLayout ?: video.size.videoLayout(
        aspect, if (motionEffect.needsReverse) 1080 else quality.limit, videoFrame
    )
    val innerSize = Dimensions(videoLayout.innerW, videoLayout.innerH)
    val output = Dimensions(videoLayout.outW, videoLayout.outH)
    val coverLayout get() = if (videoFrame == coverFrame) videoLayout
        else computeFrameLayout(innerSize.width, innerSize.height, coverFrame)
    val effectiveDurationMs get() = motionEffect.durationMs(clip)
    val hasSound get() = video.audio && !mute
    val previewKey get() = CoverKey(custom ?: video.uri, if (custom == null) clip.coverMs else null,
        innerSize.crop(Aspect.ORIGINAL, 720))
}

data class CoverKey(val uri: Uri, val timeMs: Long?, val size: Dimensions)

private inline fun <T> Context.retrieve(uri: Uri, work: MediaMetadataRetriever.() -> T): T {
    val reader = MediaMetadataRetriever()
    try {
        reader.setDataSource(this, uri)
        return reader.work()
    } finally {
        reader.release()
    }
}

fun Context.inspectVideo(uri: Uri) = retrieve(uri) {
    val duration = extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0
    val w = extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
    val h = extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
    val rotation = extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
    val audio = extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO) == "yes"
    require(duration > 0 && w > 0 && h > 0) { "无法读取视频信息，请更换视频" }
    val size = if (rotation % 180 == 0) Dimensions(w, h) else Dimensions(h, w)
    val name = runCatching {
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }
    }.getOrNull() ?: uri.lastPathSegment ?: "视频"
    Video(uri, duration, size, rotation, audio, name)
}

private fun Context.readPhoto(uri: Uri, target: Dimensions): Pair<Bitmap, Matrix> {
    fun open() = checkNotNull(contentResolver.openInputStream(uri))
    val exif = open().use { ExifInterface(it) }
    val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    open().use { BitmapFactory.decodeStream(it, null, opts) }
    require(opts.outWidth > 0 && opts.outHeight > 0)
    val rotated = exif.rotationDegrees % 180 != 0
    val w = if (rotated) opts.outHeight else opts.outWidth
    val h = if (rotated) opts.outWidth else opts.outHeight
    var sample = 1
    while ((w / sample >= 2 * target.width && h / sample >= 2 * target.height) ||
        (w / sample).toLong() * (h / sample) > 14_000_000) sample *= 2
    opts.inJustDecodeBounds = false
    opts.inSampleSize = sample
    val bitmap = open().use { checkNotNull(BitmapFactory.decodeStream(it, null, opts)) }
    val matrix = Matrix().apply {
        if (exif.isFlipped) postScale(-1f, 1f)
        postRotate(exif.rotationDegrees.toFloat())
    }
    return bitmap to matrix
}

// The retriever already applies the movie rotation. Draw in one pass to avoid a full-sized
// intermediate for a rotated, mirrored or transparent custom image.
fun Context.coverSource(project: Project, preview: Boolean): Bitmap {
    val target = if (preview) project.previewKey.size else project.innerSize
    val (source, transform) = if (project.custom != null) {
        readPhoto(project.custom, target)
    } else retrieve(project.video.uri) {
        val us = min(project.clip.coverMs, project.video.duration - 50) * 1000
        val closest = MediaMetadataRetriever.OPTION_CLOSEST
        val size = project.video.size
        val longest = max(size.width, size.height)
        val frame = if (Build.VERSION.SDK_INT >= 27 && ((preview && longest > 1920) || longest > 4096)) {
            val scale = max(target.width.toFloat() / size.width, target.height.toFloat() / size.height)
            val bounds = size.crop(Aspect.ORIGINAL, (max(size.width, size.height) * scale).roundToInt().coerceIn(2, 4096))
            getScaledFrameAtTime(us, closest, bounds.width, bounds.height)
        } else {
            getFrameAtTime(us, closest)
        }
        checkNotNull(frame) { "无法提取封面，请选择其他画面" } to Matrix()
    }
    try {
        val rect = android.graphics.RectF(0f, 0f, source.width.toFloat(), source.height.toFloat())
        transform.mapRect(rect)
        val scale = max(target.width / rect.width(), target.height / rect.height())
        transform.postTranslate(-rect.centerX(), -rect.centerY())
        transform.postScale(scale, scale)
        transform.postTranslate(target.width / 2f, target.height / 2f)
        return Bitmap.createBitmap(target.width, target.height, Bitmap.Config.ARGB_8888).also {
            Canvas(it).apply {
                drawColor(android.graphics.Color.WHITE)
                drawBitmap(source, transform, Paint(Paint.FILTER_BITMAP_FLAG))
            }
        }
    } finally {
        source.recycle()
    }
}

fun Project.renderCover(source: Bitmap) = CoverEffects.render(
    source, coverFilter, coverFrame, frameCaption, effectiveDurationMs
)

data class EncodedCover(val jpeg: ByteArray, val meanLuma: Float)

fun Context.encodeCover(project: Project, file: File, now: LocalDateTime): EncodedCover {
    val source = coverSource(project, preview = false)
    val mean: Float
    val bitmap = try {
        mean = CoverEffects.filterMean(project.coverFilter, source)
        CoverEffects.render(source, project.coverFilter, project.coverFrame, project.frameCaption,
            project.effectiveDurationMs, mean, project.coverLayout)
    } finally {
        source.recycle()
    }
    try {
        file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it)) }
    } finally {
        bitmap.recycle()
    }
    val date = now.format(DateTimeFormatter.ofPattern("yyyy:MM:dd HH:mm:ss", Locale.US))
    ExifInterface(file).apply {
        setAttribute(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL.toString())
        setAttribute(ExifInterface.TAG_DATETIME, date)
        setAttribute(ExifInterface.TAG_DATETIME_ORIGINAL, date)
        setAttribute(ExifInterface.TAG_DATETIME_DIGITIZED, date)
        saveAttributes()
    }
    return EncodedCover(file.readBytes(), mean)
}
