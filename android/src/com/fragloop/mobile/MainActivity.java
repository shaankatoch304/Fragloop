package com.fragloop.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.TextUtils;
import android.text.format.DateUtils;
import android.util.LruCache;
import android.util.Size;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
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
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Fragloop Mobile: pairing state, received files and the background receiver. */
public class MainActivity extends Activity
        implements SharedPreferences.OnSharedPreferenceChangeListener {

    private static final int COL_BG = 0xFF0E1117;
    private static final int COL_CARD = 0xFF14181F;
    private static final int COL_CARD_DEEP = 0xFF0E1117;
    private static final int COL_BORDER = 0xFF222835;
    private static final int COL_BORDER_SOFT = 0xFF2B3345;
    private static final int COL_BUTTON = 0xFF1A1F29;
    private static final int COL_TEXT = 0xFFEEF1F6;
    private static final int COL_SUBTEXT = 0xFFAAB2C4;
    private static final int COL_FAINT = 0xFF8A93A6;
    private static final int COL_MUTED = 0xFF6F7789;
    private static final int COL_LINK = 0xFF6AA9F4;
    private static final int COL_ACCENT = 0xFF2F80ED;
    private static final int COL_OK = 0xFF3FB950;
    private static final int COL_WAIT = 0xFFD29922;
    private static final int COL_MARK_BG = 0xFF172A43;
    private static final int REQUEST_INSTALL_PERMISSION = 501;

    private SharedPreferences prefs;
    private String appVersion = "1.0.0";
    private TextView statusTitle;
    private TextView statusSubtitle;
    private View statusDot;
    private TextView codeLabel;
    private TextView codeView;
    private TextView instructions;
    private Button unpair;
    private LinearLayout filesContainer;
    private TextView filesCount;
    private TextView updateSubtitle;
    private Button updateButton;

    private UpdateChecker.Release latestRelease;
    private boolean checkingUpdates;
    private boolean downloadingUpdate;
    private boolean updateCheckFailed;
    private boolean awaitingInstallPermission;
    private int downloadPercent;
    private File pendingUpdateApk;

    private final ExecutorService thumbPool = Executors.newFixedThreadPool(2);
    private final ExecutorService ioPool = Executors.newSingleThreadExecutor();
    private final LruCache<String, Bitmap> thumbCache = new LruCache<>(64);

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
            statusDot.setBackground(oval(COL_OK));
            codeLabel.setVisibility(View.GONE);
            codeView.setVisibility(View.GONE);
            instructions.setVisibility(View.GONE);
            unpair.setVisibility(View.VISIBLE);
        } else {
            statusTitle.setText("Waiting for pairing");
            statusSubtitle.setText(
                    "Open Fragloop Studio on your PC to pair this phone");
            statusDot.setBackground(oval(COL_WAIT));
            String code = prefs.getString(ReceiverService.KEY_CODE, "------");
            String shown = code.length() == 6
                    ? code.substring(0, 3) + " " + code.substring(3) : code;
            codeView.setText(shown);
            codeLabel.setVisibility(View.VISIBLE);
            codeView.setVisibility(View.VISIBLE);
            instructions.setVisibility(View.VISIBLE);
            unpair.setVisibility(View.GONE);
        }
        refreshFiles();
        renderUpdateUi();
    }

    // ---- app updates ----

    private void renderUpdateUi() {
        if (updateSubtitle == null || updateButton == null) {
            return;
        }
        String version = "Version " + appVersion;
        boolean newer = latestRelease != null
                && UpdateChecker.isNewer(latestRelease.version, appVersion);
        String status;
        int color = COL_MUTED;
        if (checkingUpdates) {
            status = "Checking for updates…";
        } else if (downloadingUpdate) {
            status = "Downloading update…";
            color = COL_LINK;
        } else if (awaitingInstallPermission) {
            status = "Allow installs from Fragloop Mobile";
            color = COL_LINK;
        } else if (newer) {
            status = version + " · " + latestRelease.version + " available";
            color = COL_LINK;
        } else if (updateCheckFailed) {
            status = version + " · Couldn't check for updates";
        } else {
            status = version + " · Up to date";
        }
        updateSubtitle.setText(status);
        updateSubtitle.setTextColor(color);
        if (checkingUpdates) {
            updateButton.setText("Checking…");
            updateButton.setEnabled(false);
            updateButton.setAlpha(0.55f);
        } else if (downloadingUpdate) {
            updateButton.setText("Downloading " + downloadPercent + "%");
            updateButton.setEnabled(false);
            updateButton.setAlpha(0.55f);
        } else {
            updateButton.setText("Update now");
            updateButton.setEnabled(true);
            updateButton.setAlpha(1f);
        }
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
            boolean failed = false;
            try {
                found = UpdateChecker.findLatest(current);
            } catch (Exception e) {
                failed = true;
            }
            final UpdateChecker.Release release = found;
            final boolean error = failed;
            runOnUiThread(() -> {
                if (isDestroyed()) {
                    return;
                }
                checkingUpdates = false;
                if (error) {
                    updateCheckFailed = true;
                    renderUpdateUi();
                    if (installIfNewer) {
                        Toast.makeText(this, "Couldn't check for updates",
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
                runOnUiThread(() -> {
                    if (isDestroyed()) {
                        return;
                    }
                    downloadingUpdate = false;
                    pendingUpdateApk = null;
                    renderUpdateUi();
                    Toast.makeText(this, "Update download failed",
                            Toast.LENGTH_LONG).show();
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

    private void refreshFiles() {
        List<HistoryStore.Item> items = HistoryStore.load(this);
        filesContainer.removeAllViews();
        int count = items.size();
        filesCount.setText(count == 1 ? "1 file" : count + " files");
        if (items.isEmpty()) {
            filesContainer.addView(buildEmptyState());
            return;
        }
        for (HistoryStore.Item item : items) {
            filesContainer.addView(buildFileCard(item));
        }
    }

    // ---- UI building ----

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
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

    private TextView text(String value, float sizeSp, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(sizeSp);
        view.setTextColor(color);
        if (bold) {
            view.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        }
        return view;
    }

    private View buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(COL_BG);
        scroll.setFillViewport(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(26), dp(20), dp(28));
        scroll.addView(root);

        // Header
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        ImageView icon = new ImageView(this);
        int iconSize = dp(44);
        LinearLayout.LayoutParams iconParams = new LinearLayout.LayoutParams(
                iconSize, iconSize);
        icon.setLayoutParams(iconParams);
        icon.setImageResource(R.mipmap.ic_launcher);
        icon.setContentDescription("Fragloop Mobile");
        header.addView(icon);

        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams titlesParams = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        titlesParams.leftMargin = dp(12);
        titles.setLayoutParams(titlesParams);
        titles.addView(text("Fragloop Mobile", 23f, COL_TEXT, true));
        TextView tagline = text("Your PC clips, on your phone", 12f,
                COL_MUTED, false);
        LinearLayout.LayoutParams taglineParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        taglineParams.topMargin = dp(2);
        titles.addView(tagline, taglineParams);
        header.addView(titles);
        root.addView(header);

        // Connection card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(COL_CARD, COL_BORDER, 18));
        card.setPadding(dp(18), dp(16), dp(18), dp(16));
        LinearLayout.LayoutParams cardParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        cardParams.topMargin = dp(20);
        card.setLayoutParams(cardParams);

        LinearLayout statusRow = new LinearLayout(this);
        statusRow.setOrientation(LinearLayout.HORIZONTAL);
        statusRow.setGravity(Gravity.CENTER_VERTICAL);
        statusDot = new View(this);
        statusDot.setLayoutParams(new LinearLayout.LayoutParams(
                dp(10), dp(10)));
        statusRow.addView(statusDot);

        LinearLayout statusTexts = new LinearLayout(this);
        statusTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams statusTextsParams =
                new LinearLayout.LayoutParams(0,
                        LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        statusTextsParams.leftMargin = dp(10);
        statusTexts.setLayoutParams(statusTextsParams);

        statusTitle = text("", 15f, COL_TEXT, true);
        statusTitle.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        statusTexts.addView(statusTitle);
        statusSubtitle = text("", 12f, COL_FAINT, false);
        LinearLayout.LayoutParams subParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        subParams.topMargin = dp(2);
        statusTexts.addView(statusSubtitle, subParams);
        statusRow.addView(statusTexts);
        card.addView(statusRow);

        codeLabel = text("PAIRING CODE", 10.5f, COL_MUTED, false);
        codeLabel.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        codeLabel.setLetterSpacing(0.14f);
        LinearLayout.LayoutParams codeLabelParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        codeLabelParams.topMargin = dp(16);
        card.addView(codeLabel, codeLabelParams);

        codeView = new TextView(this);
        codeView.setTextColor(COL_TEXT);
        codeView.setTextSize(34f);
        codeView.setTypeface(Typeface.create("monospace", Typeface.BOLD));
        codeView.setLetterSpacing(0.16f);
        codeView.setGravity(Gravity.CENTER);
        codeView.setBackground(rounded(COL_CARD_DEEP, COL_BORDER, 12));
        codeView.setPadding(dp(10), dp(11), dp(10), dp(11));
        LinearLayout.LayoutParams codeParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        codeParams.topMargin = dp(8);
        card.addView(codeView, codeParams);

        instructions = text("1. On your PC, open Fragloop Studio → Settings → "
                + "Mobile.\n"
                + "2. Click Pair phone, pick this device and enter the code "
                + "above.\n"
                + "3. Keep both devices on the same Wi-Fi.", 12.5f,
                COL_SUBTEXT, false);
        instructions.setLineSpacing(dp(4), 1f);
        LinearLayout.LayoutParams hintParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        hintParams.topMargin = dp(14);
        card.addView(instructions, hintParams);

        unpair = new Button(this);
        unpair.setText("Unpair phone");
        unpair.setAllCaps(false);
        unpair.setTextColor(0xFFC3CAD8);
        unpair.setTextSize(12.5f);
        unpair.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        unpair.setBackground(rounded(COL_BUTTON, COL_BORDER_SOFT, 10));
        unpair.setPadding(dp(16), dp(8), dp(16), dp(8));
        unpair.setMinimumWidth(0);
        unpair.setMinWidth(0);
        unpair.setMinimumHeight(0);
        unpair.setMinHeight(0);
        unpair.setStateListAnimator(null);
        LinearLayout.LayoutParams unpairParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        unpairParams.topMargin = dp(14);
        card.addView(unpair, unpairParams);
        unpair.setOnClickListener(view -> {
            Intent intent = new Intent(this, ReceiverService.class);
            intent.setAction(ReceiverService.ACTION_UNPAIR);
            startForegroundService(intent);
            Toast.makeText(this, "Phone unpaired", Toast.LENGTH_SHORT).show();
        });

        root.addView(card);

        // App updates card
        LinearLayout updateCard = new LinearLayout(this);
        updateCard.setOrientation(LinearLayout.HORIZONTAL);
        updateCard.setGravity(Gravity.CENTER_VERTICAL);
        updateCard.setBackground(rounded(COL_CARD, COL_BORDER, 16));
        updateCard.setPadding(dp(16), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams updateCardParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        updateCardParams.topMargin = dp(12);
        updateCard.setLayoutParams(updateCardParams);

        LinearLayout updateTexts = new LinearLayout(this);
        updateTexts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams updateTextsParams =
                new LinearLayout.LayoutParams(
                        0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        updateTexts.setLayoutParams(updateTextsParams);
        TextView updateTitle = text("App updates", 13.5f, COL_TEXT, false);
        updateTitle.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        updateTexts.addView(updateTitle);
        updateSubtitle = text("", 11.5f, COL_MUTED, false);
        LinearLayout.LayoutParams updateSubtitleParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        updateSubtitleParams.topMargin = dp(2);
        updateTexts.addView(updateSubtitle, updateSubtitleParams);
        updateCard.addView(updateTexts);

        updateButton = new Button(this);
        updateButton.setText("Update now");
        updateButton.setAllCaps(false);
        updateButton.setTextColor(0xFFFFFFFF);
        updateButton.setTextSize(12.5f);
        updateButton.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        updateButton.setBackground(rounded(COL_ACCENT, 0, 10));
        updateButton.setPadding(dp(14), dp(9), dp(14), dp(9));
        updateButton.setMinimumWidth(0);
        updateButton.setMinWidth(0);
        updateButton.setMinimumHeight(0);
        updateButton.setMinHeight(0);
        updateButton.setStateListAnimator(null);
        LinearLayout.LayoutParams updateButtonParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        updateButtonParams.leftMargin = dp(10);
        updateButton.setLayoutParams(updateButtonParams);
        updateButton.setOnClickListener(view -> onUpdateNowClicked());
        updateCard.addView(updateButton);
        root.addView(updateCard);

        // Files section header
        LinearLayout section = new LinearLayout(this);
        section.setOrientation(LinearLayout.HORIZONTAL);
        section.setGravity(Gravity.CENTER_VERTICAL);
        TextView heading = text("From your PC", 17f, COL_TEXT, true);
        section.addView(heading);
        View gap = new View(this);
        section.addView(gap, new LinearLayout.LayoutParams(0, 1, 1f));
        filesCount = text("0 files", 11f, COL_SUBTEXT, false);
        filesCount.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        filesCount.setBackground(rounded(COL_CARD, COL_BORDER, 20));
        filesCount.setPadding(dp(10), dp(4), dp(10), dp(4));
        section.addView(filesCount);
        LinearLayout.LayoutParams sectionParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        sectionParams.topMargin = dp(24);
        root.addView(section, sectionParams);

        TextView filesHint = text(
                "Tap to open · Hold to share or delete · Saved once in Gallery.",
                11.5f, COL_MUTED, false);
        LinearLayout.LayoutParams filesHintParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        LinearLayout.LayoutParams.WRAP_CONTENT);
        filesHintParams.topMargin = dp(5);
        root.addView(filesHint, filesHintParams);

        filesContainer = new LinearLayout(this);
        filesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams filesParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        filesParams.topMargin = dp(4);
        root.addView(filesContainer, filesParams);

        TextView footer = text("Transfers stay on your local Wi-Fi. Nothing goes "
                + "to the cloud, and this phone only accepts clips from the "
                + "PC you paired. Files live in your Gallery under "
                + "Movies/Fragloop and Pictures/Fragloop.", 11.5f,
                COL_MUTED, false);
        footer.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams footerParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        footerParams.topMargin = dp(22);
        root.addView(footer, footerParams);

        return scroll;
    }

    private View buildEmptyState() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_HORIZONTAL);
        box.setBackground(rounded(COL_CARD, COL_BORDER, 16));
        box.setPadding(dp(22), dp(24), dp(22), dp(24));
        LinearLayout.LayoutParams boxParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        boxParams.topMargin = dp(10);
        box.setLayoutParams(boxParams);

        TextView mark = text("↓", 22f, COL_LINK, false);
        mark.setGravity(Gravity.CENTER);
        mark.setBackground(oval(COL_MARK_BG));
        box.addView(mark, new LinearLayout.LayoutParams(dp(46), dp(46)));

        TextView title = text("No clips yet", 14.5f, COL_TEXT, true);
        LinearLayout.LayoutParams titleParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        titleParams.topMargin = dp(12);
        box.addView(title, titleParams);

        TextView body = text("Send clips or screenshots from Fragloop Studio on "
                + "your PC.\nThey'll appear here and in your Gallery, saved "
                + "only once.", 12f, COL_FAINT, false);
        body.setGravity(Gravity.CENTER);
        body.setLineSpacing(dp(3), 1f);
        LinearLayout.LayoutParams bodyParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        bodyParams.topMargin = dp(6);
        box.addView(body, bodyParams);
        return box;
    }

    private View buildFileCard(HistoryStore.Item item) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setBackground(rounded(COL_CARD, COL_BORDER, 14));
        card.setPadding(dp(10), dp(10), dp(12), dp(10));
        card.setClickable(true);
        card.setFocusable(true);
        LinearLayout.LayoutParams cardParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        cardParams.topMargin = dp(10);
        card.setLayoutParams(cardParams);
        TypedValue ripple = new TypedValue();
        if (getTheme().resolveAttribute(android.R.attr.selectableItemBackground,
                ripple, true) && ripple.resourceId != 0) {
            card.setForeground(getDrawable(ripple.resourceId));
        }
        card.setOnClickListener(view -> openItem(item));
        card.setOnLongClickListener(view -> {
            showItemMenu(item);
            return true;
        });

        FrameLayout thumb = new FrameLayout(this);
        thumb.setLayoutParams(new LinearLayout.LayoutParams(dp(64), dp(64)));
        thumb.setBackground(rounded(COL_CARD_DEEP, COL_BORDER, 12));

        ImageView image = new ImageView(this);
        image.setLayoutParams(new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT));
        image.setScaleType(ImageView.ScaleType.CENTER_CROP);
        image.setBackground(rounded(COL_CARD_DEEP, COL_BORDER, 12));
        image.setClipToOutline(true);
        image.setVisibility(View.INVISIBLE);
        thumb.addView(image);

        TextView badge = new TextView(this);
        FrameLayout.LayoutParams badgeParams = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        badge.setLayoutParams(badgeParams);
        badge.setText(item.isImage() ? "PNG" : "VIDEO");
        badge.setTextColor(COL_MUTED);
        badge.setTextSize(9.5f);
        badge.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        badge.setLetterSpacing(0.08f);
        thumb.addView(badge);
        card.addView(thumb);

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams textsParams = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        textsParams.leftMargin = dp(12);
        texts.setLayoutParams(textsParams);

        TextView name = text(item.name, 13.5f, COL_TEXT, false);
        name.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        name.setSingleLine(true);
        name.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        texts.addView(name);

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
        TextView meta = text(metaText.toString(), 11.5f, COL_FAINT, false);
        LinearLayout.LayoutParams metaParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        metaParams.topMargin = dp(3);
        texts.addView(meta, metaParams);

        TextView place = text("In Gallery · "
                + (item.isImage() ? "Pictures/Fragloop" : "Movies/Fragloop"),
                10.5f, COL_LINK, false);
        place.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        LinearLayout.LayoutParams placeParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        placeParams.topMargin = dp(3);
        texts.addView(place, placeParams);
        card.addView(texts);

        TextView more = text("⋮", 20f, COL_MUTED, false);
        more.setGravity(Gravity.CENTER);
        more.setPadding(dp(8), dp(4), dp(2), dp(4));
        more.setClickable(true);
        more.setFocusable(true);
        more.setOnClickListener(view -> showItemMenu(item));
        card.addView(more);

        loadThumb(item, image, badge);
        return card;
    }

    // ---- long-press actions ----

    private void showItemMenu(HistoryStore.Item item) {
        final Dialog dialog = new Dialog(this);
        FrameLayout wrap = new FrameLayout(this);
        wrap.setPadding(dp(10), dp(10), dp(10), dp(14));

        LinearLayout sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setBackground(rounded(COL_CARD, COL_BORDER, 20));
        sheet.setPadding(dp(18), dp(12), dp(18), dp(10));

        View grabber = new View(this);
        grabber.setBackground(rounded(0xFF2B3345, 0, 2));
        LinearLayout.LayoutParams grabberParams = new LinearLayout.LayoutParams(
                dp(36), dp(4));
        grabberParams.gravity = Gravity.CENTER_HORIZONTAL;
        grabberParams.bottomMargin = dp(14);
        sheet.addView(grabber, grabberParams);

        TextView title = text(item.name, 14f, COL_TEXT, false);
        title.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        title.setSingleLine(true);
        title.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        sheet.addView(title);

        StringBuilder metaText = new StringBuilder(
                item.isImage() ? "Screenshot" : "Video");
        String size = sizeText(item.size);
        if (!size.isEmpty()) {
            metaText.append(" · ").append(size);
        }
        TextView sub = text(metaText.toString(), 11.5f, COL_MUTED, false);
        LinearLayout.LayoutParams subParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        subParams.topMargin = dp(2);
        sheet.addView(sub, subParams);

        View divider = new View(this);
        divider.setBackgroundColor(COL_BORDER);
        LinearLayout.LayoutParams dividerParams =
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        Math.max(1, dp(1)));
        dividerParams.topMargin = dp(12);
        dividerParams.bottomMargin = dp(4);
        sheet.addView(divider, dividerParams);

        sheet.addView(actionRow("▶", "Open", "View in Gallery", COL_LINK,
                () -> {
                    dialog.dismiss();
                    openItem(item);
                }));
        sheet.addView(actionRow("↗", "Share",
                "Send to WhatsApp, Instagram and more", COL_LINK, () -> {
                    dialog.dismiss();
                    shareItem(item);
                }));
        sheet.addView(actionRow("✕", "Delete",
                "Remove from this phone and Gallery", 0xFFF47067, () -> {
                    dialog.dismiss();
                    confirmDelete(item);
                }));

        TextView cancel = text("Cancel", 13f, COL_SUBTEXT, false);
        cancel.setGravity(Gravity.CENTER);
        cancel.setPadding(dp(8), dp(13), dp(8), dp(11));
        cancel.setClickable(true);
        TypedValue ripple = new TypedValue();
        if (getTheme().resolveAttribute(android.R.attr.selectableItemBackground,
                ripple, true) && ripple.resourceId != 0) {
            cancel.setBackground(getDrawable(ripple.resourceId));
        }
        cancel.setOnClickListener(view -> dialog.dismiss());
        LinearLayout.LayoutParams cancelParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        cancelParams.topMargin = dp(4);
        sheet.addView(cancel, cancelParams);

        wrap.addView(sheet, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT));
        dialog.setContentView(wrap);
        dialog.setCanceledOnTouchOutside(true);
        dialog.show();
        Window window = dialog.getWindow();
        if (window != null) {
            window.setBackgroundDrawable(new ColorDrawable(0));
            window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams attrs = window.getAttributes();
            attrs.width = WindowManager.LayoutParams.MATCH_PARENT;
            attrs.height = WindowManager.LayoutParams.WRAP_CONTENT;
            attrs.gravity = Gravity.BOTTOM;
            attrs.dimAmount = 0.6f;
            window.setAttributes(attrs);
        }
    }

    private View actionRow(String symbol, String label, String hint, int color,
                           Runnable action) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setClickable(true);
        row.setFocusable(true);
        row.setPadding(0, dp(10), 0, dp(10));
        TypedValue ripple = new TypedValue();
        if (getTheme().resolveAttribute(android.R.attr.selectableItemBackground,
                ripple, true) && ripple.resourceId != 0) {
            row.setForeground(getDrawable(ripple.resourceId));
        }

        TextView icon = text(symbol, 14f, color, true);
        icon.setGravity(Gravity.CENTER);
        icon.setBackground(rounded(COL_CARD_DEEP, COL_BORDER, 10));
        row.addView(icon, new LinearLayout.LayoutParams(dp(36), dp(36)));

        LinearLayout labels = new LinearLayout(this);
        labels.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams labelsParams = new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        labelsParams.leftMargin = dp(12);
        labels.setLayoutParams(labelsParams);
        boolean danger = "Delete".equals(label);
        TextView title = text(label, 13.5f, danger ? color : COL_TEXT, false);
        title.setTypeface(Typeface.create("sans-serif-medium",
                Typeface.NORMAL));
        labels.addView(title);
        TextView desc = text(hint, 11.5f, COL_MUTED, false);
        LinearLayout.LayoutParams descParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT);
        descParams.topMargin = dp(1);
        labels.addView(desc, descParams);
        row.addView(labels);
        row.setOnClickListener(view -> action.run());
        return row;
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

    private void confirmDelete(HistoryStore.Item item) {
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("Delete clip?")
                .setMessage("Remove \"" + item.name + "\" from your phone? "
                        + "It will be deleted from the Gallery too.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Delete",
                        (d, which) -> deleteItem(item))
                .show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE)
                .setTextColor(0xFFF47067);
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

    private void loadThumb(HistoryStore.Item item, ImageView image,
                           TextView badge) {
        Bitmap cached = thumbCache.get(item.uri);
        if (cached != null) {
            image.setImageBitmap(cached);
            image.setVisibility(View.VISIBLE);
            badge.setVisibility(View.GONE);
            return;
        }
        final int px = dp(160);
        final String uriText = item.uri;
        thumbPool.execute(() -> {
            Bitmap bitmap = null;
            try {
                bitmap = getContentResolver().loadThumbnail(
                        Uri.parse(uriText), new Size(px, px), null);
            } catch (Exception ignored) {
                // keep the type badge when no thumbnail is available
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
                image.setImageBitmap(loaded);
                image.setVisibility(View.VISIBLE);
                badge.setVisibility(View.GONE);
            });
        });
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
}
