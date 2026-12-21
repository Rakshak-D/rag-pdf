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
    private boolean rotate,visual,paper;
    private String chat;
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        chat=args==null?null:args.getString("chat");
        rotate=args!=null && "true".equals(args.getString("rotate"));
        paper=args!=null && "true".equals(args.getString("paper"));
        visual=args!=null && "true".equals(args.getString("visual"));
        start();
    }

    private View find(View v, String prefix) {
        if (prefix == null && v instanceof PageImage && ((ImageView)v).getDrawable() != null) return v;
        if ("input".equals(prefix) && v instanceof EditText) return v;
        if (prefix != null && v instanceof Button &&
            (((Button)v).getText().toString().startsWith(prefix) || (v.getContentDescription()!=null &&
                v.getContentDescription().toString().startsWith(prefix)))) return v;
        if (v instanceof ViewGroup) {
            ViewGroup g = (ViewGroup)v;
            for (int i=0;i<g.getChildCount();i++) {
                View hit = find(g.getChildAt(i),prefix);
                if (hit != null) return hit;
            }
        }
        return null;
    }

    // Exercise the real two-pointer detector, independent of the accessibility zoom action.
    private void pinch(PageImage image) {
        MotionEvent.PointerProperties[] props=new MotionEvent.PointerProperties[2];
        MotionEvent.PointerCoords[] points=new MotionEvent.PointerCoords[2];
        for (int i=0;i<2;i++) {
            props[i]=new MotionEvent.PointerProperties();
            props[i].id=i;
            props[i].toolType=MotionEvent.TOOL_TYPE_FINGER;
            points[i]=new MotionEvent.PointerCoords();
            points[i].pressure=1;
            points[i].y=image.getHeight()/2f;
        }
        long time=android.os.SystemClock.uptimeMillis();
        int index=1<<MotionEvent.ACTION_POINTER_INDEX_SHIFT;
        int[] steps={MotionEvent.ACTION_DOWN,MotionEvent.ACTION_POINTER_DOWN|index,
            MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,
            MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,
            MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,MotionEvent.ACTION_MOVE,
            MotionEvent.ACTION_POINTER_UP|index,MotionEvent.ACTION_UP};
        for (int i=0;i<steps.length;i++) {
            float x=image.getWidth()*(.29f-.023f*Math.min(10,i));
            points[0].x=x;
            points[1].x=image.getWidth()-x;
            MotionEvent event=MotionEvent.obtain(time,time+16L*i,steps[i],i==0 || i==steps.length-1?1:2,
                props,points,0,0,1,1,0,0,InputDevice.SOURCE_TOUCHSCREEN,0);
            image.dispatchTouchEvent(event);
            event.recycle();
        }
        if (image.visiblePage().width()>=.99f) throw new AssertionError("pinch zoom "+image.visiblePage()+" in "+image.getWidth());
        image.performClick();
    }

    private EditText dialogInput(View root) {
        for (View window:android.view.inspector.WindowInspector.getGlobalWindowViews()) {
            if (window==root) continue;
            View field=find(window,"input");
            if (field!=null) return (EditText)field;
        }
        return null;
    }

    private void checkPageText(View root) {
        press(root,"Page text");
        waitForIdleSync();
        boolean[] read={false};
        runOnMainSync(()->{
            for (View window:android.view.inspector.WindowInspector.getGlobalWindowViews()) {
                java.util.ArrayList<View> hits=new java.util.ArrayList<>();
                window.findViewsWithText(hits,"Quartz",View.FIND_VIEWS_WITH_TEXT);
                if (!hits.isEmpty() && ((TextView)hits.get(0)).isTextSelectable()) {
                    read[0]=true;
                    find(window,"Close").performClick();
                    return;
                }
            }
        });
        if (!read[0]) throw new AssertionError("missing selectable page text");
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
            if (!"passage".equals(ChatJourney.contract(slot,"Gemini","What?","Quartz",null,mock)) ||
                !"picture".equals(ChatJourney.contract(slot,"Gemini","What?","",new byte[]{1},mock)))
                throw new AssertionError("answer mock");
            try {
                ChatJourney.contract(slot,"Gemini","What?","Quartz",null,(p,k,r,b)->{throw new EOFException();});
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
            if (chat!=null) {
                new ChatJourney(this,reader).run(chat);
                report.putString("stream","PASS chat "+chat);
                finish(Activity.RESULT_OK,report);
                return;
            }
            if (visual) {
                TextView[] sink=new TextView[1];
                runOnMainSync(()->sink[0]=new TextView(reader));
                FieldNotes.prepare(reader,sink[0]);
                report.putString("stream","Synthetic survey fixtures prepared");
                finish(Activity.RESULT_OK,report);
                return;
            }
            if (paper) {
                File paperFile=new File(context.getFilesDir(),"paper.pdf");
                TextView[] status=new TextView[1];
                runOnMainSync(()->status[0]=new TextView(reader));
                long started=System.nanoTime();
                String key=reader.ingest(Uri.fromFile(paperFile),status[0]);
                long elapsed=(System.nanoTime()-started)/1000000;
                View root=reader.getWindow().getDecorView();
                runOnMainSync(()->{
                    reader.open(key,0,"");
                    reader.matches("Attention",true);
                });
                Thread.sleep(900);
                capture(root,"paper-search");
                PdfWorker.read(context,paperFile,0,"match:Attention",(in,count)->{
                    Bitmap page=PdfWorker.bitmap(in);
                    float focus=in.readFloat();
                    if (count!=15 || !(focus>0 && focus<1)) throw new AssertionError("paper match");
                    page.recycle();
                });
                runOnMainSync(()->reader.open(key,0,"match:Attention"));
                Thread.sleep(1600);
                capture(root,"paper-reader");
                report.putString("stream","PASS 15-page paper, first page match, ingest "+elapsed+" ms");
                finish(Activity.RESULT_OK,report);
                return;
            }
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
                reader.matches("quartz",true);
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
                    if (image.getImageAlpha()!=255) return;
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
            checkPageText(root);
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
                pinch((PageImage)image);
            });
            if (scales[1] <= scales[0] || Math.abs(scales[2]-scales[0]) > 0.001f)
                throw new AssertionError("zoom did not reset");
            SharedPreferences prefs = context.getSharedPreferences("test",0);
            boolean restart=prefs.contains("previous");
            if (restart && !"fixture-only".equals(Answers.secret(prefs,"OpenAI"))) throw new AssertionError("restart decrypt");
            if (prefs.contains("profilesTested") && !"gemini-test".equals(Answers.stored(prefs,"Gemini")))
                throw new AssertionError("inactive key after restart");
            prefs.edit().clear().commit();
            Answers.save(prefs,"test","fixture-only");
            if (prefs.getAll().toString().contains("fixture-only")) throw new AssertionError("plaintext");
            if (!"fixture-only".equals(Answers.secret(prefs,"OpenAI"))) throw new AssertionError("decrypt");
            try {
                Answers.secret(prefs,"Groq");
                throw new AssertionError("provider mismatch");
            } catch (IOException expected) { }
            Answers.save(prefs,"xAI","grok","synthetic-xai");
            Answers.save(prefs,"Gemini","flash","gemini-test");
            Answers.save(prefs,"xAI","grok2","");
            if (!"synthetic-xai".equals(Answers.secret(prefs,"xAI")) ||
                !"flash".equals(Answers.model(prefs,"Gemini"))) throw new AssertionError("provider switch");
            Answers.save(prefs,"xAI","grok2","replacement");
            Answers.remove(prefs,"xAI");
            if (Answers.saved(prefs,"xAI") || !Answers.saved(prefs,"Gemini") ||
                prefs.getAll().toString().contains("gemini-test")) throw new AssertionError("profile removal");
            Answers.save(prefs,"OpenAI","test","");
            prefs.edit().putBoolean("previous",true).putBoolean("profilesTested",true).commit();
            runOnMainSync(()->reader.matches("quartz",true));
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
                reader.matches("Control",true);
            });
            savePassage(root);
            press(root,"Back to PDF");
            press(root,"Library");
            press(root,"Notebook");
            press(root,"Compare passages");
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
            for (int i=0;i<50 && find(root,null)==null;i++) Thread.sleep(100);
            if (find(root,null)==null) throw new AssertionError("source not ready");
            RectF[] before=new RectF[1];
            runOnMainSync(()->{
                PageImage page=(PageImage)find(root,null);
                page.performClick();
                long now=android.os.SystemClock.uptimeMillis();
                for (int i=0;i<3;i++) {
                    int action=i==0?MotionEvent.ACTION_DOWN:i==1?MotionEvent.ACTION_MOVE:MotionEvent.ACTION_UP;
                    MotionEvent event=MotionEvent.obtain(now,now+i*100,action,500-i*86,800-i*72,0);
                    page.onTouchEvent(event);
                    event.recycle();
                }
                before[0]=page.visiblePage();
            });
            press(root,"Find");
            runOnMainSync(()->dialogInput(root).setText("unsent quartz"));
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
            waitForIdleSync();
            String[] failure={null};
            runOnMainSync(()->{
                Reader activity=(Reader)landscape;
                if (((View)activity.root.getParent()).getPaddingLeft()<activity.dp(activity.gutter))
                    failure[0]="lost gutter";
                RectF after=((PageImage)find(rotated,null)).visiblePage();
                EditText draft=dialogInput(rotated);
                if (after.width()>=.99f || Math.abs(after.centerX()-before[0].centerX())>.025f ||
                        Math.abs(after.centerY()-before[0].centerY())>.025f)
                    failure[0]="viewport "+before[0]+" -> "+after;
                if (draft==null || !"unsent quartz".contentEquals(draft.getText()))
                    failure[0]="search draft lost, "+failure[0];
                if (draft!=null) find(draft.getRootView(),"Close").performClick();
            });
            if (failure[0]!=null) throw new AssertionError(failure[0]);
            capture(rotated,rotate?"landscape":"recreated");
            if (rotate) {
                // A new Share activity follows the device orientation. Let the rotation
                // finish first so we never poll a detached window for the imported page.
                ActivityMonitor portrait=addMonitor(Reader.class.getName(),null,false);
                runOnMainSync(()->landscape.setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT));
                Activity restored=waitForMonitorWithTimeout(portrait,5000);
                removeMonitor(portrait);
                if (restored==null) throw new AssertionError("return to portrait");
                waitForIdleSync();
            }
            share(context,other);
            report.putString("stream","PASS share, Compare, viewport and draft, "+(rotate?"rotation":"activity recreation")+", mocked text/image/embedding, quota, disconnect, Notebook, Study, 100 pages "+manyMs+" ms, previous key recovered "+restart+", import, deduplication, FTS, highlight geometry, selectable text, zoom, pinch, key storage, corrupt PDF. Import "+(indexed-start)/1000000+" ms. MiniLM "+semantic);
            finish(Activity.RESULT_OK,report);
        } catch (Throwable t) {
            report.putString("stream","FAIL " + android.util.Log.getStackTraceString(t));
            finish(Activity.RESULT_CANCELED,report);
        }
    }
}
