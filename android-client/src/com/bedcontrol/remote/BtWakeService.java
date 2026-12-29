package com.bedcontrol.remote;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/**
 * Keeps the Bluetooth HID keyboard registered and the "Wake PC" action available while the
 * phone is asleep or Kimyos is in the background. Android unregisters BluetoothHidDevice apps
 * whose UID drops below IMPORTANCE_VISIBLE (no foreground activity and no foreground service);
 * a foreground service of type connectedDevice holds the process at IMPORTANCE_FOREGROUND_SERVICE,
 * so the phone stays a working Bluetooth keyboard like an alarm app stays alive.
 * The ongoing notification has a "Wake PC" action that sends the Spacebar twice without
 * opening the app. Nothing here is installed on the PC.
 */
public class BtWakeService extends Service {
    public static final String ACTION_WAKE = "com.bedcontrol.remote.action.BT_WAKE";
    private static final String CHANNEL = "kimyos_keyboard";
    private static final int NOTIF_ID = 47802;
    private static volatile boolean active = false;
    private static volatile long wakeSentAt = 0L;

    public static boolean isActive() {
        return active;
    }

    public static void start(Context ctx) {
        if (active) return;
        try {
            if (ctx == null) return;
            Context c = ctx.getApplicationContext();
            if (!BtWake.hasBtPermission(c)) return;
            Intent i = new Intent(c, BtWakeService.class);
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
            else c.startService(i);
        } catch (Exception ignored) {
        }
    }

    public static void stop(Context ctx) {
        try {
            if (ctx == null) return;
            ctx.getApplicationContext().stopService(new Intent(ctx.getApplicationContext(), BtWakeService.class));
        } catch (Exception ignored) {
        }
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                if (nm != null && nm.getNotificationChannel(CHANNEL) == null) {
                    NotificationChannel ch = new NotificationChannel(CHANNEL, "Bluetooth keyboard", NotificationManager.IMPORTANCE_LOW);
                    ch.setDescription("Keeps the Kimyos Bluetooth keyboard ready to wake your PC");
                    ch.setShowBadge(false);
                    nm.createNotificationChannel(ch);
                }
            } catch (Exception ignored) {
            }
        }
    }

    private int piFlags() {
        int f = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) f |= PendingIntent.FLAG_IMMUTABLE;
        return f;
    }

    private Notification buildNotification() {
        Intent open = new Intent(this, MainActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPi = PendingIntent.getActivity(this, 0, open, piFlags());
        Intent wake = new Intent(this, BtWakeService.class);
        wake.setAction(ACTION_WAKE);
        PendingIntent wakePi = PendingIntent.getService(this, 1, wake, piFlags());
        boolean justWoke = wakeSentAt > 0 && (System.currentTimeMillis() - wakeSentAt) < 4000;
        String text = justWoke ? "Wake key sent - Spacebar pressed twice" : "Active - tap Wake PC to wake your laptop (Space x2)";
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(this, CHANNEL);
        else b = new Notification.Builder(this);
        b.setSmallIcon(R.drawable.ic_stat_bt)
                .setContentTitle("Kimyos Bluetooth keyboard")
                .setContentText(text)
                .setContentIntent(openPi)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_SERVICE);
        b.addAction(R.drawable.ic_stat_bt, "Wake PC", wakePi);
        return b.build();
    }

    private void goForeground() {
        try {
            Notification n = buildNotification();
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
            } else {
                startForeground(NOTIF_ID, n);
            }
        } catch (Exception e) {
            try {
                startForeground(NOTIF_ID, buildNotification());
            } catch (Exception ignored) {
            }
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        active = true;
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        active = true;
        goForeground();
        boolean wake = intent != null && ACTION_WAKE.equals(intent.getAction());
        if (wake) {
            wakeSentAt = System.currentTimeMillis();
            try {
                BtWake.get(this).sendWakeKey();
            } catch (Exception ignored) {
            }
            // Refresh the notification shortly after so the text resets.
            try {
                NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
                if (nm != null) nm.notify(NOTIF_ID, buildNotification());
            } catch (Exception ignored) {
            }
        } else {
            try {
                BtWake.get(this).startAndRegister();
            } catch (Exception ignored) {
            }
        }
        return START_STICKY;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        // Keep running when the app is swiped from recents so the keyboard stays armed.
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onDestroy() {
        active = false;
        try {
            stopForeground(true);
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
