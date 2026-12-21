package app.ragpdf;

import android.app.Service;
import android.content.*;
import android.graphics.*;
import android.graphics.pdf.PdfRenderer;
import android.graphics.pdf.content.PdfPageTextContent;
import android.os.*;
import java.io.*;
import java.nio.ByteBuffer;
import java.util.concurrent.*;

/** The parser sees only one read-only descriptor. It has no app UID, network or library access. */
public final class PdfWorker extends Service {
    private static final int READ = IBinder.FIRST_CALL_TRANSACTION;
    private static final int END = 0x52414731;
    private static final int MAX_BYTES = 24 * 1024 * 1024;

    @Override public IBinder onBind(Intent intent) {
        return new Binder() {
            @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                    throws RemoteException {
                if (code != READ) return super.onTransact(code,data,reply,flags);
                ParcelFileDescriptor pdf = data.readFileDescriptor();
                ParcelFileDescriptor pipe = data.readFileDescriptor();
                int index = data.readInt();
                String requested = data.readString();
                boolean cover = data.readInt()!=0;
                new Thread(() -> {
                    Handler handler = new Handler(Looper.getMainLooper());
                    Runnable abort = () -> android.os.Process.killProcess(android.os.Process.myPid());
                    handler.postDelayed(abort,index<0 ? 120000 : 20000);
                    try (DataOutputStream out = new DataOutputStream(new BufferedOutputStream(
                             new ParcelFileDescriptor.AutoCloseOutputStream(pipe)));
                         ParcelFileDescriptor input = pdf;
                         PdfRenderer reader = new PdfRenderer(input)) {
                        int count = reader.getPageCount();
                        if (count < 1 || count > 500) throw new IOException();
                        out.writeInt(count);
                        boolean legacy=Build.VERSION.SDK_INT<35;
                        String boxes=requested==null || (requested.startsWith("match:") && !Evidence.precise(requested.substring(6)))?"":requested;
                        if (index<0) {
                            if (legacy) LegacyText.extract(input,reader,out);
                            else extract(reader,out);
                        } else {
                            if (legacy && boxes.startsWith("match:"))
                                boxesForPage(reader,input,index,boxes,cover,out);
                            else try (PdfRenderer.Page p=reader.openPage(index)) { draw(p,boxes,cover,out); }
                        }
                        out.writeInt(END);
                    } catch (Exception ignored) {
                        // The receiver treats truncated frames as a failed operation.
                    } finally { handler.removeCallbacks(abort); }
                }).start();
                return true;
            }
        };
    }

    private static void boxesForPage(PdfRenderer reader,ParcelFileDescriptor pdf,int index,String match,
                                     boolean cover,DataOutputStream out) throws IOException {
        try (PdfRenderer.Page p=reader.openPage(index)) {
            draw(p,LegacyText.find(pdf,p,match.substring(6)),cover,out);
        }
    }

    static void passage(DataOutputStream out,String text,String boxes) throws IOException {
        out.writeBoolean(true);
        out.writeUTF(text);
        out.writeUTF(boxes);
        if (out.size()>MAX_BYTES) throw new IOException();
    }

    private static void extract(PdfRenderer renderer, DataOutputStream out) throws IOException {
        if (Build.VERSION.SDK_INT < 35) throw new IOException("Native PDF text requires API 35");
        for (int i=0;i<renderer.getPageCount();i++) {
            try (PdfRenderer.Page p = renderer.openPage(i)) {
                for (PdfPageTextContent block : p.getTextContents()) {
                    String text = block.getText().trim();
                    if (text.isEmpty()) continue;
                    StringBuilder boxes = new StringBuilder();
                    for (RectF r : block.getBounds()) {
                        boxes.append(r.left+" "+r.top+" "+r.right+" "+r.bottom+";");
                        if (boxes.length()>12000) { boxes.setLength(0); break; }
                    }
                    for (int start=0;start<text.length();start+=3000) {
                        passage(out,text.substring(start,Math.min(start+3000,text.length())),boxes.toString());
                    }
                }
            }
            out.writeBoolean(false);
        }
    }

    private static void draw(PdfRenderer.Page p,String boxes,boolean cover,DataOutputStream out) throws IOException {
        // The pipe requires a second pixel buffer in both processes.
        int edge=Runtime.getRuntime().maxMemory()<192L*1024*1024?1536:2048;
        float scale = Math.min(3f,(cover?300f:edge)/Math.max(p.getWidth(),p.getHeight()));
        int width = Math.max(1,Math.round(p.getWidth()*scale));
        int height = Math.max(1,Math.round(p.getHeight()*scale));
        Bitmap bitmap = Bitmap.createBitmap(width,height,Bitmap.Config.ARGB_8888);
        bitmap.eraseColor(Color.WHITE);
        p.render(bitmap,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
        Canvas canvas = new Canvas(bitmap);
        Paint paint = new Paint();
        paint.setColor(0x80d9f04a);
        canvas.scale(scale,scale);
        float focus=-1;
        if (boxes.startsWith("view:")) {
            String[] parts=boxes.substring(5).split(" ");
            focus=(Float.parseFloat(parts[1])+Float.parseFloat(parts[3]))/2;
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(3);
            canvas.drawRect(Float.parseFloat(parts[0])*width/scale,Float.parseFloat(parts[1])*height/scale,
                Float.parseFloat(parts[2])*width/scale,Float.parseFloat(parts[3])*height/scale,paint);
        } else if (Build.VERSION.SDK_INT>=35 && boxes.startsWith("match:")) {
            var hits=p.searchText(boxes.substring(6));
            if (hits.size()==1) for (android.graphics.pdf.models.PageMatchBounds match : hits)
                for (RectF r : match.getBounds()) {
                    if (focus<0) focus=r.centerY()/p.getHeight();
                    canvas.drawRect(r,paint);
                }
        } else if (!boxes.isEmpty()) for (String box: boxes.split(";")) {
            String[] n = box.split(" ");
            if (focus<0) focus=Float.parseFloat(n[1])/p.getHeight();
            canvas.drawRect(Float.parseFloat(n[0]),Float.parseFloat(n[1]),Float.parseFloat(n[2]),Float.parseFloat(n[3]),paint);
        }
        ByteBuffer pixels = ByteBuffer.allocate(bitmap.getByteCount());
        bitmap.copyPixelsToBuffer(pixels);
        out.writeInt(width);
        out.writeInt(height);
        out.write(pixels.array());
        out.writeFloat(focus);
    }

    interface Sink {
        void read(DataInputStream stream,int count) throws IOException;
    }

    static Bitmap bitmap(DataInputStream in) throws IOException {
        int w = in.readInt(), h = in.readInt();
        if (w<1 || h<1 || w>2048 || h>2048) throw new IOException();
        Bitmap b = Bitmap.createBitmap(w,h,Bitmap.Config.ARGB_8888);
        byte[] pixels = new byte[b.getByteCount()];
        in.readFully(pixels);
        b.copyPixelsFromBuffer(ByteBuffer.wrap(pixels));
        return b;
    }

    static void read(Context context,File file,int index,String boxes,Sink sink) throws Exception {
        read(context,file,index,boxes,false,sink);
    }

    static void read(Context context,File file,int index,String boxes,boolean cover,Sink sink) throws Exception {
        CompletableFuture<IBinder> ready = new CompletableFuture<>();
        ServiceConnection connection = new ServiceConnection() {
            public void onServiceConnected(ComponentName name,IBinder service) { ready.complete(service); }
            public void onServiceDisconnected(ComponentName name) { ready.completeExceptionally(new IOException()); }
        };
        if (!context.bindService(new Intent(context,PdfWorker.class),connection,Context.BIND_AUTO_CREATE))
            throw new IOException();
        try {
            IBinder binder = ready.get(12,TimeUnit.SECONDS);
            ParcelFileDescriptor[] pair = ParcelFileDescriptor.createPipe();
            try (DataInputStream in = new DataInputStream(new BufferedInputStream(
                    new ParcelFileDescriptor.AutoCloseInputStream(pair[0])))) {
                try (ParcelFileDescriptor write = pair[1];
                     ParcelFileDescriptor pdf = ParcelFileDescriptor.open(file,ParcelFileDescriptor.MODE_READ_ONLY)) {
                    Parcel args = Parcel.obtain(binder);
                    try {
                        args.writeFileDescriptor(pdf.getFileDescriptor());
                        args.writeFileDescriptor(write.getFileDescriptor());
                        args.writeInt(index);
                        args.writeString(boxes);
                        args.writeInt(cover?1:0);
                        if (!binder.transact(READ,args,null,IBinder.FLAG_ONEWAY)) throw new IOException();
                    } finally { args.recycle(); }
                }
                int count = in.readInt();
                if (count<1 || count>500 || index>=count) throw new IOException();
                sink.read(in,count);
                if (in.readInt()!=END) throw new IOException();
            }
        } finally { context.unbindService(connection); }
    }
}
