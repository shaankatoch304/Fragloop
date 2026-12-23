package com.fragloop.mobile;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/** Finds and downloads the newest Fragloop Mobile APK published on GitHub. */
final class UpdateChecker {
    private static final String RELEASES_URL =
            "https://api.github.com/repos/shaankatoch304/Fragloop/releases?per_page=10";
    private static final String ASSET_PREFIX = "Fragloop-Mobile-";
    private static final String ASSET_SUFFIX = ".apk";

    interface Progress {
        void onProgress(int percent);
    }

    static final class Release {
        final String version;
        final String url;
        final long size;

        Release(String version, String url, long size) {
            this.version = version;
            this.url = url;
            this.size = size;
        }
    }

    private UpdateChecker() {
    }

    static Release findLatest(String currentVersion) throws IOException {
        HttpURLConnection connection = null;
        try {
            URL url = new URL(RELEASES_URL);
            connection = (HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(10000);
            connection.setReadTimeout(15000);
            connection.setRequestProperty("Accept",
                    "application/vnd.github+json");
            connection.setRequestProperty("User-Agent",
                    "Fragloop-Mobile/" + currentVersion);
            int code = connection.getResponseCode();
            if (code != 200) {
                throw new IOException("GitHub returned HTTP " + code);
            }
            String body = readAll(connection.getInputStream());
            try {
                return parse(body);
            } catch (Exception e) {
                throw new IOException("Unexpected update response", e);
            }
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    static Release parse(String json) throws Exception {
        JSONArray releases = new JSONArray(json);
        Release best = null;
        for (int i = 0; i < releases.length(); i++) {
            JSONObject release = releases.optJSONObject(i);
            if (release == null || release.optBoolean("draft", false)
                    || release.optBoolean("prerelease", false)) {
                continue;
            }
            JSONArray assets = release.optJSONArray("assets");
            if (assets == null) {
                continue;
            }
            for (int j = 0; j < assets.length(); j++) {
                JSONObject asset = assets.optJSONObject(j);
                if (asset == null) {
                    continue;
                }
                String name = asset.optString("name", "");
                if (!name.startsWith(ASSET_PREFIX)
                        || !name.endsWith(ASSET_SUFFIX)) {
                    continue;
                }
                String version = name.substring(ASSET_PREFIX.length(),
                        name.length() - ASSET_SUFFIX.length());
                String url = asset.optString("browser_download_url", "");
                if (!validVersion(version)
                        || !url.startsWith("https://")) {
                    continue;
                }
                long size = asset.optLong("size", 0L);
                Release candidate = new Release(version, url, size);
                if (best == null
                        || compareVersions(candidate.version, best.version)
                        > 0) {
                    best = candidate;
                }
            }
        }
        return best;
    }

    static void download(String urlString, File target, Progress progress)
            throws IOException {
        HttpURLConnection connection = null;
        try {
            URL url = new URL(urlString);
            if (!"https".equalsIgnoreCase(url.getProtocol())) {
                throw new IOException("Refusing an insecure update URL");
            }
            File parent = target.getParentFile();
            if (parent != null && !parent.exists()) {
                parent.mkdirs();
            }
            connection = (HttpURLConnection) url.openConnection();
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(30000);
            connection.setInstanceFollowRedirects(true);
            connection.setRequestProperty("User-Agent", "Fragloop-Mobile");
            int code = connection.getResponseCode();
            if (code != 200) {
                throw new IOException("Download returned HTTP " + code);
            }
            long total = connection.getContentLengthLong();
            int lastPercent = -1;
            long done = 0;
            try (InputStream in = connection.getInputStream();
                 OutputStream out = new FileOutputStream(target)) {
                byte[] buffer = new byte[65536];
                int read;
                while ((read = in.read(buffer)) != -1) {
                    out.write(buffer, 0, read);
                    done += read;
                    if (progress != null && total > 0) {
                        int percent = (int) Math.min(100, done * 100 / total);
                        if (percent != lastPercent) {
                            lastPercent = percent;
                            progress.onProgress(percent);
                        }
                    }
                }
            }
            if (done <= 0) {
                throw new IOException("The update file is empty");
            }
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    static boolean isNewer(String candidate, String current) {
        return compareVersions(candidate, current) > 0;
    }

    static int compareVersions(String a, String b) {
        int[] left = versionParts(a);
        int[] right = versionParts(b);
        int count = Math.max(left.length, right.length);
        for (int i = 0; i < count; i++) {
            int l = i < left.length ? left[i] : 0;
            int r = i < right.length ? right[i] : 0;
            if (l != r) {
                return l < r ? -1 : 1;
            }
        }
        return 0;
    }

    private static boolean validVersion(String text) {
        if (text == null || text.isEmpty()) {
            return false;
        }
        String[] parts = text.split("\\.", -1);
        if (parts.length < 1 || parts.length > 4) {
            return false;
        }
        for (String part : parts) {
            if (part.isEmpty()) {
                return false;
            }
            for (int i = 0; i < part.length(); i++) {
                if (!Character.isDigit(part.charAt(i))) {
                    return false;
                }
            }
        }
        return true;
    }

    private static int[] versionParts(String text) {
        if (text == null) {
            return new int[0];
        }
        String[] parts = text.split("\\.", -1);
        int[] numbers = new int[parts.length];
        for (int i = 0; i < parts.length; i++) {
            try {
                numbers[i] = Integer.parseInt(parts[i]);
            } catch (NumberFormatException e) {
                numbers[i] = 0;
            }
        }
        return numbers;
    }

    private static String readAll(InputStream stream) throws IOException {
        try (InputStream in = stream;
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int read;
            while ((read = in.read(buffer)) != -1) {
                out.write(buffer, 0, read);
            }
            return out.toString("UTF-8");
        }
    }
}
