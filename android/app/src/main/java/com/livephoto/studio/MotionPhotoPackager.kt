package com.livephoto.studio

import java.io.InputStream
import java.io.OutputStream

enum class ExportMode(val label: String, val prefix: String) {
    HUAWEI_HARMONY("华为 / 荣耀动态照片 (.jpg)", "IMG"),
    ANDROID_MOTION("小米 / OPPO / vivo / 小红书实况图 (.jpg)", "MVIMG")
}

/** Input JPEG is freshly encoded, with upright pixels, baseline EXIF and no old XMP. */
object MotionPhotoPackager {
    private const val XMP_ID = "http://ns.adobe.com/xap/1.0/\u0000"

    // Stream the movie once, without allocating a second movie-sized buffer.
    fun write(
        jpeg: ByteArray, movie: InputStream, movieSize: Long, clip: Clip,
        mode: ExportMode, output: OutputStream, effectiveDurationMs: Long = clip.durationMs,
        reverse: Boolean = false
    ): Long {
        require(movieSize > 0 && clip.durationMs in ClipRangeMath.MIN..ClipRangeMath.MAX)
        require(clip.coverMs in clip.startMs..clip.endMs)
        require(effectiveDurationMs == clip.durationMs || effectiveDurationMs == clip.durationMs * 2)
        val relative = if (reverse) clip.endMs - clip.coverMs else clip.coverMs - clip.startMs
        val tail = if (mode == ExportMode.HUAWEI_HARMONY) {
            val timing = "$relative:$effectiveDurationMs".padEnd(20)
            val length = "LIVE_$movieSize".padEnd(20)
            (timing + length).toByteArray(Charsets.US_ASCII).also { require(it.size == 40) }
        } else ByteArray(0)
        val offset = movieSize + tail.size
        val payload = (XMP_ID + xml(offset, relative * 1000)).toByteArray(Charsets.UTF_8)
        val length = payload.size + 2
        require(length <= 65535)
        val pos = insertionPoint(jpeg)
        output.write(jpeg, 0, pos)
        output.write(0xff)
        output.write(0xe1)
        output.write(length ushr 8)
        output.write(length and 255)
        output.write(payload)
        output.write(jpeg, pos, jpeg.size - pos)
        check(movie.copyTo(output, 65536) == movieSize) { "视频数据不完整" }
        output.write(tail)
        return jpeg.size + 4L + payload.size + offset
    }

    // Keep JFIF and EXIF ahead of the XMP APP1. Segment lengths include their own two bytes.
    private fun insertionPoint(jpeg: ByteArray): Int {
        fun byte(i: Int) = jpeg[i].toInt() and 255
        require(jpeg.size >= 4 && byte(0) == 255 && byte(1) == 216 &&
            byte(jpeg.size - 2) == 255 && byte(jpeg.lastIndex) == 217)
        var p = 2
        while (p + 3 < jpeg.size && byte(p) == 255 && byte(p + 1) in 224..225) {
            val n = (byte(p + 2) shl 8) or byte(p + 3)
            require(n >= 2 && p + 2 + n <= jpeg.size - 2)
            p += 2 + n
        }
        return p
    }

    private fun xml(offset: Long, us: Long) = """
        <x:xmpmeta xmlns:x="adobe:ns:meta/">
          <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
            <rdf:Description rdf:about=""
              xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"
              xmlns:Container="http://ns.google.com/photos/1.0/container/"
              xmlns:Item="http://ns.google.com/photos/1.0/container/item/"
              GCamera:MicroVideo="1" GCamera:MicroVideoVersion="1"
              GCamera:MicroVideoOffset="$offset" GCamera:MicroVideoPresentationTimestampUs="$us"
              GCamera:MotionPhoto="1" GCamera:MotionPhotoVersion="1"
              GCamera:MotionPhotoPresentationTimestampUs="$us">
              <Container:Directory>
                <rdf:Seq>
                  <rdf:li rdf:parseType="Resource">
                    <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary"/>
                  </rdf:li>
                  <rdf:li rdf:parseType="Resource">
                    <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="$offset"/>
                  </rdf:li>
                </rdf:Seq>
              </Container:Directory>
            </rdf:Description>
          </rdf:RDF>
        </x:xmpmeta>
    """.trimIndent()
}
