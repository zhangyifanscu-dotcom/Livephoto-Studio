package com.livephoto.studio

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.media.MediaMuxer
import android.opengl.EGL14
import android.opengl.EGLExt
import android.opengl.GLES20
import android.view.Surface
import androidx.media3.common.C
import androidx.media3.common.util.GlProgram
import androidx.media3.common.util.GlUtil
import androidx.media3.common.util.UnstableApi
import java.io.File
import java.nio.ByteBuffer
import kotlinx.coroutines.CancellationException
import kotlin.math.roundToInt

@androidx.annotation.OptIn(UnstableApi::class)
internal object MotionEffectEncoder {
    private const val FPS = 24
    private const val EOS = MediaCodec.BUFFER_FLAG_END_OF_STREAM
    private const val CONFIG = MediaCodec.BUFFER_FLAG_CODEC_CONFIG
    private const val AVC = MediaFormat.MIMETYPE_VIDEO_AVC
    private const val AAC = MediaFormat.MIMETYPE_AUDIO_AAC

    private data class Packet(val bytes: ByteBuffer, val info: MediaCodec.BufferInfo)
    private data class Audio(val format: MediaFormat, val packets: List<Packet>)

    // Finish the short AAC stream before starting the muxer. Rejected audio
    // formats can then be dropped without leaving a partial track in the MP4.
    private fun audio(project: Project, pcm: MotionPcm, checkActive: () -> Unit): Audio {
        val format = MediaFormat.createAudioFormat(AAC, pcm.rate, pcm.channels).apply {
            setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
            setInteger(MediaFormat.KEY_BIT_RATE, if (pcm.channels == 1) 96000 else 160000)
        }
        val encoder = MediaCodec.createEncoderByType(AAC)
        try {
            encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            encoder.start()
            val total = pcm.frames * project.motionEffect.passes
            val fade = if (project.audioFade) FadeEnvelope(project.effectiveDurationMs, pcm.rate) else null
            var cursor = 0
            var ended = false
            var outputFormat: MediaFormat? = null
            val packets = ArrayList<Packet>()
            val info = MediaCodec.BufferInfo()
            var idle = 0
            while (true) {
                checkActive()
                check(++idle < 500) { "AAC 编码超时" }
                val index = if (ended) -1 else encoder.dequeueInputBuffer(5000)
                if (index >= 0) {
                    idle = 0
                    val input = checkNotNull(encoder.getInputBuffer(index))
                    input.clear()
                    val capacity = minOf(1024, input.remaining() / (pcm.channels * 2))
                    check(capacity > 0)
                    val end = minOf(total, cursor + capacity)
                    pcm.write(input, project.motionEffect, cursor, end, fade)
                    ended = cursor == total
                    encoder.queueInputBuffer(index, 0, input.position(), cursor * 1_000_000L / pcm.rate,
                        if (ended) EOS else 0)
                    cursor = end
                }
                val out = encoder.dequeueOutputBuffer(info, if (index >= 0) 0 else 5000)
                if (out == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) outputFormat = encoder.outputFormat
                if (out < 0) continue
                idle = 0
                val pts = info.presentationTimeUs
                if (info.flags and CONFIG == 0 && info.size > 0 && pts >= 0 &&
                    pts < project.effectiveDurationMs * 1000 && pts > (packets.lastOrNull()?.info?.presentationTimeUs ?: -1L)) {
                    val bytes = ByteBuffer.allocateDirect(info.size)
                    bytes.put(checkNotNull(encoder.getOutputBuffer(out))).flip()
                    packets.add(Packet(bytes, MediaCodec.BufferInfo().apply {
                        set(0, info.size, pts, info.flags and EOS.inv())
                    }))
                }
                encoder.releaseOutputBuffer(out, false)
                if (info.flags and EOS != 0) break
            }
            check(packets.isNotEmpty())
            return Audio(checkNotNull(outputFormat), packets)
        } finally {
            encoder.release()
        }
    }

    fun encode(
        project: Project, forward: File, output: File, pcm: MotionPcm?,
        checkActive: () -> Unit, progress: (Int) -> Unit
    ): Boolean {
        val audio = try {
            pcm?.let { audio(project, it, checkActive) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
        val size = project.output
        val format = MediaFormat.createVideoFormat(AVC, size.width, size.height).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, project.quality.bitrate)
            setInteger(MediaFormat.KEY_FRAME_RATE, FPS)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
        }
        val reader = MediaMetadataRetriever()
        try {
            reader.setDataSource(forward.absolutePath)
            val encoder = MediaCodec.createEncoderByType(AVC)
            try {
                encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
                val input = encoder.createInputSurface()
                try {
                    encoder.start()
                    val muxer = MediaMuxer(output.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
                    try {
                        val writer = Writer(encoder, muxer, audio, checkActive)
                        drawFrames(input, reader, project, checkActive, writer, progress)
                        encoder.signalEndOfInputStream()
                        writer.finish(project.effectiveDurationMs * 1000)
                        muxer.stop()
                    } finally {
                        muxer.release()
                    }
                } finally {
                    input.release()
                }
            } finally {
                encoder.release()
            }
        } finally {
            reader.release()
        }
        return project.hasSound && audio == null
    }

    private class Writer(
        val encoder: MediaCodec, val muxer: MediaMuxer, val audio: Audio?, val checkActive: () -> Unit
    ) {
        private val info = MediaCodec.BufferInfo()
        private var videoTrack = -1
        private var audioTrack = -1
        private var nextAudio = 0
        private var lastPts = -1L

        private fun writeAudio(until: Long) {
            val packets = audio?.packets ?: return
            while (nextAudio < packets.size && packets[nextAudio].info.presentationTimeUs <= until) {
                val packet = packets[nextAudio++]
                muxer.writeSampleData(audioTrack, packet.bytes, packet.info)
            }
        }

        fun drain(final: Boolean = false) {
            var idle = 0
            while (true) {
                checkActive()
                val index = encoder.dequeueOutputBuffer(info, if (final) 10000 else 0)
                when {
                    index == MediaCodec.INFO_TRY_AGAIN_LATER -> {
                        if (!final) return
                        check(++idle < 1000) { "视频编码超时" }
                    }
                    index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        videoTrack = muxer.addTrack(encoder.outputFormat)
                        if (audio != null) audioTrack = muxer.addTrack(audio.format)
                        muxer.start()
                    }
                    index >= 0 -> {
                        idle = 0
                        if (info.flags and CONFIG == 0 && info.size > 0) {
                            val buffer = checkNotNull(encoder.getOutputBuffer(index))
                            writeAudio(info.presentationTimeUs)
                            muxer.writeSampleData(videoTrack, buffer, info)
                            lastPts = maxOf(lastPts, info.presentationTimeUs)
                        }
                        encoder.releaseOutputBuffer(index, false)
                        if (info.flags and EOS != 0) return
                    }
                }
            }
        }

        fun finish(durationUs: Long) {
            drain(final = true)
            check(lastPts in 0 until durationUs)
            writeAudio(durationUs)
            // Give the last frame an explicit duration for non-integral 24 fps clips.
            info.set(0, 0, durationUs, EOS)
            muxer.writeSampleData(videoTrack, ByteBuffer.allocateDirect(0), info)
        }
    }

    // EGL must stay on one thread between makeCurrent and teardown. Only one
    // decoded bitmap and one texture are live, even for a 12-second boomerang.
    private fun drawFrames(
        input: Surface, reader: MediaMetadataRetriever, project: Project,
        checkActive: () -> Unit, writer: Writer, progress: (Int) -> Unit
    ) {
        val display = GlUtil.getDefaultEglDisplay()
        val context = GlUtil.createEglContext(display)
        try {
            val surface = GlUtil.createEglSurface(display, input, C.COLOR_TRANSFER_SDR, true)
            try {
                val size = project.output
                GlUtil.focusEglSurface(display, context, surface, size.width, size.height)
                val program = GlProgram(
                    """attribute vec2 pos;
                       varying vec2 uv;
                       void main() {
                         gl_Position = vec4(pos, 0.0, 1.0);
                         uv = vec2(0.5 + pos.x * 0.5, 0.5 - pos.y * 0.5);
                       }""",
                    """precision mediump float;
                       varying vec2 uv;
                       uniform sampler2D image;
                       void main() { gl_FragColor = texture2D(image, uv); }"""
                )
                val texture = GlUtil.generateTexture()
                program.use()
                program.setBufferAttribute("pos", floatArrayOf(-1f,-1f, 1f,-1f, -1f,1f, 1f,1f), 2)
                program.setSamplerTexIdUniform("image", texture, 0)
                val durationUs = project.clip.durationMs * 1000
                val count = (durationUs * FPS / 1_000_000.0).roundToInt()
                val total = count * project.motionEffect.passes
                for (i in 0 until total) {
                    checkActive()
                    writer.drain()
                    val sourceUs = project.motionEffect.sourceIndex(i, count) * durationUs / count
                    val bitmap = checkNotNull(reader.getFrameAtTime(sourceUs, MediaMetadataRetriever.OPTION_CLOSEST))
                    try {
                        GlUtil.setTexture(texture, bitmap)
                    } finally {
                        bitmap.recycle()
                    }
                    program.bindAttributesAndUniforms()
                    GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)
                    GlUtil.checkGlError()
                    check(EGLExt.eglPresentationTimeANDROID(display, surface, i * durationUs / count * 1000))
                    check(EGL14.eglSwapBuffers(display, surface))
                    progress((i + 1) * 100 / total)
                }
                GlUtil.deleteTexture(texture)
                program.delete()
            } finally {
                GlUtil.destroyEglSurface(display, surface)
            }
        } finally {
            GlUtil.destroyEglContext(display, context)
        }
    }
}