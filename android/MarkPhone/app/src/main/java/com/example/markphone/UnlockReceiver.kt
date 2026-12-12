package com.example.markphone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class UnlockReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_USER_PRESENT) {
            try {
                context.startService(Intent(context, MarkService::class.java).apply {
                    action = MarkService.ACTION_FLUSH_PENDING
                })
            } catch (_: Exception) {
            }
        }
    }
}
