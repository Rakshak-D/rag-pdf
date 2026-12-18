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
import org.json.*;


public final class CheckReader extends Instrumentation {
    private boolean rotate;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        rotate=args!=null && "true".equals(args.getString("rotate"));
        start();
    }

    private View find(View v, String prefix) {
        if (prefix == null && v instanceof ImageView && ((ImageView)v).getDrawable() != null) return v;
        if ("input".equals(prefix) && v instanceof EditText) return v;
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

    private void capture(View root,String name) throws Exception {
        waitForIdleSync();
        Bitmap[] bitmap=new Bitmap[1];
        runOnMainSync(()->{
            bitmap[0]=Bitmap.createBitmap(root.getWidth(),root.getHeight(),Bitmap.Config.ARGB_8888);
            root.draw(new Canvas(bitmap[0]));
        });
        try (FileOutputStream out=getTargetContext().openFileOutput(name+".png",0)) {
            bitmap[0].compress(Bitmap.CompressFormat.PNG,100,out);
        }
    }

    private void press(View root,String text) {
        boolean[] found={false};
        runOnMainSync(()->{
            View button=find(root,text);
            if (button!=null && button.isEnabled()) found[0]=button.performClick();
        });
        if (!found[0]) throw new AssertionError("Missing button "+text);
        waitForIdleSync();
    }

    private void offlineContracts(Context context,String id) throws Exception {
        SharedPreferences slot=context.getSharedPreferences("contract",0);
        Answers.save(slot,"Gemini","model","synthetic-only");
        Answers.Transport mock=(provider,key,route,body)->{
            if (!provider.equals("Gemini") || !key.equals("synthetic-only") ||
                !body.getString("model").equals("model")) throw new AssertionError("provider slot");
            if (route.equals("embeddings")) {
                JSONArray inputs=body.getJSONArray("input"), rows=new JSONArray();
                for (int i=0;i<inputs.length();i++) {
                    boolean match=i>0 && inputs.getString(i).contains("Quartz");
                    JSONObject row=new JSONObject().put("embedding",new JSONArray(match?"[1,0]":"[0,1]"));
                    if (i>0) row.put("index",i);
                    rows.put(row);
                }
                return new JSONObject().put("data",rows);
            }
            if (!route.equals("chat/completions") || body.getInt("max_tokens")!=512)
                throw new AssertionError("answer request");
            Object content=body.getJSONArray("messages").getJSONObject(1).get("content");
            boolean vision=content instanceof JSONArray;
            if (vision && !((JSONArray)content).getJSONObject(1).getJSONObject("image_url")
                    .getString("url").startsWith("data:image/png;base64,")) throw new AssertionError("image");
            if (!vision && !content.toString().contains("Quartz")) throw new AssertionError("passage");
            JSONObject message=new JSONObject().put("content",vision?"picture":"passage");
            return new JSONObject().put("choices",new JSONArray().put(new JSONObject().put("message",message)));
        };
        try (android.database.sqlite.SQLiteDatabase db=context.openOrCreateDatabase("library.db",0,null);
             Vectors active=new Vectors(context.getFilesDir(),slot,false,mock);
             Vectors failed=new Vectors(context.getFilesDir(),slot,false,(p,k,r,b)->{throw new Answers.Failure(429);})) {
            active.build(db,id,()->false,n->{});
            try {
                failed.build(db,id,()->false,n->{});
                throw new AssertionError("quota");
            } catch (Answers.Failure expected) { }
            long pid=active.rank(db,id,"Quartz",java.util.List.of()).get(0);
            try (android.database.Cursor c=db.rawQuery("SELECT page FROM passages WHERE rowid=?",new String[]{""+pid})) {
                if (!c.moveToFirst() || c.getInt(0)!=1) throw new AssertionError("cloud activation");
            }
            if (!"passage".equals(Answers.send(slot,"Gemini","What?","Quartz",null,mock)) ||
                !"picture".equals(Answers.send(slot,"Gemini","What?","",new byte[]{1},mock)))
                throw new AssertionError("answer mock");
            try {
                Answers.send(slot,"Gemini","What?","Quartz",null,(p,k,r,b)->{throw new EOFException();});
                throw new AssertionError("network interruption");
            } catch (EOFException expected) { }
        } finally { slot.edit().clear().apply(); }
    }

    private void share(Context context,File sample) throws Exception {
        ContentResolver resolver=context.getContentResolver();
        ContentValues item=new ContentValues();
        item.put("_display_name","RAG-PDF share fixture.pdf");
        item.put("mime_type","application/pdf");
        Uri uri=resolver.insert(android.provider.MediaStore.Downloads.EXTERNAL_CONTENT_URI,item);
        if (uri==null) throw new AssertionError("fixture URI");
        try {
            try (InputStream input=new FileInputStream(sample); OutputStream output=resolver.openOutputStream(uri)) {
                input.transferTo(output);
            }
            Intent intent=new Intent(context,Reader.class).setAction(Intent.ACTION_SEND).setType("application/pdf")
                .putExtra(Intent.EXTRA_STREAM,uri)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK|Intent.FLAG_GRANT_READ_URI_PERMISSION);
            intent.setClipData(ClipData.newRawUri("Fixture",uri));
            Reader shared=(Reader)startActivitySync(intent);
            waitForIdleSync();
            boolean[] confirmed={false};
            runOnMainSync(()->{
                for (View window:android.view.inspector.WindowInspector.getGlobalWindowViews()) {
                    Button positive=window.findViewById(android.R.id.button1);
                    if (positive!=null && "Import".contentEquals(positive.getText())) {
                        positive.performClick();
                        confirmed[0]=true;
                    }
                }
            });
            if (!confirmed[0]) throw new AssertionError("share dialog");
            View root=shared.getWindow().getDecorView();
            for (int i=0;i<60 && find(root,null)==null;i++) Thread.sleep(100);
            if (find(root,null)==null) throw new AssertionError("share import");
        } finally { resolver.delete(uri,null,null); }
    }

    private void savePassage(View root) {
        press(root,"Save");
        boolean[] saved={false};
        runOnMainSync(()->{
            for (View window:android.view.inspector.WindowInspector.getGlobalWindowViews()) {
                Button positive=window.findViewById(android.R.id.button1);
                EditText input=(EditText)find(window,"input");
                if (positive!=null && input!=null) {
                    input.setText("What was the measured power?");
                    positive.performClick();
                    saved[0]=true;
                }
            }
        });
        waitForIdleSync();
        if (!saved[0]) throw new AssertionError("missing save dialog");
        if (find(root,"Saved")==null) throw new AssertionError("passage save");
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
                    page.getCanvas().drawText(n==1 ? "Voyager "+System.nanoTime() : "Quartz sensor measured 184 W.",50,100,paint);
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
            boolean restart=prefs.contains("previous");
            if (restart && !"fixture-only".equals(Answers.secret(prefs,"OpenAI"))) throw new AssertionError("restart decrypt");
            prefs.edit().clear().commit();
            Answers.save(prefs,"test","fixture-only");
            if (prefs.getAll().toString().contains("fixture-only")) throw new AssertionError("plaintext");
            if (!"fixture-only".equals(Answers.secret(prefs,"OpenAI"))) throw new AssertionError("decrypt");
            try {
                Answers.secret(prefs,"Groq");
                throw new AssertionError("provider mismatch");
            } catch (IOException expected) { }
            prefs.edit().putBoolean("previous",true).commit();
            runOnMainSync(()->reader.matches("quartz",false));
            capture(root,"results");
            savePassage(root);
            press(root,"Back to PDF");
            press(root,"Library");
            press(root,"Notebook");
            capture(root,"notebook");
            press(root,"Study");
            capture(root,"study");
            press(root,"Reveal passage");
            Thread.sleep(220);
            capture(root,"revealed");
            press(root,"sample.pdf");
            if (context.getSharedPreferences("reader",0).getInt(id,-1)!=1) throw new AssertionError("saved page");
            press(root,"Study");
            press(root,"Notebook");
            press(root,"Library");
            long many=System.nanoTime();
            PdfDocument pages=new PdfDocument();
            try (FileOutputStream out=new FileOutputStream(file)) {
                for (int n=1;n<=100;n++) {
                    PdfDocument.Page page=pages.startPage(new PdfDocument.PageInfo.Builder(360,550,n).create());
                    page.getCanvas().drawText(n==1?"Control sensor measured 162 W.":"Test page "+n+" "+many,50,100,new Paint());
                    pages.finishPage(page);
                }
                pages.writeTo(out);
            } finally { pages.close(); }
            File other=new File(context.getCacheDir(),"Lab.pdf");
            if (!file.renameTo(other)) throw new IOException("fixture rename");
            String lab=reader.ingest(Uri.fromFile(other),progress[0]);
            long manyMs=(System.nanoTime()-many)/1000000;
            runOnMainSync(()->{
                reader.open(lab,0,"");
                reader.matches("Control",false);
            });
            savePassage(root);
            press(root,"Back to PDF");
            press(root,"Library");
            press(root,"Notebook");
            press(root,"Compare");
            press(root,"Lab.pdf");
            press(root,"sample.pdf");
            capture(root,"compare");
            press(root,"sample.pdf");
            press(root,"Compare");
            press(root,"sample.pdf");
            offlineContracts(context,id);
            String semantic="not installed";
            if (new File(context.getFilesDir(),"mini.onnx").isFile()) {
                long begin=System.nanoTime();
                try (android.database.sqlite.SQLiteDatabase db=context.openOrCreateDatabase("library.db",0,null);
                     Vectors vectors=new Vectors(context.getFilesDir(),null,false)) {
                    vectors.build(db,id,()->false,n->{});
                    long built=System.nanoTime();
                    long modelPss=android.os.Debug.getPss();
                    long cancellation=System.nanoTime();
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
                    semantic="load+build "+(built-begin)/1000000+" ms, cancel+rank "+(queried-cancellation)/1000000+" ms, loaded PSS "+modelPss+" KiB";
                }
            }
            ActivityMonitor monitor=addMonitor(Reader.class.getName(),null,false);
            if (rotate) runOnMainSync(()->reader.setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE));
            else runOnMainSync(reader::recreate);
            Activity landscape=waitForMonitorWithTimeout(monitor,5000);
            removeMonitor(monitor);
            if (landscape==null) throw new AssertionError("rotation");
            View rotated=landscape.getWindow().getDecorView();
            for (int i=0;i<50 && find(rotated,null)==null;i++) Thread.sleep(100);
            if (find(rotated,null)==null || !"PDF page 2".contentEquals(find(rotated,null).getContentDescription()))
                throw new AssertionError("lost source after rotation");
            capture(rotated,rotate?"landscape":"recreated");
            share(context,other);
            report.putString("stream","PASS share, Compare, "+(rotate?"rotation":"activity recreation")+", mocked text/image/embedding, quota, disconnect, Notebook, Study, 100 pages "+manyMs+" ms, previous key recovered "+restart+", import, deduplication, FTS, highlight geometry, zoom, key storage, corrupt PDF. Import "+(indexed-start)/1000000+" ms. MiniLM "+semantic);
            finish(Activity.RESULT_OK,report);
        } catch (Throwable t) {
            report.putString("stream","FAIL " + t);
            finish(Activity.RESULT_CANCELED,report);
        }
    }
}
