package app.ragpdf;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.pdf.PdfDocument;
import android.net.Uri;
import android.os.Bundle;
import android.view.*;
import android.widget.*;
import java.io.*;

public final class CheckReader extends Instrumentation {
    @Override public void onCreate(Bundle args) { super.onCreate(args); start(); }

    private View find(View v, String prefix) {
        if (prefix == null && v instanceof ImageView && ((ImageView)v).getDrawable() != null) return v;
        if (prefix != null && v instanceof Button && ((Button)v).getText().toString().startsWith(prefix)) return v;
        if (v instanceof ViewGroup) {
            ViewGroup g = (ViewGroup)v;
            for (int i=0;i<g.getChildCount();i++) {
                View hit = find(g.getChildAt(i),prefix);
                if (hit != null) return hit;
            }
        }
        return null;
    }

    @Override public void onStart() {
        Bundle report = new Bundle();
        try {
            Context context = getTargetContext();
            Reader reader = (Reader) startActivitySync(new Intent(context,Reader.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            File file = new File(context.getCacheDir(),"sample.pdf");
            PdfDocument pdf = new PdfDocument();
            try (FileOutputStream out = new FileOutputStream(file)) {
                for (int n=1;n<=2;n++) {
                    PdfDocument.Page page = pdf.startPage(new PdfDocument.PageInfo.Builder(360,550,n).create());
                    Paint paint = new Paint();
                    paint.setTextSize(16);
                    page.getCanvas().drawText(n==1 ? "Voyager "+System.nanoTime() : "Quartz sensor",50,100,paint);
                    pdf.finishPage(page);
                }
                pdf.writeTo(out);
            } finally { pdf.close(); }
            TextView[] progress = new TextView[1];
            runOnMainSync(() -> progress[0] = new TextView(reader));
            long start=System.nanoTime();
            String id = reader.ingest(Uri.fromFile(file),progress[0]);
            long indexed=System.nanoTime();
            if (!id.equals(reader.ingest(Uri.fromFile(file),progress[0]))) throw new AssertionError("duplicate");
            File bad=new File(context.getCacheDir(),"broken.pdf");
            try (FileOutputStream out = new FileOutputStream(bad)) { out.write(1); }
            try {
                reader.ingest(Uri.fromFile(bad),progress[0]);
                throw new AssertionError("accepted corrupt input");
            } catch (IOException expected) { }
            View root = reader.getWindow().getDecorView();
            runOnMainSync(() -> {
                reader.open(id,0,"");
                reader.matches("quartz",false);
                View source = find(root,"Open p. 2");
                if (source != null) source.performClick();
            });
            Bitmap[] shot = new Bitmap[1];
            boolean[] marked = {false};
            for (int i=0;i<50 && !marked[0];i++) {
                Thread.sleep(100);
                runOnMainSync(() -> {
                    ImageView image = (ImageView)find(root,null);
                    if (image == null || !"PDF page 2".contentEquals(image.getContentDescription())) return;
                    Bitmap bitmap = ((BitmapDrawable)image.getDrawable()).getBitmap();
                    for (int y=260;y<306;y++) for (int x=150;x<400;x++) {
                        int pixel = bitmap.getPixel(x,y);
                        if (Color.green(pixel) > Color.blue(pixel)+30) marked[0]=true;
                    }
                    shot[0]=Bitmap.createBitmap(root.getWidth(),root.getHeight(),Bitmap.Config.ARGB_8888);
                    root.draw(new Canvas(shot[0]));
                });
            }
            if (!marked[0]) throw new AssertionError("missing highlight on second page");
            try (FileOutputStream out = context.openFileOutput("reader.png",0)) {
                shot[0].compress(Bitmap.CompressFormat.PNG,100,out);
            }
            float[] scales = new float[3];
            runOnMainSync(() -> {
                ImageView image = (ImageView)find(root,null);
                float[] values = new float[9];
                for (int i=0;i<3;i++) {
                    image.getImageMatrix().getValues(values);
                    scales[i]=values[Matrix.MSCALE_X];
                    RectF crop=((PageImage)image).visiblePage();
                    if (crop==null || (i==1 && crop.width()>=1 && crop.height()>=1)) throw new AssertionError("crop");
                    if (i<2) image.performClick();
                }
            });
            if (scales[1] <= scales[0] || Math.abs(scales[2]-scales[0]) > 0.001f)
                throw new AssertionError("zoom did not reset");
            SharedPreferences prefs = context.getSharedPreferences("test",0);
            Answers.save(prefs,"test","fixture-only");
            if (prefs.getAll().toString().contains("fixture-only")) throw new AssertionError("plaintext");
            if (!"fixture-only".equals(Answers.secret(prefs))) throw new AssertionError("decrypt");
            prefs.edit().clear().apply();
            String semantic="not installed";
            if (new File(context.getFilesDir(),"mini.onnx").isFile()) {
                long begin=System.nanoTime();
                try (android.database.sqlite.SQLiteDatabase db=context.openOrCreateDatabase("library.db",0,null);
                     Vectors vectors=new Vectors(context.getFilesDir(),null,false)) {
                    vectors.build(db,id,()->false,n->{});
                    long built=System.nanoTime();
                    try {
                        vectors.build(db,id,()->true,n->{});
                        throw new AssertionError("cancellation");
                    } catch (InterruptedException expected) { }
                    java.util.List<Long> ids = vectors.rank(db,id,"crystal detector",java.util.List.of());
                    long queried=System.nanoTime();
                    try (android.database.Cursor c=db.rawQuery("SELECT page FROM passages WHERE book=? AND rowid=?",
                            new String[]{id,ids.get(0).toString()})) {
                        if (!c.moveToFirst() || c.getInt(0)!=1) throw new AssertionError("semantic miss");
                    }
                    if (!vectors.rank(db,id,"quartz",java.util.List.of(ids.get(0))).get(0).equals(ids.get(0)))
                        throw new AssertionError("hybrid miss");
                    semantic="load+build "+(built-begin)/1000000+" ms, cancel+rank "+(queried-built)/1000000+" ms";
                }
            }
            report.putString("stream","PASS import, deduplication, FTS, highlight geometry, zoom, key storage, corrupt PDF. Import "+(indexed-start)/1000000+" ms. MiniLM "+semantic);
            finish(Activity.RESULT_OK,report);
        } catch (Throwable t) {
            report.putString("stream","FAIL " + t);
            finish(Activity.RESULT_CANCELED,report);
        }
    }
}
