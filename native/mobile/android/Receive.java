package org.wechathistory.receive;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;
import java.io.*;

public final class Receive extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (state != null) return;
        if (!Intent.ACTION_SEND.equals(getIntent().getAction())) { finish(); return; }
        boolean text = "text/plain".equals(getIntent().getType());
        Intent dest = new Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType(text ? "text/plain" : "application/zip")
            .putExtra(Intent.EXTRA_TITLE, text ? "聊天记录.txt" : "聊天记录.zip");
        startActivityForResult(dest, 1);
    }
    @Override protected void onActivityResult(int request, int code, Intent data) {
        super.onActivityResult(request,code,data);
        if (request != 1 || code != RESULT_OK || data == null || data.getData()==null) { finish(); return; }
        new Thread(() -> {
            try {
                Uri uri = getIntent().getParcelableExtra(Intent.EXTRA_STREAM);
                String text = getIntent().getStringExtra(Intent.EXTRA_TEXT);
                if (uri != null && !"content".equals(uri.getScheme())) throw new IOException();
                if (uri == null && text == null) throw new IOException();
                try (InputStream in = uri == null ? new ByteArrayInputStream(text.getBytes("UTF-8"))
                                                    : getContentResolver().openInputStream(uri);
                     OutputStream out = getContentResolver().openOutputStream(data.getData(),"wt")) {
                    byte[] bytes = new byte[32768];
                    int n,total=0;
                    while ((n=in.read(bytes))!=-1) {
                        if ((total+=n)>67108864) throw new IOException();
                        out.write(bytes,0,n);
                    }
                }
                done("已保存。传到电脑后在资料中心预览导入。");
            } catch (Exception e) { done("保存失败，请删除不完整文件并检查权限及大小。"); }
        }).start();
    }
    private void done(String text) {
        runOnUiThread(() -> { Toast.makeText(this,text,Toast.LENGTH_LONG).show();finish(); });
    }
}
