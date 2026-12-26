package dev.ultimateprinter.eye

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo

/** Runs while the plotter hangs on the phone: without it Android freezes the app, and the pen with it, once another app is in front. */
class Keep : Service() {
    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, id: Int): Int {
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("plotter", "Plotter", NotificationManager.IMPORTANCE_LOW))
        val note = Notification.Builder(this, "plotter").setSmallIcon(R.drawable.icon).setContentTitle("The plotter is connected").setOngoing(true).build()
        startForeground(1, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        return START_NOT_STICKY
    }
}
