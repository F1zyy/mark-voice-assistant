package com.example.markphone

import java.nio.ByteBuffer
import java.nio.ByteOrder

/** All timing is monotonic. The reply window limits speech *onset*, not utterance length. */
internal class TalkTurn(
    private val armedAt: Long,
    val followup: Boolean,
    private val afterWake: Boolean,
) {
    enum class Result { LISTEN, SEND, DISCARD }
    private var startedAt: Long? = null
    private var lastSpeech = armedAt
    private var pcm: ByteBuffer? = null
    var transcript: String = ""
        private set

    fun frame(now: Long, samples: ShortArray, count: Int, recognized: String): Result {
        val deadline = armedAt + if (followup) 10_000 else 3_000
        if (startedAt == null && now >= deadline) return Result.DISCARD
        val words = if (afterWake) WakeMatcher.commandAfterWake(recognized) else recognized.trim()
        if (words.length > 2048) return Result.DISCARD
        val heard = (0 until count).any { samples[it] > 500 || samples[it] < -500 }
        if (heard || words.isNotEmpty() && words != transcript) {
            if (startedAt == null) startedAt = now
            lastSpeech = now
        }
        val start = startedAt ?: return Result.LISTEN
        transcript = words
        val buffer = pcm ?: ByteBuffer.allocate(16_000 * 2 * 11).order(ByteOrder.LITTLE_ENDIAN).also { pcm = it }
        if (buffer.remaining() < count * 2) return Result.SEND
        for (i in 0 until count) buffer.putShort(samples[i])
        return if (now - lastSpeech >= 900 || now - start >= 10_000) Result.SEND else Result.LISTEN
    }

    /** Silence before the first voice frame is never submitted. */
    fun audioFallback(): ByteArray? {
        val buffer = pcm ?: return null
        if (buffer.position() < 3200 || PhoneProtocol.usableTranscript(transcript, followup)) return null
        return buffer.array().copyOf(buffer.position())
    }

    fun hasVoice() = startedAt != null
}
