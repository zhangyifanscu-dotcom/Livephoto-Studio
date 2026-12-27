package com.livephoto.studio

import android.content.Context
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.Size
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.BitmapOverlay
import androidx.media3.effect.GlMatrixTransformation
import androidx.media3.effect.OverlayEffect
import androidx.media3.effect.Presentation
import androidx.media3.effect.TextureOverlay
import androidx.media3.transformer.Composition
import androidx.media3.transformer.DefaultEncoderFactory
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import androidx.media3.transformer.EncoderSelector
import androidx.media3.transformer.EncoderUtil
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import androidx.media3.transformer.VideoEncoderSettings
import com.google.common.collect.ImmutableList
import java.io.File
import kotlin.math.abs
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

enum class MotionEffect(val title: String, val passes: Int, val needsReverse: Boolean) {
    NORMAL("正常播放", 1, false), BOOMERANG("往返循环", 2, true),
    REVERSE("倒放", 1, true), LOOP2("双倍循环", 2, false);

    fun durationMs(clip: Clip) = clip.durationMs * passes

    fun sourceIndex(index: Int, length: Int): Int = when (this) {
        REVERSE -> length - 1 - index
        BOOMERANG -> if (index < length) index else 2 * length - 1 - index
        LOOP2 -> index % length
        NORMAL -> index
    }
}

fun Project.mediaItem(clipped: Boolean): MediaItem {
    val builder = MediaItem.Builder().setUri(video.uri)
    if (clipped) builder.setClippingConfiguration(
        MediaItem.ClippingConfiguration.Builder()
            .setStartPositionMs(clip.startMs)
            .setEndPositionMs(clip.endMs)
            .build()
    )
    return builder.build()
}

// Match DefaultEncoderFactory's closest-area fallback before drawing the JPEG.
// Transformer normally encodes portrait video sideways with rotation metadata.
@androidx.annotation.OptIn(UnstableApi::class)
internal fun Project.forEncoder(): Project {
    if (videoFrame == CoverFrame.NONE) return this
    val w = maxOf(output.width, output.height)
    val h = minOf(output.width, output.height)
    val mime = MimeTypes.VIDEO_H264
    val size = EncoderSelector.DEFAULT.selectEncoderInfos(mime)
        .mapNotNull { EncoderUtil.getSupportedResolution(it, mime, w, h) }
        .minByOrNull { abs(w * h - it.width * it.height) } ?: return this
    val layout = if (output.width < output.height) videoLayout.fitEncoder(size.height, size.width)
        else videoLayout.fitEncoder(size.width, size.height)
    return copy(encoderLayout = layout)
}

// Media3 clips each transformation to NDC before applying the next. Presentation
// has already centre-cropped to the inner size. Resize the viewport and place that
// rectangle in one step, so there is no second aspect fit or automatic recentering.
@androidx.annotation.OptIn(UnstableApi::class)
internal class FramePlacement(private val layout: FrameLayout) : GlMatrixTransformation {
    private val matrix = with(layout) {
        floatArrayOf(
            scaleX, 0f, 0f, 0f,
            0f, scaleY, 0f, 0f,
            0f, 0f, 1f, 0f,
            translateX, translateY, 0f, 1f
        )
    }

    override fun configure(inputWidth: Int, inputHeight: Int): Size {
        check(inputWidth == layout.innerW && inputHeight == layout.innerH)
        return Size(layout.outW, layout.outH)
    }

    override fun getGlMatrixArray(presentationTimeUs: Long): FloatArray = matrix
}

// Returns true when an audio codec failed and we saved a silent motion effect.
@androidx.annotation.OptIn(UnstableApi::class)
suspend fun Context.transcode(project: Project, file: File, meanLuma: Float, update: (Int) -> Unit): Boolean {
    if (!project.motionEffect.needsReverse) {
        val fade = if (project.audioFade && project.hasSound) AudioFadeProcessor(project.effectiveDurationMs) else null
        transform(project, file, fade, meanLuma, update)
        return false
    }
    val forward = File(file.parentFile, "forward.mp4")
    val capture = if (project.hasSound) PcmCapture(project.clip.durationMs) else null
    var pcm: MotionPcm?
    try {
        transform(project, forward, capture, meanLuma) { update(it * 35 / 100) }
        pcm = capture?.pcm?.takeIf { it.count > 0 }
    } catch (e: ExportException) {
        if (capture == null || e.codecInfo?.isVideo != false) throw e
        currentCoroutineContext().ensureActive()
        forward.delete()
        transform(project.copy(mute = true), forward, null, meanLuma) { update(it * 35 / 100) }
        pcm = null
    }
    return withTimeout(240_000) {
        withContext(Dispatchers.IO) {
            val job = currentCoroutineContext()
            MotionEffectEncoder.encode(project, forward, file, pcm, { job.ensureActive() }) {
                update(35 + it * 65 / 100)
            }
        }
    }
}

@androidx.annotation.OptIn(UnstableApi::class)
private suspend fun Context.transform(
    project: Project, file: File, processor: AudioProcessor?, meanLuma: Float, update: (Int) -> Unit
) {
    val layout = project.videoLayout
    val overlay = if (project.videoFrame == CoverFrame.NONE) null else withContext(Dispatchers.Default) {
        CoverEffects.renderFrameOverlayBitmap(layout, project.videoFrame, project.frameCaption,
            project.effectiveDurationMs)
    }
    try {
        val videoEffects = buildList<Effect> {
            add(Presentation.createForWidthAndHeight(
                layout.innerW, layout.innerH, Presentation.LAYOUT_SCALE_TO_FIT_WITH_CROP
            ))
            if (project.videoFilter != CoverFilter.NONE) add(VideoColorFilter(project.videoFilter, meanLuma))
            if (overlay != null) {
                add(FramePlacement(layout))
                // Composite last so that neither the mat nor the lettering is colour graded.
                val bitmapOverlay = BitmapOverlay.createStaticBitmapOverlay(overlay)
                add(OverlayEffect(ImmutableList.of<TextureOverlay>(bitmapOverlay)))
            }
        }
        runTransformer(project, file, processor, videoEffects, update)
    } finally {
        overlay?.recycle()
    }
}

// Transformer requires start, progress and cancellation on its application looper.
@androidx.annotation.OptIn(UnstableApi::class)
private suspend fun Context.runTransformer(
    project: Project, file: File, processor: AudioProcessor?, videoEffects: List<Effect>, update: (Int) -> Unit
) {
    val item = EditedMediaItem.Builder(project.mediaItem(true))
        .setRemoveAudio(project.mute || !project.video.audio)
        .setEffects(Effects(emptyList(), videoEffects))
        .build()
    val clips = if (project.motionEffect == MotionEffect.LOOP2) listOf(item, item) else listOf(item)
    val sequence = EditedMediaItemSequence.Builder(clips).build()
    val composition = Composition.Builder(sequence)
        .setEffects(Effects(listOfNotNull(processor), emptyList()))
        .setHdrMode(Composition.HDR_MODE_TONE_MAP_HDR_TO_SDR_USING_OPEN_GL)
        .build()
    val encoder = DefaultEncoderFactory.Builder(this)
        .setRequestedVideoEncoderSettings(
            VideoEncoderSettings.Builder().setBitrate(project.quality.bitrate).apply {
                if (project.motionEffect.needsReverse) setiFrameIntervalSeconds(.25f)
            }.build()
        ).setEnableFallback(true).build()
    val completed = CompletableDeferred<ExportResult>()
    val transformer = Transformer.Builder(this)
        .setVideoMimeType(MimeTypes.VIDEO_H264)
        .setAudioMimeType(MimeTypes.AUDIO_AAC)
        .setEncoderFactory(encoder)
        .addListener(object : Transformer.Listener {
            override fun onCompleted(composition: Composition, exportResult: ExportResult) {
                completed.complete(exportResult)
            }
            override fun onError(composition: Composition, exportResult: ExportResult, exportException: ExportException) {
                completed.completeExceptionally(exportException)
            }
        }).build()
    try {
        transformer.start(composition, file.absolutePath)
        val holder = ProgressHolder()
        val result = withTimeout(180_000) {
            while (!completed.isCompleted) {
                if (transformer.getProgress(holder) == Transformer.PROGRESS_STATE_AVAILABLE) {
                    update(holder.progress)
                }
                delay(120)
            }
            completed.await()
        }
        // Fallback may change encoder settings. Never publish a different video format.
        check(result.videoMimeType == MimeTypes.VIDEO_H264 && result.videoFrameCount > 0)
        check(result.width > 0 && result.height > 0 && result.width % 2 == 0 && result.height % 2 == 0)
        check(result.audioMimeType == null || (!project.mute && result.audioMimeType == MimeTypes.AUDIO_AAC))
    } finally {
        if (!completed.isCompleted) transformer.cancel()
    }
}
