package com.terminaldeck;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * 极简 FileProvider（不依赖 support 库）：
 * content://com.terminaldeck.files/capture/<filename>
 * 映射到 getExternalFilesDir(null)/capture/<filename>，供原厂相机写入拍照输出。
 */
public class CaptureProvider extends ContentProvider {

    public static final String AUTHORITY = "com.terminaldeck.files";

    @Override public boolean onCreate() { return true; }

    private File dir() {
        File d = new File(getContext().getExternalFilesDir(null), "capture");
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private File fileFor(Uri uri) {
        if (uri == null) return null;
        String seg = uri.getLastPathSegment();
        if (seg == null || seg.isEmpty() || seg.contains("..") || seg.contains("/") || seg.contains("\\")) return null;
        return new File(dir(), seg);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        File f = fileFor(uri);
        // Follow androidx FileProvider: report metadata even before the file has been
        // created. Some camera apps query name/size first and bail out if query() is null.
        if (f == null) return null;
        String[] cols = projection != null ? projection
                : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor c = new MatrixCursor(cols, 1);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) row[i] = f.getName();
            else if (OpenableColumns.SIZE.equals(cols[i])) row[i] = f.exists() ? f.length() : 0L;
            else row[i] = null;
        }
        c.addRow(row);
        return c;
    }

    @Override
    public String getType(Uri uri) { return "image/jpeg"; }

    @Override
    public Uri insert(Uri uri, ContentValues values) { return null; }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) { return 0; }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) { return 0; }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File f = fileFor(uri);
        if (f == null) throw new FileNotFoundException("bad uri " + uri);
        int m;
        // Mirrors androidx FileProvider: "rw" must NOT truncate. ColorOS/OPPO cameras open
        // the output URI with "rw" again after writing the JPEG to append their metadata
        // trailer; truncating here leaves only the ~190-byte trailer and no image.
        if (mode == null || mode.equals("r")) {
            m = ParcelFileDescriptor.MODE_READ_ONLY;
        } else if (mode.equals("w") || mode.equals("wt")) {
            m = ParcelFileDescriptor.MODE_CREATE | ParcelFileDescriptor.MODE_TRUNCATE | ParcelFileDescriptor.MODE_WRITE_ONLY;
        } else if (mode.equals("wa")) {
            m = ParcelFileDescriptor.MODE_CREATE | ParcelFileDescriptor.MODE_WRITE_ONLY | ParcelFileDescriptor.MODE_APPEND;
        } else if (mode.equals("rw")) {
            m = ParcelFileDescriptor.MODE_CREATE | ParcelFileDescriptor.MODE_READ_WRITE;
        } else if (mode.equals("rwt")) {
            m = ParcelFileDescriptor.MODE_CREATE | ParcelFileDescriptor.MODE_TRUNCATE | ParcelFileDescriptor.MODE_READ_WRITE;
        } else {
            throw new FileNotFoundException("invalid mode: " + mode);
        }
        return ParcelFileDescriptor.open(f, m);
    }
}
