package com.fragloop.mobile;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.Uri;
import android.provider.MediaStore;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

/**
 * History of files received from the PC.
 *
 * Entries only point at the MediaStore item that is already in the phone's
 * gallery, so the list and the gallery share one copy of every clip.
 */
final class HistoryStore {
    static final String KEY_HISTORY = "history";
    static final int MAX_ITEMS = 60;

    private static final Object LOCK = new Object();

    static final class Item {
        final String name;
        final String uri;
        final String kind;
        final long size;
        final long time;

        Item(String name, String uri, String kind, long size, long time) {
            this.name = name;
            this.uri = uri;
            this.kind = kind;
            this.size = size;
            this.time = time;
        }

        boolean isImage() {
            return "image".equals(kind);
        }
    }

    private HistoryStore() {
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(ReceiverService.PREFS,
                Context.MODE_PRIVATE);
    }

    static List<Item> load(Context context) {
        synchronized (LOCK) {
            SharedPreferences sp = prefs(context);
            if (!sp.contains(KEY_HISTORY)) {
                // First run after installing over an older build: adopt files
                // already saved to the Fragloop gallery folders.
                List<Item> seeded = seedFromGallery(context);
                write(sp, seeded);
                return seeded;
            }
            return parse(sp.getString(KEY_HISTORY, ""));
        }
    }

    static Item findByName(Context context, String name, String kind) {
        for (Item item : load(context)) {
            if (item.name.equals(name) && item.kind.equals(kind)) {
                return item;
            }
        }
        return null;
    }

    static void record(Context context, String name, String uri, String kind,
                       long size, long time) {
        synchronized (LOCK) {
            List<Item> items = load(context);
            List<Item> kept = new ArrayList<>();
            kept.add(new Item(name, uri, kind, size, time));
            for (Item item : items) {
                if (item.name.equals(name) && item.kind.equals(kind)) {
                    continue; // replaced: the old gallery copy is deleted
                }
                if (item.uri.equals(uri)) {
                    continue;
                }
                kept.add(item);
            }
            if (kept.size() > MAX_ITEMS) {
                kept = new ArrayList<>(kept.subList(0, MAX_ITEMS));
            }
            write(prefs(context), kept);
        }
    }

    static void remove(Context context, String uri) {
        synchronized (LOCK) {
            List<Item> items = load(context);
            List<Item> kept = new ArrayList<>();
            for (Item item : items) {
                if (!item.uri.equals(uri)) {
                    kept.add(item);
                }
            }
            write(prefs(context), kept);
        }
    }

    private static List<Item> parse(String raw) {
        List<Item> items = new ArrayList<>();
        if (raw == null || raw.isEmpty()) {
            return items;
        }
        try {
            JSONArray array = new JSONArray(raw);
            for (int i = 0; i < array.length(); i++) {
                JSONObject obj = array.optJSONObject(i);
                if (obj == null) {
                    continue;
                }
                String name = obj.optString("name", "");
                String uri = obj.optString("uri", "");
                String kind = obj.optString("kind", "video");
                if (name.isEmpty() || uri.isEmpty()) {
                    continue;
                }
                items.add(new Item(name, uri, kind,
                        obj.optLong("size", 0L), obj.optLong("time", 0L)));
            }
        } catch (Exception ignored) {
            // A corrupt history must not hide new uploads.
        }
        return items;
    }

    private static void write(SharedPreferences sp, List<Item> items) {
        JSONArray array = new JSONArray();
        for (Item item : items) {
            try {
                JSONObject obj = new JSONObject();
                obj.put("name", item.name);
                obj.put("uri", item.uri);
                obj.put("kind", item.kind);
                obj.put("size", item.size);
                obj.put("time", item.time);
                array.put(obj);
            } catch (Exception ignored) {
                // skip an entry that cannot be serialized
            }
        }
        sp.edit().putString(KEY_HISTORY, array.toString()).commit();
    }

    private static List<Item> seedFromGallery(Context context) {
        List<Item> items = new ArrayList<>();
        ContentResolver resolver = context.getContentResolver();
        collect(resolver, MediaStore.Video.Media.EXTERNAL_CONTENT_URI,
                "video", "Movies/Fragloop", items);
        collect(resolver, MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                "image", "Pictures/Fragloop", items);
        Collections.sort(items, new Comparator<Item>() {
            @Override
            public int compare(Item a, Item b) {
                return Long.compare(b.time, a.time);
            }
        });
        if (items.size() > MAX_ITEMS) {
            return new ArrayList<>(items.subList(0, MAX_ITEMS));
        }
        return items;
    }

    private static void collect(ContentResolver resolver, Uri collection,
                                String kind, String folder, List<Item> out) {
        String[] projection = {
                MediaStore.MediaColumns._ID,
                MediaStore.MediaColumns.DISPLAY_NAME,
                MediaStore.MediaColumns.SIZE,
                MediaStore.MediaColumns.DATE_ADDED
        };
        String selection = MediaStore.MediaColumns.RELATIVE_PATH + " LIKE ?";
        String[] args = {folder + "%"};
        Cursor cursor = null;
        try {
            cursor = resolver.query(collection, projection, selection, args,
                    null);
            if (cursor == null) {
                return;
            }
            while (cursor.moveToNext()) {
                long id = cursor.getLong(0);
                String name = cursor.getString(1);
                long size = cursor.getLong(2);
                long added = cursor.getLong(3); // seconds since epoch
                if (name == null || name.isEmpty()) {
                    continue;
                }
                Uri uri = ContentUris.withAppendedId(collection, id);
                out.add(new Item(name, uri.toString(), kind, size,
                        added * 1000L));
            }
        } catch (Exception ignored) {
            // Gallery query is best-effort; files from uploads still list.
        } finally {
            if (cursor != null) {
                try {
                    cursor.close();
                } catch (Exception ignored) {
                    // already closed
                }
            }
        }
    }
}
