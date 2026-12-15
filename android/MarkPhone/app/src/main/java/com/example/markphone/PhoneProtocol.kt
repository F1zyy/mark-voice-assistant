package com.example.markphone

import okhttp3.HttpUrl
import okhttp3.Request
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** The UI supplies a host (not a URL containing credentials), a port and a secret separately. */
internal object PhoneProtocol {
    private val ipv4 = Regex("""(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}""")
    private val packageName = Regex("""[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+""")
    private val letters = Regex("[a-zа-яё]", RegexOption.IGNORE_CASE)

    private fun localAddress(host: String): Boolean {
        if (host == "localhost" || host == "::1") return true
        if (!ipv4.matches(host)) return false
        val octets = host.split('.').map { it.toInt() }
        if (octets.any { it > 255 }) return false
        val (first, second) = octets
        return first == 10 || first == 127 ||
            first == 172 && second in 16..31 ||
            first == 192 && second == 168 ||
            first == 100 && second in 64..127 // private overlay address, e.g. Tailscale
    }

    fun request(host: String, port: Int, token: String): Request {
        val secure = host.startsWith("wss://")
        val address = host.removePrefix(if (secure) "wss://" else "ws://")
        require(port in 1..65535) { "Порт должен быть от 1 до 65535" }
        require(token.length in 24..512 && !token.startsWith("replace-") &&
            token.all { it.code in 33..126 }) {
            "Введите токен сервера: 24–512 символов ASCII без пробелов"
        }
        val url = try {
            HttpUrl.Builder().scheme(if (secure) "https" else "http").host(address).port(port).build()
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException("Укажите только адрес ПК, без пути и порта")
        }
        require(secure || localAddress(url.host)) {
            "Для внешнего адреса укажите wss://, для локального — IP"
        }
        return Request.Builder().url(url).header("Authorization", "Bearer $token").build()
    }

    // Keep in sync with mark_server.handle_audio. A valid local transcript needs no recording upload.
    private val clock = Regex("""(?:[01]?\d|2[0-3]):[0-5]\d""")
    fun usableTranscript(text: String, followup: Boolean): Boolean =
        text.length in 3..2048 && letters.containsMatchIn(text) ||
            followup && (text.lowercase() in setOf("да", "ок") || clock.matches(text))

    fun validAction(action: JSONObject, apps: Set<String>): Boolean {
        val args = action.optJSONObject("arguments") ?: return false
        fun string(key: String) = args.opt(key) as? String
        fun bounded(key: String, limit: Int) = string(key)?.let { it.isNotBlank() && it.length <= limit } == true
        fun validPackage() = bounded("package", 160) && packageName.matches(args.getString("package"))
        return when (action.opt("tool")) {
            "phone_open_app" -> validPackage() && string("package") in apps
            "phone_open_settings" -> !args.has("section") ||
                string("section") in setOf("", "wifi", "sound", "display", "battery")
            "phone_music" -> string("action") in setOf("play", "pause", "stop", "next", "previous") &&
                (string("action") != "play" || validPackage() &&
                    (string("package") in apps || string("package") == "ru.yandex.music"))
            "phone_media" -> string("action") in setOf("next", "previous", "play_pause")
            "phone_volume" -> string("direction") in setOf("up", "down", "mute", "unmute")
            "phone_alarm" -> (args.opt("hour") as? Int ?: -1) in 0..23 &&
                (args.opt("minute") as? Int ?: -1) in 0..59 &&
                (!args.has("label") || (string("label")?.length ?: 201) <= 200)
            "phone_torch" -> args.opt("on") is Boolean
            "phone_notify" -> bounded("text", 2048)
            "phone_navigate" -> bounded("destination", 1024) &&
                (!args.has("mode") || string("mode") in setOf("walking", "driving", "transit"))
            else -> false
        }
    }

    // The local server emits canonical mono PCM16 (Python wave writer), not an arbitrary media file.
    fun wavSampleRate(wav: ByteArray): Int? {
        if (wav.size !in 46..4_000_000 || wav.size % 2 != 0) return null
        val b = ByteBuffer.wrap(wav).order(ByteOrder.LITTLE_ENDIAN)
        if (b.getInt(0) != 0x46464952 || b.getInt(8) != 0x45564157 || b.getInt(12) != 0x20746d66 ||
            b.getInt(16) != 16 || b.getShort(20).toInt() != 1 || b.getShort(22).toInt() != 1 ||
            b.getShort(34).toInt() != 16 || b.getInt(36) != 0x61746164 ||
            b.getInt(40) != wav.size - 44 || b.getInt(4) != wav.size - 8
        ) return null
        return b.getInt(24).takeIf { it in 8000..48000 && wav.size - 44 <= it * 2 * 90 }
    }
}
