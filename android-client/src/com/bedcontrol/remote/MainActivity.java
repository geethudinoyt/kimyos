package com.bedcontrol.remote;

import android.Manifest;
import android.app.Activity;
import android.app.KeyguardManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.bluetooth.BluetoothAdapter;
import android.content.ActivityNotFoundException;
import android.content.pm.PackageManager;
import android.hardware.biometrics.BiometricPrompt;
import android.hardware.fingerprint.FingerprintManager;
import android.os.CancellationSignal;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Color;
import android.net.DhcpInfo;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import android.util.Log;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.ConsoleMessage;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

public class MainActivity extends Activity {

    private static final int DISCOVERY_PORT = 47801;
    private static final String NOTIF_CHANNEL = "kimyos_files";
    private WebView web;
    private volatile boolean discovering = false;
    private boolean pageLoaded = false;
    private String pendingPairLink = null;
    private boolean pendingOpenFiles = false;
    private volatile boolean appInForeground = true;
    private boolean askedNotificationPermission = false;
    private final Object watchLock = new Object();
    private volatile boolean watchActive = false;
    private String watchHost = "";
    private int watchPort = 47800;
    private String watchPin = "";
    private Thread watchThread = null;
    private String lastNotifiedShareKey = "";
    private static final int REQ_BT_PERM = 46;
    private static final int REQ_BT_ENABLE = 47;
    private static final int REQ_BT_DISCOVER = 48;
    private BtWake btWake;
    private String pendingBtAction = "";
    private final BtWake.Listener btStateListener = new BtWake.Listener() {
        @Override
        public void onBtState() {
            pushBtStatus();
        }
    };
    private final BtWake.ScanListener btScanListener = new BtWake.ScanListener() {
        @Override
        public void onBtScanChanged() {
            pushBtDevices();
            pushBtStatus();
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            btWake = BtWake.get(this);
            btWake.addListener(btStateListener);
            btWake.addScanListener(btScanListener);
        } catch (Exception ignored) {
        }

        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
        window.setStatusBarColor(Color.parseColor("#000000"));
        window.setNavigationBarColor(Color.parseColor("#000000"));

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#000000"));
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        s.setAllowContentAccess(true);
        s.setAllowFileAccessFromFileURLs(true);
        s.setAllowUniversalAccessFromFileURLs(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setTextZoom(100);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage cm) {
                Log.i("BedControlJS", cm.message() + " @" + cm.sourceId() + ":" + cm.lineNumber());
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                Log.e("BedControlJS", "WebView error " + error.getErrorCode() + " " + error.getDescription() + " " + request.getUrl());
            }
            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                pageLoaded = true;
                deliverPairLink();
                deliverOpenFiles();
            }
        });
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");

        setContentView(web);
        web.loadUrl("file:///android_asset/index.html");
        handleIntent(getIntent());
    }

    private void handleIntent(Intent intent) {
        if (intent == null) return;
        try {
            Uri data = intent.getData();
            if (data != null && "kimyos".equals(data.getScheme())) {
                pendingPairLink = data.toString();
                deliverPairLink();
            }
            if (intent.getBooleanExtra("open_files", false)) {
                intent.removeExtra("open_files");
                pendingOpenFiles = true;
                deliverOpenFiles();
            }
        } catch (Exception e) {
            Log.i("BedControlJS", "Intent handling failed: " + e.getMessage());
        }
    }

    private void deliverPairLink() {
        if (!pageLoaded || pendingPairLink == null) return;
        final String link = pendingPairLink;
        pendingPairLink = null;
        runJs("window.onPairingLink && window.onPairingLink(" + JSONObject.quote(link) + ")");
    }

    private void deliverOpenFiles() {
        if (!pageLoaded || !pendingOpenFiles) return;
        pendingOpenFiles = false;
        runJs("window.onOpenFiles && window.onOpenFiles()");
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_BT_PERM) return;
        boolean all = grantResults != null && grantResults.length > 0;
        if (grantResults != null) {
            for (int r : grantResults) if (r != PackageManager.PERMISSION_GRANTED) all = false;
        }
        if (all) {
            String action = pendingBtAction == null || pendingBtAction.isEmpty() ? "scan" : pendingBtAction;
            beginBtFlow(action);
        } else {
            Toast.makeText(this, "Nearby devices permission is needed for the Bluetooth keyboard", Toast.LENGTH_LONG).show();
            pushBtStatus();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_BT_ENABLE) {
            if (resultCode == RESULT_OK) {
                String action = pendingBtAction == null || pendingBtAction.isEmpty() ? "scan" : pendingBtAction;
                beginBtFlow(action);
            } else {
                Toast.makeText(this, "Bluetooth must be on for the Bluetooth keyboard", Toast.LENGTH_SHORT).show();
                pushBtStatus();
            }
            return;
        }
        if (requestCode == REQ_BT_DISCOVER) {
            if (resultCode != RESULT_CANCELED) {
                try {
                    btWake.noteVisible(Math.max(30, resultCode));
                } catch (Exception ignored) {
                }
                pushBtStatus();
            } else {
                Toast.makeText(this, "Phone visibility was cancelled", Toast.LENGTH_SHORT).show();
                pushBtStatus();
            }
            return;
        }
        if (requestCode == 45) {
            if (resultCode == RESULT_OK && data != null) {
                final String text = data.getStringExtra("qr");
                if (text != null && text.length() > 0) {
                    runJs("window.onQrScanResult && window.onQrScanResult(" + JSONObject.quote(text) + ")");
                }
            } else if (data != null) {
                final String error = data.getStringExtra("error");
                if (error != null && error.length() > 0) {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            Toast.makeText(MainActivity.this, error, Toast.LENGTH_LONG).show();
                        }
                    });
                }
            }
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
    }

    private void showShareNotification(int count, String names) {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel ch = new NotificationChannel(NOTIF_CHANNEL, "Files from PC", NotificationManager.IMPORTANCE_HIGH);
                ch.setDescription("New files ready to copy from Kimyos PC");
                nm.createNotificationChannel(ch);
            }
            Intent open = new Intent(this, MainActivity.class);
            open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            open.putExtra("open_files", true);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
            PendingIntent pi = PendingIntent.getActivity(this, 43, open, flags);
            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(this, NOTIF_CHANNEL);
            else b = new Notification.Builder(this);
            b.setSmallIcon(android.R.drawable.stat_sys_download_done)
             .setContentTitle("Kimyos: " + count + (count == 1 ? " file" : " files") + " ready from PC")
             .setContentText(names)
             .setAutoCancel(true)
             .setContentIntent(pi)
             .setPriority(Notification.PRIORITY_HIGH);
            if (Build.VERSION.SDK_INT >= 21) b.setCategory(Notification.CATEGORY_MESSAGE);
            nm.notify(47802, b.build());
        } catch (Exception ignored) {
        }
    }

    private void runShareWatch() {
        while (true) {
            final String host; final int port; final String pin;
            synchronized (watchLock) {
                if (!watchActive) break;
                host = watchHost; port = watchPort; pin = watchPin;
            }
            try {
                Thread.sleep(3000);
            } catch (InterruptedException e) {
                break;
            }
            synchronized (watchLock) {
                if (!watchActive) break;
            }
            if (appInForeground) continue;
            HttpURLConnection conn = null;
            try {
                URL u = new URL("http://" + host + ":" + port + "/api/shares");
                conn = (HttpURLConnection) u.openConnection();
                conn.setConnectTimeout(2500);
                conn.setReadTimeout(2500);
                conn.setUseCaches(false);
                conn.setRequestProperty("X-Pin", pin == null ? "" : pin);
                int code = conn.getResponseCode();
                if (code == 200) {
                    InputStream is = conn.getInputStream();
                    ByteArrayOutputStream bo = new ByteArrayOutputStream();
                    byte[] buf = new byte[4096];
                    int n;
                    while ((n = is.read(buf)) != -1) bo.write(buf, 0, n);
                    is.close();
                    JSONObject o = new JSONObject(new String(bo.toByteArray(), StandardCharsets.UTF_8));
                    JSONArray arr = o.optJSONArray("shares");
                    int count = arr == null ? 0 : arr.length();
                    if (count > 0) {
                        StringBuilder names = new StringBuilder();
                        StringBuilder key = new StringBuilder();
                        for (int i = 0; i < count && i < 3; i++) {
                            JSONObject s = arr.optJSONObject(i);
                            if (s == null) continue;
                            String nm = s.optString("name", "file");
                            if (i > 0) names.append(", ");
                            names.append(nm);
                            key.append(s.optString("id", nm)).append('|');
                        }
                        if (count > 3) names.append(" +").append(count - 3).append(" more");
                        String k = key.toString();
                        if (!k.equals(lastNotifiedShareKey)) {
                            lastNotifiedShareKey = k;
                            showShareNotification(count, names.toString());
                        }
                    } else {
                        lastNotifiedShareKey = "";
                    }
                }
            } catch (Exception ignored) {
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
    }

    private boolean biometricsReady() {
        if (Build.VERSION.SDK_INT < 28) return false;
        try {
            KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
            FingerprintManager fm = (FingerprintManager) getSystemService(Context.FINGERPRINT_SERVICE);
            return km != null && km.isDeviceSecure() && fm != null && fm.isHardwareDetected() && fm.hasEnrolledFingerprints();
        } catch (Exception e) {
            return false;
        }
    }

    /** Sends a standard Wake-on-LAN magic packet for the given MAC to LAN broadcast addresses. */
    private void sendMagicPacket(String mac) {
        DatagramSocket sock = null;
        try {
            String cleaned = mac == null ? "" : mac.replace(":", "").replace("-", "").replace(" ", "").trim().toUpperCase();
            if (cleaned.length() != 12) return;
            byte[] macBytes = new byte[6];
            for (int i = 0; i < 6; i++) {
                macBytes[i] = (byte) Integer.parseInt(cleaned.substring(i * 2, i * 2 + 2), 16);
            }
            byte[] packet = new byte[102];
            Arrays.fill(packet, 0, 6, (byte) 0xFF);
            for (int i = 0; i < 16; i++) {
                System.arraycopy(macBytes, 0, packet, 6 + i * 6, 6);
            }
            List<InetAddress> targets = new ArrayList<InetAddress>();
            targets.add(InetAddress.getByName("255.255.255.255"));
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                InetAddress bc = computeBroadcast(wm);
                if (bc != null && !targets.contains(bc)) targets.add(bc);
            }
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            int[] ports = new int[]{9, 7};
            for (int rep = 0; rep < 6; rep++) {
                for (int ti = 0; ti < targets.size(); ti++) {
                    InetAddress target = targets.get(ti);
                    for (int pi = 0; pi < ports.length; pi++) {
                        try {
                            sock.send(new DatagramPacket(packet, packet.length, target, ports[pi]));
                        } catch (Exception ignored) {
                        }
                    }
                }
                Thread.sleep(320);
            }
            Log.i("BedControlJS", "Wake-on-LAN magic packet sent for " + cleaned);
        } catch (Exception e) {
            Log.i("BedControlJS", "Wake-on-LAN failed: " + e.getMessage());
        } finally {
            if (sock != null) {
                try { sock.close(); } catch (Exception ignored) { }
            }
        }
    }

    private void runJs(final String js) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (web != null) web.evaluateJavascript(js, null);
            }
        });
    }

    private File inboxFileOrNull(String name) {
        try {
            File f = InboxProvider.resolve(this, name);
            return f.isFile() ? f : null;
        } catch (Exception e) {
            return null;
        }
    }

    private void downloadInboxFile(final String url, final String pin, final String id, final String filename) {
        final String safe = InboxProvider.safeName(filename);
        HttpURLConnection conn = null;
        InputStream in = null;
        FileOutputStream out = null;
        File tmp = null;
        try {
            if (url == null || !(url.startsWith("http://") || url.startsWith("https://"))) {
                throw new IOException("Invalid file address");
            }
            File dir = InboxProvider.inboxDir(this);
            File target = new File(dir, safe);
            tmp = new File(dir, ".part-" + safe);
            conn = (HttpURLConnection) new URL(url).openConnection();
            conn.setConnectTimeout(7000);
            conn.setReadTimeout(20000);
            conn.setUseCaches(false);
            conn.setRequestProperty("X-Pin", pin == null ? "" : pin);
            int code = conn.getResponseCode();
            if (code != 200) throw new IOException("PC replied HTTP " + code);
            long total = -1;
            try {
                String cl = conn.getHeaderField("Content-Length");
                if (cl != null) total = Long.parseLong(cl.trim());
            } catch (Exception ignored) {
            }
            in = conn.getInputStream();
            out = new FileOutputStream(tmp);
            byte[] buf = new byte[65536];
            long received = 0;
            long lastReport = 0;
            int n;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
                received += n;
                long now = System.currentTimeMillis();
                if (now - lastReport > 140) {
                    lastReport = now;
                    runJs("window.__onDownloadProgress && window.__onDownloadProgress(" + JSONObject.quote(id) + "," + received + "," + total + ")");
                }
            }
            out.flush();
            out.close();
            out = null;
            in.close();
            in = null;
            if (target.exists() && !target.delete()) throw new IOException("Could not replace old file");
            if (!tmp.renameTo(target)) throw new IOException("Could not save file");
            tmp = null;
            runJs("window.__onDownloadDone && window.__onDownloadDone(" + JSONObject.quote(id) + "," + JSONObject.quote(target.getName()) + ",true," + JSONObject.quote("") + ")");
        } catch (Exception e) {
            if (out != null) { try { out.close(); } catch (Exception ignored) { } }
            if (in != null) { try { in.close(); } catch (Exception ignored) { } }
            if (tmp != null) { try { tmp.delete(); } catch (Exception ignored) { } }
            String msg = e.getMessage() == null ? "Copy failed" : e.getMessage();
            runJs("window.__onDownloadDone && window.__onDownloadDone(" + JSONObject.quote(id) + "," + JSONObject.quote(safe) + ",false," + JSONObject.quote(msg) + ")");
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    private String listInboxJson() {
        try {
            File dir = InboxProvider.inboxDir(this);
            File[] files = dir.listFiles();
            if (files == null) files = new File[0];
            Arrays.sort(files, new Comparator<File>() {
                @Override
                public int compare(File a, File b) {
                    return Long.compare(b.lastModified(), a.lastModified());
                }
            });
            JSONArray arr = new JSONArray();
            long totalBytes = 0;
            for (int i = 0; i < files.length; i++) {
                File f = files[i];
                String name = f.getName();
                if (!f.isFile() || name.endsWith(".part") || name.startsWith(".part-")) continue;
                JSONObject o = new JSONObject();
                o.put("name", name);
                o.put("size", f.length());
                o.put("mtime", f.lastModified());
                o.put("mime", InboxProvider.mimeFor(name));
                o.put("isApk", name.toLowerCase().endsWith(".apk"));
                arr.put(o);
                totalBytes += f.length();
            }
            JSONObject root = new JSONObject();
            root.put("ok", true);
            root.put("files", arr);
            root.put("totalBytes", totalBytes);
            return root.toString();
        } catch (Exception e) {
            return "{\"ok\":false,\"files\":[]}";
        }
    }

    private class Bridge {
        @JavascriptInterface
        public void discover() {
            startDiscovery();
        }

        @JavascriptInterface
        public void wakeLan(final String mac) {
            Thread t = new Thread(new Runnable() {
                @Override
                public void run() {
                    sendMagicPacket(mac);
                }
            }, "bedcontrol-wol");
            t.setDaemon(true);
            t.start();
        }

        @JavascriptInterface
        public void setKeepScreenOn(final boolean on) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (web != null) {
                        web.setKeepScreenOn(on);
                    }
                }
            });
        }

        @JavascriptInterface
        public void vibrate(final int ms) {
            try {
                Vibrator v = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
                if (v == null || !v.hasVibrator()) return;
                int duration = Math.max(1, Math.min(ms, 60));
                if (Build.VERSION.SDK_INT >= 26) {
                    v.vibrate(VibrationEffect.createOneShot(duration, VibrationEffect.DEFAULT_AMPLITUDE));
                } else {
                    v.vibrate(duration);
                }
            } catch (Exception ignored) {
            }
        }

        @JavascriptInterface
        public void downloadFile(final String url, final String pin, final String id, final String filename) {
            Thread t = new Thread(new Runnable() {
                @Override
                public void run() {
                    downloadInboxFile(url, pin, id, filename);
                }
            }, "kimyos-download");
            t.setDaemon(true);
            t.start();
        }

        @JavascriptInterface
        public String listInbox() {
            return listInboxJson();
        }

        @JavascriptInterface
        public boolean deleteInboxFile(String name) {
            try {
                File f = InboxProvider.resolve(MainActivity.this, name);
                return !f.exists() || f.delete();
            } catch (Exception e) {
                return false;
            }
        }

        @JavascriptInterface
        public boolean clearInbox() {
            try {
                File dir = InboxProvider.inboxDir(MainActivity.this);
                File[] files = dir.listFiles();
                if (files == null) return true;
                boolean ok = true;
                for (int i = 0; i < files.length; i++) {
                    String n = files[i].getName();
                    if (files[i].isFile() && !n.endsWith(".part") && !n.startsWith(".part-")) {
                        if (!files[i].delete()) ok = false;
                    }
                }
                return ok;
            } catch (Exception e) {
                return false;
            }
        }

        @JavascriptInterface
        public String installInboxFile(final String name) {
            final File f = inboxFileOrNull(name);
            if (f == null) return "error:File not found";
            if (Build.VERSION.SDK_INT >= 26 && !getPackageManager().canRequestPackageInstalls()) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        try {
                            Intent s = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName()));
                            s.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                            startActivity(s);
                        } catch (Exception e) {
                            Toast.makeText(MainActivity.this, "Open Settings and allow installs for Kimyos", Toast.LENGTH_LONG).show();
                        }
                    }
                });
                return "need_permission";
            }
            final Uri uri = InboxProvider.uriFor(f.getName());
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        Intent i = new Intent(Intent.ACTION_VIEW);
                        i.setDataAndType(uri, "application/vnd.android.package-archive");
                        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                        i.setClipData(ClipData.newRawUri("", uri));
                        startActivity(i);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Could not open the Android installer", Toast.LENGTH_LONG).show();
                    }
                }
            });
            return "ok";
        }

        @JavascriptInterface
        public String openInboxFile(final String name, final String mime) {
            final File f = inboxFileOrNull(name);
            if (f == null) return "error:File not found";
            final Uri uri = InboxProvider.uriFor(f.getName());
            final String type = (mime == null || mime.length() == 0) ? InboxProvider.mimeFor(f.getName()) : mime;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        Intent i = new Intent(Intent.ACTION_VIEW);
                        i.setDataAndType(uri, type);
                        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                        i.setClipData(ClipData.newRawUri("", uri));
                        startActivity(Intent.createChooser(i, "Open with"));
                    } catch (ActivityNotFoundException e) {
                        Toast.makeText(MainActivity.this, "No app on the phone can open this file", Toast.LENGTH_LONG).show();
                    }
                }
            });
            return "ok";
        }

        @JavascriptInterface
        public void setOrientation(final boolean landscape) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        setRequestedOrientation(landscape ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE : ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
                    } catch (Exception ignored) {
                    }
                }
            });
        }

        @JavascriptInterface
        public boolean biometricAvailable() {
            return biometricsReady();
        }

        @JavascriptInterface
        public void authenticateBiometric() {
            if (Build.VERSION.SDK_INT < 28) {
                runJs("window.onBiometricResult && window.onBiometricResult(false)");
                return;
            }
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        BiometricPrompt prompt = new BiometricPrompt.Builder(MainActivity.this)
                            .setTitle("Unlock Kimyos")
                            .setSubtitle("Confirm it is you to open Kimyos")
                            .setNegativeButton("Use app PIN", getMainExecutor(), new android.content.DialogInterface.OnClickListener() {
                                @Override
                                public void onClick(android.content.DialogInterface d, int which) {
                                    runJs("window.onBiometricResult && window.onBiometricResult(false)");
                                }
                            })
                            .build();
                        prompt.authenticate(new CancellationSignal(), getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                            @Override
                            public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                                runJs("window.onBiometricResult && window.onBiometricResult(true)");
                            }
                            @Override
                            public void onAuthenticationError(int errorCode, CharSequence errString) {
                                runJs("window.onBiometricResult && window.onBiometricResult(false)");
                            }
                            @Override
                            public void onAuthenticationFailed() {
                            }
                        });
                    } catch (Exception e) {
                        runJs("window.onBiometricResult && window.onBiometricResult(false)");
                    }
                }
            });
        }

        @JavascriptInterface
        public void setWatch(final String host, final int port, final String pin, final boolean active) {
            synchronized (watchLock) {
                boolean wasActive = watchActive;
                String oldHost = watchHost;
                watchHost = host == null ? "" : host;
                watchPort = port > 0 ? port : 47800;
                watchPin = pin == null ? "" : pin;
                watchActive = active && watchHost.length() > 0;
                if (!watchActive) {
                    lastNotifiedShareKey = "";
                } else if (!wasActive || !oldHost.equals(watchHost)) {
                    lastNotifiedShareKey = "";
                    if (watchThread == null || !watchThread.isAlive()) {
                        watchThread = new Thread(new Runnable() {
                            @Override
                            public void run() {
                                runShareWatch();
                            }
                        }, "kimyos-share-watch");
                        watchThread.setDaemon(true);
                        watchThread.start();
                    }
                }
            }
        }

        @JavascriptInterface
        public void requestNotificationPermission() {
            if (Build.VERSION.SDK_INT >= 33 && !askedNotificationPermission) {
                if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                    askedNotificationPermission = true;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 44);
                            } catch (Exception ignored) {
                            }
                        }
                    });
                }
            }
        }

        @JavascriptInterface
        public void scanQr() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        startActivityForResult(new Intent(MainActivity.this, QrScanActivity.class), 45);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Could not open the QR scanner", Toast.LENGTH_LONG).show();
                    }
                }
            });
        }

        @JavascriptInterface
        public void btWakeSetup() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        startActivity(new Intent(MainActivity.this, BtWakeActivity.class));
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Could not open Bluetooth wake setup", Toast.LENGTH_LONG).show();
                    }
                }
            });
        }

        @JavascriptInterface
        public void btWakeAutoPair() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        Intent i = new Intent(MainActivity.this, BtWakeActivity.class);
                        i.putExtra(BtWakeActivity.EXTRA_AUTO, true);
                        startActivity(i);
                    } catch (Exception e) {
                        Toast.makeText(MainActivity.this, "Could not open Bluetooth wake setup", Toast.LENGTH_LONG).show();
                    }
                }
            });
        }

        @JavascriptInterface
        public boolean btWakeSend() {
            try {
                return BtWake.get(MainActivity.this).sendWakeKey();
            } catch (Exception e) {
                return false;
            }
        }

        @JavascriptInterface
        public String btWakeInfo() {
            try {
                return BtWake.get(MainActivity.this).infoJson();
            } catch (Exception e) {
                return "{}";
            }
        }

        @JavascriptInterface
        public void btWakeStart() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    beginBtFlow("scan");
                }
            });
        }

        @JavascriptInterface
        public void btWakeVisible() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    beginBtFlow("visible");
                }
            });
        }

        @JavascriptInterface
        public void btWakePair(final String addr) {
            try {
                btWake.pairWith(addr);
            } catch (Exception ignored) {
            }
            pushBtStatus();
            pushBtDevices();
        }

        @JavascriptInterface
        public void btWakeForget() {
            try {
                btWake.disable();
            } catch (Exception ignored) {
            }
            pushBtStatus();
            pushBtDevices();
        }

        @JavascriptInterface
        public void btWakeRefresh() {
            pushBtStatus();
            pushBtDevices();
        }

        @JavascriptInterface
        public String platform() {
            return "android";
        }

        @JavascriptInterface
        public void toast(final String message) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    Toast.makeText(MainActivity.this, message, Toast.LENGTH_SHORT).show();
                }
            });
        }
    }

    private void pushBtStatus() {
        try {
            if (web == null || btWake == null) return;
            runJs("window.onBtStatus && window.onBtStatus(" + JSONObject.quote(btWake.infoJson()) + ")");
        } catch (Exception ignored) {
        }
    }

    private void pushBtDevices() {
        try {
            if (web == null || btWake == null) return;
            runJs("window.onBtDevices && window.onBtDevices(" + JSONObject.quote(btWake.foundJson()) + ")");
        } catch (Exception ignored) {
        }
    }

    private String[] missingBtPermissions() {
        java.util.List<String> need = new ArrayList<String>();
        if (Build.VERSION.SDK_INT >= 31) {
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_CONNECT);
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_SCAN);
        } else if (Build.VERSION.SDK_INT >= 23) {
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.ACCESS_FINE_LOCATION);
        }
        return need.toArray(new String[0]);
    }

    private void beginBtFlow(String action) {
        try {
            pendingBtAction = action == null ? "scan" : action;
            if (btWake == null || !BtWake.sdkOk() || !btWake.isSupported()) {
                Toast.makeText(this, "This phone cannot act as a Bluetooth keyboard (Android 9+ needed)", Toast.LENGTH_LONG).show();
                pushBtStatus();
                return;
            }
            String[] need = missingBtPermissions();
            if (need.length > 0) {
                requestPermissions(need, REQ_BT_PERM);
                return;
            }
            if (!btWake.isBluetoothOn()) {
                try {
                    startActivityForResult(new Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE), REQ_BT_ENABLE);
                } catch (Exception e) {
                    Toast.makeText(this, "Turn on Bluetooth to continue", Toast.LENGTH_SHORT).show();
                }
                return;
            }
            runBtAction(pendingBtAction);
        } catch (Exception e) {
            Toast.makeText(this, "Bluetooth error: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private void runBtAction(String action) {
        try {
            btWake.enableAndStart();
            if ("visible".equals(action)) {
                Intent i = new Intent(BluetoothAdapter.ACTION_REQUEST_DISCOVERABLE);
                i.putExtra(BluetoothAdapter.EXTRA_DISCOVERABLE_DURATION, 180);
                startActivityForResult(i, REQ_BT_DISCOVER);
            } else {
                boolean ok = btWake.startScan();
                if (!ok) Toast.makeText(this, "Could not start Bluetooth search", Toast.LENGTH_SHORT).show();
            }
        } catch (Exception e) {
            Toast.makeText(this, "Bluetooth error: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
        pushBtStatus();
        pushBtDevices();
    }

    private InetAddress computeBroadcast(WifiManager wm) {
        try {
            DhcpInfo d = wm.getDhcpInfo();
            if (d == null) return null;
            int ip = d.ipAddress;
            int mask = d.netmask;
            if (ip == 0 || mask == 0) return null;
            int bc = (ip & mask) | ~mask;
            byte[] b = new byte[4];
            b[0] = (byte) (bc & 0xff);
            b[1] = (byte) ((bc >> 8) & 0xff);
            b[2] = (byte) ((bc >> 16) & 0xff);
            b[3] = (byte) ((bc >> 24) & 0xff);
            return InetAddress.getByAddress(b);
        } catch (Exception e) {
            return null;
        }
    }

    private void startDiscovery() {
        if (discovering) return;
        discovering = true;
        Thread t = new Thread(new Runnable() {
            @Override
            public void run() {
                WifiManager.MulticastLock lock = null;
                DatagramSocket sock = null;
                try {
                    WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                    if (wm != null) {
                        lock = wm.createMulticastLock("bedcontrol_discovery");
                        lock.setReferenceCounted(false);
                        lock.acquire();
                    }
                    sock = new DatagramSocket();
                    sock.setBroadcast(true);
                    sock.setSoTimeout(300);

                    byte[] payload = "BEDCONTROL_DISCOVER_V1".getBytes(StandardCharsets.UTF_8);
                    List<InetAddress> targets = new ArrayList<InetAddress>();
                    targets.add(InetAddress.getByName("255.255.255.255"));
                    if (wm != null) {
                        InetAddress bc = computeBroadcast(wm);
                        if (bc != null && !targets.contains(bc)) targets.add(bc);
                    }

                    long deadline = System.currentTimeMillis() + 3600;
                    long nextSend = 0;
                    Set<String> seen = new HashSet<String>();
                    byte[] buf = new byte[2048];

                    while (System.currentTimeMillis() < deadline) {
                        long now = System.currentTimeMillis();
                        if (now >= nextSend) {
                            for (int i = 0; i < targets.size(); i++) {
                                try {
                                    sock.send(new DatagramPacket(payload, payload.length, targets.get(i), DISCOVERY_PORT));
                                } catch (Exception ignored) {
                                }
                            }
                            nextSend = now + 700;
                        }
                        try {
                            DatagramPacket rp = new DatagramPacket(buf, buf.length);
                            sock.receive(rp);
                            String text = new String(rp.getData(), rp.getOffset(), rp.getLength(), StandardCharsets.UTF_8);
                            if (text.startsWith("{") && text.contains("BedControl") && seen.add(text)) {
                                final String json = text;
                                runOnUiThread(new Runnable() {
                                    @Override
                                    public void run() {
                                        if (web != null) {
                                            String js = "window.onPcDiscovered && window.onPcDiscovered(" + JSONObject.quote(json) + ")";
                                            web.evaluateJavascript(js, null);
                                        }
                                    }
                                });
                            }
                        } catch (SocketTimeoutException ignored) {
                        } catch (Exception ignored) {
                        }
                    }
                } catch (Exception ignored) {
                } finally {
                    if (sock != null) {
                        try { sock.close(); } catch (Exception ignored) { }
                    }
                    if (lock != null) {
                        try { lock.release(); } catch (Exception ignored) { }
                    }
                    discovering = false;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            if (web != null) {
                                web.evaluateJavascript("window.onDiscoverDone && window.onDiscoverDone()", null);
                            }
                        }
                    });
                }
            }
        }, "bedcontrol-discovery");
        t.setDaemon(true);
        t.start();
    }

    @Override
    public void onBackPressed() {
        if (web == null) {
            super.onBackPressed();
            return;
        }
        web.evaluateJavascript("(window.handleBack && window.handleBack()) || 'exit'", new ValueCallback<String>() {
            @Override
            public void onReceiveValue(String value) {
                if (value != null && value.contains("handled")) {
                    return;
                }
                moveTaskToBack(true);
            }
        });
    }

    @Override
    protected void onPause() {
        appInForeground = false;
        if (web != null) {
            web.evaluateJavascript("window.onAppPause && window.onAppPause()", null);
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        appInForeground = true;
        try {
            BtWake.get(this).onForeground();
        } catch (Exception ignored) {
        }
        if (web != null) {
            web.evaluateJavascript("window.onAppResume && window.onAppResume()", null);
        }
        if (pageLoaded) {
            pushBtStatus();
            pushBtDevices();
        }
    }

    @Override
    protected void onDestroy() {
        try {
            if (btWake != null) {
                btWake.removeListener(btStateListener);
                btWake.removeScanListener(btScanListener);
            }
        } catch (Exception ignored) {
        }
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
