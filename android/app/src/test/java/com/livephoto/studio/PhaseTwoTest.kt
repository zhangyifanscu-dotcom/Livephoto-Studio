package com.livephoto.studio

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor
import org.junit.Assert.*
import org.junit.Test

class PhaseTwoTest {
    private val clip = Clip(3000, 9000, 4250)

    @Test fun playbackOrderAndEffectiveDuration() {
        val expected = mapOf(
            MotionEffect.NORMAL to listOf(0, 1, 2),
            MotionEffect.LOOP2 to listOf(0, 1, 2, 0, 1, 2),
            MotionEffect.REVERSE to listOf(2, 1, 0),
            MotionEffect.BOOMERANG to listOf(0, 1, 2, 2, 1, 0)
        )
        for ((effect, frames) in expected) {
            assertEquals(frames, frames.indices.map { effect.sourceIndex(it, 3) })
            assertEquals(2000L * frames.size, effect.durationMs(clip))
        }
    }

    @Test fun trailerAndBothXmpTimestampsUseOutputTimeline() {
        for (effect in MotionEffect.entries) {
            val out = ByteArrayOutputStream()
            val jpeg = byteArrayOf(-1, -40, -1, -39)
            val mp4 = ByteArray(10)
            MotionPhotoPackager.write(jpeg, mp4.inputStream(), 10, clip,
                ExportMode.HUAWEI_HARMONY, out, effect.durationMs(clip), effect == MotionEffect.REVERSE)
            val result = out.toByteArray().decodeToString()
            val cover = if (effect == MotionEffect.REVERSE) 4750 else 1250
            assertEquals("$cover:${effect.durationMs(clip)}".padEnd(20) + "LIVE_10".padEnd(20), result.takeLast(40))
            for (tag in listOf("MotionPhoto", "MicroVideo"))
                assertTrue(result.contains("${tag}PresentationTimestampUs=\"${cover}000\""))
        }
    }

    @Test fun fadeUsesWholeCompositionAndShortClipLimit() {
        val loop = FadeEnvelope(12000, 48000)
        assertEquals(0f, loop.gain(0), 0f)
        assertEquals(.5f, loop.gain(8400), .0001f)
        assertEquals(1f, loop.gain(288000), 0f)
        assertEquals(.5f, loop.gain(576000 - 8401L), .0001f)
        assertEquals(0f, loop.gain(575999), 0f)
        assertEquals(0f, loop.gain(576000), 0f)
        val short = FadeEnvelope(500, 48000)
        assertEquals(.5f, short.gain(4000), .0001f)
        assertEquals(1f, short.gain(8000), .0001f)
    }

    @Test fun reverseAndBoomerangKeepStereoPairsAcrossBuffers() {
        val pcm = MotionPcm(6, 2, 500)
        val input = ByteBuffer.allocate(16).order(ByteOrder.nativeOrder())
        for (i in 1..4) input.putShort(i.toShort()).putShort((-i).toShort())
        input.flip()
        pcm.append(input)
        assertEquals(0, input.position())
        assertEquals(6, pcm.count)
        val output = ByteBuffer.allocate(24)
        pcm.write(output, MotionEffect.BOOMERANG, 0, 2, null)
        pcm.write(output, MotionEffect.BOOMERANG, 2, 6, null)
        output.flip()
        assertEquals(listOf(1,-1,2,-2,3,-3,3,-3,2,-2,1,-1), List(12) { output.short.toInt() })
        output.clear()
        pcm.write(output, MotionEffect.REVERSE, 0, 3, FadeEnvelope(500, 6))
        output.flip()
        assertEquals(listOf(0,0,2,-2,0,0), List(6) { output.short.toInt() })
    }

    @Test fun filterEndpointsAndLuminanceMatchReference() {
        val endpoints = mapOf(
            CoverFilter.NONE to listOf(0,0,0,255,255,255),
            CoverFilter.VIVID to listOf(-12,-12,-12,272,272,272),
            CoverFilter.FUJI to listOf(9,17,23,243,255,248),
            CoverFilter.KODAK to listOf(17,8,2,268,253,224),
            CoverFilter.WARM to listOf(24,5,8,282,241,209)
        )
        for ((filter, expected) in endpoints) {
            val matrix = CoverEffects.matrix(filter)
            for (i in 0..2) {
                val low = matrix[i * 5 + 4]
                assertEquals(expected[i].toFloat(), low, .001f)
                val high = low + 255 * (0..2).map { matrix[i * 5 + it] }.sum()
                assertEquals(expected[i + 3].toFloat(), high, .001f)
            }
            assertEquals(1f, matrix[18], 0f)
        }
        val mono = CoverEffects.matrix(CoverFilter.MONO, 100f)
        for (i in 0..2) {
            assertEquals(-18f, mono[i * 5 + 4], .001f)
            assertEquals(.299f * 1.18f, mono[i * 5], .001f)
        }
    }

    @Test fun processorUsesOneGainPerStereoFrameAndResetsOnFlush() {
        val processor = AudioFadeProcessor(500)
        val format = AudioProcessor.AudioFormat(48000, 2, C.ENCODING_PCM_16BIT)
        assertEquals(format, processor.configure(format))
        processor.flush()
        fun next(frames: Int): ByteBuffer {
            val input = ByteBuffer.allocateDirect(frames * 4).order(ByteOrder.nativeOrder())
            repeat(frames) { input.putShort(8000).putShort(-8000) }
            input.flip()
            processor.queueInput(input)
            assertFalse(input.hasRemaining())
            return processor.output
        }
        assertEquals(0, next(4000).int)
        val midpoint = next(4000)
        assertEquals(4000, midpoint.short.toInt())
        assertEquals(-4000, midpoint.short.toInt())
        val tail = next(16000)
        assertEquals(8000, tail.short.toInt())
        assertEquals(0, tail.getInt(tail.limit() - 4))
        processor.flush()
        assertEquals(0, next(1).int)
    }
}

