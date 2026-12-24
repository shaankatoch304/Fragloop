package com.fragloop.mobile;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import android.provider.MediaStore;
import android.util.Log;

import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Foreground receiver for Fragloop Studio on the same Wi-Fi.
 *
 * UDP 47825 answers discovery probes; HTTP 47826 pairs once with the
 * 6-digit code shown in the app, then accepts raw uploads authenticated with
 * the pairing token and saves them to the gallery via MediaStore.
 */
public class ReceiverService extends Service {
    public static final String ACTION_UNPAIR = "com.fragloop.mobile.UNPAIR";
    public static final String ACTION_TRANSFER_PROGRESS =
            "com.fragloop.mobile.TRANSFER_PROGRESS";
    public static final String PREFS = "fragloop";
    public static final String KEY_CODE = "pair_code";
    public static final String KEY_TOKEN = "token";
    public static final String KEY_PEER = "peer";
    public static final String KEY_DEVICE_ID = "device_id";
    public static final String KEY_RECEIVED = "received";

    private static final String TAG = "FragloopMobile";
    private static final int DISCOVERY_PORT = 47825;
    private static final int UPLOAD_PORT = 47826;
    private static final String PROBE = "FRAGLOOP_DISCOVER_V1";
    private static final String CHANNEL_ID = "fragloop";
    private static final int NOTIFICATION_ID = 1;
    private static final long MAX_UPLOAD = 16L * 1024 * 1024 * 1024; // 16 GB

    private static volatile Transfer activeTransfer;

    private final SecureRandom random = new SecureRandom();
    private volatile boolean running = true;
    private volatile boolean serversStarted = false;
    private volatile ServerSocket serverSocket;
    private volatile DatagramSocket udpSocket;
    private SharedPreferences prefs;
    private String deviceId;
    private String deviceName;
    private int wrongCodes = 0;

    @Override
    public void onCreate() {
        super.onCreate();
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        deviceId = prefs.getString(KEY_DEVICE_ID, null);
        if (deviceId == null) {
            deviceId = randomHex(8);
            prefs.edit().putString(KEY_DEVICE_ID, deviceId).apply();
        }
        deviceName = Build.MODEL == null ? "Android" : Build.MODEL;
        if (prefs.getString(KEY_CODE, null) == null) {
            newCode();
        }
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_UNPAIR.equals(intent.getAction())) {
            unpair();
        }
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICATION_ID, buildNotification(),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTIFICATION_ID, buildNotification());
        }
        if (!serversStarted) {
            serversStarted = true;
            new Thread(this::udpLoop, "fragloop-udp").start();
            new Thread(this::tcpLoop, "fragloop-tcp").start();
        }
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        running = false;
        activeTransfer = null;
        closeQuietly(serverSocket);
        closeQuietly(udpSocket);
        super.onDestroy();
    }

    private void unpair() {
        prefs.edit().remove(KEY_TOKEN).remove(KEY_PEER).apply();
        newCode();
        wrongCodes = 0;
        updateNotification();
    }

    private void newCode() {
        String code = String.format(Locale.ROOT, "%06d", random.nextInt(1000000));
        prefs.edit().putString(KEY_CODE, code).apply();
    }

    private String randomHex(int bytes) {
        byte[] data = new byte[bytes];
        random.nextBytes(data);
        StringBuilder out = new StringBuilder(bytes * 2);
        for (byte b : data) {
            out.append(String.format(Locale.ROOT, "%02x", b & 0xff));
        }
        return out.toString();
    }

    private boolean isPaired() {
        String token = prefs.getString(KEY_TOKEN, "");
        return token != null && !token.isEmpty();
    }

    // ---- discovery ----

    private void udpLoop() {
        DatagramSocket socket = null;
        try {
            socket = new DatagramSocket(null);
            socket.setReuseAddress(true);
            socket.setBroadcast(true);
            socket.bind(new InetSocketAddress(DISCOVERY_PORT));
            udpSocket = socket;
            byte[] buffer = new byte[512];
            while (running) {
                DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                try {
                    socket.receive(packet);
                } catch (SocketException e) {
                    break;
                } catch (IOException e) {
                    continue;
                }
                String text = new String(packet.getData(), packet.getOffset(),
                        packet.getLength(), StandardCharsets.UTF_8).trim();
                if (!PROBE.equals(text)) {
                    continue;
                }
                try {
                    String reply = "{\"fragloop\":1,\"id\":\"" + deviceId
                            + "\",\"name\":\"" + jsonEscape(deviceName)
                            + "\",\"port\":" + UPLOAD_PORT + ",\"paired\":"
                            + (isPaired() ? "true" : "false") + "}";
                    byte[] data = reply.getBytes(StandardCharsets.UTF_8);
                    socket.send(new DatagramPacket(data, data.length,
                            packet.getAddress(), packet.getPort()));
                } catch (IOException e) {
                    Log.w(TAG, "discovery reply failed", e);
                }
            }
        } catch (IOException e) {
            Log.w(TAG, "discovery listener failed", e);
        } finally {
            closeQuietly(socket);
        }
    }

    // ---- HTTP ----

    private void tcpLoop() {
        ServerSocket server = null;
        try {
            server = new ServerSocket();
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress(UPLOAD_PORT));
            serverSocket = server;
            while (running) {
                Socket client;
                try {
                    client = server.accept();
                } catch (SocketException e) {
                    break;
                } catch (IOException e) {
                    continue;
                }
                new Thread(() -> handleClient(client), "fragloop-http").start();
            }
        } catch (IOException e) {
            Log.w(TAG, "upload listener failed", e);
        } finally {
            closeQuietly(server);
        }
    }

    private void handleClient(Socket socket) {
        try (Socket client = socket) {
            client.setSoTimeout(30000);
            InputStream in = new BufferedInputStream(client.getInputStream(), 65536);
            OutputStream out = client.getOutputStream();
            String requestLine = readLine(in);
            if (requestLine == null) {
                return;
            }
            String[] parts = requestLine.split(" ");
            if (parts.length != 3 || !parts[2].startsWith("HTTP/1.")) {
                respond(out, 400, error("Bad request"));
                return;
            }
            String method = parts[0];
            String target = parts[1];
            Map<String, String> headers = new HashMap<>();
            while (true) {
                String line = readLine(in);
                if (line == null) {
                    return;
                }
                if (line.isEmpty()) {
                    break;
                }
                int colon = line.indexOf(':');
                if (colon > 0) {
                    headers.put(line.substring(0, colon).trim()
                                    .toLowerCase(Locale.ROOT),
                            line.substring(colon + 1).trim());
                }
                if (headers.size() > 64) {
                    respond(out, 431, error("Too many headers"));
                    return;
                }
            }
            String path = target;
            String query = "";
            int question = target.indexOf('?');
            if (question >= 0) {
                path = target.substring(0, question);
                query = target.substring(question + 1);
            }
            if ("GET".equals(method) && "/ping".equals(path)) {
                respond(out, 200, "{\"ok\":true,\"id\":\"" + deviceId
                        + "\",\"name\":\"" + jsonEscape(deviceName) + "\"}");
                return;
            }
            if (!"POST".equals(method)) {
                respond(out, 405, error("Method not allowed"));
                return;
            }
            if ("/pair".equals(path)) {
                handlePair(in, out, headers);
                return;
            }
            if ("/upload".equals(path)) {
                handleUpload(in, out, headers, query);
                return;
            }
            respond(out, 404, error("Not found"));
        } catch (Exception e) {
            Log.w(TAG, "request failed", e);
        }
    }

    private void handlePair(InputStream in, OutputStream out,
                            Map<String, String> headers) throws IOException {
        long length = contentLength(headers, 4096);
        if (length <= 0) {
            respond(out, 400, error("Bad request"));
            return;
        }
        byte[] body = readExactly(in, (int) length);
        if (body == null) {
            respond(out, 400, error("Bad request"));
            return;
        }
        try {
            org.json.JSONObject request = new org.json.JSONObject(
                    new String(body, StandardCharsets.UTF_8));
            if (isPaired()) {
                respond(out, 409, error(
                        "This phone is already paired. Unpair it in the app first."));
                return;
            }
            String shown = prefs.getString(KEY_CODE, "");
            String code = request.optString("code", "");
            if (shown == null || !constantTimeEquals(shown, code)) {
                wrongCodes++;
                try {
                    Thread.sleep(300);
                } catch (InterruptedException ignored) {
                    Thread.currentThread().interrupt();
                }
                if (wrongCodes >= 10) {
                    newCode();
                    wrongCodes = 0;
                    updateNotification();
                }
                respond(out, 403, error("Wrong pairing code"));
                return;
            }
            String token = randomHex(32);
            String peer = request.optString("name", "PC");
            if (peer.isEmpty()) {
                peer = "PC";
            }
            if (peer.length() > 64) {
                peer = peer.substring(0, 64);
            }
            prefs.edit().putString(KEY_TOKEN, token).putString(KEY_PEER, peer)
                    .apply();
            wrongCodes = 0;
            updateNotification();
            respond(out, 200, "{\"token\":\"" + token + "\",\"id\":\""
                    + deviceId + "\",\"name\":\"" + jsonEscape(deviceName)
                    + "\"}");
        } catch (Exception e) {
            respond(out, 400, error("Bad request"));
        }
    }

    private void handleUpload(InputStream in, OutputStream out,
                              Map<String, String> headers, String query)
            throws IOException {
        long length = contentLength(headers, MAX_UPLOAD);
        String auth = headers.get("authorization");
        String token = prefs.getString(KEY_TOKEN, "");
        if (token == null || token.isEmpty() || auth == null
                || !constantTimeEquals("Bearer " + token, auth)) {
            drain(in, length);
            respond(out, 401, error("Not paired"));
            return;
        }
        if (length <= 0) {
            respond(out, 400, error("Missing or invalid Content-Length"));
            return;
        }
        Map<String, String> params = parseQuery(query);
        String kind = params.get("kind");
        String name = safeName(params.get("name"));
        if (name == null || !("video".equals(kind) || "image".equals(kind))) {
            drain(in, length);
            respond(out, 400, error("Unsupported file"));
            return;
        }
        boolean image = "image".equals(kind);
        ContentResolver resolver = getContentResolver();
        Uri collection = image
                ? MediaStore.Images.Media.EXTERNAL_CONTENT_URI
                : MediaStore.Video.Media.EXTERNAL_CONTENT_URI;
        HistoryStore.Item previous = HistoryStore.findByName(this, name, kind);
        ContentValues values = new ContentValues();
        values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        values.put(MediaStore.MediaColumns.MIME_TYPE, mimeFor(name));
        values.put(MediaStore.MediaColumns.RELATIVE_PATH,
                image ? "Pictures/Fragloop" : "Movies/Fragloop");
        values.put(MediaStore.MediaColumns.IS_PENDING, 1);
        Uri item = null;
        Transfer transfer = new Transfer(name, length);
        try {
            item = resolver.insert(collection, values);
            if (item == null) {
                drain(in, length);
                respond(out, 507, error("Could not save on the phone"));
                return;
            }
            publishTransfer(transfer, 0);
            try (OutputStream file = new BufferedOutputStream(
                    resolver.openOutputStream(item), 65536)) {
                byte[] buffer = new byte[65536];
                long left = length;
                long doneBytes = 0;
                int lastPercent = 0;
                while (left > 0) {
                    int read = in.read(buffer, 0,
                            (int) Math.min(buffer.length, left));
                    if (read < 0) {
                        throw new IOException("upload ended early");
                    }
                    file.write(buffer, 0, read);
                    left -= read;
                    doneBytes += read;
                    int percent = (int) Math.min(100,
                            doneBytes * 100 / length);
                    if (percent != lastPercent) {
                        lastPercent = percent;
                        publishTransfer(transfer, doneBytes);
                    }
                }
                if (lastPercent < 100) {
                    publishTransfer(transfer, length);
                }
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.MediaColumns.IS_PENDING, 0);
            resolver.update(item, done, null, null);
            String uri = item.toString();
            HistoryStore.record(this, name, uri, kind, length,
                    System.currentTimeMillis());
            prefs.edit().putString(KEY_RECEIVED, name).apply();
            if (previous != null && !previous.uri.equals(uri)) {
                try {
                    // Re-sent file: drop the old gallery entry, keep one copy.
                    resolver.delete(Uri.parse(previous.uri), null, null);
                } catch (Exception ignored) {
                    // old copy could not be removed; keep the new one
                }
            }
            updateNotification();
            respond(out, 200, "{\"ok\":true}");
        } catch (Exception e) {
            Log.w(TAG, "upload failed", e);
            if (item != null) {
                try {
                    resolver.delete(item, null, null);
                } catch (Exception ignored) {
                    // best effort: the pending entry is hidden from the gallery
                }
            }
            try {
                respond(out, 500, error("Upload failed"));
            } catch (IOException ignored) {
                // client already gone
            }
        } finally {
            clearTransfer(transfer);
        }
    }

    // ---- transfer progress ----

    static final class Transfer {
        final String name;
        final long total;
        volatile long done;

        Transfer(String name, long total) {
            this.name = name;
            this.total = total;
        }

        int percent() {
            if (total <= 0) {
                return 0;
            }
            return (int) Math.max(0, Math.min(100, done * 100 / total));
        }
    }

    static Transfer activeTransfer() {
        return activeTransfer;
    }

    private void publishTransfer(Transfer transfer, long done) {
        transfer.done = Math.max(0, Math.min(transfer.total, done));
        activeTransfer = transfer;
        sendProgressBroadcast();
        updateNotification();
    }

    private void clearTransfer(Transfer transfer) {
        if (activeTransfer != transfer) {
            return;
        }
        activeTransfer = null;
        sendProgressBroadcast();
        updateNotification();
    }

    private void sendProgressBroadcast() {
        sendBroadcast(new Intent(ACTION_TRANSFER_PROGRESS)
                .setPackage(getPackageName()));
    }

    // ---- helpers ----

    private static void drain(InputStream in, long length) {
        if (length <= 0 || length > MAX_UPLOAD) {
            return;
        }
        byte[] buffer = new byte[65536];
        long left = length;
        try {
            while (left > 0) {
                int read = in.read(buffer, 0, (int) Math.min(buffer.length, left));
                if (read < 0) {
                    return;
                }
                left -= read;
            }
        } catch (IOException ignored) {
            // caller closes the socket
        }
    }

    private static long contentLength(Map<String, String> headers, long max) {
        String raw = headers.get("content-length");
        if (raw == null) {
            return -1;
        }
        try {
            long value = Long.parseLong(raw.trim());
            return value > 0 && value <= max ? value : -1;
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    private static byte[] readExactly(InputStream in, int count)
            throws IOException {
        byte[] data = new byte[count];
        int offset = 0;
        while (offset < count) {
            int read = in.read(data, offset, count - offset);
            if (read < 0) {
                return null;
            }
            offset += read;
        }
        return data;
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        int b;
        while ((b = in.read()) != -1) {
            if (b == '\n') {
                break;
            }
            if (buffer.size() >= 8192) {
                throw new IOException("header line too long");
            }
            buffer.write(b);
        }
        if (b == -1 && buffer.size() == 0) {
            return null;
        }
        String line = new String(buffer.toByteArray(), StandardCharsets.UTF_8);
        if (line.endsWith("\r")) {
            line = line.substring(0, line.length() - 1);
        }
        return line;
    }

    private static void respond(OutputStream out, int status, String json)
            throws IOException {
        byte[] body = json.getBytes(StandardCharsets.UTF_8);
        String reason;
        switch (status) {
            case 200: reason = "OK"; break;
            case 400: reason = "Bad Request"; break;
            case 401: reason = "Unauthorized"; break;
            case 403: reason = "Forbidden"; break;
            case 404: reason = "Not Found"; break;
            case 405: reason = "Method Not Allowed"; break;
            case 409: reason = "Conflict"; break;
            case 431: reason = "Request Header Fields Too Large"; break;
            case 507: reason = "Insufficient Storage"; break;
            default: reason = "Error"; break;
        }
        String head = "HTTP/1.1 " + status + " " + reason + "\r\n"
                + "Content-Type: application/json\r\n"
                + "Content-Length: " + body.length + "\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.UTF_8));
        out.write(body);
        out.flush();
    }

    private static String error(String message) {
        return "{\"error\":\"" + jsonEscape(message) + "\"}";
    }

    private static String jsonEscape(String text) {
        if (text == null) {
            return "";
        }
        StringBuilder out = new StringBuilder(text.length() + 8);
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c == '"' || c == '\\') {
                out.append('\\').append(c);
            } else if (c < 0x20 || c > 0x7e) {
                out.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
            } else {
                out.append(c);
            }
        }
        return out.toString();
    }

    private static boolean constantTimeEquals(String a, String b) {
        return MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8),
                b.getBytes(StandardCharsets.UTF_8));
    }

    private static Map<String, String> parseQuery(String query) {
        Map<String, String> params = new HashMap<>();
        if (query == null || query.isEmpty()) {
            return params;
        }
        for (String pair : query.split("&")) {
            int eq = pair.indexOf('=');
            if (eq <= 0) {
                continue;
            }
            try {
                String key = java.net.URLDecoder.decode(
                        pair.substring(0, eq), "UTF-8");
                String value = java.net.URLDecoder.decode(
                        pair.substring(eq + 1), "UTF-8");
                params.put(key, value);
            } catch (Exception ignored) {
                // skip malformed parameter
            }
        }
        return params;
    }

    private static String safeName(String raw) {
        if (raw == null) {
            return null;
        }
        String name = raw.replace('\\', '/');
        int slash = name.lastIndexOf('/');
        if (slash >= 0) {
            name = name.substring(slash + 1);
        }
        name = name.replaceAll("[^A-Za-z0-9 ._-]", "_").trim();
        while (name.startsWith(".")) {
            name = name.substring(1);
        }
        if (name.isEmpty() || name.length() > 120) {
            return null;
        }
        String lower = name.toLowerCase(Locale.ROOT);
        if (!(lower.endsWith(".mp4") || lower.endsWith(".mkv")
                || lower.endsWith(".png"))) {
            return null;
        }
        return lower.length() > 4 ? name : null;
    }

    static String mimeFor(String name) {
        String lower = name.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".png")) {
            return "image/png";
        }
        if (lower.endsWith(".mkv")) {
            return "video/x-matroska";
        }
        return "video/mp4";
    }

    private static void closeQuietly(java.io.Closeable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (IOException ignored) {
            // closing down
        }
    }

    // ---- notification ----

    private void createChannel() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        NotificationChannel channel = new NotificationChannel(CHANNEL_ID,
                "Fragloop Mobile", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Receiving clips from your PC");
        manager.createNotificationChannel(channel);
    }

    private Notification buildNotification() {
        String peer = prefs.getString(KEY_PEER, "");
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pending = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle("Fragloop Mobile")
                .setContentIntent(pending)
                .setOngoing(true);
        Transfer transfer = activeTransfer;
        if (transfer != null) {
            int percent = transfer.percent();
            builder.setContentText("Receiving " + transfer.name + " - "
                            + percent + "%")
                    .setProgress(100, percent, false);
        } else {
            String text = (peer != null && !peer.isEmpty())
                    ? "Paired with " + peer + " - ready to receive"
                    : "Waiting for pairing - code "
                            + prefs.getString(KEY_CODE, "");
            builder.setContentText(text);
        }
        return builder.build();
    }

    private void updateNotification() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.notify(NOTIFICATION_ID, buildNotification());
    }
}
