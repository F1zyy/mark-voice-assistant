package com.example.markphone

import org.json.JSONObject

/** Device-unlock handoff stays in this service only; process death cannot replay old requests. */
internal class PendingAction {
    private var action: JSONObject? = null
    private var expiresAt = 0L

    fun save(value: JSONObject, now: Long) {
        action = value
        expiresAt = now + 60_000
    }

    fun clear() { action = null }

    fun take(now: Long): JSONObject? {
        val value = action
        clear()
        return value?.takeIf { now < expiresAt }
    }
}
