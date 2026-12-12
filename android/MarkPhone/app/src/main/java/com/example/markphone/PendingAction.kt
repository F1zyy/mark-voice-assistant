package com.example.markphone

import android.content.Context
import org.json.JSONObject

object PendingAction {
    private const val PREFS = "mark_pending"
    private const val KEY = "action"

    fun save(context: Context, action: JSONObject) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY, action.toString())
            .apply()
    }

    fun take(context: Context): JSONObject? {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val raw = prefs.getString(KEY, null) ?: return null
        prefs.edit().remove(KEY).apply()
        return try {
            JSONObject(raw)
        } catch (_: Exception) {
            null
        }
    }

    fun has(context: Context): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, null) != null
}
