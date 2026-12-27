package org.json

// android.jar throws "Method ... not mocked" on the local JVM. Only the test source set
// supplies these four accessors. The APK always uses the Android framework classes.
class JSONObject private constructor(private val fields: Map<String, Any?>) {
    constructor(json: String) : this(FixtureReader(json).readObject().fields)

    fun opt(key: String): Any? = fields[key]
    fun optJSONArray(key: String): JSONArray? = opt(key) as? JSONArray

    private class FixtureReader(val source: String) {
        var index = 0

        private fun take(c: Char): Boolean {
            while (source.getOrNull(index)?.isWhitespace() == true) index++
            if (source.getOrNull(index) != c) return false
            index++
            return true
        }

        fun readObject(): JSONObject {
            require(take('{'))
            val fields = mutableMapOf<String, Any?>()
            if (!take('}')) {
                do {
                    val name = string()
                    require(take(':'))
                    fields[name] = value()
                } while (take(','))
                require(take('}'))
            }
            return JSONObject(fields)
        }

        private fun value(): Any? {
            if (take('[')) {
                val items = mutableListOf<Any?>()
                if (!take(']')) {
                    do { items.add(value()) } while (take(','))
                    require(take(']'))
                }
                return JSONArray(items)
            }
            return when (source.getOrNull(index)) {
                '{' -> readObject()
                '"' -> string()
                else -> {
                    val token = source.substring(index).takeWhile { it !in ",]}" && !it.isWhitespace() }
                    index += token.length
                    when (token) {
                        "null" -> null
                        "true", "false" -> token.toBoolean()
                        else -> token.toDouble()
                    }
                }
            }
        }

        private fun string() = buildString {
            require(take('"'))
            while (index < source.length) {
                when (val c = source[index++]) {
                    '"' -> return@buildString
                    '\\' -> {
                        val escape = requireNotNull(source.getOrNull(index++))
                        if (escape == 'u') {
                            require(index + 4 <= source.length)
                            append(source.substring(index, index + 4).toInt(16).toChar())
                            index += 4
                        } else {
                            val slot = "\"\\/bfnrt".indexOf(escape)
                            require(slot >= 0)
                            append("\"\\/\b\u000c\n\r\t"[slot])
                        }
                    }
                    else -> append(c)
                }
            }
            throw IllegalArgumentException("Unterminated string")
        }
    }
}

class JSONArray(private val items: List<Any?>) {
    fun length() = items.size
    fun optJSONObject(index: Int) = items.getOrNull(index) as? JSONObject
}
