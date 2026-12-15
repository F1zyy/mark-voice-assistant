package com.example.markphone

import android.content.res.AssetManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.SystemClock
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineRecognizer
import com.k2fsa.sherpa.onnx.OnlineRecognizerConfig
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import java.io.Closeable

/** Single owner on the session worker: only this thread of execution touches native ASR. */
internal class VoiceCapture(assets: AssetManager) : Closeable {
    private companion object {
        const val RATE = 16_000
        const val BLOCK = 1600 // 100 ms
    }

    private val recognizer = OnlineRecognizer(
        assets,
        OnlineRecognizerConfig(
            modelConfig = OnlineModelConfig(
                transducer = OnlineTransducerModelConfig(
                    encoder = "sherpa-stream-ru2/encoder.int8.onnx",
                    decoder = "sherpa-stream-ru2/decoder.onnx",
                    joiner = "sherpa-stream-ru2/joiner.int8.onnx",
                ),
                tokens = "sherpa-stream-ru2/tokens.txt",
                numThreads = 2,
                modelType = "zipformer2",
                modelingUnit = "bpe",
                bpeVocab = "sherpa-stream-ru2/bpe.model",
            ),
            enableEndpoint = false,
        ),
    )
    private val shorts = ShortArray(BLOCK)
    private val floats = FloatArray(BLOCK)

    /** Idle audio is consumed locally. Release the recorder before waiting for a server reply. */
    suspend fun listen(
        followup: Boolean,
        pressed: () -> Boolean,
        status: (String) -> Unit,
        checkConnection: () -> Unit,
    ): TalkTurn {
        val mono = AudioFormat.CHANNEL_IN_MONO
        val pcm = AudioFormat.ENCODING_PCM_16BIT
        val minimum = AudioRecord.getMinBufferSize(RATE, mono, pcm)
        check(minimum > 0) { "Не поддерживается запись 16 кГц" }
        val recorder = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE, mono, pcm, maxOf(BLOCK * 4, minimum)
        )
        try {
            check(recorder.state == AudioRecord.STATE_INITIALIZED)
            recorder.startRecording()
            check(recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            val stream = recognizer.createStream()
            try {
                var since = SystemClock.elapsedRealtime()
                var turn = if (followup) TalkTurn(since, true, false) else null
                status(if (followup) "Жду вашего ответа…" else "Скажите «Марк» или нажмите M")
                while (true) {
                    currentCoroutineContext().ensureActive()
                    checkConnection()
                    if (pressed()) {
                        val active = turn
                        if (active != null && active.hasVoice()) return active
                        recognizer.reset(stream)
                        turn = TalkTurn(SystemClock.elapsedRealtime(), active?.followup == true, false)
                        status("Говорите…")
                    }
                    val n = recorder.read(shorts, 0, BLOCK, AudioRecord.READ_BLOCKING)
                    check(n > 0) { "Микрофон недоступен" }
                    for (i in 0 until n) floats[i] = shorts[i] / 32768f
                    stream.acceptWaveform(if (n == BLOCK) floats else floats.copyOf(n), RATE)
                    while (recognizer.isReady(stream)) recognizer.decode(stream)
                    val words = recognizer.getResult(stream).text
                    val now = SystemClock.elapsedRealtime()
                    if (turn == null) {
                        if (WakeMatcher.isWake(words)) {
                            turn = TalkTurn(now, false, true)
                            status("Слушаю…")
                            // Never replay the chunk containing the wake word to the server.
                        } else if (now - since > 20_000) {
                            recognizer.reset(stream)
                            since = now
                        }
                        continue
                    }
                    when (turn.frame(now, shorts, n, words)) {
                        TalkTurn.Result.SEND -> return turn
                        TalkTurn.Result.DISCARD -> {
                            recognizer.reset(stream)
                            turn = null
                            since = now
                            status("Скажите «Марк» или нажмите M")
                        }
                        TalkTurn.Result.LISTEN -> Unit
                    }
                }
            } finally {
                stream.release()
            }
        } finally {
            recorder.release()
        }
    }

    override fun close() = recognizer.release()
}

internal suspend fun playSpeech(wav: ByteArray) {
    val rate = PhoneProtocol.wavSampleRate(wav) ?: return
    val size = wav.size - 44
    val track = AudioTrack.Builder()
        .setAudioFormat(AudioFormat.Builder().setSampleRate(rate)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
        .setBufferSizeInBytes(size)
        .setTransferMode(AudioTrack.MODE_STATIC)
        .build()
    try {
        if (track.write(wav, 44, size) != size) return
        track.play()
        val end = SystemClock.elapsedRealtime() + size * 500L / rate + 1_000
        while (track.playbackHeadPosition < size / 2 && SystemClock.elapsedRealtime() < end) {
            delay(40)
        }
    } finally {
        track.release()
    }
}
