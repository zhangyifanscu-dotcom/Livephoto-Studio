package com.livephoto.studio

import java.io.ByteArrayOutputStream
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.*
import org.junit.Test

class MotionPhotoPackagerTest {
    // APP0, EXIF APP1, quantization marker, EOI. No decoder required.
    private val jpeg = "\u00ff\u00d8\u00ff\u00e0\u0000\u0004AB\u00ff\u00e1\u0000\bExif\u0000\u0000\u00ff\u00db\u0000\u0002\u00ff\u00d9"
        .toByteArray(Charsets.ISO_8859_1)
    private val mp4 = ByteArray(12345) { it.toByte() }
    private val clip = Clip(3201, 6201, 4124)

    private fun checkPackage(mode: ExportMode, tail: Int): ByteArray {
        val stream = ByteArrayOutputStream()
        val size = MotionPhotoPackager.write(jpeg, mp4.inputStream(), mp4.size.toLong(), clip, mode, stream)
        val result = stream.toByteArray()
        assertEquals(result.size.toLong(), size)
        fun byte(i: Int) = result[i].toInt() and 255
        assertArrayEquals(jpeg.copyOfRange(0, 18), result.copyOfRange(0, 18))
        assertEquals(255, byte(18))
        assertEquals(225, byte(19))
        val after = 20 + byte(20) * 256 + byte(21)
        val data = result.copyOfRange(22, after).decodeToString()
        val id = "http://ns.adobe.com/xap/1.0/\u0000"
        assertTrue(data.startsWith(id))
        val xml = data.removePrefix(id)
        assertFalse(xml.contains("Item:Length=\"0\""))
        val document = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
            .newDocumentBuilder().parse(xml.byteInputStream())
        val attrs = document.getElementsByTagName("rdf:Description").item(0).attributes
        val offset = mp4.size + tail
        fun tag(key: String) = attrs.getNamedItemNS("http://ns.google.com/photos/1.0/camera/", key).nodeValue
        for (key in listOf("MotionPhoto", "MicroVideo")) {
            assertEquals("1", tag(key))
            assertEquals("1", tag(key + "Version"))
            assertEquals("923000", tag(key + "PresentationTimestampUs"))
        }
        assertEquals(offset.toString(), tag("MicroVideoOffset"))
        val items = document.getElementsByTagNameNS("http://ns.google.com/photos/1.0/container/", "Item")
        assertEquals(2, items.length)
        fun item(i: Int, key: String) = items.item(i).attributes.getNamedItem("Item:$key")?.nodeValue
        assertEquals("Primary", item(0, "Semantic"))
        assertEquals("image/jpeg", item(0, "Mime"))
        assertNull(item(0, "Length"))
        assertEquals("MotionPhoto", item(1, "Semantic"))
        assertEquals("video/mp4", item(1, "Mime"))
        assertEquals(offset.toString(), item(1, "Length"))
        val start = after + jpeg.size - 18
        assertArrayEquals(jpeg.copyOfRange(18, jpeg.size), result.copyOfRange(after, start))
        assertEquals(start, result.size - offset)
        assertArrayEquals(mp4, result.copyOfRange(start, start + mp4.size))
        return result
    }

    @Test fun harmonyByteLayout() {
        val bytes = checkPackage(ExportMode.HUAWEI_HARMONY, 40)
        val footer = bytes.copyOfRange(bytes.size - 40, bytes.size)
        assertArrayEquals("923:3000            LIVE_12345          ".toByteArray(Charsets.US_ASCII), footer)
        val liveLen = footer.decodeToString(25, 40).trim().toInt()
        val mp4Start = 20 + (bytes[20].toInt() and 255) * 256 + (bytes[21].toInt() and 255) + jpeg.size - 18
        assertEquals(mp4Start, bytes.size - 40 - liveLen)
    }

    @Test fun androidEndsWithMp4() { checkPackage(ExportMode.ANDROID_MOTION, 0) }

    @Test fun aJpegDecoderCanStillReadThePrimaryImage() {
        // Kotlin's Android test compile classpath omits java.desktop. Resolve the
        // real JDK JPEG codec at JVM test runtime and still decode both outputs.
        val buffered = Class.forName("java.awt.image.BufferedImage")
        val imageIO = Class.forName("javax.imageio.ImageIO")
        val int = Integer.TYPE
        val photo = buffered.getConstructor(int, int, int).newInstance(
            64, 48, buffered.getField("TYPE_INT_RGB").getInt(null))
        val original = ByteArrayOutputStream()
        val write = imageIO.getMethod("write", Class.forName("java.awt.image.RenderedImage"),
            String::class.java, java.io.OutputStream::class.java)
        assertEquals(true, write.invoke(null, photo, "jpeg", original))
        val read = imageIO.getMethod("read", java.io.InputStream::class.java)
        for (mode in ExportMode.entries) {
            val packed = ByteArrayOutputStream()
            MotionPhotoPackager.write(original.toByteArray(), mp4.inputStream(), mp4.size.toLong(),
                clip, mode, packed)
            val decoded = read.invoke(null, packed.toByteArray().inputStream())
            assertEquals(64, buffered.getMethod("getWidth").invoke(decoded))
            assertEquals(48, buffered.getMethod("getHeight").invoke(decoded))
        }
    }

    @Test(expected = IllegalStateException::class)
    fun incompleteMovieFails() {
        MotionPhotoPackager.write(jpeg, mp4.inputStream(), 12346, clip,
            ExportMode.HUAWEI_HARMONY, ByteArrayOutputStream())
    }
}
