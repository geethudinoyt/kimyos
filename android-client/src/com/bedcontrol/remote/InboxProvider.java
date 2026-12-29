package com.bedcontrol.remote;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import android.webkit.MimeTypeMap;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Read-only ContentProvider that exposes files from Kimyos' private inbox
 * to Android's package installer and document viewers via temporary URI grants.
 * No storage permission and no access to the rest of the phone are needed.
 */
public class InboxProvider extends ContentProvider {
    public static final String AUTHORITY = "com.bedcontrol.remote.inbox";

    public static File inboxDir(Context c) {
        File base = c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
        if (base == null) base = c.getFilesDir();
        File dir = new File(base, "Inbox");
        if (!dir.exists()) dir.mkdirs();
        return dir;
    }

    public static String safeName(String raw) {
        String n = raw == null ? "" : raw;
        int slash = Math.max(n.lastIndexOf('/'), n.lastIndexOf('\\'));
        if (slash >= 0) n = n.substring(slash + 1);
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < n.length(); i++) {
            char ch = n.charAt(i);
            if (ch < 32 || "\\/:*?\"<>|".indexOf(ch) >= 0) sb.append('_');
            else sb.append(ch);
        }
        n = sb.toString().trim();
        while (n.startsWith(".")) n = n.substring(1);
        if (n.length() > 120) {
            int dot = n.lastIndexOf('.');
            String ext = (dot > 0 && n.length() - dot <= 10) ? n.substring(dot) : "";
            n = n.substring(0, 120 - ext.length()) + ext;
        }
        if (n.length() == 0) n = "file";
        return n;
    }

    public static File resolve(Context c, String name) throws FileNotFoundException {
        try {
            File dir = inboxDir(c);
            String safe = safeName(name);
            File f = new File(dir, safe);
            String base = dir.getCanonicalPath() + File.separator;
            if (!f.getCanonicalPath().startsWith(base)) throw new FileNotFoundException("Invalid path");
            return f;
        } catch (FileNotFoundException e) {
            throw e;
        } catch (Exception e) {
            throw new FileNotFoundException("Invalid path");
        }
    }

    public static String mimeFor(String name) {
        String lower = name == null ? "" : name.toLowerCase();
        if (lower.endsWith(".apk")) return "application/vnd.android.package-archive";
        int dot = lower.lastIndexOf('.');
        if (dot >= 0 && dot < lower.length() - 1) {
            String mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(lower.substring(dot + 1));
            if (mime != null && mime.length() > 0) return mime;
        }
        return "application/octet-stream";
    }

    public static Uri uriFor(String name) {
        return new Uri.Builder().scheme("content").authority(AUTHORITY).appendPath(safeName(name)).build();
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public String getType(Uri uri) {
        if (uri == null) return null;
        return mimeFor(uri.getLastPathSegment());
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        MatrixCursor cursor = new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE});
        try {
            File f = resolve(getContext(), uri.getLastPathSegment());
            if (f.isFile()) cursor.addRow(new Object[]{f.getName(), f.length()});
        } catch (Exception ignored) {
        }
        return cursor;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (mode == null || !mode.equals("r")) throw new SecurityException("Read-only provider");
        File f = resolve(getContext(), uri.getLastPathSegment());
        if (!f.isFile()) throw new FileNotFoundException("File not found");
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
