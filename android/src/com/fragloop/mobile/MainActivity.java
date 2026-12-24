package com.fragloop.mobile;

import android.Manifest;
import android.annotation.SuppressLint;
import android.annotation.TargetApi;
import android.app.Activity;
import android.app.Dialog;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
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
import android.text.style.TypefaceSpan;
import android.util.LruCache;
import android.util.Size;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageButton;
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

    // Palette: one near-black surface, hairlines, one muted cobalt accent.
    private static final int COL_BG = 0xFF0B0D10;
    private static final int COL_SURFACE = 0xFF14171C;
    private static final int COL_RAISED = 0xFF16191F;
    private static final int COL_HAIRLINE = 0xFF1E232B;
    private static final int COL_HAIRLINE_STRONG = 0xFF2A2F38;
    private static final int COL_TEXT = 0xFFF2F3F5;
    private static final int COL_TEXT2 = 0xFFA3A9B3;
    private static final int COL_TEXT3 = 0xFF7A828F;
    private static final int COL_ACCENT = 0xFF6F9BE6;
    private static final int COL_OK = 0xFF4FB477;
    private static final int COL_WARN = 0xFFD9A54A;
    private static final int COL_DANGER = 0xFFE5645B;
    private static final int RIPPLE = 0x1FFFFFFF;

    private static final String STATE_FILTER = "file_filter";
    private static final String STATE_AWAITING_INSTALL = "awaiting_install";
    private static final int REQUEST_INSTALL_PERMISSION = 501;

    private SharedPreferences prefs;
    private String appVersion = "1.1.0";
    private View statusRing;
    private View statusDot;
    private TextView statusTitle;
    private TextView statusSubtitle;
    private LinearLayout codeBlock;
    private LinearLayout codeRow;
    private TextView[] codeDigits;
    private Button copyCode;
    private Button unpair;
    private LinearLayout transferCard;
    private TextView transferPercent;
    private TextView transferName;
    private TextView transferSize;
    private View transferProgressFill;
    private View transferProgressRest;
    private boolean transferReceiverRegistered;
    private TextView filesSummary;
    private LinearLayout libraryTabs;
    private LinearLayout filesContainer;
    private FrameLayout[] filterTabs;
    private TextView[] filterLabels;
    private View[] filterUnderlines;
    private int fileFilter = 0;
    private LinearLayout updateRow;
    private TextView updateSubtitle;
    private Button updateAction;
    private LinearLayout updateProgressTrack;
    private View updateProgressFill;
    private View updateProgressRest;

    private UpdateChecker.Release latestRelease;
    private boolean checkingUpdates;
    private boolean downloadingUpdate;
    private boolean updateCheckFailed;
    private boolean awaitingInstallPermission;
    private int downloadPercent;
    private File pendingUpdateApk;

    private final BroadcastReceiver transferReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            renderTransferUi();
        }
    };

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
        if (savedInstanceState != null) {
            fileFilter = Math.max(0, Math.min(2,
                    savedInstanceState.getInt(STATE_FILTER, 0)));
            if (savedInstanceState.getBoolean(STATE_AWAITING_INSTALL,
                    false)) {
                File cached = new File(getCacheDir(), "fragloop-update.apk");
                if (cached.exists()) {
                    pendingUpdateApk = cached;
                    awaitingInstallPermission = true;
                }
            }
        }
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
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putInt(STATE_FILTER, fileFilter);
        outState.putBoolean(STATE_AWAITING_INSTALL,
                awaitingInstallPermission && pendingUpdateApk != null
                        && pendingUpdateApk.exists());
    }

    @Override
    @SuppressLint("UnspecifiedRegisterReceiverFlag")
    protected void onResume() {
        super.onResume();
        ensureService();
        prefs.registerOnSharedPreferenceChangeListener(this);
        if (!transferReceiverRegistered) {
            IntentFilter filter = new IntentFilter(
                    ReceiverService.ACTION_TRANSFER_PROGRESS);
            if (Build.VERSION.SDK_INT >= 33) {
                registerReceiver(transferReceiver, filter,
                        Context.RECEIVER_NOT_EXPORTED);
            } else {
                registerReceiver(transferReceiver, filter);
            }
            transferReceiverRegistered = true;
        }
        updateUi();
    }

    @Override
    protected void onPause() {
        prefs.unregisterOnSharedPreferenceChangeListener(this);
        if (transferReceiverRegistered) {
            try {
                unregisterReceiver(transferReceiver);
            } catch (IllegalArgumentException ignored) {
                // already gone with the activity
            }
            transferReceiverRegistered = false;
        }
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
                || ReceiverService.KEY_CODE.equals(key)) {
            runOnUiThread(this::renderConnectionUi);
        } else if (HistoryStore.KEY_HISTORY.equals(key)) {
            runOnUiThread(this::refreshFiles);
        }
    }

    private void ensureService() {
        Intent intent = new Intent(this, ReceiverService.class);
        startForegroundService(intent);
    }

    // ---- state ----

    private void updateUi() {
        renderConnectionUi();
        renderTransferUi();
        refreshFiles();
        renderUpdateUi();
    }

    private void renderConnectionUi() {
        String peer = prefs.getString(ReceiverService.KEY_PEER, "");
        String token = prefs.getString(ReceiverService.KEY_TOKEN, "");
        boolean paired = token != null && !token.isEmpty();
        if (paired) {
            statusTitle.setText("Paired with " + (peer == null || peer.isEmpty()
                    ? "your PC" : peer));
            statusSubtitle.setText("Listening on Wi-Fi for new clips");
            statusRing.setBackground(oval(0x2E4FB477));
            statusDot.setBackground(oval(COL_OK));
            codeBlock.setVisibility(View.GONE);
            unpair.setVisibility(View.VISIBLE);
        } else {
            statusTitle.setText("Waiting for pairing");
            statusSubtitle.setText(
                    "Enter this code in Fragloop Studio on your PC.");
            statusRing.setBackground(oval(0x2ED9A54A));
            statusDot.setBackground(oval(COL_WARN));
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
                    codeDigits[i].setTextColor(COL_TEXT3);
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
                "Unpair", true, () -> {
                    Intent intent = new Intent(this, ReceiverService.class);
                    intent.setAction(ReceiverService.ACTION_UNPAIR);
                    startForegroundService(intent);
                    Toast.makeText(this, "Phone unpaired", Toast.LENGTH_SHORT)
                            .show();
                });
    }

    // ---- app updates ----

    private void renderUpdateUi() {
        if (updateSubtitle == null || updateAction == null
                || updateRow == null) {
            return;
        }
        String version = "v" + appVersion;
        boolean newer = latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion);
        String status;
        String action = null;
        int color = COL_TEXT3;
        if (checkingUpdates) {
            status = version + " · Checking…";
        } else if (downloadingUpdate) {
            status = "Downloading update · " + downloadPercent + "%";
            color = COL_ACCENT;
        } else if (awaitingInstallPermission) {
            status = "Allow installs to finish";
            color = COL_WARN;
            action = "Open settings";
        } else if (newer) {
            status = "Version " + latestRelease.version + " is available";
            color = COL_ACCENT;
            action = "Update";
        } else if (updateCheckFailed) {
            status = version + " · Couldn't check";
            action = "Retry";
        } else {
            status = version + " · Up to date";
        }
        updateSubtitle.setText(status);
        updateSubtitle.setTextColor(color);

        if (action == null) {
            updateAction.setVisibility(View.GONE);
        } else {
            updateAction.setVisibility(View.VISIBLE);
            updateAction.setText(action);
            updateAction.setTextColor(COL_ACCENT);
            if (newer && !checkingUpdates && !downloadingUpdate
                    && !awaitingInstallPermission) {
                updateAction.setContentDescription(
                        "Update to version " + latestRelease.version);
            } else if (awaitingInstallPermission) {
                updateAction.setContentDescription("Open install settings");
            } else {
                updateAction.setContentDescription(action);
            }
        }

        boolean rowEnabled = !checkingUpdates && !downloadingUpdate
                && !awaitingInstallPermission && !newer;
        updateRow.setClickable(rowEnabled);
        updateRow.setFocusable(rowEnabled);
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
        setProgressWeights(updateProgressFill, updateProgressRest,
                downloadPercent);
    }

    private void renderTransferUi() {
        if (transferCard == null) {
            return;
        }
        ReceiverService.Transfer transfer = ReceiverService.activeTransfer();
        if (transfer == null) {
            transferCard.setVisibility(View.GONE);
            return;
        }
        int percent = transfer.percent();
        transferPercent.setText(String.format(Locale.ROOT, "%d%%", percent));
        transferName.setText(transfer.name);
        String size = sizeText(transfer.total);
        long done = Math.min(transfer.total, Math.max(0, transfer.done));
        transferSize.setText(size.isEmpty() || done == 0
                ? size : sizeText(done) + " of " + size);
        transferCard.setContentDescription("Receiving " + transfer.name
                + ", " + percent + "%");
        setProgressWeights(transferProgressFill, transferProgressRest, percent);
        transferCard.setVisibility(View.VISIBLE);
    }

    private static void setProgressWeights(View fill, View rest,
                                           int percent) {
        int clamped = Math.max(0, Math.min(100, percent));
        LinearLayout.LayoutParams fillLp =
                (LinearLayout.LayoutParams) fill.getLayoutParams();
        fillLp.weight = clamped;
        fill.setLayoutParams(fillLp);
        LinearLayout.LayoutParams restLp =
                (LinearLayout.LayoutParams) rest.getLayoutParams();
        restLp.weight = 100 - clamped;
        rest.setLayoutParams(restLp);
    }

    private void checkForUpdates(boolean userInitiated) {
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
                    if (userInitiated) {
                        Toast.makeText(this, "Couldn't check for updates"
                                + (error.isEmpty() ? "" : ": " + error),
                                Toast.LENGTH_SHORT).show();
                    }
                    return;
                }
                latestRelease = release;
                updateCheckFailed = false;
                renderUpdateUi();
                if (userInitiated && (release == null
                        || !UpdateChecker.isNewer(release.version,
                        appVersion))) {
                    Toast.makeText(this,
                            "You're on the latest version",
                            Toast.LENGTH_SHORT).show();
                }
            });
        });
    }

    private void onUpdateActionClicked() {
        if (checkingUpdates || downloadingUpdate) {
            return;
        }
        if (awaitingInstallPermission) {
            if (pendingUpdateApk != null && pendingUpdateApk.exists()) {
                beginInstall(pendingUpdateApk);
            } else {
                awaitingInstallPermission = false;
                renderUpdateUi();
            }
            return;
        }
        boolean newer = latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion);
        if (newer) {
            if (pendingUpdateApk != null && pendingUpdateApk.exists()) {
                beginInstall(pendingUpdateApk);
            } else {
                startUpdateDownload();
            }
        } else {
            checkForUpdates(true);
        }
    }

    private void onUpdateRowClicked() {
        boolean newer = latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion);
        if (!checkingUpdates && !downloadingUpdate
                && !awaitingInstallPermission && !newer) {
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
        StringBuilder summary = new StringBuilder();
        summary.append(items.size())
                .append(items.size() == 1 ? " clip" : " clips")
                .append(" · ").append(videos)
                .append(videos == 1 ? " video" : " videos")
                .append(" · ").append(shots)
                .append(shots == 1 ? " screenshot" : " screenshots");
        String totalSize = sizeText(totalBytes);
        if (!totalSize.isEmpty()) {
            summary.append(" · ").append(totalSize);
        }
        filesSummary.setText(summary.toString());
        boolean libraryEmpty = items.isEmpty();
        filesSummary.setVisibility(libraryEmpty ? View.GONE : View.VISIBLE);
        libraryTabs.setVisibility(libraryEmpty ? View.GONE : View.VISIBLE);
        styleTabs();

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
            filesContainer.addView(buildEmptyState(libraryEmpty));
            return;
        }
        for (int i = 0; i < shown.size(); i++) {
            if (i > 0) {
                filesContainer.addView(insetDivider(70));
            }
            filesContainer.addView(buildFileRow(shown.get(i)));
        }
    }

    private void styleTabs() {
        if (filterTabs == null) {
            return;
        }
        for (int i = 0; i < filterTabs.length; i++) {
            boolean selected = i == fileFilter;
            filterTabs[i].setSelected(selected);
            filterLabels[i].setTextColor(selected ? COL_TEXT : COL_TEXT3);
            filterUnderlines[i].setBackgroundColor(
                    selected ? COL_ACCENT : 0x00000000);
        }
    }

    private View buildEmptyState(boolean libraryEmpty) {
        String title;
        String body;
        int iconRes;
        int tint;
        if (libraryEmpty) {
            title = "No clips yet";
            body = "Send clips or screenshots from Fragloop Studio on your "
                    + "PC. They'll show up here and in your Gallery.";
            iconRes = R.drawable.ic_inbox;
            tint = COL_ACCENT;
        } else if (fileFilter == 1) {
            title = "No videos yet";
            body = "Send a recording or replay from Fragloop Studio and it "
                    + "will show up here.";
            iconRes = R.drawable.ic_videocam;
            tint = COL_TEXT3;
        } else {
            title = "No screenshots yet";
            body = "Send a screenshot from Fragloop Studio and it will show "
                    + "up here.";
            iconRes = R.drawable.ic_image;
            tint = COL_TEXT3;
        }
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setPadding(dp(16), dp(44), dp(16), dp(36));
        LinearLayout.LayoutParams boxLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        box.setLayoutParams(boxLp);

        ImageView icon = iconView(iconRes, tint);
        box.addView(icon, new LinearLayout.LayoutParams(dp(28), dp(28)));

        TextView titleView = text(title, 16f, COL_TEXT, mediumType());
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        titleLp.topMargin = dp(14);
        box.addView(titleView, titleLp);

        TextView bodyView = text(body, 13f, COL_TEXT3);
        bodyView.setGravity(Gravity.CENTER);
        bodyView.setLineSpacing(dp(3), 1f);
        bodyView.setMaxWidth(dp(300));
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(WRAP, WRAP);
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

    private static Typeface condensedType() {
        return Typeface.create("sans-serif-condensed", Typeface.BOLD);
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

    private GradientDrawable topRounded(int fill, int radiusDp) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        float r = dp(radiusDp);
        drawable.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
        return drawable;
    }

    private GradientDrawable oval(int fill) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setShape(GradientDrawable.OVAL);
        drawable.setColor(fill);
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

    private TextView text(CharSequence value, float sizeSp, int color) {
        return text(value, sizeSp, color, null);
    }

    private TextView text(CharSequence value, float sizeSp, int color,
                          Typeface typeface) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(sizeSp);
        view.setTextColor(color);
        if (typeface != null) {
            view.setTypeface(typeface);
        }
        return view;
    }

    /** Flat text button: no fill, ripple only, at least 48dp tall. */
    private Button textButton(String label, float sizeSp, int color,
                              Typeface typeface) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextSize(sizeSp);
        button.setTextColor(color);
        button.setTypeface(typeface);
        button.setAllCaps(false);
        button.setGravity(Gravity.CENTER);
        button.setMinWidth(0);
        button.setMinimumWidth(0);
        button.setMinHeight(0);
        button.setMinimumHeight(0);
        button.setPadding(0, 0, 0, 0);
        button.setIncludeFontPadding(false);
        button.setStateListAnimator(null);
        button.setBackground(rippleBg(rounded(0x00000000, 0, 10), 10, RIPPLE));
        button.setClickable(true);
        button.setFocusable(true);
        return button;
    }

    private ImageView iconView(int resId, int tint) {
        ImageView view = new ImageView(this);
        view.setImageResource(resId);
        view.setImageTintList(ColorStateList.valueOf(tint));
        view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        return view;
    }

    private View divider(int color) {
        View view = new View(this);
        view.setBackgroundColor(color);
        view.setLayoutParams(new LinearLayout.LayoutParams(
                MATCH, Math.max(1, dp(1))));
        return view;
    }

    private View insetDivider(int leftDp) {
        View view = divider(COL_HAIRLINE);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                MATCH, Math.max(1, dp(1)));
        lp.leftMargin = dp(leftDp);
        view.setLayoutParams(lp);
        return view;
    }

    private View stepRow(String number, String body, int topMarginDp) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.TOP);
        TextView num = text(number, 12f, COL_TEXT3, condensedType());
        num.setGravity(Gravity.TOP | Gravity.START);
        num.setIncludeFontPadding(false);
        num.setPadding(0, dp(2), 0, 0);
        row.addView(num, new LinearLayout.LayoutParams(dp(18), WRAP));
        TextView label = text(body, 13.5f, COL_TEXT2);
        label.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams labelLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        labelLp.leftMargin = dp(4);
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
        root.setPadding(dp(20), dp(8), dp(20), dp(32));
        scroll.addView(root, new FrameLayout.LayoutParams(MATCH, WRAP));

        root.addView(buildHeader());
        root.addView(buildConnection());
        root.addView(buildUpdateSection());
        root.addView(buildLibrary());
        root.addView(buildPrivacyFooter());

        applyRootInsets(scroll);
        return scroll;
    }

    private View buildHeader() {
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(0, dp(10), 0, dp(6));

        ImageView mark = new ImageView(this);
        mark.setImageResource(R.drawable.ic_brand_mark);
        mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        header.addView(mark, new LinearLayout.LayoutParams(dp(24), dp(24)));

        TextView wordmark = text("Fragloop", 17f, COL_TEXT, mediumType());
        wordmark.setLetterSpacing(0.01f);
        LinearLayout.LayoutParams wordLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        wordLp.leftMargin = dp(10);
        header.addView(wordmark, wordLp);

        TextView eyebrow = text("MOBILE", 10.5f, COL_TEXT3, mediumType());
        eyebrow.setLetterSpacing(0.16f);
        LinearLayout.LayoutParams eyebrowLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        eyebrowLp.leftMargin = dp(8);
        header.addView(eyebrow, eyebrowLp);
        return header;
    }

    private View buildConnection() {
        LinearLayout block = new LinearLayout(this);
        block.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams blockLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        blockLp.topMargin = dp(26);
        block.setLayoutParams(blockLp);

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.TOP);

        FrameLayout ring = new FrameLayout(this);
        ring.setBackground(oval(0x2ED9A54A));
        statusRing = ring;
        statusDot = new View(this);
        statusDot.setBackground(oval(COL_WARN));
        ring.addView(statusDot, new FrameLayout.LayoutParams(dp(8), dp(8), Gravity.CENTER));
        LinearLayout.LayoutParams ringLp =
                new LinearLayout.LayoutParams(dp(16), dp(16));
        ringLp.topMargin = dp(3);
        statusRow.addView(ring, ringLp);

        LinearLayout statusTexts = new LinearLayout(this);
        statusTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(12);
        textsLp.rightMargin = dp(4);
        statusTexts.setLayoutParams(textsLp);
        statusTitle = text("", 15.5f, COL_TEXT, mediumType());
        statusTitle.setMaxLines(2);
        statusTitle.setEllipsize(TextUtils.TruncateAt.END);
        statusTexts.addView(statusTitle);
        statusSubtitle = text("", 13.5f, COL_TEXT2);
        statusSubtitle.setLineSpacing(dp(2), 1f);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        subLp.topMargin = dp(3);
        statusTexts.addView(statusSubtitle, subLp);
        statusRow.addView(statusTexts);

        unpair = textButton("Unpair", 13f, COL_TEXT3, mediumType());
        unpair.setMinHeight(dp(48));
        // Keeps the 48dp target while lining the label up with the title.
        unpair.setPadding(dp(10), 0, 0, dp(27));
        unpair.setContentDescription("Unpair phone");
        unpair.setOnClickListener(v -> confirmUnpair());
        statusRow.addView(unpair, new LinearLayout.LayoutParams(WRAP, WRAP));
        block.addView(statusRow, new LinearLayout.LayoutParams(MATCH, WRAP));

        transferCard = new LinearLayout(this);
        transferCard.setOrientation(LinearLayout.VERTICAL);
        transferCard.setBackground(rounded(COL_SURFACE, 0, 12));
        transferCard.setPadding(dp(16), dp(14), dp(16), dp(16));
        LinearLayout.LayoutParams transferLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        transferLp.topMargin = dp(18);
        transferCard.setLayoutParams(transferLp);
        transferCard.setVisibility(View.GONE);

        LinearLayout transferTop = new LinearLayout(this);
        transferTop.setOrientation(LinearLayout.HORIZONTAL);
        transferTop.setGravity(Gravity.CENTER_VERTICAL);
        TextView transferEyebrow = text("RECEIVING FROM PC", 10.5f,
                COL_ACCENT, mediumType());
        transferEyebrow.setLetterSpacing(0.16f);
        transferTop.addView(transferEyebrow,
                new LinearLayout.LayoutParams(0, WRAP, 1f));
        transferPercent = text("0%", 15f, COL_TEXT, mediumType());
        transferTop.addView(transferPercent,
                new LinearLayout.LayoutParams(WRAP, WRAP));
        transferCard.addView(transferTop,
                new LinearLayout.LayoutParams(MATCH, WRAP));

        transferName = text("", 14f, COL_TEXT, mediumType());
        transferName.setMaxLines(1);
        transferName.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        LinearLayout.LayoutParams transferNameLp =
                new LinearLayout.LayoutParams(MATCH, WRAP);
        transferNameLp.topMargin = dp(8);
        transferCard.addView(transferName, transferNameLp);

        transferSize = text("", 12.5f, COL_TEXT3);
        LinearLayout.LayoutParams transferSizeLp =
                new LinearLayout.LayoutParams(MATCH, WRAP);
        transferSizeLp.topMargin = dp(2);
        transferCard.addView(transferSize, transferSizeLp);

        LinearLayout transferTrack = new LinearLayout(this);
        transferTrack.setOrientation(LinearLayout.HORIZONTAL);
        transferTrack.setBackground(rounded(COL_HAIRLINE, 0, 2));
        transferProgressFill = new View(this);
        transferProgressFill.setBackground(rounded(COL_ACCENT, 0, 2));
        transferTrack.addView(transferProgressFill,
                new LinearLayout.LayoutParams(0, MATCH, 0f));
        transferProgressRest = new View(this);
        transferTrack.addView(transferProgressRest,
                new LinearLayout.LayoutParams(0, MATCH, 100f));
        LinearLayout.LayoutParams transferTrackLp =
                new LinearLayout.LayoutParams(MATCH, dp(4));
        transferTrackLp.topMargin = dp(12);
        transferCard.addView(transferTrack, transferTrackLp);
        block.addView(transferCard);

        codeBlock = new LinearLayout(this);
        codeBlock.setOrientation(LinearLayout.VERTICAL);

        LinearLayout codeHeader = new LinearLayout(this);
        codeHeader.setOrientation(LinearLayout.HORIZONTAL);
        codeHeader.setGravity(Gravity.CENTER_VERTICAL);
        TextView codeLabel = text("PAIRING CODE", 10.5f, COL_TEXT3, mediumType());
        codeLabel.setLetterSpacing(0.16f);
        codeHeader.addView(codeLabel, new LinearLayout.LayoutParams(0, WRAP, 1f));

        copyCode = textButton("Copy", 13f, COL_ACCENT, mediumType());
        copyCode.setCompoundDrawablesRelativeWithIntrinsicBounds(
                R.drawable.ic_copy, 0, 0, 0);
        copyCode.setCompoundDrawableTintList(ColorStateList.valueOf(COL_ACCENT));
        copyCode.setCompoundDrawablePadding(dp(6));
        copyCode.setMinHeight(dp(48));
        copyCode.setPadding(dp(10), 0, dp(2), 0);
        copyCode.setContentDescription("Copy pairing code");
        copyCode.setOnClickListener(v -> copyPairCode());
        codeHeader.addView(copyCode, new LinearLayout.LayoutParams(WRAP, WRAP));
        codeBlock.addView(codeHeader, new LinearLayout.LayoutParams(MATCH, WRAP));

        codeRow = new LinearLayout(this);
        codeRow.setOrientation(LinearLayout.HORIZONTAL);
        codeRow.setGravity(Gravity.CENTER);
        codeRow.setMinimumHeight(dp(64));
        codeRow.setBackground(rounded(COL_SURFACE, 0, 12));
        codeRow.setPadding(dp(8), dp(8), dp(8), dp(8));
        codeRow.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES);
        codeDigits = new TextView[6];
        for (int i = 0; i < 6; i++) {
            TextView digit = new TextView(this);
            digit.setGravity(Gravity.CENTER);
            digit.setTextSize(32f);
            digit.setTypeface(condensedType());
            digit.setTextColor(COL_TEXT3);
            digit.setLetterSpacing(0.04f);
            digit.setIncludeFontPadding(false);
            digit.setMinimumWidth(dp(26));
            digit.setPadding(dp(3), 0, dp(3), 0);
            digit.setText("–");
            digit.setImportantForAccessibility(
                    View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            LinearLayout.LayoutParams digitLp =
                    new LinearLayout.LayoutParams(WRAP, WRAP);
            if (i == 3) {
                digitLp.leftMargin = dp(12);
            }
            codeRow.addView(digit, digitLp);
            codeDigits[i] = digit;
        }
        codeBlock.addView(codeRow, new LinearLayout.LayoutParams(MATCH, WRAP));

        View stepsDivider = divider(COL_HAIRLINE);
        LinearLayout.LayoutParams stepsDividerLp =
                new LinearLayout.LayoutParams(MATCH, Math.max(1, dp(1)));
        stepsDividerLp.topMargin = dp(20);
        stepsDividerLp.bottomMargin = dp(14);
        codeBlock.addView(stepsDivider, stepsDividerLp);

        LinearLayout steps = new LinearLayout(this);
        steps.setOrientation(LinearLayout.VERTICAL);
        steps.addView(stepRow("1",
                "Open Fragloop Studio → Settings → Mobile.", 0));
        steps.addView(stepRow("2",
                "Click Pair phone, pick this phone and enter the code.",
                dp(10)));
        steps.addView(stepRow("3",
                "Keep both devices on the same Wi-Fi network.", dp(10)));
        codeBlock.addView(steps, new LinearLayout.LayoutParams(MATCH, WRAP));

        LinearLayout.LayoutParams codeLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        codeLp.topMargin = dp(10);
        block.addView(codeBlock, codeLp);
        return block;
    }

    private View buildUpdateSection() {
        LinearLayout section = new LinearLayout(this);
        section.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams sectionLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        sectionLp.topMargin = dp(26);
        section.setLayoutParams(sectionLp);

        section.addView(divider(COL_HAIRLINE));

        updateRow = new LinearLayout(this);
        updateRow.setOrientation(LinearLayout.HORIZONTAL);
        updateRow.setGravity(Gravity.CENTER_VERTICAL);
        updateRow.setMinimumHeight(dp(56));
        updateRow.setPadding(0, dp(6), 0, dp(6));
        updateRow.setForeground(rippleFg(0, RIPPLE));
        updateRow.setClickable(true);
        updateRow.setFocusable(true);
        updateRow.setOnClickListener(v -> onUpdateRowClicked());

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        texts.setLayoutParams(textsLp);
        TextView title = text("App updates", 14f, COL_TEXT, mediumType());
        texts.addView(title);
        updateSubtitle = text("", 12.5f, COL_TEXT3);
        updateSubtitle.setAccessibilityLiveRegion(
                View.ACCESSIBILITY_LIVE_REGION_POLITE);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        subLp.topMargin = dp(2);
        texts.addView(updateSubtitle, subLp);
        updateRow.addView(texts);

        updateAction = textButton("Update", 14f, COL_ACCENT, mediumType());
        updateAction.setMinHeight(dp(48));
        updateAction.setPadding(dp(12), 0, dp(2), 0);
        updateAction.setOnClickListener(v -> onUpdateActionClicked());
        updateAction.setVisibility(View.GONE);
        updateRow.addView(updateAction, new LinearLayout.LayoutParams(WRAP, WRAP));
        section.addView(updateRow, new LinearLayout.LayoutParams(MATCH, WRAP));

        updateProgressTrack = new LinearLayout(this);
        updateProgressTrack.setOrientation(LinearLayout.HORIZONTAL);
        updateProgressTrack.setBackground(rounded(COL_HAIRLINE, 0, 1));
        updateProgressFill = new View(this);
        updateProgressFill.setBackground(rounded(COL_ACCENT, 0, 1));
        updateProgressTrack.addView(updateProgressFill,
                new LinearLayout.LayoutParams(0, MATCH, 0f));
        updateProgressRest = new View(this);
        updateProgressTrack.addView(updateProgressRest,
                new LinearLayout.LayoutParams(0, MATCH, 100f));
        updateProgressTrack.setVisibility(View.GONE);
        section.addView(updateProgressTrack,
                new LinearLayout.LayoutParams(MATCH, dp(2)));

        section.addView(divider(COL_HAIRLINE));
        return section;
    }

    private View buildLibrary() {
        LinearLayout section = new LinearLayout(this);
        section.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams sectionLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        sectionLp.topMargin = dp(28);
        section.setLayoutParams(sectionLp);

        TextView heading = text("From your PC", 20f, COL_TEXT, mediumType());
        section.addView(heading, new LinearLayout.LayoutParams(MATCH, WRAP));

        filesSummary = text("", 12.5f, COL_TEXT3);
        LinearLayout.LayoutParams summaryLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        summaryLp.topMargin = dp(4);
        section.addView(filesSummary, summaryLp);

        LinearLayout filterRow = new LinearLayout(this);
        filterRow.setOrientation(LinearLayout.HORIZONTAL);
        filterRow.setGravity(Gravity.BOTTOM);
        String[] filters = {"All", "Videos", "Screenshots"};
        filterTabs = new FrameLayout[filters.length];
        filterLabels = new TextView[filters.length];
        filterUnderlines = new View[filters.length];
        for (int i = 0; i < filters.length; i++) {
            final int index = i;
            FrameLayout tab = new FrameLayout(this);
            tab.setClickable(true);
            tab.setFocusable(true);
            tab.setMinimumWidth(dp(48));
            tab.setPadding(0, 0, dp(28), 0);
            tab.setForeground(rippleFg(0, RIPPLE));
            tab.setAccessibilityDelegate(new View.AccessibilityDelegate() {
                @Override
                public void onInitializeAccessibilityNodeInfo(View host,
                        AccessibilityNodeInfo info) {
                    super.onInitializeAccessibilityNodeInfo(host, info);
                    info.setClassName(Button.class.getName());
                    info.setSelected(host.isSelected());
                }
            });

            LinearLayout inner = new LinearLayout(this);
            inner.setOrientation(LinearLayout.VERTICAL);
            TextView label = text(filters[i], 13.5f, COL_TEXT3, mediumType());
            label.setSingleLine(true);
            label.setGravity(Gravity.CENTER);
            label.setPadding(0, 0, 0, dp(9));
            inner.addView(label, new LinearLayout.LayoutParams(WRAP, WRAP));
            View underline = new View(this);
            underline.setBackgroundColor(0x00000000);
            inner.addView(underline, new LinearLayout.LayoutParams(MATCH, dp(2)));
            tab.addView(inner, new FrameLayout.LayoutParams(WRAP, WRAP,
                    Gravity.BOTTOM | Gravity.START));
            tab.setOnClickListener(v -> {
                if (fileFilter != index) {
                    fileFilter = index;
                    refreshFiles();
                }
            });
            filterRow.addView(tab, new LinearLayout.LayoutParams(WRAP, dp(48)));
            filterTabs[i] = tab;
            filterLabels[i] = label;
            filterUnderlines[i] = underline;
        }
        libraryTabs = new LinearLayout(this);
        libraryTabs.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams filterLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        filterLp.topMargin = dp(6);
        libraryTabs.addView(filterRow, filterLp);
        libraryTabs.addView(divider(COL_HAIRLINE));
        section.addView(libraryTabs, new LinearLayout.LayoutParams(MATCH, WRAP));

        filesContainer = new LinearLayout(this);
        filesContainer.setOrientation(LinearLayout.VERTICAL);
        section.addView(filesContainer, new LinearLayout.LayoutParams(MATCH, WRAP));
        return section;
    }

    private View buildPrivacyFooter() {
        LinearLayout footer = new LinearLayout(this);
        footer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams footerLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        footerLp.topMargin = dp(32);
        footer.setLayoutParams(footerLp);

        footer.addView(divider(COL_HAIRLINE));

        SpannableStringBuilder body = new SpannableStringBuilder(
                "Private by design. ");
        int introEnd = body.length();
        body.setSpan(new ForegroundColorSpan(COL_TEXT2), 0, introEnd,
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        body.setSpan(new TypefaceSpan("sans-serif-medium"), 0, introEnd,
                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        body.append("Transfers stay on your local Wi-Fi. Nothing goes to the "
                + "cloud, and files are saved once in your Gallery under "
                + "Movies/\u2060Fragloop and Pictures/\u2060Fragloop.");
        TextView view = text(body, 12.5f, COL_TEXT3);
        view.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams bodyLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        bodyLp.topMargin = dp(16);
        footer.addView(view, bodyLp);
        return footer;
    }

    private static final class Thumb {
        FrameLayout frame;
        ImageView image;
        TextView badge;
        FrameLayout play;
    }

    private Thumb buildThumb(HistoryStore.Item item, int sizeDp, int radiusDp) {
        Thumb thumb = new Thumb();
        FrameLayout frame = new FrameLayout(this);
        frame.setBackground(rounded(COL_SURFACE, 0, radiusDp));
        frame.setClipToOutline(true);
        thumb.frame = frame;

        ImageView image = new ImageView(this);
        image.setScaleType(ImageView.ScaleType.CENTER_CROP);
        image.setVisibility(View.INVISIBLE);
        frame.addView(image, new FrameLayout.LayoutParams(MATCH, MATCH));
        thumb.image = image;

        TextView badge = text(item.isImage() ? "PNG" : "VIDEO", 8.5f, COL_TEXT3,
                mediumType());
        badge.setLetterSpacing(0.08f);
        frame.addView(badge, new FrameLayout.LayoutParams(
                WRAP, WRAP, Gravity.CENTER));
        thumb.badge = badge;

        if (!item.isImage()) {
            int playSize = Math.round(sizeDp * 0.36f);
            int glyphSize = Math.max(7, Math.round(playSize * 0.5f));
            int inset = Math.max(3, Math.round(sizeDp * 0.07f));
            FrameLayout play = new FrameLayout(this);
            play.setBackground(oval(0x9E000000));
            ImageView glyph = iconView(R.drawable.ic_play_arrow, 0xFFFFFFFF);
            play.addView(glyph, new FrameLayout.LayoutParams(
                    dp(glyphSize), dp(glyphSize), Gravity.CENTER));
            FrameLayout.LayoutParams playLp = new FrameLayout.LayoutParams(
                    dp(playSize), dp(playSize), Gravity.START | Gravity.BOTTOM);
            playLp.leftMargin = dp(inset);
            playLp.bottomMargin = dp(inset);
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

    private View buildFileRow(HistoryStore.Item item) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setClickable(true);
        row.setFocusable(true);
        row.setForeground(rippleFg(0, RIPPLE));
        row.setPadding(0, dp(12), 0, dp(12));
        row.setLayoutParams(new LinearLayout.LayoutParams(MATCH, WRAP));
        row.setOnClickListener(view -> openItem(item));
        row.setOnLongClickListener(view -> {
            showItemMenu(item);
            return true;
        });
        row.setAccessibilityDelegate(new View.AccessibilityDelegate() {
            @Override
            public void onInitializeAccessibilityNodeInfo(View host,
                    AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host, info);
                info.addAction(new AccessibilityNodeInfo.AccessibilityAction(
                        R.id.action_more_options, "More options"));
            }

            @Override
            public boolean performAccessibilityAction(View host, int action,
                                                      Bundle args) {
                if (action == R.id.action_more_options) {
                    showItemMenu(item);
                    return true;
                }
                return super.performAccessibilityAction(host, action, args);
            }
        });

        Thumb thumb = buildThumb(item, 56, 8);
        row.addView(thumb.frame, new LinearLayout.LayoutParams(dp(56), dp(56)));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        textsLp.leftMargin = dp(14);
        textsLp.rightMargin = dp(2);
        texts.setLayoutParams(textsLp);

        TextView name = text(item.name, 14.5f, COL_TEXT, mediumType());
        name.setSingleLine(true);
        name.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        texts.addView(name);

        TextView meta = text(itemMeta(item), 12.5f, COL_TEXT3);
        meta.setSingleLine(true);
        meta.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams metaLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        metaLp.topMargin = dp(3);
        texts.addView(meta, metaLp);
        row.addView(texts);

        ImageButton more = new ImageButton(this);
        more.setBackground(null);
        more.setImageResource(R.drawable.ic_more_vert);
        more.setImageTintList(ColorStateList.valueOf(COL_TEXT3));
        more.setScaleType(ImageView.ScaleType.FIT_CENTER);
        more.setPadding(dp(15), dp(15), dp(15), dp(15));
        more.setForeground(circleRippleFg(RIPPLE));
        more.setContentDescription("Actions for " + item.name);
        more.setClickable(true);
        more.setFocusable(true);
        more.setOnClickListener(view -> showItemMenu(item));
        more.setOnLongClickListener(view -> {
            showItemMenu(item);
            return true;
        });
        row.addView(more, new LinearLayout.LayoutParams(dp(48), dp(48)));

        loadThumb(item, thumb);
        return row;
    }

    // ---- long-press actions ----

    private void showItemMenu(HistoryStore.Item item) {
        final Dialog dialog = new Dialog(this);
        dialog.setTitle("Options for " + item.name);
        FrameLayout wrap = new FrameLayout(this);

        LinearLayout sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(topRounded(COL_RAISED, 20));
        sheet.setPadding(dp(20), dp(10), dp(20), dp(8));

        View grabber = new View(this);
        grabber.setBackground(rounded(0xFF333A45, 0, 2));
        LinearLayout.LayoutParams grabberLp =
                new LinearLayout.LayoutParams(dp(32), dp(4));
        grabberLp.gravity = Gravity.CENTER_HORIZONTAL;
        grabberLp.bottomMargin = dp(16);
        sheet.addView(grabber, grabberLp);

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        Thumb thumb = buildThumb(item, 44, 6);
        header.addView(thumb.frame, new LinearLayout.LayoutParams(dp(44), dp(44)));

        LinearLayout headerTexts = new LinearLayout(this);
        headerTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams headerTextsLp =
                new LinearLayout.LayoutParams(0, WRAP, 1f);
        headerTextsLp.leftMargin = dp(14);
        headerTexts.setLayoutParams(headerTextsLp);
        TextView title = text(item.name, 15f, COL_TEXT, mediumType());
        title.setMaxLines(2);
        title.setEllipsize(TextUtils.TruncateAt.END);
        headerTexts.addView(title);
        TextView meta = text(itemMeta(item), 12.5f, COL_TEXT3);
        LinearLayout.LayoutParams metaLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        metaLp.topMargin = dp(3);
        headerTexts.addView(meta, metaLp);
        header.addView(headerTexts);
        sheet.addView(header, new LinearLayout.LayoutParams(MATCH, WRAP));
        loadThumb(item, thumb);

        View topDivider = divider(COL_HAIRLINE_STRONG);
        LinearLayout.LayoutParams topDividerLp =
                new LinearLayout.LayoutParams(MATCH, Math.max(1, dp(1)));
        topDividerLp.topMargin = dp(16);
        topDividerLp.bottomMargin = dp(4);
        sheet.addView(topDivider, topDividerLp);

        sheet.addView(actionRow(R.drawable.ic_visibility, "Open", null,
                "Open in Gallery", false, () -> {
                    dialog.dismiss();
                    openItem(item);
                }));
        sheet.addView(divider(COL_HAIRLINE_STRONG));
        sheet.addView(actionRow(R.drawable.ic_share, "Share", null,
                "Share to another app", false, () -> {
                    dialog.dismiss();
                    shareItem(item);
                }));
        sheet.addView(divider(COL_HAIRLINE_STRONG));
        sheet.addView(actionRow(R.drawable.ic_delete, "Delete",
                "Remove from this phone and Gallery",
                "Delete from phone and Gallery", true, () -> {
                    dialog.dismiss();
                    confirmDelete(item);
                }));

        Button cancel = textButton("Cancel", 15f, COL_TEXT2, mediumType());
        cancel.setMinHeight(dp(52));
        cancel.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams cancelLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        cancelLp.topMargin = dp(2);
        cancel.setOnClickListener(view -> dialog.dismiss());
        sheet.addView(cancel, cancelLp);

        applyBottomInset(sheet, dp(20), dp(10), dp(20), dp(8));
        ScrollView sheetScroll = new ScrollView(this);
        sheetScroll.setVerticalScrollBarEnabled(false);
        sheetScroll.addView(sheet, new FrameLayout.LayoutParams(MATCH, WRAP));
        wrap.addView(sheetScroll, new FrameLayout.LayoutParams(MATCH, WRAP));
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

    private View actionRow(int iconRes, String label, String hint,
                           String description, boolean danger, Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setClickable(true);
        row.setFocusable(true);
        row.setMinimumHeight(dp(52));
        row.setPadding(0, dp(12), 0, dp(12));
        row.setForeground(rippleFg(10, RIPPLE));
        row.setContentDescription(description);

        ImageView icon = iconView(iconRes, danger ? COL_DANGER : COL_TEXT2);
        row.addView(icon, new LinearLayout.LayoutParams(dp(20), dp(20)));

        LinearLayout labels = new LinearLayout(this);
        labels.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams labelsLp = new LinearLayout.LayoutParams(0, WRAP, 1f);
        labelsLp.leftMargin = dp(16);
        labels.setLayoutParams(labelsLp);
        TextView title = text(label, 15f,
                danger ? COL_DANGER : COL_TEXT, mediumType());
        labels.addView(title);
        if (hint != null) {
            TextView desc = text(hint, 12.5f, COL_TEXT3);
            LinearLayout.LayoutParams descLp = new LinearLayout.LayoutParams(WRAP, WRAP);
            descLp.topMargin = dp(2);
            labels.addView(desc, descLp);
        }
        row.addView(labels);
        row.setOnClickListener(view -> action.run());
        return row;
    }

    private void confirm(String title, String message, String actionLabel,
                         boolean danger, Runnable onConfirm) {
        final Dialog dialog = new Dialog(this);
        dialog.setTitle(title);
        FrameLayout wrap = new FrameLayout(this);
        wrap.setPadding(dp(14), dp(14), dp(14), dp(14));

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(COL_RAISED, COL_HAIRLINE_STRONG, 12));
        // Right and bottom stay tight so action labels align 24dp in.
        card.setPadding(dp(24), dp(24), dp(10), dp(8));

        TextView titleView = text(title, 18f, COL_TEXT, mediumType());
        titleView.setPadding(0, 0, dp(14), 0);
        card.addView(titleView, new LinearLayout.LayoutParams(MATCH, WRAP));

        TextView messageView = text(message, 13.5f, COL_TEXT2);
        messageView.setLineSpacing(dp(3), 1f);
        messageView.setPadding(0, 0, dp(14), 0);
        LinearLayout.LayoutParams messageLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        messageLp.topMargin = dp(10);
        card.addView(messageView, messageLp);

        LinearLayout buttons = new LinearLayout(this);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        buttons.setGravity(Gravity.END | Gravity.CENTER_VERTICAL);
        Button cancel = textButton("Cancel", 14f, COL_TEXT2, mediumType());
        cancel.setMinHeight(dp(48));
        cancel.setPadding(dp(14), 0, dp(14), 0);
        buttons.addView(cancel, new LinearLayout.LayoutParams(WRAP, WRAP));
        Button go = textButton(actionLabel, 14f,
                danger ? COL_DANGER : COL_ACCENT, mediumType());
        go.setMinHeight(dp(48));
        go.setPadding(dp(14), 0, dp(14), 0);
        LinearLayout.LayoutParams goLp = new LinearLayout.LayoutParams(WRAP, WRAP);
        goLp.leftMargin = dp(2);
        buttons.addView(go, goLp);
        LinearLayout.LayoutParams buttonsLp = new LinearLayout.LayoutParams(MATCH, WRAP);
        buttonsLp.topMargin = dp(12);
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
                    getResources().getDisplayMetrics().widthPixels - dp(28),
                    dp(420));
            attrs.height = WindowManager.LayoutParams.WRAP_CONTENT;
            attrs.gravity = Gravity.CENTER;
            attrs.dimAmount = 0.65f;
            window.setAttributes(attrs);
        }
    }

    private void confirmDelete(HistoryStore.Item item) {
        confirm(item.isImage() ? "Delete this screenshot?" : "Delete this video?",
                "\"" + item.name + "\" will be removed from this phone and "
                        + "your Gallery. This can't be undone.",
                "Delete", true, () -> deleteItem(item));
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
            Toast.makeText(this, "No app can share this file",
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
                Toast.makeText(this, "No app on this phone can open that file",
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
    @TargetApi(Build.VERSION_CODES.R)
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
