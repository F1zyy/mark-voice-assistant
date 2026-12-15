package com.example.markphone

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.ByteString
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class PhoneProtocolTest {
    private val secret = "x".repeat(32)
    private val speech = ShortArray(1600) { 800 }
    private val silence = ShortArray(1600)

    @Test fun tokenInHeaderOnly() {
        for (host in listOf("localhost", "100.64.0.2", "192.168.10.2", "wss://mark.example")) {
            val request = PhoneProtocol.request(host, 8765, secret)
            assertFalse(request.url.toString().contains(secret))
            assertNull(request.url.query)
            assertEquals("Bearer $secret", request.header("Authorization"))
            assertEquals(host.startsWith("wss://"), request.url.isHttps)
        }
    }

    @Test fun noAmbiguousAddressOrCleartextInternetEndpoint() {
        for (host in listOf("192.168.0.1/?token=x", "100.128.0.1", "8.8.8.8", "192.168.0.1@host",
            "172.32.0.1", "10.0.0.02", "ws://not-local.example", "wss://host/path")) {
            assertThrows(IllegalArgumentException::class.java) { PhoneProtocol.request(host, 8765, secret) }
        }
        for (key in listOf("", "short", "replace-$secret", "$secret\r\n")) {
            assertThrows(IllegalArgumentException::class.java) { PhoneProtocol.request("localhost", 8765, key) }
        }
    }

    @Test fun actionsMustHaveTypedArguments() {
        fun valid(tool: String, args: String) = PhoneProtocol.validAction(
            JSONObject().put("tool", tool).put("arguments", JSONObject(args)), setOf("org.example")
        )
        assertTrue(valid("phone_alarm", """{"hour":7,"minute":0}"""))
        assertFalse(valid("phone_alarm", """{"hour":24,"minute":0}"""))
        assertFalse(valid("phone_alarm", """{"hour":"7","minute":0}"""))
        assertFalse(valid("phone_torch", """{"on":"false"}"""))
        assertFalse(valid("phone_media", "{}"))
        assertFalse(valid("phone_volume", """{"direction":"no"}"""))
        assertFalse(valid("phone_open_app", """{"package":"not/A/package"}"""))
        assertFalse(valid("phone_open_app", """{"package":"org.unknown"}"""))
        assertTrue(valid("phone_open_app", """{"package":"org.example"}"""))
        assertFalse(valid("phone_navigate", """{"destination":"Дом","mode":"walking&x=3"}"""))
        assertFalse(valid("unknown", "{}"))
    }

    @Test fun pendingCommandsAreOneShotAndExpireAfterOneMinute() {
        val pending = PendingAction()
        val command = JSONObject()
        pending.save(command, 500)
        assertSame(command, pending.take(600))
        assertNull(pending.take(610))
        pending.save(command, 500)
        assertNull(pending.take(60_500))
    }

    @Test fun wakeWordIsNotASubstringOrAnArbitraryEdit() {
        assertTrue(WakeMatcher.isWake("Эй, Марк!"))
        assertEquals("пауза", WakeMatcher.commandAfterWake("Эй, МАРК, пауза"))
        for (other in listOf("маркет", "маркетолог", "парк", "макет", "сумрак", "Марк2")) {
            assertFalse(other, WakeMatcher.isWake(other))
        }
    }

    @Test fun silenceDoesNotUploadOrContaminateTheNextRequest() {
        val turn = TalkTurn(0, followup = true, afterWake = false)
        for (i in 1..99) {
            assertEquals(TalkTurn.Result.LISTEN, turn.frame(i * 100L, silence, 1600, ""))
        }
        assertEquals(TalkTurn.Result.DISCARD, turn.frame(10_000, silence, 1600, ""))
        assertNull(turn.audioFallback())
    }

    @Test fun speechStartingLateIsStillAFollowup() {
        val turn = TalkTurn(0, followup = true, afterWake = false)
        assertEquals(TalkTurn.Result.LISTEN, turn.frame(9_900, speech, 1600, ""))
        assertEquals(TalkTurn.Result.LISTEN, turn.frame(10_100, speech, 1600, "07:30"))
        assertEquals(TalkTurn.Result.SEND, turn.frame(11_000, silence, 1600, "07:30"))
        assertTrue(turn.followup)
        assertEquals("07:30", turn.transcript)
        assertNull(turn.audioFallback())
    }

    @Test fun pcmFallbackOnlyForUnrecognizedSpeechAndInLittleEndian() {
        val turn = TalkTurn(0, followup = false, afterWake = true)
        turn.frame(500, speech, 1600, "Марк")
        val audio = turn.audioFallback()!!
        assertEquals(3200, audio.size)
        assertEquals(800, ByteBuffer.wrap(audio).order(ByteOrder.LITTLE_ENDIAN).short.toInt())
        turn.frame(700, speech, 1600, "Марк, громче")
        assertNull(turn.audioFallback())
        assertEquals("громче", turn.transcript)
    }

    @Test fun wavMustBeMonoPcmWithConsistentSizes() {
        val b = ByteBuffer.allocate(100).order(ByteOrder.LITTLE_ENDIAN)
        b.putInt(0, 0x46464952).putInt(4, 92).putInt(8, 0x45564157).putInt(12, 0x20746d66)
            .putInt(16, 16).putShort(20, 1).putShort(22, 1).putInt(24, 22050)
            .putShort(34, 16).putInt(36, 0x61746164).putInt(40, 56)
        assertEquals(22050, PhoneProtocol.wavSampleRate(b.array()))
        b.putShort(22, 2)
        assertNull(PhoneProtocol.wavSampleRate(b.array()))
        b.putShort(22, 1).putInt(40, Int.MAX_VALUE)
        assertNull(PhoneProtocol.wavSampleRate(b.array()))
    }

    @Test fun singleSocketTransmitsOnlyFallbackAudioAndKeepsReplyFlag() {
        val binaryBytes = AtomicInteger()
        val received = mutableListOf<JSONObject>()
        MockWebServer().use { server ->
            server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    binaryBytes.addAndGet(bytes.size)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val frame = JSONObject(text)
                    received.add(frame)
                    if (frame.getString("type") == "end") {
                        webSocket.send("""{"type":"answer","text":"Уточните","awaiting_reply":true}""")
                        webSocket.send("""{"type":"done"}""")
                    }
                }
            }))
            server.start()
            runBlocking {
                withTimeout(5_000) {
                    PhoneSocket(PhoneProtocol.request("localhost", server.port, secret)).use { socket ->
                        socket.open(JSONObject().put("type", "hello"))
                        val first = TalkTurn(0, followup = false, afterWake = false)
                        first.frame(100, speech, 1600, "включи")
                        assertTrue(socket.ask(first) { assertEquals("Уточните", it.getString("text")) })
                        assertEquals(0, binaryBytes.get())
                        val reply = TalkTurn(0, followup = true, afterWake = false)
                        reply.frame(100, speech, 1600, "да")
                        socket.ask(reply) {}
                        assertEquals(0, binaryBytes.get())
                        val third = TalkTurn(0, followup = true, afterWake = false)
                        third.frame(100, speech, 1600, "")
                        socket.ask(third) {}
                        assertEquals(3200, binaryBytes.get())
                    }
                }
            }
            val request = server.takeRequest(1, TimeUnit.SECONDS)!!
            assertEquals("/", request.path)
            assertEquals("Bearer $secret", request.getHeader("Authorization"))
            assertEquals(1, server.requestCount)
            assertEquals(listOf("hello", "end", "end", "end"), received.map { it.getString("type") })
            assertTrue(received[2].getBoolean("followup"))
            assertEquals("да", received[2].getString("asr_text"))
        }
    }

    @Test fun tokenRejectionDoesNotBecomeAReconnectLoop() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(401))
            server.start()
            assertThrows(BadToken::class.java) {
                runBlocking {
                    withTimeout(5_000) {
                        PhoneSocket(PhoneProtocol.request("localhost", server.port, secret)).use { socket ->
                            socket.open(JSONObject().put("type", "hello"))
                        }
                    }
                }
            }
            assertEquals(1, server.requestCount)
        }
    }

    @Test fun ignoreUnsolicitedCommandBeforeAnyTurn() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: okhttp3.Response) {
                    webSocket.send("""{"type":"answer","action":{"tool":"phone_torch","arguments":{"on":true}}}""")
                }
            }))
            server.start()
            assertThrows(java.io.IOException::class.java) {
                runBlocking {
                    withTimeout(5_000) {
                        PhoneSocket(PhoneProtocol.request("localhost", server.port, secret)).use { socket ->
                            socket.open(JSONObject().put("type", "hello"))
                            while (true) {
                                socket.checkConnection()
                                kotlinx.coroutines.delay(10)
                            }
                        }
                    }
                }
            }
        }
    }
}
