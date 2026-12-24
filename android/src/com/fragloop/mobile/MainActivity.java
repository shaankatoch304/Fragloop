package com.fragloop.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.Dialog;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.TextUtils;
import android.text.format.DateUtils;
import android.text.style.ForegroundColorSpan;
import android.util.LruCache;
import android.util.Size;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Fragloop Mobile: pairing state, received files and the background receiver. */
@SuppressWarnings("deprecation")
public class MainActivity extends Activity
        implements SharedPreferences.OnSharedPreferenceChangeListener {

    private static final int MATCH = LinearLayout.LayoutParams.MATCH_PARENT;
    private static final int WRAP = LinearLayout.LayoutParams.WRAP_CONTENT;

    private static final int COL_BG = 0xFF0C1017;
    private static final int COL_CARD = 0xFF141922;
    private static final int COL_CARD_DEEP = 0xFF0D121B;
    private static final int COL_SHEET = 0xFF161C26;
    private static final int COL_BORDER = 0xFF222A38;
    private static final int COL_BORDER_SOFT = 0xFF2C3547;
    private static final int COL_BUTTON = 0xFF1A202B;
    private static final int COL_TEXT = 0xFFEEF1F6;
    private static final int COL_SUBTEXT = 0xFFAAB2C4;
    private static final int COL_FAINT = 0xFF8A93A6;
    private static final int COL_MUTED = 0xFF7F899E;
    private static final int COL_LINK = 0xFF6AA9F4;
    private static final int COL_ACCENT = 0xFF2673E0;
    private static final int COL_ACCENT_SOFT = 0xFF172A43;
    private static final int COL_OK = 0xFF3FB950;
    private static final int COL_OK_TEXT = 0xFF6FD98A;
    private static final int COL_OK_BG = 0xFF163022;
    private static final int COL_WAIT = 0xFFD29922;
    private static final int COL_WAIT_TEXT = 0xFFF0B64B;
    private static final int COL_WAIT_BG = 0xFF332811;
    private static final int COL_DANGER = 0xFFF47067;
    private static final int COL_DANGER_BG = 0xFF3A1D21;
    private static final int COL_DANGER_FILL = 0xFFD93A3A;
    private static final int COL_SHARE_TEXT = 0xFF7AD6A0;
    private static final int COL_SHARE_BG = 0xFF152B21;
    private static final int COL_HERO_START = 0xFF19283F;
    private static final int COL_HERO_END = 0xFF111722;
    private static final int COL_HERO_STROKE = 0xFF2A3B56;
    private static final int COL_TRACK = 0xFF1D2432;
    private static final int RIPPLE_LIGHT = 0x33FFFFFF;
    private static final int RIPPLE_SOFT = 0x22FFFFFF;
    private static final int REQUEST_INSTALL_PERMISSION = 501;

    private SharedPreferences prefs;
    private String appVersion = "1.0.0";
    private View statusRing;
    private View statusDot;
    private TextView statusTitle;
    private TextView statusSubtitle;
    private TextView statusPill;
    private LinearLayout codeBlock;
    private LinearLayout codeRow;
    private TextView[] codeDigits;
    private LinearLayout copyCode;
    private TextView unpair;
    private TextView statsTotal;
    private TextView statsVideos;
    private TextView statsShots;
    private LinearLayout filesContainer;
    private TextView filesCount;
    private LinearLayout filterRow;
    private TextView[] filterChips;
    private int fileFilter = 0;
    private TextView updateSubtitle;
    private TextView updateButton;
    private LinearLayout updateProgressTrack;
    private View updateProgressFill;
    private View updateProgressRest;
    private Boolean updateButtonPrimary;

    private UpdateChecker.Release latestRelease;
    private boolean checkingUpdates;
    private boolean downloadingUpdate;
    private boolean updateCheckFailed;
    private boolean awaitingInstallPermission;
    private int downloadPercent;
    private File pendingUpdateApk;

    private final ExecutorService thumbPool = Executors.newFixedThreadPool(2);
    private final ExecutorService ioPool = Executors.newSingleThreadExecutor();
    private final LruCache<String, Bitmap> thumbCache =
            new LruCache<String, Bitmap>(24 * 1024) {
                @Override
                protected int sizeOf(String key, Bitmap value) {
                    return Math.max(1, value.getByteCount() / 1024);
                }
            };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            String installed = getPackageManager().getPackageInfo(
                    getPackageName(), 0).versionName;
            if (installed != null && !installed.isEmpty()) {
                appVersion = installed;
            }
        } catch (Exception ignored) {
            // fall back to the default label
        }
        prefs = getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE);
        setContentView(buildUi());
        // Needs the decor view, so it has to run after setContentView().
        setupWindow();
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        updateUi();
        checkForUpdates(false);
    }

    @Override
    protected void onResume() {
        super.onResume();
        ensureService();
        prefs.registerOnSharedPreferenceChangeListener(this);
        updateUi();
    }

    @Override
    protected void onPause() {
        prefs.unregisterOnSharedPreferenceChangeListener(this);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        ioPool.shutdownNow();
        thumbPool.shutdownNow();
        super.onDestroy();
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode,
                                    Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQUEST_INSTALL_PERMISSION) {
            awaitingInstallPermission = false;
            if (getPackageManager().canRequestPackageInstalls()) {
                if (pendingUpdateApk != null && pendingUpdateApk.exists()) {
                    installSession(pendingUpdateApk);
                    return;
                }
            } else {
                Toast.makeText(this,
                        "Allow installs from Fragloop Mobile to update",
                        Toast.LENGTH_LONG).show();
            }
            renderUpdateUi();
        }
    }

    @Override
    public void onSharedPreferenceChanged(SharedPreferences shared, String key) {
        if (ReceiverService.KEY_TOKEN.equals(key)
                || ReceiverService.KEY_PEER.equals(key)
                || ReceiverService.KEY_CODE.equals(key)
                || HistoryStore.KEY_HISTORY.equals(key)) {
            runOnUiThread(this::updateUi);
        }
    }

    private void ensureService() {
        Intent intent = new Intent(this, ReceiverService.class);
        startForegroundService(intent);
    }

    // ---- state ----

    private void updateUi() {
        String peer = prefs.getString(ReceiverService.KEY_PEER, "");
        String token = prefs.getString(ReceiverService.KEY_TOKEN, "");
        boolean paired = token != null && !token.isEmpty();
        if (paired) {
            statusTitle.setText("Connected to " + (peer == null || peer.isEmpty()
                    ? "your PC" : peer));
            statusSubtitle.setText(
                    "Listening on Wi-Fi · new clips arrive automatically");
            statusRing.setBackground(oval(COL_OK_BG));
            statusDot.setBackground(oval(COL_OK));
            statusPill.setText("PAIRED");
            statusPill.setTextColor(COL_OK_TEXT);
            statusPill.setBackground(rounded(COL_OK_BG, 0, 20));
            codeBlock.setVisibility(View.GONE);
            unpair.setVisibility(View.VISIBLE);
        } else {
            statusTitle.setText("Waiting for pairing");
            statusSubtitle.setText(
                    "Open Fragloop Studio on your PC to pair this phone");
            statusRing.setBackground(oval(COL_WAIT_BG));
            statusDot.setBackground(oval(COL_WAIT));
            statusPill.setText("SETUP");
            statusPill.setTextColor(COL_WAIT_TEXT);
            statusPill.setBackground(rounded(COL_WAIT_BG, 0, 20));
            String code = prefs.getString(ReceiverService.KEY_CODE, "");
            if (code == null) {
                code = "";
            }
            boolean valid = code.length() == 6;
            for (int i = 0; i < codeDigits.length; i++) {
                if (valid) {
                    codeDigits[i].setText(String.valueOf(code.charAt(i)));
                    codeDigits[i].setTextColor(COL_TEXT);
                } else {
                    codeDigits[i].setText("–");
                    codeDigits[i].setTextColor(COL_MUTED);
                }
            }
            codeRow.setContentDescription(valid
                    ? "Pairing code " + code.substring(0, 3) + " "
                            + code.substring(3)
                    : "Pairing code not ready");
            copyCode.setVisibility(valid ? View.VISIBLE : View.GONE);
            codeBlock.setVisibility(View.VISIBLE);
            unpair.setVisibility(View.GONE);
        }
        refreshFiles();
        renderUpdateUi();
    }

    private void copyPairCode() {
        String code = prefs.getString(ReceiverService.KEY_CODE, "");
        if (code == null || code.length() != 6) {
            return;
        }
        ClipboardManager clipboard = getSystemService(ClipboardManager.class);
        if (clipboard == null) {
            return;
        }
        clipboard.setPrimaryClip(ClipData.newPlainText(
                "Fragloop pairing code", code));
        if (Build.VERSION.SDK_INT < 33) {
            Toast.makeText(this, "Pairing code copied", Toast.LENGTH_SHORT)
                    .show();
        }
    }

    private void confirmUnpair() {
        confirm("Unpair this phone?",
                "Fragloop Studio on your PC will need to pair this phone "
                        + "again with a new code before it can send clips.",
                "Unpair", R.drawable.ic_warning, () -> {
                    Intent intent = new Intent(this, ReceiverService.class);
                    intent.setAction(ReceiverService.ACTION_UNPAIR);
                    startForegroundService(intent);
                    Toast.makeText(this, "Phone unpaired", Toast.LENGTH_SHORT)
                            .show();
                });
    }

    // ---- app updates ----

    private void renderUpdateUi() {
        if (updateSubtitle == null || updateButton == null) {
            return;
        }
        String version = "v" + appVersion;
        boolean newer = latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion);
        String status;
        int color = COL_MUTED;
        if (checkingUpdates) {
            status = version + " · Checking…";
            color = COL_SUBTEXT;
        } else if (downloadingUpdate) {
            status = version + " · Downloading " + downloadPercent + "%";
            color = COL_LINK;
        } else if (awaitingInstallPermission) {
            status = "Allow installs to finish";
            color = COL_WAIT_TEXT;
        } else if (newer) {
            status = "Version " + latestRelease.version + " is available";
            color = COL_LINK;
        } else if (updateCheckFailed) {
            status = version + " · Couldn't check";
        } else {
            status = version + " · Up to date";
        }
        updateSubtitle.setText(status);
        updateSubtitle.setTextColor(color);

        if (updateButtonPrimary == null || updateButtonPrimary != newer) {
            updateButtonPrimary = newer;
            updateButton.setTextColor(newer ? 0xFFFFFFFF : 0xFFC3CAD8);
            updateButton.setBackground(rippleBg(rounded(
                    newer ? COL_ACCENT : COL_BUTTON,
                    newer ? 0 : COL_BORDER_SOFT, 12), 12, RIPPLE_SOFT));
            updateButton.setPadding(dp(12), dp(10), dp(12), dp(10));
        }
        if (checkingUpdates) {
            updateButton.setText("Checking…");
            updateButton.setEnabled(false);
            updateButton.setAlpha(0.55f);
        } else if (downloadingUpdate) {
            updateButton.setText("Updating…");
            updateButton.setEnabled(false);
            updateButton.setAlpha(0.55f);
        } else {
            updateButton.setText("Update now");
            updateButton.setEnabled(true);
            updateButton.setAlpha(1f);
        }
        renderUpdateProgress();
    }

    private void renderUpdateProgress() {
        if (updateProgressTrack == null) {
            return;
        }
        updateProgressTrack.setVisibility(
                downloadingUpdate ? View.VISIBLE : View.GONE);
        if (!downloadingUpdate) {
            return;
        }
        int percent = Math.max(0, Math.min(100, downloadPercent));
        LinearLayout.LayoutParams fillLp =
                (LinearLayout.LayoutParams) updateProgressFill.getLayoutParams();
        fillLp.weight = percent;
        updateProgressFill.setLayoutParams(fillLp);
        LinearLayout.LayoutParams restLp =
                (LinearLayout.LayoutParams) updateProgressRest.getLayoutParams();
        restLp.weight = 100 - percent;
        updateProgressRest.setLayoutParams(restLp);
    }

    private void checkForUpdates(boolean installIfNewer) {
        if (checkingUpdates || downloadingUpdate) {
            return;
        }
        checkingUpdates = true;
        updateCheckFailed = false;
        renderUpdateUi();
        final String current = appVersion;
        ioPool.execute(() -> {
            UpdateChecker.Release found = null;
            String failure = null;
            try {
                found = UpdateChecker.findLatest(current);
            } catch (Exception e) {
                failure = e.getMessage();
            }
            final UpdateChecker.Release release = found;
            final String error = failure;
            runOnUiThread(() -> {
                if (isDestroyed()) {
                    return;
                }
                checkingUpdates = false;
                if (error != null) {
                    updateCheckFailed = true;
                    renderUpdateUi();
                    if (installIfNewer) {
                        Toast.makeText(this, "Couldn't check for updates"
                                + (error.isEmpty() ? "" : ": " + error),
                                Toast.LENGTH_SHORT).show();
                    }
                    return;
                }
                latestRelease = release;
                updateCheckFailed = false;
                renderUpdateUi();
                if (installIfNewer) {
                    if (release != null && UpdateChecker.isNewer(
                            release.version, appVersion)) {
                        startUpdateDownload();
                    } else {
                        Toast.makeText(this,
                                "You're on the latest version",
                                Toast.LENGTH_SHORT).show();
                    }
                }
            });
        });
    }

    private void onUpdateNowClicked() {
        if (checkingUpdates || downloadingUpdate) {
            return;
        }
        if (latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion)) {
            startUpdateDownload();
        } else {
            checkForUpdates(true);
        }
    }

    private void startUpdateDownload() {
        final UpdateChecker.Release release = latestRelease;
        if (release == null || downloadingUpdate) {
            return;
        }
        downloadingUpdate = true;
        downloadPercent = 0;
        updateCheckFailed = false;
        renderUpdateUi();
        ioPool.execute(() -> {
            File apk = new File(getCacheDir(), "fragloop-update.apk");
            if (apk.exists()) {
                apk.delete();
            }
            try {
                UpdateChecker.download(release.url, apk, percent ->
                        runOnUiThread(() -> {
                            if (isDestroyed()) {
                                return;
                            }
                            downloadPercent = percent;
                            renderUpdateUi();
                        }));
            } catch (Exception e) {
                if (apk.exists()) {
                    apk.delete();
                }
                final String reason = e.getMessage();
                runOnUiThread(() -> {
                    if (isDestroyed()) {
                        return;
                    }
                    downloadingUpdate = false;
                    pendingUpdateApk = null;
                    renderUpdateUi();
                    Toast.makeText(this, "Update download failed"
                            + (reason == null || reason.isEmpty()
                            ? "" : ": " + reason), Toast.LENGTH_LONG).show();
                });
                return;
            }
            runOnUiThread(() -> {
                if (isDestroyed()) {
                    return;
                }
                downloadingUpdate = false;
                pendingUpdateApk = apk;
                renderUpdateUi();
                beginInstall(apk);
            });
        });
    }

    private void beginInstall(File apk) {
        if (!getPackageManager().canRequestPackageInstalls()) {
            awaitingInstallPermission = true;
            renderUpdateUi();
            try {
                Intent settings = new Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName()));
                startActivityForResult(settings, REQUEST_INSTALL_PERMISSION);
            } catch (ActivityNotFoundException e) {
                awaitingInstallPermission = false;
                renderUpdateUi();
                Toast.makeText(this, "Allow installing unknown apps for "
                        + "Fragloop Mobile in Settings", Toast.LENGTH_LONG)
                        .show();
            }
            return;
        }
        installSession(apk);
    }

    private void installSession(File apk) {
        try {
            PackageInstaller installer = getPackageManager()
                    .getPackageInstaller();
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(
                            PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setSize(apk.length());
            int sessionId = installer.createSession(params);
            PackageInstaller.Session session = installer.openSession(
                    sessionId);
            try {
                try (InputStream in = new FileInputStream(apk);
                     OutputStream out = session.openWrite("base.apk", 0,
                             apk.length())) {
                    byte[] buffer = new byte[65536];
                    int read;
                    while ((read = in.read(buffer)) != -1) {
                        out.write(buffer, 0, read);
                    }
                    out.flush();
                    session.fsync(out);
                }
                Intent callback = new Intent(this,
                        InstallResultReceiver.class).setAction(
                        InstallResultReceiver.ACTION_INSTALL_RESULT);
                PendingIntent pending = PendingIntent.getBroadcast(this,
                        sessionId, callback, PendingIntent.FLAG_UPDATE_CURRENT
                                | PendingIntent.FLAG_MUTABLE);
                session.commit(pending.getIntentSender());
            } finally {
                try {
                    session.close();
                } catch (Exception ignored) {
                    // session already handed to the installer
                }
            }
            Toast.makeText(this, "Finish installing the update",
                    Toast.LENGTH_SHORT).show();
            renderUpdateUi();
        } catch (Exception e) {
            Toast.makeText(this, "Could not start the update",
                    Toast.LENGTH_LONG).show();
            renderUpdateUi();
        }
    }

    // ---- files ----

    private void refreshFiles() {
        List<HistoryStore.Item> items = HistoryStore.load(this);
        int videos = 0;
        int shots = 0;
        long totalBytes = 0L;
        for (HistoryStore.Item item : items) {
            if (item.isImage()) {
                shots++;
            } else {
                videos++;
            }
            if (item.size > 0) {
                totalBytes += item.size;
            }
        }
        statsTotal.setText(String.valueOf(items.size()));
        statsVideos.setText(String.valueOf(videos));
        statsShots.setText(String.valueOf(shots));
        String totalSize = sizeText(totalBytes);
        if (!totalSize.isEmpty()) {
            filesCount.setText(totalSize);
        } else {
            filesCount.setText(items.size() == 1
                    ? "1 file" : items.size() + " files");
        }
        styleChips();

        filesContainer.removeAllViews();
        List<HistoryStore.Item> shown = new ArrayList<>();
        for (HistoryStore.Item item : items) {
            boolean image = item.isImage();
            if (fileFilter == 0 || (fileFilter == 1 && !image)
                    || (fileFilter == 2 && image)) {
                shown.add(item);
            }
        }
        if (shown.isEmpty()) {
            filesContainer.addView(buildEmptyState(items.isEmpty()));
            return;
        }
        for (HistoryStore.Item item : shown) {
            filesContainer.addView(buildFileCard(item));
        }
    }

    private void styleChips() {
        if (filterChips == null) {
            return;
        }
        for (int i = 0; i < filterChips.length; i++) {
            TextView chip = filterChips[i];
            boolean selected = i == fileFilter;
            chip.setSelected(selected);
            chip.setTextColor(selected ? 0xFFFFFFFF : COL_SUBTEXT);
            chip.setBackground(rippleBg(
                    rounded(selected ? COL_ACCENT : COL_CARD,
                            selected ? 0 : COL_BORDER, 20),
                    20, selected ? 0x40FFFFFF : RIPPLE_SOFT));
        }
    }

    private View buildEmptyState(boolean libraryEmpty) {
        String title;
        String body;
        int iconRes;
        if (libraryEmpty) {
            title = "No clips yet";
            body = "Send clips or screenshots from Fragloop Studio on your "
                    + "PC. They'll appear here and in your Gallery, saved "
                    + "only once.";
            iconRes = R.drawable.ic_arrow_downward;
        } else if (fileFilter == 1) {
            title = "No videos yet";
            body = "Send a recording or replay from Fragloop Studio and it "
                    + "will show up here.";
            iconRes = R.drawable.ic_videocam;
        } else {
            title = "No screenshots yet";
            body = "Send a screenshot from Fragloop Studio and it will show "
                    + "up here.";
            iconRes = R.drawable.ic_image;
        }
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setBackground(rounded(COL_CARD, COL_BORDER, 18));
        box.setPadding(dp(22), dp(26), dp(22), dp(26));
        LinearLayout.LayoutParams boxLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        boxLp.topMargin = dp(10);
        box.setLayoutParams(boxLp);

        FrameLayout halo = new FrameLayout(this);
        halo.setBackground(circle(0xFF111D2E, 0xFF243650));
        FrameLayout inner = new FrameLayout(this);
        inner.setBackground(oval(COL_ACCENT_SOFT));
        ImageView icon = iconView(iconRes, COL_LINK);
        inner.addView(icon, new FrameLayout.LayoutParams(
                dp(26), dp(26), Gravity.CENTER));
        halo.addView(inner, new FrameLayout.LayoutParams(
                dp(60), dp(60), Gravity.CENTER));
        box.addView(halo, new LinearLayout.LayoutParams(dp(86), dp(86)));

        TextView titleView = text(title, 15.5f, COL_TEXT, true);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        titleLp.topMargin = dp(14);
        box.addView(titleView, titleLp);

        TextView bodyView = text(body, 12.5f, COL_FAINT, false);
        bodyView.setGravity(Gravity.CENTER);
        bodyView.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        bodyLp.topMargin = dp(6);
        box.addView(bodyView, bodyLp);
        return box;
    }

    // ---- UI helpers ----

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private static Typeface mediumType() {
        return Typeface.create("sans-serif-medium", Typeface.NORMAL);
    }

    private static Typeface boldType() {
        return Typeface.create("sans-serif", Typeface.BOLD);
    }

    private GradientDrawable rounded(int fill, int stroke, int radiusDp) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(dp(radiusDp));
        if (stroke != 0) {
            drawable.setStroke(Math.max(1, dp(1)), stroke);
        }
        return drawable;
    }

    private GradientDrawable oval(int fill) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setShape(GradientDrawable.OVAL);
        drawable.setColor(fill);
        return drawable;
    }

    private GradientDrawable circle(int fill, int stroke) {
        GradientDrawable drawable = oval(fill);
        if (stroke != 0) {
            drawable.setStroke(Math.max(1, dp(1)), stroke);
        }
        return drawable;
    }

    private RippleDrawable rippleBg(GradientDrawable content, int radiusDp,
                                    int rippleColor) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content,
                rounded(0xFFFFFFFF, 0, radiusDp));
    }

    private RippleDrawable rippleFg(int radiusDp, int rippleColor) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), null,
                rounded(0xFFFFFFFF, 0, radiusDp));
    }

    private RippleDrawable circleRippleFg(int rippleColor) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), null,
                oval(0xFFFFFFFF));
    }

    private TextView text(CharSequence value, float sizeSp, int color,
                          boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(sizeSp);
        view.setTextColor(color);
        if (bold) {
            view.setTypeface(boldType());
        }
        return view;
    }

    private ImageView iconView(int resId, int tint) {
        ImageView view = new ImageView(this);
        view.setImageResource(resId);
        view.setImageTintList(ColorStateList.valueOf(tint));
        view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        return view;
    }

    private FrameLayout iconTile(int resId, int sizeDp, int radiusDp, int bg,
                                 int tint) {
        FrameLayout tile = new FrameLayout(this);
        tile.setBackground(rounded(bg, 0, radiusDp));
        ImageView icon = iconView(resId, tint);
        int inner = Math.round(sizeDp * 0.56f);
        tile.addView(icon, new FrameLayout.LayoutParams(
                dp(inner), dp(inner), Gravity.CENTER));
        return tile;
    }

    private TextView makeButton(String label, int fill, int stroke,
                                int textColor, int radiusDp, int padH,
                                int padV, float sizeSp) {
        TextView button = text(label, sizeSp, textColor, false);
        button.setTypeface(mediumType());
        button.setGravity(Gravity.CENTER);
        button.setMinHeight(dp(42));
        button.setBackground(rippleBg(
                rounded(fill, stroke, radiusDp), radiusDp, RIPPLE_SOFT));
        button.setPadding(dp(padH), dp(padV), dp(padH), dp(padV));
        button.setClickable(true);
        button.setFocusable(true);
        return button;
    }

    private View divider(int color) {
        View view = new View(this);
        view.setBackgroundColor(color);
        view.setLayoutParams(new LinearLayout.LayoutParams(
                MATCH, Math.max(1, dp(1))));
        return view;
    }

    private View stepRow(String number, String body, int topMarginDp) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.TOP);
        TextView badge = text(number, 10.5f, 0xFF9CC5FF, false);
        badge.setTypeface(mediumType());
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(oval(0xFF1B3150));
        row.addView(badge, new LinearLayout.LayoutParams(dp(20), dp(20)));
        TextView label = text(body, 12f, COL_SUBTEXT, false);
        label.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams labelLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        labelLp.leftMargin = dp(10);
        row.addView(label, labelLp);
        if (topMarginDp > 0) {
            LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(MATCH, WRAP);
            rowLp.topMargin = dp(topMarginDp);
            row.setLayoutParams(rowLp);
        }
        return row;
    }

    private void setupWindow() {
        if (Build.VERSION.SDK_INT >= 30) {
            Api30.setupWindow(getWindow());
        }
    }

    private void applyRootInsets(ScrollView scroll) {
        if (Build.VERSION.SDK_INT >= 30) {
            Api30.applyRootInsets(scroll);
        }
    }

    private void applyBottomInset(View view, int left, int top, int right,
                                  int bottom) {
        if (Build.VERSION.SDK_INT >= 30) {
            Api30.applyBottomInset(view, left, top, right, bottom);
        }
    }

    // ---- layout ----

    private View buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(COL_BG);
        scroll.setFillViewport(true);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setClipToPadding(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(16), dp(20), dp(24));
        scroll.addView(root, new FrameLayout.LayoutParams(MATCH, WRAP));

        root.addView(buildHeader());
        root.addView(buildHeroCard());
        root.addView(buildUpdateCard());
        root.addView(buildStatsRow());
        root.addView(buildFilesSection());
        root.addView(buildPrivacyCard());

        applyRootInsets(scroll);
        return scroll;
    }

    private View buildHeader() {
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);

        ImageView icon = new ImageView(this);
        icon.setImageResource(R.mipmap.ic_launcher);
        icon.setContentDescription("Fragloop Mobile");
        header.addView(icon, new LinearLayout.LayoutParams(dp(50), dp(50)));

        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams titlesLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        titlesLp.leftMargin = dp(13);
        titles.setLayoutParams(titlesLp);

        SpannableStringBuilder brand = new SpannableStringBuilder(
                "Fragloop Mobile");
        brand.setSpan(new ForegroundColorSpan(COL_TEXT), 0, 8,
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        brand.setSpan(new ForegroundColorSpan(COL_LINK), 8, brand.length(),
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        titles.addView(text(brand, 24f, COL_TEXT, true));

        TextView tagline = text("Your PC clips, on your phone", 12.5f,
                COL_SUBTEXT, false);
        LinearLayout.LayoutParams taglineLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        taglineLp.topMargin = dp(2);
        titles.addView(tagline, taglineLp);
        header.addView(titles);
        return header;
    }

    private View buildHeroCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable bg = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{COL_HERO_START, COL_HERO_END});
        bg.setCornerRadius(dp(22));
        bg.setStroke(Math.max(1, dp(1)), COL_HERO_STROKE);
        card.setBackground(bg);
        card.setPadding(dp(18), dp(18), dp(18), dp(18));
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cardLp.topMargin = dp(20);
        card.setLayoutParams(cardLp);

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);

        FrameLayout ring = new FrameLayout(this);
        ring.setBackground(oval(COL_WAIT_BG));
        statusRing = ring;
        statusDot = new View(this);
        statusDot.setBackground(oval(COL_WAIT));
        ring.addView(statusDot, new FrameLayout.LayoutParams(
                dp(9), dp(9), Gravity.CENTER));
        statusRow.addView(ring, new LinearLayout.LayoutParams(dp(22), dp(22)));

        LinearLayout statusTexts = new LinearLayout(this);
        statusTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(11);
        statusTexts.setLayoutParams(textsLp);
        statusTitle = text("", 16f, COL_TEXT, false);
        statusTitle.setTypeface(mediumType());
        statusTitle.setMaxLines(2);
        statusTitle.setEllipsize(TextUtils.TruncateAt.END);
        statusTexts.addView(statusTitle);
        statusSubtitle = text("", 12.5f, COL_SUBTEXT, false);
        statusSubtitle.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        subLp.topMargin = dp(2);
        statusTexts.addView(statusSubtitle, subLp);
        statusRow.addView(statusTexts);

        statusPill = text("SETUP", 9.5f, COL_WAIT_TEXT, false);
        statusPill.setTypeface(mediumType());
        statusPill.setLetterSpacing(0.08f);
        statusPill.setGravity(Gravity.CENTER);
        statusPill.setPadding(dp(10), dp(4), dp(10), dp(4));
        statusPill.setBackground(rounded(COL_WAIT_BG, 0, 20));
        LinearLayout.LayoutParams pillLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        pillLp.leftMargin = dp(8);
        statusRow.addView(statusPill, pillLp);
        card.addView(statusRow, new LinearLayout.LayoutParams(MATCH, WRAP));

        codeBlock = new LinearLayout(this);
        codeBlock.setOrientation(LinearLayout.VERTICAL);

        LinearLayout codeHeader = new LinearLayout(this);
        codeHeader.setOrientation(LinearLayout.HORIZONTAL);
        codeHeader.setGravity(Gravity.CENTER_VERTICAL);
        TextView codeLabel = text("PAIRING CODE", 10.5f, COL_MUTED, false);
        codeLabel.setTypeface(mediumType());
        codeLabel.setLetterSpacing(0.14f);
        codeHeader.addView(codeLabel, new LinearLayout.LayoutParams(0, WRAP, 1f));

        copyCode = new LinearLayout(this);
        copyCode.setOrientation(LinearLayout.HORIZONTAL);
        copyCode.setGravity(Gravity.CENTER_VERTICAL);
        copyCode.setClickable(true);
        copyCode.setFocusable(true);
        copyCode.setMinimumHeight(dp(36));
        copyCode.setPadding(dp(9), dp(6), dp(11), dp(6));
        copyCode.setBackground(rippleBg(
                rounded(0xFF15253D, 0xFF28405F, 10), 10, 0x336AA9F4));
        copyCode.setContentDescription("Copy pairing code");
        ImageView copyIcon = iconView(R.drawable.ic_content_copy, COL_LINK);
        copyCode.addView(copyIcon, new LinearLayout.LayoutParams(dp(14), dp(14)));
        TextView copyLabel = text("Copy code", 11.5f, COL_LINK, false);
        copyLabel.setTypeface(mediumType());
        LinearLayout.LayoutParams copyLabelLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        copyLabelLp.leftMargin = dp(5);
        copyCode.addView(copyLabel, copyLabelLp);
        copyCode.setOnClickListener(v -> copyPairCode());
        codeHeader.addView(copyCode, new LinearLayout.LayoutParams(WRAP, WRAP));
        codeBlock.addView(codeHeader, new LinearLayout.LayoutParams(MATCH, WRAP));

        codeRow = new LinearLayout(this);
        codeRow.setOrientation(LinearLayout.HORIZONTAL);
        codeRow.setGravity(Gravity.CENTER_VERTICAL);
        codeDigits = new TextView[6];
        for (int i = 0; i < 6; i++) {
            TextView digit = new TextView(this);
            digit.setGravity(Gravity.CENTER);
            digit.setTextSize(27f);
            digit.setTypeface(Typeface.create("monospace", Typeface.BOLD));
            digit.setTextColor(COL_MUTED);
            digit.setText("–");
            digit.setBackground(rounded(0xFF0C1523, 0xFF2C405E, 13));
            LinearLayout.LayoutParams digitLp =
                    new LinearLayout.LayoutParams(0, dp(56), 1f);
            if (i > 0) {
                digitLp.leftMargin = dp(i == 3 ? 12 : 6);
            }
            codeRow.addView(digit, digitLp);
            codeDigits[i] = digit;
        }
        LinearLayout.LayoutParams codeRowLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        codeRowLp.topMargin = dp(9);
        codeBlock.addView(codeRow, codeRowLp);

        LinearLayout steps = new LinearLayout(this);
        steps.setOrientation(LinearLayout.VERTICAL);
        steps.setBackground(rounded(0xFF0F1622, 0xFF1F2C40, 14));
        steps.setPadding(dp(12), dp(11), dp(12), dp(11));
        steps.addView(stepRow("1",
                "Open Fragloop Studio on your PC → Settings → Mobile.", 0));
        steps.addView(stepRow("2",
                "Click Pair phone, pick this phone and enter the code above.",
                dp(8)));
        steps.addView(stepRow("3",
                "Keep both devices on the same Wi-Fi network.", dp(8)));
        LinearLayout.LayoutParams stepsLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        stepsLp.topMargin = dp(14);
        codeBlock.addView(steps, stepsLp);

        LinearLayout.LayoutParams blockLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        blockLp.topMargin = dp(18);
        card.addView(codeBlock, blockLp);

        unpair = makeButton("Unpair phone", COL_BUTTON, COL_BORDER_SOFT,
                0xFFC3CAD8, 12, 18, 11, 12.5f);
        unpair.setOnClickListener(v -> confirmUnpair());
        LinearLayout.LayoutParams unpairWrapper = new LinearLayout.LayoutParams(MATCH, WRAP);
        unpairWrapper.topMargin = dp(16);
        card.addView(unpair, unpairWrapper);
        return card;
    }

    private View buildUpdateCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(COL_CARD, COL_BORDER, 18));
        card.setPadding(dp(14), dp(14), dp(14), dp(14));
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cardLp.topMargin = dp(12);
        card.setLayoutParams(cardLp);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        FrameLayout tile = iconTile(R.drawable.ic_arrow_downward, 38, 12,
                COL_ACCENT_SOFT, COL_LINK);
        row.addView(tile, new LinearLayout.LayoutParams(dp(38), dp(38)));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(11);
        texts.setLayoutParams(textsLp);
        TextView title = text("App updates", 14f, COL_TEXT, false);
        title.setTypeface(mediumType());
        texts.addView(title);
        updateSubtitle = text("", 11.5f, COL_MUTED, false);
        updateSubtitle.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        subLp.topMargin = dp(2);
        texts.addView(updateSubtitle, subLp);
        row.addView(texts);

        updateButton = makeButton("Update now", COL_BUTTON, COL_BORDER_SOFT,
                0xFFC3CAD8, 12, 12, 10, 12f);
        updateButton.setMinWidth(dp(96));
        LinearLayout.LayoutParams buttonLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        buttonLp.leftMargin = dp(8);
        updateButton.setOnClickListener(v -> onUpdateNowClicked());
        row.addView(updateButton, buttonLp);
        card.addView(row, new LinearLayout.LayoutParams(MATCH, WRAP));

        updateProgressTrack = new LinearLayout(this);
        updateProgressTrack.setOrientation(LinearLayout.HORIZONTAL);
        updateProgressTrack.setBackground(rounded(COL_TRACK, 0, 3));
        updateProgressFill = new View(this);
        updateProgressFill.setBackground(rounded(COL_ACCENT, 0, 3));
        updateProgressTrack.addView(updateProgressFill,
                new LinearLayout.LayoutParams(0, MATCH, 0f));
        updateProgressRest = new View(this);
        updateProgressTrack.addView(updateProgressRest,
                new LinearLayout.LayoutParams(0, MATCH, 100f));
        updateProgressTrack.setVisibility(View.GONE);
        LinearLayout.LayoutParams trackLp =
                new LinearLayout.LayoutParams(MATCH, dp(5));
        trackLp.topMargin = dp(12);
        card.addView(updateProgressTrack, trackLp);
        return card;
    }

    private View buildStatsRow() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        rowLp.topMargin = dp(12);
        row.setLayoutParams(rowLp);

        String[] labels = {"Clips", "Videos", "Screenshots"};
        int[] icons = {R.drawable.ic_folder, R.drawable.ic_videocam,
                R.drawable.ic_image};
        int[] tints = {0xFF8CBBFF, 0xFFF39285, COL_SHARE_TEXT};
        int[] bgs = {COL_ACCENT_SOFT, 0xFF32201F, COL_SHARE_BG};
        TextView[] counts = new TextView[3];
        for (int i = 0; i < labels.length; i++) {
            LinearLayout tile = new LinearLayout(this);
            tile.setOrientation(LinearLayout.VERTICAL);
            tile.setBackground(rounded(COL_CARD, COL_BORDER, 16));
            tile.setPadding(dp(12), dp(11), dp(12), dp(11));

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            TextView count = text("0", 21f, COL_TEXT, false);
            count.setTypeface(mediumType());
            top.addView(count, new LinearLayout.LayoutParams(0, WRAP, 1f));
            FrameLayout iconBox = iconTile(icons[i], 28, 9, bgs[i], tints[i]);
            top.addView(iconBox, new LinearLayout.LayoutParams(dp(28), dp(28)));
            tile.addView(top, new LinearLayout.LayoutParams(MATCH, WRAP));

            TextView label = text(labels[i], 10f, COL_MUTED, false);
            label.setTypeface(mediumType());
            label.setLetterSpacing(0.03f);
            label.setSingleLine(true);
            LinearLayout.LayoutParams labelLp =
                    new LinearLayout.LayoutParams(MATCH, WRAP);
            labelLp.topMargin = dp(5);
            tile.addView(label, labelLp);

            LinearLayout.LayoutParams tileLp =
                    new LinearLayout.LayoutParams(0, WRAP, 1f);
            if (i > 0) {
                tileLp.leftMargin = dp(8);
            }
            row.addView(tile, tileLp);
            counts[i] = count;
        }
        statsTotal = counts[0];
        statsVideos = counts[1];
        statsShots = counts[2];
        return row;
    }

    private View buildFilesSection() {
        LinearLayout section = new LinearLayout(this);
        section.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams sectionLp =
                new LinearLayout.LayoutParams(MATCH, WRAP);
        sectionLp.topMargin = dp(24);
        section.setLayoutParams(sectionLp);

        LinearLayout headingRow = new LinearLayout(this);
        headingRow.setOrientation(LinearLayout.HORIZONTAL);
        headingRow.setGravity(Gravity.CENTER_VERTICAL);
        TextView heading = text("From your PC", 18f, COL_TEXT, true);
        headingRow.addView(heading, new LinearLayout.LayoutParams(0, WRAP, 1f));
        filesCount = text("0 files", 11f, COL_SUBTEXT, false);
        filesCount.setTypeface(mediumType());
        filesCount.setBackground(rounded(COL_CARD, COL_BORDER, 20));
        filesCount.setPadding(dp(11), dp(4), dp(11), dp(4));
        headingRow.addView(filesCount, new LinearLayout.LayoutParams(WRAP, WRAP));
        section.addView(headingRow, new LinearLayout.LayoutParams(MATCH, WRAP));

        TextView hint = text("Tap to open · Hold or use ⋮ for more", 11.5f,
                COL_MUTED, false);
        LinearLayout.LayoutParams hintLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        hintLp.topMargin = dp(5);
        section.addView(hint, hintLp);

        filterRow = new LinearLayout(this);
        filterRow.setOrientation(LinearLayout.HORIZONTAL);
        String[] filters = {"All", "Videos", "Screenshots"};
        filterChips = new TextView[filters.length];
        for (int i = 0; i < filters.length; i++) {
            final int index = i;
            TextView chip = text(filters[i], 12f, COL_SUBTEXT, false);
            chip.setTypeface(mediumType());
            chip.setGravity(Gravity.CENTER);
            chip.setSingleLine(true);
            chip.setMinHeight(dp(38));
            chip.setPadding(dp(15), dp(8), dp(15), dp(8));
            chip.setClickable(true);
            chip.setFocusable(true);
            chip.setOnClickListener(v -> {
                if (fileFilter != index) {
                    fileFilter = index;
                    refreshFiles();
                }
            });
            LinearLayout.LayoutParams chipLp =
                    new LinearLayout.LayoutParams(WRAP, WRAP);
            if (i > 0) {
                chipLp.leftMargin = dp(8);
            }
            filterRow.addView(chip, chipLp);
            filterChips[i] = chip;
        }
        LinearLayout.LayoutParams filterLp =
                new LinearLayout.LayoutParams(MATCH, WRAP);
        filterLp.topMargin = dp(12);
        section.addView(filterRow, filterLp);

        filesContainer = new LinearLayout(this);
        filesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams filesLp =
                new LinearLayout.LayoutParams(MATCH, WRAP);
        filesLp.topMargin = dp(2);
        section.addView(filesContainer, filesLp);
        return section;
    }

    private View buildPrivacyCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.TOP);
        card.setBackground(rounded(0xFF0F141D, 0xFF1D2635, 18));
        card.setPadding(dp(14), dp(14), dp(14), dp(14));
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cardLp.topMargin = dp(22);
        card.setLayoutParams(cardLp);

        FrameLayout tile = iconTile(R.drawable.ic_shield, 36, 12,
                COL_SHARE_BG, COL_OK_TEXT);
        card.addView(tile, new LinearLayout.LayoutParams(dp(36), dp(36)));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(12);
        texts.setLayoutParams(textsLp);
        TextView title = text("Private by design", 12.5f, COL_TEXT, false);
        title.setTypeface(mediumType());
        texts.addView(title);
        TextView body = text("Transfers stay on your local Wi-Fi. Nothing goes "
                + "to the cloud, and files are saved once in your Gallery "
                + "under Movies/Fragloop and Pictures/Fragloop.", 11.5f,
                COL_MUTED, false);
        body.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        bodyLp.topMargin = dp(3);
        texts.addView(body, bodyLp);
        card.addView(texts);
        return card;
    }

    private static final class Thumb {
        FrameLayout frame;
        ImageView image;
        TextView badge;
        FrameLayout play;
    }

    private Thumb buildThumb(HistoryStore.Item item, int radiusDp) {
        Thumb thumb = new Thumb();
        FrameLayout frame = new FrameLayout(this);
        frame.setBackground(rounded(COL_CARD_DEEP, COL_BORDER_SOFT, radiusDp));
        frame.setClipToOutline(true);
        thumb.frame = frame;

        ImageView image = new ImageView(this);
        image.setScaleType(ImageView.ScaleType.CENTER_CROP);
        image.setVisibility(View.INVISIBLE);
        frame.addView(image, new FrameLayout.LayoutParams(MATCH, MATCH));
        thumb.image = image;

        TextView badge = text(item.isImage() ? "PNG" : "VIDEO", 9f, COL_MUTED,
                false);
        badge.setTypeface(mediumType());
        badge.setLetterSpacing(0.08f);
        frame.addView(badge, new FrameLayout.LayoutParams(
                WRAP, WRAP, Gravity.CENTER));
        thumb.badge = badge;

        if (!item.isImage()) {
            FrameLayout play = new FrameLayout(this);
            play.setBackground(oval(0xAA0B0F16));
            ImageView glyph = iconView(R.drawable.ic_play_arrow, 0xFFFFFFFF);
            play.addView(glyph, new FrameLayout.LayoutParams(
                    dp(11), dp(11), Gravity.CENTER));
            FrameLayout.LayoutParams playLp = new FrameLayout.LayoutParams(
                    dp(24), dp(24), Gravity.START | Gravity.BOTTOM);
            playLp.leftMargin = dp(6);
            playLp.bottomMargin = dp(6);
            play.setVisibility(View.GONE);
            frame.addView(play, playLp);
            thumb.play = play;
        }
        return thumb;
    }

    private void loadThumb(HistoryStore.Item item, Thumb holder) {
        Bitmap cached = thumbCache.get(item.uri);
        if (cached != null) {
            applyThumb(holder, cached);
            return;
        }
        final int px = dp(144);
        final String uriText = item.uri;
        thumbPool.execute(() -> {
            Bitmap bitmap = null;
            try {
                bitmap = getContentResolver().loadThumbnail(
                        Uri.parse(uriText), new Size(px, px), null);
            } catch (Exception ignored) {
                // keep the type badge when there is no thumbnail
            }
            if (bitmap == null) {
                return;
            }
            thumbCache.put(uriText, bitmap);
            final Bitmap loaded = bitmap;
            runOnUiThread(() -> {
                if (isDestroyed()) {
                    return;
                }
                applyThumb(holder, loaded);
            });
        });
    }

    private void applyThumb(Thumb holder, Bitmap bitmap) {
        holder.image.setImageBitmap(bitmap);
        holder.image.setVisibility(View.VISIBLE);
        holder.badge.setVisibility(View.GONE);
        if (holder.play != null) {
            holder.play.setVisibility(View.VISIBLE);
        }
    }

    private View buildFileCard(HistoryStore.Item item) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setBackground(rounded(COL_CARD, COL_BORDER, 18));
        card.setForeground(rippleFg(18, RIPPLE_SOFT));
        card.setPadding(dp(10), dp(10), dp(6), dp(10));
        card.setClickable(true);
        card.setFocusable(true);
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cardLp.topMargin = dp(10);
        card.setLayoutParams(cardLp);
        card.setOnClickListener(view -> openItem(item));
        card.setOnLongClickListener(view -> {
            showItemMenu(item);
            return true;
        });

        Thumb thumb = buildThumb(item, 14);
        card.addView(thumb.frame, new LinearLayout.LayoutParams(dp(72), dp(72)));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(12);
        texts.setLayoutParams(textsLp);

        TextView name = text(item.name, 14f, COL_TEXT, false);
        name.setTypeface(mediumType());
        name.setSingleLine(true);
        name.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        texts.addView(name);

        TextView meta = text(itemMeta(item), 11.5f, COL_FAINT, false);
        LinearLayout.LayoutParams metaLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        metaLp.topMargin = dp(3);
        texts.addView(meta, metaLp);

        LinearLayout placeRow = new LinearLayout(this);
        placeRow.setOrientation(LinearLayout.HORIZONTAL);
        placeRow.setGravity(Gravity.CENTER_VERTICAL);
        ImageView folder = iconView(R.drawable.ic_folder, COL_LINK);
        placeRow.addView(folder, new LinearLayout.LayoutParams(dp(12), dp(12)));
        String folderPath = item.isImage()
                ? "Pictures/Fragloop" : "Movies/Fragloop";
        TextView place = text(folderPath, 10.5f, COL_LINK, false);
        place.setTypeface(mediumType());
        LinearLayout.LayoutParams placeTextLp =
                new LinearLayout.LayoutParams(WRAP, WRAP);
        placeTextLp.leftMargin = dp(4);
        placeRow.addView(place, placeTextLp);
        placeRow.setContentDescription(
                "Saved in Gallery under " + folderPath);
        LinearLayout.LayoutParams placeLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        placeLp.topMargin = dp(4);
        texts.addView(placeRow, placeLp);
        card.addView(texts);

        FrameLayout more = new FrameLayout(this);
        more.setClickable(true);
        more.setFocusable(true);
        more.setForeground(circleRippleFg(RIPPLE_LIGHT));
        more.setContentDescription("Actions for " + item.name);
        ImageView moreIcon = iconView(R.drawable.ic_more_vert, COL_MUTED);
        more.addView(moreIcon, new FrameLayout.LayoutParams(
                dp(20), dp(20), Gravity.CENTER));
        more.setOnClickListener(view -> showItemMenu(item));
        more.setOnLongClickListener(view -> {
            showItemMenu(item);
            return true;
        });
        card.addView(more, new LinearLayout.LayoutParams(dp(44), dp(44)));

        loadThumb(item, thumb);
        return card;
    }

    // ---- long-press actions ----

    private void showItemMenu(HistoryStore.Item item) {
        final Dialog dialog = new Dialog(this);
        FrameLayout wrap = new FrameLayout(this);
        int margin = dp(10);
        wrap.setPadding(margin, margin, margin, margin);

        LinearLayout sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(rounded(COL_SHEET, COL_BORDER_SOFT, 24));
        sheet.setPadding(dp(16), dp(10), dp(16), dp(14));

        View grabber = new View(this);
        grabber.setBackground(rounded(0xFF354155, 0, 2));
        LinearLayout.LayoutParams grabberLp =
                new LinearLayout.LayoutParams(dp(38), dp(4));
        grabberLp.gravity = Gravity.CENTER_HORIZONTAL;
        grabberLp.bottomMargin = dp(14);
        sheet.addView(grabber, grabberLp);

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        Thumb thumb = buildThumb(item, 14);
        header.addView(thumb.frame, new LinearLayout.LayoutParams(dp(54), dp(54)));

        LinearLayout headerTexts = new LinearLayout(this);
        headerTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams headerTextsLp =
                new LinearLayout.LayoutParams(0, WRAP, 1f);
        headerTextsLp.leftMargin = dp(14);
        headerTexts.setLayoutParams(headerTextsLp);
        TextView title = text(item.name, 15f, COL_TEXT, false);
        title.setTypeface(mediumType());
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        headerTexts.addView(title);
        TextView meta = text(itemMeta(item), 12f, COL_MUTED, false);
        LinearLayout.LayoutParams metaLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        metaLp.topMargin = dp(3);
        headerTexts.addView(meta, metaLp);
        header.addView(headerTexts);
        sheet.addView(header, new LinearLayout.LayoutParams(MATCH, WRAP));
        loadThumb(item, thumb);

        LinearLayout.LayoutParams topDividerLp =
                new LinearLayout.LayoutParams(MATCH, Math.max(1, dp(1)));
        topDividerLp.topMargin = dp(14);
        topDividerLp.bottomMargin = dp(4);
        View topDivider = divider(COL_BORDER);
        topDivider.setLayoutParams(topDividerLp);
        sheet.addView(topDivider);

        sheet.addView(actionRow(R.drawable.ic_visibility, "Open",
                "View in Gallery", COL_LINK, COL_ACCENT_SOFT, false, () -> {
                    dialog.dismiss();
                    openItem(item);
                }));
        sheet.addView(divider(0xFF1E2532));
        sheet.addView(actionRow(R.drawable.ic_share, "Share",
                "Send to WhatsApp, Instagram and more", COL_SHARE_TEXT,
                COL_SHARE_BG, false, () -> {
                    dialog.dismiss();
                    shareItem(item);
                }));
        sheet.addView(divider(0xFF1E2532));
        sheet.addView(actionRow(R.drawable.ic_delete, "Delete",
                "Remove from this phone and Gallery", COL_DANGER,
                COL_DANGER_BG, true, () -> {
                    dialog.dismiss();
                    confirmDelete(item);
                }));

        TextView cancel = makeButton("Cancel", COL_BUTTON, COL_BORDER_SOFT,
                0xFFC3CAD8, 14, 14, 12, 13f);
        LinearLayout.LayoutParams cancelLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cancelLp.topMargin = dp(10);
        cancel.setOnClickListener(view -> dialog.dismiss());
        sheet.addView(cancel, cancelLp);

        ScrollView sheetScroll = new ScrollView(this);
        sheetScroll.setVerticalScrollBarEnabled(false);
        sheetScroll.addView(sheet, new FrameLayout.LayoutParams(MATCH, WRAP));
        wrap.addView(sheetScroll, new FrameLayout.LayoutParams(MATCH, WRAP));
        applyBottomInset(wrap, margin, margin, margin, margin);
        dialog.setContentView(wrap);
        dialog.setCanceledOnTouchOutside(true);
        dialog.show();
        Window window = dialog.getWindow();
        if (window != null) {
            window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams attrs = window.getAttributes();
            attrs.width = Math.min(
                    getResources().getDisplayMetrics().widthPixels, dp(580));
            attrs.height = WindowManager.LayoutParams.WRAP_CONTENT;
            attrs.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            attrs.dimAmount = 0.65f;
            window.setAttributes(attrs);
        }
    }

    private View actionRow(int iconRes, String label, String hint, int tint,
                           int iconBg, boolean danger, Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setClickable(true);
        row.setFocusable(true);
        row.setPadding(0, dp(10), 0, dp(10));
        row.setForeground(rippleFg(14, RIPPLE_SOFT));

        FrameLayout tile = iconTile(iconRes, 40, 12, iconBg, tint);
        row.addView(tile, new LinearLayout.LayoutParams(dp(40), dp(40)));

        LinearLayout labels = new LinearLayout(this);
        labels.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams labelsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        labelsLp.leftMargin = dp(14);
        labels.setLayoutParams(labelsLp);
        TextView title = text(label, 14f, danger ? COL_DANGER : COL_TEXT, false);
        title.setTypeface(mediumType());
        labels.addView(title);
        TextView desc = text(hint, 11.5f, COL_MUTED, false);
        LinearLayout.LayoutParams descLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        descLp.topMargin = dp(1);
        labels.addView(desc, descLp);
        row.addView(labels);
        row.setOnClickListener(view -> action.run());
        return row;
    }

    private void confirm(String title, String message, String actionLabel,
                         int iconRes, Runnable onConfirm) {
        final Dialog dialog = new Dialog(this);
        FrameLayout wrap = new FrameLayout(this);
        wrap.setPadding(dp(14), dp(14), dp(14), dp(14));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(COL_SHEET, COL_BORDER_SOFT, 22));
        card.setPadding(dp(22), dp(22), dp(22), dp(18));

        FrameLayout iconBox = iconTile(iconRes, 48, 24, COL_DANGER_BG,
                COL_DANGER);
        card.addView(iconBox, new LinearLayout.LayoutParams(dp(48), dp(48)));

        TextView titleView = text(title, 17.5f, COL_TEXT, true);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        titleLp.topMargin = dp(14);
        card.addView(titleView, titleLp);

        TextView messageView = text(message, 12.5f, COL_SUBTEXT, false);
        messageView.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams messageLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        messageLp.topMargin = dp(6);
        card.addView(messageView, messageLp);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        TextView cancel = makeButton("Cancel", COL_BUTTON, COL_BORDER_SOFT,
                0xFFC3CAD8, 14, 12, 12, 13.5f);
        buttons.addView(cancel, new LinearLayout.LayoutParams(0, WRAP, 1f));
        TextView go = makeButton(actionLabel, COL_DANGER_FILL, 0, 0xFFFFFFFF,
                14, 12, 12, 13.5f);
        LinearLayout.LayoutParams goLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        goLp.leftMargin = dp(10);
        buttons.addView(go, goLp);
        LinearLayout.LayoutParams buttonsLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        buttonsLp.topMargin = dp(18);
        card.addView(buttons, buttonsLp);

        cancel.setOnClickListener(view -> dialog.dismiss());
        go.setOnClickListener(view -> {
            dialog.dismiss();
            onConfirm.run();
        });

        ScrollView cardScroll = new ScrollView(this);
        cardScroll.setVerticalScrollBarEnabled(false);
        cardScroll.addView(card, new FrameLayout.LayoutParams(MATCH, WRAP));
        wrap.addView(cardScroll, new FrameLayout.LayoutParams(MATCH, WRAP));
        applyBottomInset(wrap, dp(14), dp(14), dp(14), dp(14));
        dialog.setContentView(wrap);
        dialog.setCanceledOnTouchOutside(true);
        dialog.show();
        Window window = dialog.getWindow();
        if (window != null) {
            window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams attrs = window.getAttributes();
            attrs.width = Math.min(
                    getResources().getDisplayMetrics().widthPixels - dp(24),
                    dp(420));
            attrs.height = WindowManager.LayoutParams.WRAP_CONTENT;
            attrs.gravity = Gravity.CENTER;
            attrs.dimAmount = 0.65f;
            window.setAttributes(attrs);
        }
    }

    private void confirmDelete(HistoryStore.Item item) {
        confirm("Delete this clip?",
                "\"" + item.name + "\" will be removed from this phone and "
                        + "your Gallery. This can't be undone.",
                "Delete", R.drawable.ic_delete, () -> deleteItem(item));
    }

    private void shareItem(HistoryStore.Item item) {
        Uri uri = Uri.parse(item.uri);
        Intent send = new Intent(Intent.ACTION_SEND);
        send.setType(ReceiverService.mimeFor(item.name));
        send.putExtra(Intent.EXTRA_STREAM, uri);
        send.setClipData(ClipData.newUri(getContentResolver(), item.name,
                uri));
        send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        Intent chooser = Intent.createChooser(send, "Share " + item.name);
        chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivity(chooser);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "No app can share this clip",
                    Toast.LENGTH_SHORT).show();
        }
    }

    private void deleteItem(HistoryStore.Item item) {
        boolean deleted = false;
        try {
            getContentResolver().delete(Uri.parse(item.uri), null, null);
            deleted = true;
        } catch (Exception ignored) {
            // fall through and tell the user
        }
        if (!deleted) {
            Toast.makeText(this, "Could not delete from Gallery",
                    Toast.LENGTH_LONG).show();
            return;
        }
        HistoryStore.remove(this, item.uri);
        thumbCache.remove(item.uri);
        updateUi();
        Toast.makeText(this, "Deleted from your phone", Toast.LENGTH_SHORT)
                .show();
    }

    private void openItem(HistoryStore.Item item) {
        Uri uri = Uri.parse(item.uri);
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(uri, ReceiverService.mimeFor(item.name));
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivity(intent);
        } catch (ActivityNotFoundException | SecurityException first) {
            Intent fallback = new Intent(Intent.ACTION_VIEW);
            fallback.setDataAndType(uri,
                    item.isImage() ? "image/*" : "video/*");
            fallback.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            try {
                startActivity(fallback);
            } catch (Exception second) {
                Toast.makeText(this, "No app on this phone can open that clip",
                        Toast.LENGTH_SHORT).show();
            }
        }
    }

    private static String itemMeta(HistoryStore.Item item) {
        StringBuilder metaText = new StringBuilder(
                item.isImage() ? "Screenshot" : "Video");
        String size = sizeText(item.size);
        if (!size.isEmpty()) {
            metaText.append(" · ").append(size);
        }
        String when = relativeTime(item.time);
        if (!when.isEmpty()) {
            metaText.append(" · ").append(when);
        }
        return metaText.toString();
    }

    private static String sizeText(long bytes) {
        if (bytes <= 0) {
            return "";
        }
        if (bytes < 1024) {
            return bytes + " B";
        }
        double kb = bytes / 1024.0;
        if (kb < 1024) {
            return Math.round(kb) + " KB";
        }
        double mb = kb / 1024.0;
        if (mb < 1024) {
            return mb < 10
                    ? String.format(Locale.ROOT, "%.1f MB", mb)
                    : String.format(Locale.ROOT, "%.0f MB", mb);
        }
        return String.format(Locale.ROOT, "%.2f GB", mb / 1024.0);
    }

    private static String relativeTime(long time) {
        if (time <= 0) {
            return "";
        }
        long now = System.currentTimeMillis();
        long delta = now - time;
        if (delta < 60000L) {
            return "Just now";
        }
        if (delta < 3600000L) {
            return (delta / 60000L) + " min ago";
        }
        if (delta < 86400000L) {
            return (delta / 3600000L) + " h ago";
        }
        return DateUtils.getRelativeTimeSpanString(time, now,
                DateUtils.DAY_IN_MILLIS).toString();
    }

    /** WindowInsets.Type and edge-to-edge APIs exist from Android 11 (API 30). */
    private static final class Api30 {
        static void setupWindow(Window window) {
            window.setDecorFitsSystemWindows(false);
            window.setStatusBarColor(Color.TRANSPARENT);
            window.setNavigationBarColor(Color.TRANSPARENT);
            window.setNavigationBarContrastEnforced(false);
            WindowInsetsController controller =
                    window.getDecorView().getWindowInsetsController();
            if (controller != null) {
                controller.setSystemBarsAppearance(0,
                        WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                                | WindowInsetsController
                                .APPEARANCE_LIGHT_NAVIGATION_BARS);
            }
        }

        static void applyRootInsets(ScrollView scroll) {
            scroll.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return insets;
            });
            scroll.requestApplyInsets();
        }

        static void applyBottomInset(View view, int left, int top, int right,
                                     int bottom) {
            view.setOnApplyWindowInsetsListener((target, insets) -> {
                Insets bars = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout());
                target.setPadding(left + bars.left, top + bars.top,
                        right + bars.right, bottom + bars.bottom);
                return insets;
            });
            view.requestApplyInsets();
        }
    }
}
