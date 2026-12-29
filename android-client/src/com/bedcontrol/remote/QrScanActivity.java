package com.bedcontrol.remote;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.graphics.Paint;
import android.graphics.RectF;
import android.hardware.Camera;
import android.os.Build;
import android.os.Bundle;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * In-app QR scanner for pairing with Kimyos PC. Uses the device camera + ZXing core (no Play Services).
 * Returns the raw QR text as RESULT_OK extra "qr".
 */
public class QrScanActivity extends Activity implements SurfaceHolder.Callback {
    private static final int REQ_CAMERA = 501;
    private SurfaceView surfaceView;
    private ScanOverlay overlay;
    private TextView hintView;
    private SurfaceHolder holder;
    private Camera camera;
    private boolean surfaceReady = false;
    private boolean active = false;
    private boolean done = false;
    private boolean decoding = false;
    private int previewW = 640, previewH = 480;
    private final QRCodeReader reader = new QRCodeReader();
    private Map<DecodeHintType, Object> hints;
    private ExecutorService executor;
    private long lastInvalidHint = 0;

    private int dp(float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        executor = Executors.newSingleThreadExecutor();
        hints = new EnumMap<DecodeHintType, Object>(DecodeHintType.class);
        List<BarcodeFormat> formats = new ArrayList<BarcodeFormat>();
        formats.add(BarcodeFormat.QR_CODE);
        hints.put(DecodeHintType.POSSIBLE_FORMATS, formats);
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        surfaceView = new SurfaceView(this);
        root.addView(surfaceView, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        holder = surfaceView.getHolder();
        holder.addCallback(this);

        overlay = new ScanOverlay(this, dp(1));
        root.addView(overlay, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        hintView = new TextView(this);
        hintView.setText("Scan the QR code in Kimyos PC");
        hintView.setTextColor(Color.WHITE);
        hintView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        hintView.setGravity(Gravity.CENTER);
        hintView.setShadowLayer(6f, 0f, 2f, Color.BLACK);
        hintView.setPadding(dp(14), dp(10), dp(14), dp(10));
        FrameLayout.LayoutParams hl = new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT);
        hl.gravity = Gravity.TOP | Gravity.CENTER_HORIZONTAL;
        hl.topMargin = dp(42);
        root.addView(hintView, hl);

        TextView hintBottom = new TextView(this);
        hintBottom.setText("Keep the whole QR inside the amber frame.\nIt connects automatically.");
        hintBottom.setTextColor(Color.parseColor("#e9e9e5"));
        hintBottom.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        hintBottom.setGravity(Gravity.CENTER);
        hintBottom.setShadowLayer(6f, 0f, 1f, Color.BLACK);
        FrameLayout.LayoutParams bl = new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT);
        bl.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        bl.bottomMargin = dp(86);
        root.addView(hintBottom, bl);

        Button cancel = new Button(this);
        cancel.setText("Cancel");
        cancel.setAllCaps(false);
        cancel.setTextColor(Color.WHITE);
        cancel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        cancel.setBackgroundColor(Color.parseColor("#CC15171A"));
        cancel.setPadding(dp(22), dp(8), dp(22), dp(8));
        cancel.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                finish();
            }
        });
        FrameLayout.LayoutParams cl = new FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT);
        cl.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        cl.bottomMargin = dp(28);
        root.addView(cancel, cl);

        setContentView(root);

        if (Build.VERSION.SDK_INT >= 23 && checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_CAMERA) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                openCameraIfReady();
            } else {
                finishWithError("Camera permission is needed to scan the QR code");
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        active = true;
        openCameraIfReady();
    }

    @Override
    protected void onPause() {
        active = false;
        releaseCamera();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        releaseCamera();
        if (executor != null) executor.shutdownNow();
        super.onDestroy();
    }

    @Override
    public void surfaceCreated(SurfaceHolder h) {
        surfaceReady = true;
        openCameraIfReady();
    }

    @Override
    public void surfaceChanged(SurfaceHolder h, int format, int width, int height) {
    }

    @Override
    public void surfaceDestroyed(SurfaceHolder h) {
        surfaceReady = false;
        releaseCamera();
    }

    private void releaseCamera() {
        Camera c = camera;
        camera = null;
        if (c != null) {
            try {
                c.setPreviewCallbackWithBuffer(null);
            } catch (Exception ignored) {
            }
            try {
                c.stopPreview();
            } catch (Exception ignored) {
            }
            try {
                c.release();
            } catch (Exception ignored) {
            }
        }
        decoding = false;
    }

    private void finishWithError(String message) {
        if (done) return;
        done = true;
        Intent data = new Intent();
        data.putExtra("error", message);
        setResult(RESULT_CANCELED, data);
        finish();
    }

    private void onQrFound(final String text) {
        if (done) return;
        done = true;
        try {
            Vibrator v = (Vibrator) getSystemService(VIBRATOR_SERVICE);
            if (v != null && v.hasVibrator()) {
                if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createOneShot(35, VibrationEffect.DEFAULT_AMPLITUDE));
                else v.vibrate(35);
            }
        } catch (Exception ignored) {
        }
        Intent data = new Intent();
        data.putExtra("qr", text);
        setResult(RESULT_OK, data);
        finish();
    }

    private boolean isKimyosQr(String s) {
        if (s == null) return false;
        String t = s.trim();
        if (t.toLowerCase().startsWith("kimyos://connect")) return true;
        return t.matches("(?i)^https?://[^/]+/pair(?:[/?].*)?$") && t.matches("(?i).*[?&]pin=\\d{6}.*");
    }

    private void openCameraIfReady() {
        if (!active || !surfaceReady || camera != null || done) return;
        if (Build.VERSION.SDK_INT >= 23 && checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) return;
        try {
            int numberOfCameras = Camera.getNumberOfCameras();
            if (numberOfCameras <= 0) {
                finishWithError("No camera found on this phone");
                return;
            }
            Camera.CameraInfo info = new Camera.CameraInfo();
            int chosen = -1;
            for (int i = 0; i < numberOfCameras; i++) {
                Camera.getCameraInfo(i, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) {
                    chosen = i;
                    break;
                }
            }
            if (chosen < 0) chosen = 0;
            Camera.getCameraInfo(chosen, info);
            camera = Camera.open(chosen);
            Camera.Parameters p = camera.getParameters();
            List<Camera.Size> sizes = p.getSupportedPreviewSizes();
            if (sizes != null && sizes.size() > 0) {
                Camera.Size best = null;
                long bestScore = Long.MAX_VALUE;
                long target = 1280L * 720L;
                for (Camera.Size s : sizes) {
                    long area = (long) s.width * (long) s.height;
                    long score = Math.abs(area - target);
                    if (score < bestScore) {
                        bestScore = score;
                        best = s;
                    }
                }
                if (best != null) {
                    previewW = best.width;
                    previewH = best.height;
                    p.setPreviewSize(previewW, previewH);
                }
            }
            try {
                p.setPreviewFormat(ImageFormat.NV21);
            } catch (Exception ignored) {
            }
            List<String> focusModes = p.getSupportedFocusModes();
            if (focusModes != null) {
                if (focusModes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)) {
                    p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
                } else if (focusModes.contains(Camera.Parameters.FOCUS_MODE_AUTO)) {
                    p.setFocusMode(Camera.Parameters.FOCUS_MODE_AUTO);
                }
            }
            camera.setParameters(p);

            int rotation = getWindowManager().getDefaultDisplay().getRotation();
            int degrees = 0;
            if (rotation == Surface.ROTATION_90) degrees = 90;
            else if (rotation == Surface.ROTATION_180) degrees = 180;
            else if (rotation == Surface.ROTATION_270) degrees = 270;
            int result;
            if (info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT) {
                result = (info.orientation + degrees) % 360;
                result = (360 - result) % 360;
            } else {
                result = (info.orientation - degrees + 360) % 360;
            }
            camera.setDisplayOrientation(result);
            camera.setPreviewDisplay(holder);

            final int pW = previewW, pH = previewH;
            int bufSize = pW * pH * 3 / 2;
            camera.addCallbackBuffer(new byte[bufSize]);
            camera.setPreviewCallbackWithBuffer(new Camera.PreviewCallback() {
                @Override
                public void onPreviewFrame(final byte[] data, Camera cam) {
                    if (done) {
                        try { cam.addCallbackBuffer(data); } catch (Exception ignored) { }
                        return;
                    }
                    if (decoding) {
                        try { cam.addCallbackBuffer(data); } catch (Exception ignored) { }
                        return;
                    }
                    decoding = true;
                    executor.execute(new Runnable() {
                        @Override
                        public void run() {
                            try {
                                PlanarYUVLuminanceSource src = new PlanarYUVLuminanceSource(data, pW, pH, 0, 0, pW, pH, false);
                                BinaryBitmap bmp = new BinaryBitmap(new HybridBinarizer(src));
                                Result r = reader.decode(bmp, hints);
                                if (r != null) {
                                    final String txt = r.getText();
                                    if (isKimyosQr(txt)) {
                                        runOnUiThread(new Runnable() {
                                            @Override
                                            public void run() {
                                                onQrFound(txt);
                                            }
                                        });
                                        return;
                                    } else {
                                        long now = System.currentTimeMillis();
                                        if (now - lastInvalidHint > 2400) {
                                            lastInvalidHint = now;
                                            runOnUiThread(new Runnable() {
                                                @Override
                                                public void run() {
                                                    if (!done) hintView.setText("Not a Kimyos QR code — scan the QR from Kimyos PC");
                                                }
                                            });
                                        }
                                    }
                                }
                            } catch (Exception ignored) {
                            } finally {
                                runOnUiThread(new Runnable() {
                                    @Override
                                    public void run() {
                                        decoding = false;
                                        Camera c = camera;
                                        if (!done && c != null) {
                                            try { c.addCallbackBuffer(data); } catch (Exception ignored) { }
                                        }
                                    }
                                });
                            }
                        }
                    });
                }
            });
            camera.startPreview();
        } catch (Exception e) {
            releaseCamera();
            finishWithError("Could not start the camera: " + e.getMessage());
        }
    }

    /** Darkened overlay with a clear square hole and amber scan corners drawn over the camera preview. */
    private static class ScanOverlay extends View {
        private final Paint dim = new Paint();
        private final Paint corner = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final int scale;

        ScanOverlay(android.content.Context ctx, int scale) {
            super(ctx);
            this.scale = Math.max(1, scale);
            dim.setColor(0xB3000000);
            dim.setStyle(Paint.Style.FILL);
            corner.setColor(0xFFF2A93B);
            corner.setStyle(Paint.Style.STROKE);
            corner.setStrokeWidth(4f * scale);
            corner.setStrokeCap(Paint.Cap.ROUND);
            line.setColor(0x66F2A93B);
            line.setStrokeWidth(2f * scale);
        }

        @Override
        protected void onDraw(Canvas canvas) {
            int w = getWidth(), h = getHeight();
            if (w <= 0 || h <= 0) return;
            int size = Math.round(Math.min(w, h) * 0.68f);
            int left = (w - size) / 2;
            int top = (h - size) / 2 - Math.round(h * 0.035f);
            int right = left + size, bottom = top + size;
            canvas.drawRect(0, 0, w, top, dim);
            canvas.drawRect(0, bottom, w, h, dim);
            canvas.drawRect(0, top, left, bottom, dim);
            canvas.drawRect(right, top, w, bottom, dim);
            int len = Math.round(size * 0.16f);
            float s = scale;
            // top-left
            canvas.drawLine(left, top, left + len, top, corner);
            canvas.drawLine(left, top, left, top + len, corner);
            // top-right
            canvas.drawLine(right, top, right - len, top, corner);
            canvas.drawLine(right, top, right, top + len, corner);
            // bottom-left
            canvas.drawLine(left, bottom, left + len, bottom, corner);
            canvas.drawLine(left, bottom, left, bottom - len, corner);
            // bottom-right
            canvas.drawLine(right, bottom, right - len, bottom, corner);
            canvas.drawLine(right, bottom, right, bottom - len, corner);
            // centre scan hint line
            canvas.drawLine(left + 14 * s, top + size / 2f, right - 14 * s, top + size / 2f, line);
        }
    }
}
