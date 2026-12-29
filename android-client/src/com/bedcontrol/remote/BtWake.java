package com.bedcontrol.remote;

import android.Manifest;
import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothHidDevice;
import android.bluetooth.BluetoothHidDeviceAppSdpSettings;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Optional "Bluetooth wake key": the phone registers itself as a standard Bluetooth HID
 * keyboard for the PC (report descriptor below). Windows Modern Standby arms paired
 * Bluetooth HID keyboards as wake sources, so a Spacebar key press can bring the laptop back
 * from real Sleep (Modern Standby) without Wake-on-LAN. Pure public Android APIs (API 28+);
 * no root and nothing installed or changed on the PC.
 *
 * Also handles discovering nearby PCs and pairing from inside the Kimyos web UI (foundJson,
 * startScan, pairWith, noteVisible) and keeps the keyboard registered while the app is in the
 * background through {@link BtWakeService}.
 */
public final class BtWake {
    private static final String TAG = "KimyosBtWake";
    private static final String PREFS = "kimyos_bt";
    private static final String K_ENABLED = "enabled";
    private static final String K_HOST = "host_addr";
    private static final String K_HOST_NAME = "host_name";

    private static BtWake sInstance;

    public interface Listener {
        void onBtState();
    }

    public interface ScanListener {
        void onBtScanChanged();
    }

    private final Context app;
    private final SharedPreferences prefs;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final ExecutorService callbackExec = Executors.newSingleThreadExecutor();
    private final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<Listener>();
    private final CopyOnWriteArrayList<ScanListener> scanListeners = new CopyOnWriteArrayList<ScanListener>();
    private final Object lock = new Object();
    private final Object scanLock = new Object();

    private BluetoothAdapter adapter;
    private Object proxyObj;      // BluetoothHidDevice on API 28+
    private Object callbackObj;   // BluetoothHidDevice.Callback on API 28+
    private boolean proxyRequested = false;
    private volatile boolean registered = false;
    private volatile int connState = BluetoothProfile.STATE_DISCONNECTED;
    private volatile String hostAddr = "";
    private volatile String hostName = "";
    private volatile String lastError = "";

    // Discovery / pairing state (used by the in-app Bluetooth keyboard card)
    private final Map<String, BluetoothDevice> foundDevices = new LinkedHashMap<String, BluetoothDevice>();
    private final List<String> foundOrder = new ArrayList<String>();
    private BroadcastReceiver scanReceiver;
    private boolean scanReceiverRegistered = false;
    private volatile boolean scanning = false;
    private volatile String pendingPairAddr = "";
    private volatile long visibleUntil = 0L;

    /** Standard 63-byte HID report descriptor for a 6-key rollover boot keyboard. */
    static final byte[] REPORT_DESC = new byte[]{
            0x05, 0x01, 0x09, 0x06, (byte) 0xA1, 0x01, 0x05, 0x07,
            0x19, (byte) 0xE0, 0x29, (byte) 0xE7, 0x15, 0x00, 0x25, 0x01,
            0x75, 0x01, (byte) 0x95, 0x08, (byte) 0x81, 0x02, 0x75, 0x08,
            (byte) 0x95, 0x01, (byte) 0x81, 0x01, 0x05, 0x08, 0x19, 0x01,
            0x29, 0x05, 0x75, 0x01, (byte) 0x95, 0x05, (byte) 0x91, 0x02,
            0x75, 0x03, (byte) 0x95, 0x01, (byte) 0x91, 0x01, 0x05, 0x07,
            0x19, 0x00, 0x29, 0x65, 0x15, 0x00, 0x25, 0x65, 0x75, 0x08,
            (byte) 0x95, 0x06, (byte) 0x81, 0x00, (byte) 0xC0
    };

    /** Spacebar usage (0x2C): a normal key press is the classic keyboard wake for Modern Standby.
     *  Wake presses it twice (down/up, down/up). */
    static final byte[] KEY_DOWN = new byte[]{0, 0, 0x2C, 0, 0, 0, 0, 0};
    static final byte[] KEY_UP = new byte[]{0, 0, 0, 0, 0, 0, 0, 0};

    private BtWake(Context ctx) {
        app = ctx.getApplicationContext();
        prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        hostAddr = prefs.getString(K_HOST, "");
        hostName = prefs.getString(K_HOST_NAME, "");
        try {
            BluetoothManager bm = (BluetoothManager) app.getSystemService(Context.BLUETOOTH_SERVICE);
            adapter = bm != null ? bm.getAdapter() : BluetoothAdapter.getDefaultAdapter();
        } catch (Exception e) {
            adapter = null;
        }
    }

    public static synchronized BtWake get(Context ctx) {
        if (sInstance == null) sInstance = new BtWake(ctx);
        return sInstance;
    }

    public static boolean sdkOk() {
        return Build.VERSION.SDK_INT >= 28;
    }

    /** Returns true when the runtime permission needed for HID/Bluetooth calls is granted. */
    public static boolean hasBtPermission(Context ctx) {
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                return ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
            }
        } catch (Exception ignored) {
        }
        return true;
    }

    public boolean isSupported() {
        return sdkOk() && adapter != null;
    }

    public boolean isEnabledPref() {
        return prefs.getBoolean(K_ENABLED, false);
    }

    public boolean isBluetoothOn() {
        try {
            return adapter != null && adapter.isEnabled();
        } catch (Exception e) {
            return false;
        }
    }

    public boolean isRegistered() {
        return registered;
    }

    public boolean isConnected() {
        return connState == BluetoothProfile.STATE_CONNECTED;
    }

    public String getHostAddr() {
        return hostAddr == null ? "" : hostAddr;
    }

    public String getHostName() {
        return hostName == null ? "" : hostName;
    }

    public String getLastError() {
        return lastError == null ? "" : lastError;
    }

    public String getAdapterName() {
        try {
            if (adapter != null) {
                String n = adapter.getName();
                if (n != null) return n;
            }
        } catch (Exception ignored) {
        }
        return "";
    }

    public void addListener(Listener l) {
        if (l != null && !listeners.contains(l)) listeners.add(l);
    }

    public void removeListener(Listener l) {
        listeners.remove(l);
    }

    public void addScanListener(ScanListener l) {
        if (l != null && !scanListeners.contains(l)) scanListeners.add(l);
    }

    public void removeScanListener(ScanListener l) {
        scanListeners.remove(l);
    }

    private void notifyChanged() {
        for (Listener l : listeners) {
            try {
                l.onBtState();
            } catch (Exception ignored) {
            }
        }
    }

    private void notifyScanChanged() {
        for (ScanListener l : scanListeners) {
            try {
                l.onBtScanChanged();
            } catch (Exception ignored) {
            }
        }
    }

    /** Called whenever the app comes to the foreground; re-arms the keyboard if it was set up. */
    public void onForeground() {
        if (!isEnabledPref() || !isSupported() || !hasBtPermission(app)) return;
        if (!isBluetoothOn()) return;
        startAndRegister();
    }

    /** User turned Bluetooth wake on (explicitly, from the pairing flow). */
    public void enableAndStart() {
        prefs.edit().putBoolean(K_ENABLED, true).apply();
        startAndRegister();
    }

    /** User removed Bluetooth wake / pairing. */
    public void disable() {
        prefs.edit().putBoolean(K_ENABLED, false).remove(K_HOST).remove(K_HOST_NAME).apply();
        hostAddr = "";
        hostName = "";
        pendingPairAddr = "";
        visibleUntil = 0L;
        stopScan();
        unregisterInternal();
        try {
            BtWakeService.stop(app);
        } catch (Exception ignored) {
        }
        notifyChanged();
        notifyScanChanged();
    }

    /** Opens the HID device profile and registers our keyboard app (API 28+). */
    public void startAndRegister() {
        if (!isSupported()) {
            lastError = "Bluetooth HID is not supported on this phone";
            notifyChanged();
            return;
        }
        if (!hasBtPermission(app)) {
            lastError = "Bluetooth permission not granted";
            notifyChanged();
            return;
        }
        if (!isBluetoothOn()) {
            lastError = "Bluetooth is off";
            notifyChanged();
            return;
        }
        lastError = "";
        if (Build.VERSION.SDK_INT < 28) return;
        if (isEnabledPref()) {
            try {
                BtWakeService.start(app);
            } catch (Exception ignored) {
            }
        }
        synchronized (lock) {
            if (proxyObj != null) {
                if (!registered) registerInternal();
                return;
            }
            if (proxyRequested) return;
            proxyRequested = true;
        }
        try {
            adapter.getProfileProxy(app, new BluetoothProfile.ServiceListener() {
                @Override
                public void onServiceConnected(int profile, BluetoothProfile proxy) {
                    if (profile != BluetoothProfile.HID_DEVICE) return;
                    synchronized (lock) {
                        proxyObj = proxy;
                        proxyRequested = false;
                    }
                    Log.i(TAG, "HID device profile connected");
                    registerInternal();
                }

                @Override
                public void onServiceDisconnected(int profile) {
                    if (profile != BluetoothProfile.HID_DEVICE) return;
                    synchronized (lock) {
                        proxyObj = null;
                        proxyRequested = false;
                    }
                    registered = false;
                    connState = BluetoothProfile.STATE_DISCONNECTED;
                    lastError = "HID profile disconnected";
                    notifyChanged();
                }
            }, BluetoothProfile.HID_DEVICE);
        } catch (Exception e) {
            synchronized (lock) {
                proxyRequested = false;
            }
            lastError = "Could not open HID profile: " + e.getMessage();
            Log.i(TAG, lastError);
            notifyChanged();
        }
    }

    private Object currentHid() {
        synchronized (lock) {
            return proxyObj;
        }
    }

    @SuppressLint("NewApi")
    private void registerInternal() {
        Object p = currentHid();
        if (p == null || registered) return;
        try {
            BluetoothHidDevice hid = (BluetoothHidDevice) p;
            if (callbackObj == null) callbackObj = makeCallback();
            BluetoothHidDeviceAppSdpSettings sdp = new BluetoothHidDeviceAppSdpSettings(
                    "Kimyos Wake Key",
                    "Kimyos Bluetooth wake key",
                    "Kimyos",
                    BluetoothHidDevice.SUBCLASS1_KEYBOARD,
                    REPORT_DESC);
            boolean sent = hid.registerApp(sdp, null, null, callbackExec, (BluetoothHidDevice.Callback) callbackObj);
            Log.i(TAG, "registerApp sent=" + sent);
            if (!sent) {
                lastError = "Bluetooth rejected the HID keyboard registration";
                notifyChanged();
            }
        } catch (Exception e) {
            lastError = "registerApp failed: " + e.getMessage();
            Log.i(TAG, lastError);
            notifyChanged();
        }
    }

    @SuppressLint("NewApi")
    private void unregisterInternal() {
        Object p = currentHid();
        try {
            if (p != null && registered) ((BluetoothHidDevice) p).unregisterApp();
        } catch (Exception ignored) {
        }
        registered = false;
        connState = BluetoothProfile.STATE_DISCONNECTED;
    }

    @SuppressLint("NewApi")
    private Object makeCallback() {
        return new BluetoothHidDevice.Callback() {
            @Override
            public void onAppStatusChanged(BluetoothDevice pluggedDevice, boolean isRegistered) {
                registered = isRegistered;
                if (isRegistered) {
                    lastError = "";
                    if (pluggedDevice != null) rememberHost(pluggedDevice);
                    final BluetoothDevice saved = findSavedHost();
                    if (saved != null) {
                        worker.execute(new Runnable() {
                            @Override
                            public void run() {
                                connectIfNeeded(saved);
                            }
                        });
                    }
                } else {
                    connState = BluetoothProfile.STATE_DISCONNECTED;
                }
                Log.i(TAG, "HID app registered=" + isRegistered
                        + " plugged=" + (pluggedDevice != null ? pluggedDevice.getAddress() : "none"));
                notifyChanged();
            }

            @Override
            public void onConnectionStateChanged(BluetoothDevice device, int state) {
                connState = state;
                if (state == BluetoothProfile.STATE_CONNECTED && device != null) rememberHost(device);
                Log.i(TAG, "HID connection state=" + state + " device=" + (device != null ? device.getAddress() : "none"));
                notifyChanged();
            }

            @Override
            public void onGetReport(BluetoothDevice device, byte type, byte id, int bufferSize) {
                try {
                    BluetoothHidDevice hid = (BluetoothHidDevice) currentHid();
                    if (hid != null) {
                        int n = Math.max(0, Math.min(bufferSize, 64));
                        hid.replyReport(device, type, id, new byte[n]);
                    }
                } catch (Exception ignored) {
                }
            }

            @Override
            public void onSetReport(BluetoothDevice device, byte type, byte id, byte[] data) {
                try {
                    BluetoothHidDevice hid = (BluetoothHidDevice) currentHid();
                    if (hid != null) hid.reportError(device, BluetoothHidDevice.ERROR_RSP_SUCCESS);
                } catch (Exception ignored) {
                }
            }

            @Override
            public void onSetProtocol(BluetoothDevice device, byte protocol) {
            }

            @Override
            public void onInterruptData(BluetoothDevice device, byte reportId, byte[] data) {
            }

            @Override
            public void onVirtualCableUnplug(BluetoothDevice device) {
                connState = BluetoothProfile.STATE_DISCONNECTED;
                notifyChanged();
            }
        };
    }

    private void rememberHost(BluetoothDevice d) {
        if (d == null) return;
        try {
            String addr = d.getAddress();
            if (addr == null || addr.isEmpty()) return;
            String name = "";
            try {
                String n = d.getName();
                if (n != null) name = n;
            } catch (Exception ignored) {
            }
            boolean changed = false;
            if (!addr.equals(hostAddr)) {
                hostAddr = addr;
                changed = true;
            }
            if (!name.isEmpty() && !name.equals(hostName)) {
                hostName = name;
                changed = true;
            }
            if (changed) {
                prefs.edit().putString(K_HOST, hostAddr).putString(K_HOST_NAME, hostName).apply();
                Log.i(TAG, "Saved wake host " + hostName + " (" + hostAddr + ")");
            }
        } catch (Exception ignored) {
        }
    }

    /** Called after the PC is bonded (from either pairing direction). */
    public void setupHost(final BluetoothDevice device) {
        if (device == null) return;
        prefs.edit().putBoolean(K_ENABLED, true).apply();
        rememberHost(device);
        startAndRegister();
        worker.execute(new Runnable() {
            @Override
            public void run() {
                connectIfNeeded(device);
            }
        });
        notifyChanged();
    }

    @SuppressLint("NewApi")
    private BluetoothDevice findSavedHost() {
        try {
            if (adapter == null) return null;
            Set<BluetoothDevice> bonded = adapter.getBondedDevices();
            if (bonded == null) return null;
            String want = hostAddr == null ? "" : hostAddr;
            if (!want.isEmpty()) {
                for (BluetoothDevice d : bonded) {
                    try {
                        if (want.equalsIgnoreCase(d.getAddress())) return d;
                    } catch (Exception ignored) {
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    @SuppressLint("NewApi")
    private void connectIfNeeded(BluetoothDevice d) {
        if (d == null) return;
        try {
            BluetoothHidDevice hid = (BluetoothHidDevice) currentHid();
            if (hid == null || !registered) return;
            int st = hid.getConnectionState(d);
            if (st == BluetoothProfile.STATE_CONNECTED || st == BluetoothProfile.STATE_CONNECTING) return;
            boolean sent = hid.connect(d);
            Log.i(TAG, "connect(" + d.getAddress() + ") sent=" + sent);
        } catch (Exception e) {
            Log.i(TAG, "connectIfNeeded: " + e);
        }
    }

    // ------------------------------------------------------------------ discovery / pairing

    @SuppressLint("NewApi")
    private void ensureScanReceiver() {
        if (scanReceiverRegistered) return;
        try {
            scanReceiver = new BroadcastReceiver() {
                @Override
                public void onReceive(Context context, Intent intent) {
                    if (intent == null || intent.getAction() == null) return;
                    String action = intent.getAction();
                    if (BluetoothDevice.ACTION_FOUND.equals(action)) {
                        try {
                            BluetoothDevice d = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
                            if (d == null) return;
                            String addr = d.getAddress();
                            if (addr == null || addr.isEmpty()) return;
                            try {
                                if (adapter != null && addr.equalsIgnoreCase(adapter.getAddress())) return;
                            } catch (Exception ignored) {
                            }
                            String name = null;
                            try {
                                name = d.getName();
                            } catch (Exception ignored) {
                            }
                            boolean isComputer = false;
                            try {
                                isComputer = d.getBluetoothClass() != null && d.getBluetoothClass().getMajorDeviceClass() == 0x0100;
                            } catch (Exception ignored) {
                            }
                            if (!isComputer && (name == null || name.trim().isEmpty())) return;
                            synchronized (scanLock) {
                                if (foundDevices.containsKey(addr)) return;
                                if (foundOrder.size() >= 24) return;
                                foundDevices.put(addr, d);
                                foundOrder.add(addr);
                            }
                            notifyScanChanged();
                        } catch (Exception ignored) {
                        }
                    } else if (BluetoothAdapter.ACTION_DISCOVERY_STARTED.equals(action)) {
                        scanning = true;
                        notifyScanChanged();
                        notifyChanged();
                    } else if (BluetoothAdapter.ACTION_DISCOVERY_FINISHED.equals(action)) {
                        scanning = false;
                        notifyScanChanged();
                        notifyChanged();
                    } else if (BluetoothDevice.ACTION_BOND_STATE_CHANGED.equals(action)) {
                        try {
                            BluetoothDevice d = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
                            if (d == null) return;
                            String addr = d.getAddress();
                            int state = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.BOND_NONE);
                            if (state == BluetoothDevice.BOND_BONDED) {
                                boolean mine = (!pendingPairAddr.isEmpty() && pendingPairAddr.equalsIgnoreCase(addr))
                                        || (pendingPairAddr.isEmpty() && visibleUntil > System.currentTimeMillis());
                                Log.i(TAG, "bonded " + addr + " mine=" + mine);
                                if (mine) {
                                    pendingPairAddr = "";
                                    visibleUntil = 0L;
                                    lastError = "";
                                    setupHost(d);
                                }
                                notifyScanChanged();
                            } else if (state == BluetoothDevice.BOND_NONE) {
                                if (!pendingPairAddr.isEmpty() && pendingPairAddr.equalsIgnoreCase(addr)) {
                                    pendingPairAddr = "";
                                    lastError = "Pairing was cancelled or failed";
                                    notifyChanged();
                                    notifyScanChanged();
                                }
                            }
                        } catch (Exception ignored) {
                        }
                    }
                }
            };
            IntentFilter f = new IntentFilter();
            f.addAction(BluetoothDevice.ACTION_FOUND);
            f.addAction(BluetoothAdapter.ACTION_DISCOVERY_STARTED);
            f.addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED);
            f.addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED);
            if (Build.VERSION.SDK_INT >= 33) {
                app.registerReceiver(scanReceiver, f, Context.RECEIVER_EXPORTED);
            } else {
                app.registerReceiver(scanReceiver, f);
            }
            scanReceiverRegistered = true;
        } catch (Exception e) {
            Log.i(TAG, "scan receiver: " + e.getMessage());
        }
    }

    /** Starts scanning for nearby PCs so the web UI can list them. */
    public boolean startScan() {
        if (!isSupported() || !hasBtPermission(app) || !isBluetoothOn()) {
            lastError = isBluetoothOn() ? "Bluetooth permission is needed" : "Bluetooth is off";
            notifyChanged();
            return false;
        }
        try {
            visibleUntil = 0L;
            pendingPairAddr = "";
            ensureScanReceiver();
            synchronized (scanLock) {
                foundDevices.clear();
                foundOrder.clear();
            }
            try {
                if (adapter.isDiscovering()) adapter.cancelDiscovery();
            } catch (Exception ignored) {
            }
            boolean ok = adapter.startDiscovery();
            scanning = ok;
            if (!ok) lastError = "Could not start Bluetooth search";
            notifyScanChanged();
            notifyChanged();
            return ok;
        } catch (Exception e) {
            lastError = "Bluetooth search failed: " + e.getMessage();
            scanning = false;
            notifyChanged();
            notifyScanChanged();
            return false;
        }
    }

    public void stopScan() {
        try {
            if (adapter != null && adapter.isDiscovering()) adapter.cancelDiscovery();
        } catch (Exception ignored) {
        }
        if (scanning) {
            scanning = false;
            notifyScanChanged();
        }
    }

    public String foundJson() {
        try {
            JSONArray arr = new JSONArray();
            List<JSONObject> computers = new ArrayList<JSONObject>();
            List<JSONObject> others = new ArrayList<JSONObject>();
            synchronized (scanLock) {
                for (String addr : foundOrder) {
                    BluetoothDevice d = foundDevices.get(addr);
                    if (d == null) continue;
                    JSONObject o = new JSONObject();
                    o.put("addr", addr);
                    String name = "";
                    try {
                        String n = d.getName();
                        if (n != null) name = n.trim();
                    } catch (Exception ignored) {
                    }
                    o.put("name", name);
                    boolean comp = false;
                    try {
                        comp = d.getBluetoothClass() != null && d.getBluetoothClass().getMajorDeviceClass() == 0x0100;
                    } catch (Exception ignored) {
                    }
                    o.put("computer", comp);
                    if (comp) computers.add(o);
                    else others.add(o);
                }
            }
            for (JSONObject o : computers) arr.put(o);
            for (JSONObject o : others) arr.put(o);
            return arr.toString();
        } catch (Exception e) {
            return "[]";
        }
    }

    /** Starts bonding with a device from the scanned list (pairing initiated from the phone). */
    public void pairWith(String address) {
        if (address == null || address.isEmpty()) return;
        if (!isSupported() || !hasBtPermission(app)) return;
        try {
            pendingPairAddr = address;
            lastError = "";
            if (!isEnabledPref()) prefs.edit().putBoolean(K_ENABLED, true).apply();
            ensureScanReceiver();
            BluetoothDevice d = adapter.getRemoteDevice(address);
            int bond = BluetoothDevice.BOND_NONE;
            try {
                bond = d.getBondState();
            } catch (Exception ignored) {
            }
            if (bond == BluetoothDevice.BOND_BONDED) {
                pendingPairAddr = "";
                setupHost(d);
            } else {
                boolean ok = d.createBond();
                if (!ok) {
                    lastError = "Could not start pairing - try again";
                    pendingPairAddr = "";
                }
                Log.i(TAG, "createBond(" + address + ") sent=" + ok);
            }
        } catch (Exception e) {
            pendingPairAddr = "";
            lastError = "Pairing failed: " + e.getMessage();
        }
        notifyChanged();
        notifyScanChanged();
    }

    /** Called after the user allowed the phone to be visible for Windows-initiated pairing. */
    public void noteVisible(int seconds) {
        try {
            seconds = Math.max(30, Math.min(seconds, 300));
        } catch (Exception ignored) {
            seconds = 180;
        }
        pendingPairAddr = "";
        visibleUntil = System.currentTimeMillis() + seconds * 1000L;
        ensureScanReceiver();
        startAndRegister();
        notifyChanged();
    }

    /** Whether the PC currently has a live HID link to this phone (used by the service notification). */
    public boolean isLinkConnected() {
        return isConnected();
    }

    /**
     * Sends the wake key (Spacebar pressed twice) over Bluetooth. Safe to call from any thread;
     * waits briefly for the HID app to register and for the paired PC link to connect.
     * Returns false if Bluetooth wake is not set up on this phone.
     */
    public boolean sendWakeKey() {
        if (!isSupported() || !hasBtPermission(app)) return false;
        if (getHostAddr().isEmpty()) return false;
        if (!isEnabledPref()) prefs.edit().putBoolean(K_ENABLED, true).apply();
        if (isEnabledPref() && hasBtPermission(app)) {
            try {
                BtWakeService.start(app);
            } catch (Exception ignored) {
            }
        }
        worker.execute(new Runnable() {
            @Override
            public void run() {
                doSendWakeKey();
            }
        });
        return true;
    }

    @SuppressLint("NewApi")
    private void doSendWakeKey() {
        try {
            if (!isBluetoothOn()) {
                Log.i(TAG, "wake key: Bluetooth is off");
                return;
            }
            long deadline = System.currentTimeMillis() + 6000;
            BluetoothHidDevice hid = null;
            while (System.currentTimeMillis() < deadline) {
                Object p = currentHid();
                if (p != null && registered) {
                    hid = (BluetoothHidDevice) p;
                    break;
                }
                startAndRegister();
                Thread.sleep(140);
            }
            if (hid == null) {
                Log.i(TAG, "wake key: HID keyboard not registered yet");
                return;
            }
            BluetoothDevice d = findSavedHost();
            if (d == null) {
                Log.i(TAG, "wake key: no paired PC saved");
                return;
            }
            long connectDeadline = System.currentTimeMillis() + 5000;
            while (System.currentTimeMillis() < connectDeadline) {
                int st = hid.getConnectionState(d);
                if (st == BluetoothProfile.STATE_CONNECTED) break;
                if (st != BluetoothProfile.STATE_CONNECTING) {
                    try {
                        hid.connect(d);
                    } catch (Exception ignored) {
                    }
                }
                Thread.sleep(180);
            }
            if (hid.getConnectionState(d) != BluetoothProfile.STATE_CONNECTED) {
                Log.i(TAG, "wake key: PC link not connected");
                return;
            }
            // Press the spacebar twice: down/up, short gap, down/up.
            for (int i = 0; i < 2; i++) {
                try {
                    hid.sendReport(d, 0, KEY_DOWN);
                } catch (Exception ignored) {
                }
                Thread.sleep(55);
                try {
                    hid.sendReport(d, 0, KEY_UP);
                } catch (Exception ignored) {
                }
                if (i == 0) Thread.sleep(140);
            }
            Log.i(TAG, "wake spacebar x2 sent to " + d.getAddress());
        } catch (Exception e) {
            Log.i(TAG, "wake key failed: " + e);
        }
    }

    /** JSON snapshot for the web UI and the setup screen. */
    public String infoJson() {
        try {
            JSONObject o = new JSONObject();
            o.put("supported", isSupported());
            o.put("permission", hasBtPermission(app));
            o.put("bluetoothOn", isBluetoothOn());
            o.put("enabled", isEnabledPref());
            o.put("registered", registered);
            o.put("connected", isConnected());
            o.put("host", getHostName());
            o.put("hostAddr", getHostAddr());
            o.put("adapterName", getAdapterName());
            o.put("error", getLastError());
            o.put("scanning", scanning);
            o.put("pairing", !(pendingPairAddr == null || pendingPairAddr.isEmpty()));
            long vis = visibleUntil - System.currentTimeMillis();
            o.put("visibleSec", vis > 0 ? (int) Math.ceil(vis / 1000.0) : 0);
            int foundCount;
            synchronized (scanLock) {
                foundCount = foundOrder.size();
            }
            o.put("found", foundCount);
            return o.toString();
        } catch (Exception e) {
            return "{}";
        }
    }
}
