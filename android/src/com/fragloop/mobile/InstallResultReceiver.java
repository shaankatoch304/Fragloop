package com.fragloop.mobile;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.widget.Toast;

/** Receives the result of PackageInstaller session commits. */
public class InstallResultReceiver extends BroadcastReceiver {
    public static final String ACTION_INSTALL_RESULT =
            "com.fragloop.mobile.INSTALL_RESULT";

    @Override
    @SuppressWarnings("deprecation")
    public void onReceive(Context context, Intent intent) {
        if (intent == null) {
            return;
        }
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS,
                PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = (Intent) intent.getParcelableExtra(
                    Intent.EXTRA_INTENT);
            if (confirm != null) {
                confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                try {
                    context.startActivity(confirm);
                } catch (Exception e) {
                    Toast.makeText(context,
                            "Could not open the update installer",
                            Toast.LENGTH_LONG).show();
                }
            }
        } else if (status == PackageInstaller.STATUS_SUCCESS) {
            Toast.makeText(context, "Fragloop Mobile updated",
                    Toast.LENGTH_LONG).show();
        } else {
            String message = intent.getStringExtra(
                    PackageInstaller.EXTRA_STATUS_MESSAGE);
            String text = "Update failed"
                    + (message == null || message.isEmpty()
                    ? "" : ": " + message);
            Toast.makeText(context, text, Toast.LENGTH_LONG).show();
        }
    }
}
