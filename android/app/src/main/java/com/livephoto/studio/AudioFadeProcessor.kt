package com.livephoto.studio

import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.roundToInt

internal class FadeEnvelope(durationMs: Long, sampleRate: Int) {
    private val frames = durationMs * sampleRate / 1000
    private val fade = minOf(sampleRate * .35, frames / 3.0).coerceAtLeast(1.0)
    fun gain(frame: Long): Float =
        (minOf(frame, frames - 1 - frame) / fade).coerceIn(0.0, 1.0).toFloat()
}

@androidx.annotation.OptIn(UnstableApi::class)
class AudioFadeProcessor(private val effectiveDurationMs: Long) : BaseAudioProcessor() {
    private var position = 0L
    private lateinit var envelope: FadeEnvelope

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT)
            throw AudioProcessor.UnhandledAudioFormatException(inputAudioFormat)
        envelope = FadeEnvelope(effectiveDurationMs, inputAudioFormat.sampleRate)
        return inputAudioFormat
    }

    override fun onFlush() { position = 0 }

    override fun queueInput(inputBuffer: ByteBuffer) {
        inputBuffer.order(ByteOrder.nativeOrder())
        val output = replaceOutputBuffer(inputBuffer.remaining())
        while (inputBuffer.hasRemaining()) {
            val gain = envelope.gain(position++)
            repeat(inputAudioFormat.channelCount) {
                output.putShort((inputBuffer.short * gain).roundToInt().toShort())
            }
        }
        output.flip()
    }
}

// Tap decoded samples before AAC priming/padding. Only the trimmed forward
// segment is stored. The second pass reads samples by frame in playback order.
internal class MotionPcm(val rate: Int, val channels: Int, durationMs: Long) {
    val frames = (durationMs * rate / 1000).toInt()
    val samples = ShortArray(frames * channels)
    var count = 0
        private set

    fun append(input: ByteBuffer) {
        val shorts = input.duplicate().order(ByteOrder.nativeOrder()).asShortBuffer()
        val size = minOf(shorts.remaining(), samples.size - count)
        shorts.get(samples, count, size)
        count += size
    }

    fun write(output: ByteBuffer, effect: MotionEffect, start: Int, end: Int, fade: FadeEnvelope?) {
        output.order(ByteOrder.nativeOrder())
        for (frame in start until end) {
            val offset = effect.sourceIndex(frame, frames) * channels
            val gain = fade?.gain(frame.toLong()) ?: 1f
            repeat(channels) { output.putShort((samples[offset + it] * gain).roundToInt().toShort()) }
        }
    }
}

@androidx.annotation.OptIn(UnstableApi::class)
internal class PcmCapture(private val durationMs: Long) : BaseAudioProcessor() {
    var pcm: MotionPcm? = null
        private set

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        val format = inputAudioFormat
        if (format.encoding != C.ENCODING_PCM_16BIT || format.channelCount !in 1..8 ||
            format.sampleRate !in 8000..96000) return AudioProcessor.AudioFormat.NOT_SET
        pcm = MotionPcm(format.sampleRate, format.channelCount, durationMs)
        return format
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        pcm?.append(inputBuffer)
        replaceOutputBuffer(inputBuffer.remaining()).put(inputBuffer).flip()
    }
}