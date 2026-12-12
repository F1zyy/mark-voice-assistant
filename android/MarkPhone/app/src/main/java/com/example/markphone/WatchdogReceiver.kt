package com.example.markphone

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class WatchdogReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!MarkWakeService.running) {
            try {
                context.startForegroundService(Intent(context, MarkWakeService::class.java))
            } catch (_: Exception) {
            }
        }
    }
}
