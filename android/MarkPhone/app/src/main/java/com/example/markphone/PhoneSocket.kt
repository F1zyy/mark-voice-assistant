package com.example.markphone

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.io.Closeable
import java.io.IOException
import java.util.concurrent.TimeUnit

/** A listener belongs to one connection. It can never update the UI or act on a stale session. */
internal class PhoneSocket(request: Request) : WebSocketListener(), Closeable {
    private companion object {
        val client = OkHttpClient.Builder()
            .followRedirects(false)
            .followSslRedirects(false)
            .pingInterval(30, TimeUnit.SECONDS)
            .build()
    }

    private val ready = CompletableDeferred<Unit>()
    private val messages = Channel<Any>(capacity = 3) // answer, optional WAV, done
    @Volatile private var failure: Exception? = null
    @Volatile private var waiting = false
    private val socket = client.newWebSocket(request, this)

    override fun onOpen(webSocket: WebSocket, response: Response) {
        ready.complete(Unit)
    }

    private fun fail(error: Exception) {
        failure = error
        ready.completeExceptionally(error)
        messages.close(error)
    }

    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
        fail(if (code == 1008) BadToken() else IOException("closed"))
        webSocket.close(1000, null)
    }

    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
        fail(if (response?.code in listOf(401, 403)) BadToken() else IOException("connection failed"))
    }

    override fun onMessage(webSocket: WebSocket, text: String) {
        if (!waiting || text.length > 64_000 || messages.trySend(text).isFailure) fail(IOException("unexpected text"))
    }

    override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
        if (!waiting || bytes.size > 4_000_000 || messages.trySend(bytes).isFailure) fail(IOException("unexpected audio"))
    }

    fun checkConnection() { failure?.let { throw it } }

    suspend fun open(hello: JSONObject) {
        withTimeoutOrNull(12_000) { ready.await() } ?: throw IOException("timeout")
        checkConnection()
        if (!socket.send(hello.toString())) throw IOException("hello failed")
    }

    /** At most one outstanding command; neither a disconnect nor a retry replays it. */
    suspend fun ask(turn: TalkTurn, onAnswer: suspend (JSONObject) -> Unit): Boolean {
        checkConnection()
        val end = JSONObject().put("type", "end")
            .put("asr_text", turn.transcript).put("followup", turn.followup)
        turn.audioFallback()?.let {
            if (!socket.send(it.toByteString())) throw IOException("audio failed")
        }
        if (messages.tryReceive().isSuccess) throw IOException("unsolicited frame")
        waiting = true
        if (!socket.send(end.toString())) throw IOException("end failed")

        val response = withTimeoutOrNull(90_000) {
            val answer = readFrame("answer", messages.receive())
            checkConnection()
            onAnswer(answer)
            val next = messages.receive()
            val wav = next as? ByteString
            readFrame("done", if (wav == null) next else messages.receive())
            waiting = false
            answer to wav
        } ?: throw IOException("response timeout")

        response.second?.let { playSpeech(it.toByteArray()) }
        return response.first.opt("awaiting_reply") == true && !response.first.has("action")
    }

    private fun readFrame(expected: String, frame: Any): JSONObject {
        val obj = (frame as? String)?.let { runCatching { JSONObject(it) }.getOrNull() }
        if (obj == null || obj.opt("type") != expected) throw IOException("invalid response")
        return obj
    }

    override fun close() {
        socket.cancel()
        messages.cancel()
    }
}

internal class BadToken : Exception()
