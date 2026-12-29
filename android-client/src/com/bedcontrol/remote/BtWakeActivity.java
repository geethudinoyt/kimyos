package com.bedcontrol.remote;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * One-tap setup for the optional Bluetooth wake key. "Pair this phone with my PC" registers the
 * phone as a Bluetooth HID keyboard and makes it visible (discoverable) so it can be picked in
 * Windows' Add device window; after pairing it connects automatically and sends a harmless test
 * key. A "search from the phone" fallback lists nearby PCs for phones whose ROM only pairs one
 * way. No PC drivers, registry or BIOS changes: Windows' built-in Bluetooth keyboard driver does
 * the work.
 */
public class BtWakeActivity extends Activity implements BtWake.Listener {
    public static final String EXTRA_AUTO = "auto";
    private static final int REQ_PERM = 601;
    private static final int REQ_ENABLE = 602;
    private static final int REQ_DISCOVER = 603;

    private static final int C_BG = 0xFF000000;
    private static final int C_CARD = 0xFF101113;
    private static final int C_TEXT = 0xFFF5F5F3;
    private static final int C_MUTED = 0xFF9C9C97;
    private static final int C_AMBER = 0xFFF2A93B;
    private static final int C_GREEN = 0xFF4BD07A;
    private static final int C_RED = 0xFFFF7A7A;

    private BtWake bt;
    private BluetoothAdapter adapter;
    private TextView statusView;
    private TextView noteView;
    private TextView devicesTitle;
    private Button btnPair;
    private Button btnSearch;
    private Button btnTest;
    private Button btnRemove;
    private LinearLayout devicesBox;
    private final Map<String, BluetoothDevice> found = new LinkedHashMap<String, BluetoothDevice>();
    private final List<String> foundOrder = new ArrayList<String>();
    private final Handler tickerHandler = new Handler(Looper.getMainLooper());
    private boolean receiverRegistered = false;
    private boolean searching = false;
    private boolean awaitingPair = false;
    private boolean autoStarted = false;
    private boolean isAutoMode = false;
    private long visibleUntil = 0L;
    private String pendingHostAddr = "";
    private String pendingHostName = "";
    private String pendingAction = "";

    private final Runnable ticker = new Runnable() {
        @Override
        public void run() {
            if (visibleUntil > 0 && System.currentTimeMillis() > visibleUntil) {
                visibleUntil = 0;
                if (awaitingPair && pendingHostAddr.isEmpty()) awaitingPair = false;
            }
            refresh();
            if (visibleUntil > 0) tickerHandler.postDelayed(this, 1000);
        }
    };

    private int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private GradientDrawable roundBg(int fill, int stroke, float radiusDp) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(fill);
        g.setCornerRadius(dp(radiusDp));
        if (stroke != 0) g.setStroke(Math.max(1, dp(1)), stroke);
        return g;
    }

    private TextView text(String s, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setLineSpacing(0, 1.12f);
        return t;
    }

    private Button button(String label, boolean primary) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(primary ? 0xFF1A1206 : C_AMBER);
        if (primary) {
            b.setBackground(roundBg(C_AMBER, 0, 14));
        } else {
            b.setBackground(roundBg(0xFF16181C, 0x55F2A93B, 14));
        }
        b.setPadding(dp(10), 0, dp(10), 0);
        return b;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(C_BG);
        getWindow().setNavigationBarColor(C_BG);
        bt = BtWake.get(this);
        try {
            isAutoMode = getIntent() != null && getIntent().getBooleanExtra(EXTRA_AUTO, false);
        } catch (Exception ignored) {
        }
        BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        adapter = bm != null ? bm.getAdapter() : BluetoothAdapter.getDefaultAdapter();

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(C_BG);
        scroll.setFillViewport(true);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(18), dp(20), dp(26));
        scroll.addView(root);

        root.addView(text("Bluetooth wake key", 24, C_TEXT, true));

        TextView sub = text("Let this phone act like a Bluetooth keyboard for your PC. Pair it once here, and Kimyos can wake the laptop from real Sleep by sending a key press - even when Wake-on-LAN over Wi-Fi does not work.", 13.5f, C_MUTED, false);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        slp.topMargin = dp(6);
        root.addView(sub, slp);

        // Status card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(roundBg(C_CARD, 0x22FFFFFF, 18));
        card.setPadding(dp(16), dp(14), dp(16), dp(14));
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        clp.topMargin = dp(16);
        root.addView(card, clp);

        statusView = text("Checking...", 13.5f, C_TEXT, false);
        card.addView(statusView);

        noteView = text("", 12.5f, C_RED, false);
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        nlp.topMargin = dp(6);
        card.addView(noteView, nlp);

        btnPair = button("Pair this phone with my PC", true);
        addTo(card, btnPair, 12);
        btnPair.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startFlow("pair");
            }
        });

        btnTest = button("Send test key", false);
        addTo(card, btnTest, 8);
        btnTest.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (bt.isConnected()) {
                    bt.sendWakeKey();
                    toast("Wake key sent (Scroll Lock)");
                } else {
                    toast("Pair your PC first");
                }
            }
        });

        btnRemove = button("Remove Bluetooth wake", false);
        addTo(card, btnRemove, 8);
        btnRemove.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                new AlertDialog.Builder(BtWakeActivity.this)
                        .setTitle("Remove Bluetooth wake?")
                        .setMessage("Kimyos will stop acting as a Bluetooth keyboard on this phone. Also remove the phone / 'Kimyos Wake Key' from Windows Settings > Bluetooth & devices so it is fully gone.")
                        .setPositiveButton("Remove", new DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(DialogInterface d, int w) {
                                bt.disable();
                                awaitingPair = false;
                                visibleUntil = 0;
                                toast("Removed on this phone");
                                refresh();
                            }
                        })
                        .setNegativeButton("Cancel", null)
                        .show();
            }
        });

        devicesTitle = text("Nearby Bluetooth devices", 15, C_TEXT, true);
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        dlp.topMargin = dp(16);
        root.addView(devicesTitle, dlp);

        devicesBox = new LinearLayout(this);
        devicesBox.setOrientation(LinearLayout.VERTICAL);
        root.addView(devicesBox);

        btnSearch = button("Can't find it? Search from the phone instead", false);
        LinearLayout.LayoutParams sblp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(46));
        sblp.topMargin = dp(14);
        root.addView(btnSearch, sblp);
        btnSearch.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startFlow("search");
            }
        });

        // Steps card
        LinearLayout steps = new LinearLayout(this);
        steps.setOrientation(LinearLayout.VERTICAL);
        steps.setBackground(roundBg(C_CARD, 0x22FFFFFF, 18));
        steps.setPadding(dp(16), dp(14), dp(16), dp(14));
        LinearLayout.LayoutParams stlp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stlp.topMargin = dp(16);
        root.addView(steps, stlp);

        steps.addView(text("How to pair (one time, PC awake)", 15, C_AMBER, true));
        String[] lines = new String[]{
                "1. From the Power tab, Connect as Bluetooth keyboard is the quick way: the PC is asked to become discoverable and this phone lists it here - tap your PC and confirm pairing on both devices.",
                "2. If your PC does not appear in the list: tap Pair this phone with my PC above and allow the visibility prompt, then on the PC open Settings > Bluetooth & devices > Add device > Bluetooth and tap your phone (the name is shown above). Confirm on both devices.",
                "3. That's it. When the card says connected to <your PC>, Wake sends the Spacebar twice over Bluetooth (and Wake-on-LAN packets). Keep Bluetooth on and Kimyos open when you tap Wake sleeping PC.",
                "No PC drivers, registry or BIOS changes - Windows' own Bluetooth keyboard support does the work. Bluetooth wake only works while Kimyos is in the foreground; it re-arms when you come back to the app."
        };
        for (int i = 0; i < lines.length; i++) {
            TextView t = text(lines[i], 13, i == 0 ? C_TEXT : C_MUTED, false);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.topMargin = dp(i == 0 ? 8 : 9);
            steps.addView(t, lp);
        }

        // Safety note card
        LinearLayout safe = new LinearLayout(this);
        safe.setOrientation(LinearLayout.VERTICAL);
        safe.setBackground(roundBg(C_CARD, 0x22FFFFFF, 18));
        safe.setPadding(dp(16), dp(14), dp(16), dp(14));
        LinearLayout.LayoutParams safelp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        safelp.topMargin = dp(14);
        root.addView(safe, safelp);
        safe.addView(text("If waking from Sleep still does not work", 15, C_AMBER, true));
        TextView note = text("No app can force a laptop whose firmware does not wake on Bluetooth or Wake-on-LAN. In that case leave \"Keep PC awake (rest mode)\" ON in the Power tab: the PC never sleeps on its own, the screen turns off, and Screen on wakes it instantly from the phone. Keep the charger plugged in, leave the lid open, and do not Quit Kimyos PC from the tray.", 13, C_MUTED, false);
        LinearLayout.LayoutParams notelp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        notelp.topMargin = dp(8);
        safe.addView(note, notelp);

        setContentView(scroll);

        IntentFilter f = new IntentFilter();
        f.addAction(BluetoothDevice.ACTION_FOUND);
        f.addAction(BluetoothAdapter.ACTION_DISCOVERY_STARTED);
        f.addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED);
        f.addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(btReceiver, f, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(btReceiver, f);
        }
        receiverRegistered = true;
        bt.addListener(this);
        refresh();
    }

    private void addTo(LinearLayout parent, View v, int topMarginDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48));
        lp.topMargin = dp(topMarginDp);
        parent.addView(v, lp);
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (bt != null && bt.isEnabledPref()) bt.onForeground();
        tickerHandler.removeCallbacks(ticker);
        tickerHandler.post(ticker);
        refresh();
        if (isAutoMode && !autoStarted) {
            // Started from Power tab: the PC was asked to become discoverable - search from here.
            autoStarted = true;
            startFlow("search");
        }
    }

    @Override
    protected void onPause() {
        tickerHandler.removeCallbacks(ticker);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        tickerHandler.removeCallbacks(ticker);
        if (bt != null) bt.removeListener(this);
        try {
            if (adapter != null) adapter.cancelDiscovery();
        } catch (Exception ignored) {
        }
        if (receiverRegistered) {
            try {
                unregisterReceiver(btReceiver);
            } catch (Exception ignored) {
            }
            receiverRegistered = false;
        }
        super.onDestroy();
    }

    @Override
    public void onBtState() {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                refresh();
            }
        });
    }

    // ---------------------------------------------------------------- status

    private String deviceName(BluetoothDevice d, String fallback) {
        try {
            String n = d.getName();
            if (n != null && !n.trim().isEmpty()) return n.trim();
        } catch (Exception ignored) {
        }
        return fallback;
    }

    private void refresh() {
        if (statusView == null) return;
        long now = System.currentTimeMillis();
        long left = visibleUntil > now ? Math.max(1, (visibleUntil - now + 999) / 1000) : 0;
        String an = bt.getAdapterName();
        StringBuilder sb = new StringBuilder();
        boolean on = bt.isBluetoothOn();
        sb.append("Bluetooth: ").append(!bt.isSupported() ? "not available on this phone" : (on ? "on" : "off"));
        if (on && !an.isEmpty()) sb.append("  (this phone: ").append(an).append(")");
        sb.append("\nKeyboard role: ");
        if (!bt.isSupported()) {
            sb.append("not supported");
        } else if (!on) {
            sb.append("off - tap Pair this phone with my PC");
        } else if (bt.isConnected()) {
            sb.append("connected to ").append(bt.getHostName().isEmpty() ? bt.getHostAddr() : bt.getHostName()).append(" - ready");
        } else if (bt.isRegistered()) {
            sb.append("registered - waiting for the PC");
        } else if (bt.isEnabledPref()) {
            sb.append("starting...");
        } else {
            sb.append("not set up");
        }
        String saved = bt.getHostName().isEmpty() ? bt.getHostAddr() : (bt.getHostName() + " (" + bt.getHostAddr() + ")");
        sb.append("\nPaired PC: ").append(saved.isEmpty() ? "none yet" : saved);
        if (left > 0) {
            sb.append("\nVisible to PCs as \"").append(an.isEmpty() ? "this phone" : an).append("\" for ").append(left).append(" s.");
            sb.append("\nOn the PC: Settings > Bluetooth & devices > Add device > Bluetooth > tap your phone.");
        }
        if (searching) sb.append("\nSearching for nearby PCs...");
        statusView.setText(sb.toString());
        statusView.setTextColor(bt.isConnected() ? C_GREEN : C_TEXT);

        String err = bt.getLastError();
        noteView.setText(err == null ? "" : err);
        noteView.setVisibility(err == null || err.isEmpty() ? View.GONE : View.VISIBLE);

        btnPair.setEnabled(left == 0);
        btnPair.setText(left > 0 ? "Visible for " + left + " s - pick the phone on the PC" : "Pair this phone with my PC");
        btnPair.setAlpha(left > 0 ? 0.6f : 1f);
        btnTest.setEnabled(bt.isConnected());
        btnTest.setAlpha(bt.isConnected() ? 1f : 0.5f);
        btnRemove.setVisibility(bt.isEnabledPref() || !saved.isEmpty() ? View.VISIBLE : View.GONE);
        btnSearch.setEnabled(!searching);
        btnSearch.setText(searching ? "Searching... (tap a PC in the list)" : "Can't find it? Search from the phone instead");
        btnSearch.setAlpha(searching ? 0.6f : 1f);
        devicesTitle.setVisibility(foundOrder.isEmpty() ? View.GONE : View.VISIBLE);
    }

    // ---------------------------------------------------------------- permissions / bluetooth

    private String[] missingPermissions() {
        List<String> need = new ArrayList<String>();
        if (Build.VERSION.SDK_INT >= 31) {
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_CONNECT);
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_SCAN);
        } else {
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.ACCESS_FINE_LOCATION);
        }
        return need.toArray(new String[0]);
    }

    private void startFlow(String action) {
        pendingAction = action;
        String[] need = missingPermissions();
        if (need.length > 0) {
            requestPermissions(need, REQ_PERM);
            return;
        }
        if (!ensureBluetooth(action)) return;
        runAction(action);
    }

    private boolean ensureBluetooth(String action) {
        if (adapter == null) {
            toast("This phone has no Bluetooth");
            return false;
        }
        try {
            if (!adapter.isEnabled()) {
                pendingAction = action;
                toast("Turn on Bluetooth to continue");
                startActivityForResult(new Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE), REQ_ENABLE);
                return false;
            }
        } catch (Exception e) {
            toast("Bluetooth is not available: " + e.getMessage());
            return false;
        }
        return true;
    }

    private void runAction(String action) {
        if ("pair".equals(action)) {
            doPair();
        } else if ("search".equals(action)) {
            doSearch();
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_PERM) return;
        boolean all = grantResults.length > 0;
        for (int r : grantResults) if (r != PackageManager.PERMISSION_GRANTED) all = false;
        if (!all) {
            toast("Nearby devices permission is needed for Bluetooth wake");
            refresh();
            return;
        }
        String action = pendingAction;
        pendingAction = "";
        if (ensureBluetooth(action)) runAction(action);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_ENABLE) {
            if (resultCode == RESULT_OK) {
                String action = pendingAction;
                pendingAction = "";
                if (action != null && !action.isEmpty()) startFlow(action);
            } else {
                pendingAction = "";
                toast("Bluetooth must be on for the wake key");
            }
            refresh();
        } else if (requestCode == REQ_DISCOVER) {
            if (resultCode != RESULT_CANCELED) {
                awaitingPair = true;
                pendingHostAddr = "";
                visibleUntil = System.currentTimeMillis() + Math.max(30, resultCode) * 1000L;
                String name = bt.getAdapterName();
                toast("Visible as " + (name.isEmpty() ? "your phone" : name));
                tickerHandler.removeCallbacks(ticker);
                tickerHandler.post(ticker);
            } else {
                toast("Phone visibility was cancelled");
            }
            refresh();
        }
    }

    // ---------------------------------------------------------------- pairing

    private void doPair() {
        try {
            bt.enableAndStart();
            Intent i = new Intent(BluetoothAdapter.ACTION_REQUEST_DISCOVERABLE);
            i.putExtra(BluetoothAdapter.EXTRA_DISCOVERABLE_DURATION, 180);
            startActivityForResult(i, REQ_DISCOVER);
        } catch (Exception e) {
            toast("Could not make the phone visible: " + e.getMessage());
        }
    }

    private void doSearch() {
        if (adapter == null) return;
        try {
            if (Build.VERSION.SDK_INT < 31) {
                try {
                    android.location.LocationManager lm = (android.location.LocationManager) getSystemService(Context.LOCATION_SERVICE);
                    boolean loc = lm != null && (lm.isProviderEnabled(android.location.LocationManager.GPS_PROVIDER) || lm.isProviderEnabled(android.location.LocationManager.NETWORK_PROVIDER));
                    if (!loc) {
                        toast("Turn Location on, or open the PC's Add device window and use Pair instead");
                        try {
                            startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));
                        } catch (Exception ignored) {
                        }
                        return;
                    }
                } catch (Exception ignored) {
                }
            }
            bt.enableAndStart();
            found.clear();
            foundOrder.clear();
            rebuildDevices();
            try {
                if (adapter.isDiscovering()) adapter.cancelDiscovery();
            } catch (Exception ignored) {
            }
            boolean ok = adapter.startDiscovery();
            searching = ok;
            if (!ok) toast("Could not start Bluetooth search - use Pair this phone with my PC instead");
            refresh();
        } catch (SecurityException se) {
            toast("Nearby devices permission is needed to search");
            refresh();
        } catch (Exception e) {
            searching = false;
            toast("Bluetooth search failed: " + e.getMessage());
            refresh();
        }
    }

    private void rebuildDevices() {
        devicesBox.removeAllViews();
        for (final String addr : foundOrder) {
            final BluetoothDevice d = found.get(addr);
            if (d == null) continue;
            String name = deviceName(d, "(no name)");
            Button row = button(name + "  -  " + addr, false);
            row.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            row.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
            row.setPadding(dp(14), 0, dp(14), 0);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(50));
            lp.topMargin = dp(8);
            row.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    pairWith(d);
                }
            });
            devicesBox.addView(row, lp);
        }
        devicesTitle.setVisibility(foundOrder.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void pairWith(BluetoothDevice d) {
        try {
            if (d == null) return;
            pendingHostAddr = d.getAddress();
            pendingHostName = deviceName(d, pendingHostAddr);
            awaitingPair = true;
            int bond = d.getBondState();
            if (bond == BluetoothDevice.BOND_BONDED) {
                toast("Already paired - connecting to " + pendingHostName);
                awaitingPair = false;
                pendingHostAddr = "";
                bt.setupHost(d);
            } else {
                boolean ok = d.createBond();
                toast(ok ? "Confirm pairing on both the phone and the PC" : "Could not start pairing - try 'Pair this phone with my PC' instead");
            }
            refresh();
        } catch (SecurityException se) {
            toast("Nearby devices permission is needed to pair");
        } catch (Exception e) {
            toast("Pairing failed: " + e.getMessage());
        }
    }

    private final BroadcastReceiver btReceiver = new BroadcastReceiver() {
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
                    if (adapter != null && addr.equalsIgnoreCase(adapter.getAddress())) return;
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
                    if (!found.containsKey(addr) && foundOrder.size() < 24) {
                        found.put(addr, d);
                        foundOrder.add(addr);
                        rebuildDevices();
                    }
                } catch (Exception ignored) {
                }
            } else if (BluetoothAdapter.ACTION_DISCOVERY_STARTED.equals(action)) {
                searching = true;
                refresh();
            } else if (BluetoothAdapter.ACTION_DISCOVERY_FINISHED.equals(action)) {
                searching = false;
                if (foundOrder.isEmpty()) toast("No PCs found - open the PC's Add device window and use Pair this phone with my PC");
                refresh();
            } else if (BluetoothDevice.ACTION_BOND_STATE_CHANGED.equals(action)) {
                try {
                    BluetoothDevice d = intent.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
                    if (d == null) return;
                    String addr = d.getAddress();
                    int state = intent.getIntExtra(BluetoothDevice.EXTRA_BOND_STATE, BluetoothDevice.BOND_NONE);
                    if (state == BluetoothDevice.BOND_BONDED) {
                        boolean mine = (!pendingHostAddr.isEmpty() && pendingHostAddr.equalsIgnoreCase(addr))
                                || (awaitingPair && pendingHostAddr.isEmpty());
                        if (mine) {
                            pendingHostAddr = "";
                            awaitingPair = false;
                            visibleUntil = 0;
                            toast("Paired - connecting to " + deviceName(d, "your PC"));
                            bt.setupHost(d);
                        }
                    } else if (state == BluetoothDevice.BOND_NONE) {
                        if (!pendingHostAddr.isEmpty() && pendingHostAddr.equalsIgnoreCase(addr)) {
                            pendingHostAddr = "";
                            awaitingPair = false;
                            toast("Pairing was not completed");
                        }
                    }
                    refresh();
                } catch (Exception ignored) {
                }
            }
        }
    };
}
