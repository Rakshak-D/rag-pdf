package app.ragpdf;

import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.*;
import android.graphics.pdf.PdfRenderer;
import android.graphics.pdf.content.PdfPageTextContent;
import android.net.Uri;
import android.os.*;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;

public final class Reader extends Activity {
    private static final ExecutorService worker = Executors.newSingleThreadExecutor();
    private SQLiteDatabase db;
    private SharedPreferences prefs;
    private LinearLayout root;
    private String doc;
    private int page;
    private int revision;
    private final int ink = 0xff18181b;
    private final int highlight = 0xffd9f04a;

    private int dp(int n) { return Math.round(getResources().getDisplayMetrics().density * n); }

    private LinearLayout column() {
        LinearLayout v = new LinearLayout(this);
        v.setOrientation(LinearLayout.VERTICAL);
        return v;
    }

    private TextView label(LinearLayout parent, String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextColor(ink);
        view.setTextSize(size);
        view.setPadding(dp(6),dp(10),dp(6),dp(10));
        parent.addView(view);
        return view;
    }

    private Button action(LinearLayout parent, String name, Runnable run) {
        Button b = new Button(this);
        b.setText(name);
        b.setAllCaps(false);
        b.setTextColor(ink);
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(0xffefede8));
        b.setOnClickListener(v -> run.run());
        if (parent.getOrientation() == LinearLayout.HORIZONTAL)
            parent.addView(b, new LinearLayout.LayoutParams(0,-2,1));
        else parent.addView(b);
        return b;
    }

    private LinearLayout row() {
        LinearLayout r = new LinearLayout(this);
        root.addView(r);
        return r;
    }

    private LinearLayout list() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout items = column();
        scroll.addView(items);
        root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        return items;
    }

    private void notice(String message) {
        if (!isDestroyed()) Toast.makeText(this,message,Toast.LENGTH_LONG).show();
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("reader", MODE_PRIVATE);
        db = openOrCreateDatabase("library.db",MODE_PRIVATE,null);
        db.execSQL("CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,title TEXT,pages INTEGER)");
        db.execSQL("CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts4(book,page,body,boxes,notindexed=book,notindexed=page,notindexed=boxes,tokenize=unicode61)");
        db.execSQL("CREATE TABLE IF NOT EXISTS answers(book TEXT,question TEXT,answer TEXT,page INTEGER,boxes TEXT)");
        root = column();
        root.setBackgroundColor(Color.WHITE);
        root.setOnApplyWindowInsetsListener((v,insets) -> {
            Insets pad = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
            v.setPadding(pad.left+dp(12),pad.top+dp(8),pad.right+dp(12),pad.bottom+dp(6));
            return insets;
        });
        setContentView(root);
        getOnBackInvokedDispatcher().registerOnBackInvokedCallback(0, () -> {
            if (doc == null) finish(); else library();
        });
        if (state != null && state.getString("id") != null) open(state.getString("id"),state.getInt("page"),"");
        else library();
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        out.putString("id",doc);
        out.putInt("page",page);
        super.onSaveInstanceState(out);
    }

    @Override protected void onDestroy() {
        revision++;
        worker.execute(db::close);
        super.onDestroy();
    }

    private void library() {
        revision++;
        doc = null;
        root.removeAllViews();
        label(root,"RAG-PDF",26).setTypeface(Typeface.SERIF);
        LinearLayout controls = row();
        action(controls,"Import PDF", () -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf"),1))
            .setBackgroundTintList(android.content.res.ColorStateList.valueOf(highlight));
        action(controls,"OpenAI key",this::settings);
        LinearLayout items = list();
        try (Cursor c = db.rawQuery("SELECT id,title,pages FROM books ORDER BY rowid DESC",null)) {
            while (c.moveToNext()) {
                String id = c.getString(0);
                Button b = action(items,c.getString(1)+"  ·  "+c.getInt(2)+" pp.",
                    () -> open(id,prefs.getInt(id,0),""));
                b.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
            }
        }
    }

    private void settings() {
        LinearLayout form = column();
        form.setPadding(dp(20),0,dp(20),0);
        EditText model = new EditText(this);
        model.setHint("Chat model ID");
        model.setText(prefs.getString("model",""));
        form.addView(model);
        EditText key = new EditText(this);
        key.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        key.setHint("API key");
        key.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        form.addView(key);
        label(form,"Ask sends your question and one matching passage to OpenAI. Provider charges may apply.",15);
        new AlertDialog.Builder(this).setTitle("OpenAI").setView(form).setNegativeButton("Cancel",null)
            .setNeutralButton("Remove",(d,w) -> prefs.edit().remove("key").remove("iv").remove("model").apply())
            .setPositiveButton("Save",(d,w) -> {
                String m = model.getText().toString().trim(), k = key.getText().toString().trim();
                if (!m.matches("[A-Za-z0-9._:-]{1,160}") || !k.matches("[!-~]{1,4096}") || m.equals(k)) {
                    notice("Enter a model ID and API key."); return;
                }
                try { Answers.save(prefs,m,k); } catch (Exception e) { notice("Could not protect the key."); }
            }).show();
    }

    @Override protected void onActivityResult(int code,int result,Intent data) {
        super.onActivityResult(code,result,data);
        if (code != 1 || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if (!"content".equals(uri.getScheme())) return;
        root.removeAllViews();
        TextView progress = label(root,"Reading PDF…",18);
        worker.execute(() -> {
            try {
                String id = ingest(uri,progress);
                runOnUiThread(() -> { if (!isDestroyed()) open(id,0,""); });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (!isDestroyed()) { library(); notice("Could not import. Use an unlocked PDF under 64 MB and 500 pages."); }
                });
            }
        });
    }

    private PdfRenderer pdf(String id) throws IOException {
        return new PdfRenderer(ParcelFileDescriptor.open(new File(getFilesDir(), id+".pdf"),ParcelFileDescriptor.MODE_READ_ONLY));
    }

    String ingest(Uri uri,TextView progress) throws Exception {
        String title = "Document";
        if ("content".equals(uri.getScheme())) try (Cursor c = getContentResolver().query(uri,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) title = c.getString(0);
        }
        MessageDigest hash = MessageDigest.getInstance("SHA-256");
        File tmp = new File(getFilesDir(),"import.part");
        try {
            try (InputStream in = getContentResolver().openInputStream(uri); FileOutputStream out = new FileOutputStream(tmp)) {
                byte[] bytes = new byte[65536];
                int total = 0;
                for (int n; (n = in.read(bytes)) != -1;) {
                    if ((total += n) > 64*1024*1024) throw new IOException();
                    hash.update(bytes,0,n);
                    out.write(bytes,0,n);
                }
                out.getFD().sync();
            }
            String id = new java.math.BigInteger(1,hash.digest()).toString(16);
            try (Cursor c = db.rawQuery("SELECT id FROM books WHERE id=?",new String[]{id})) {
                if (c.moveToFirst()) return id;
            }
            File dest = new File(getFilesDir(),id+".pdf");
            if (!tmp.renameTo(dest)) throw new IOException();
            boolean complete = false;
            try (PdfRenderer renderer = pdf(id)) {
                int count = renderer.getPageCount();
                if (count < 1 || count > 500) throw new IOException();
                db.beginTransaction();
                try {
                    for (int i=0;i<count;i++) {
                        String stage = "Indexing page "+(i+1)+" of "+count;
                        runOnUiThread(() -> progress.setText(stage));
                        try (PdfRenderer.Page p = renderer.openPage(i)) {
                            for (PdfPageTextContent block : p.getTextContents()) {
                                String text = block.getText().trim();
                                if (text.isEmpty()) continue;
                                StringBuilder boxes = new StringBuilder();
                                for (RectF r : block.getBounds()) boxes.append(r.left+" "+r.top+" "+r.right+" "+r.bottom+";");
                                db.execSQL("INSERT INTO passages VALUES(?,?,?,?)",new Object[]{id,i,text,boxes.toString()});
                            }
                        }
                    }
                    db.execSQL("INSERT INTO books VALUES(?,?,?)",new Object[]{id,title,count});
                    db.setTransactionSuccessful();
                } finally { db.endTransaction(); }
                complete = true;
            } finally { if (!complete) dest.delete(); }
            return id;
        } finally { tmp.delete(); }
    }

    void open(String id,int index,String boxes) {
        int ticket = ++revision;
        doc = id;
        page = index;
        prefs.edit().putInt(id,index).apply();
        root.removeAllViews();
        LinearLayout bar = row();
        action(bar,"Library",this::library);
        action(bar,"Find",() -> prompt(false));
        action(bar,"Ask",() -> prompt(true));
        action(bar,"History",this::history);
        PageImage image = new PageImage(this);
        image.setContentDescription("PDF page "+(index+1));
        image.setTooltipText("Double-tap or pinch to zoom");
        root.addView(image,new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout nav = row();
        action(nav,"Previous",() -> open(id,index-1,"")).setEnabled(index>0);
        TextView number = label(nav,""+(index+1),16);
        Button next = action(nav,"Next",() -> open(id,index+1,""));
        next.setEnabled(false);
        worker.execute(() -> {
            try (PdfRenderer renderer = pdf(id); PdfRenderer.Page p = renderer.openPage(index)) {
                int count = renderer.getPageCount();
                float scale = Math.min(3f,2048f/Math.max(p.getWidth(),p.getHeight()));
                int width = Math.max(1,Math.round(p.getWidth()*scale));
                int height = Math.max(1,Math.round(p.getHeight()*scale));
                Bitmap bitmap = Bitmap.createBitmap(width,height,Bitmap.Config.ARGB_8888);
                bitmap.eraseColor(Color.WHITE);
                p.render(bitmap,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
                Canvas canvas = new Canvas(bitmap);
                Paint paint = new Paint();
                paint.setColor(0x80d9f04a);
                canvas.scale(scale,scale);
                if (boxes.startsWith("match:")) {
                    for (android.graphics.pdf.models.PageMatchBounds match : p.searchText(boxes.substring(6)))
                        for (RectF r : match.getBounds()) canvas.drawRect(r,paint);
                } else if (!boxes.isEmpty()) for (String box: boxes.split(";")) {
                    String[] n = box.split(" ");
                    canvas.drawRect(Float.parseFloat(n[0]),Float.parseFloat(n[1]),Float.parseFloat(n[2]),Float.parseFloat(n[3]),paint);
                }
                runOnUiThread(() -> {
                    if (ticket != revision) return;
                    image.setImageBitmap(bitmap);
                    number.setText(getString(R.string.page_position,index+1,count));
                    next.setEnabled(index+1<count);
                });
            } catch (Exception e) { runOnUiThread(() -> notice("Cannot read this page.")); }
        });
    }

    private void history() {
        String id = doc;
        root.removeAllViews();
        action(root,"Back to PDF",() -> open(id,page,""));
        LinearLayout items = list();
        try (Cursor c = db.rawQuery("SELECT question,answer,page,boxes FROM answers WHERE book=? ORDER BY rowid DESC LIMIT 50",new String[]{id})) {
            if (c.getCount()==0) label(items,"No saved answers.",16);
            while (c.moveToNext()) {
                int source = c.getInt(2);
                String boxes = c.getString(3);
                label(items,c.getString(0),19).setTypeface(Typeface.SERIF);
                label(items,c.getString(1),16).setTextIsSelectable(true);
                action(items,"Source · p. "+(source+1),() -> open(id,source,boxes));
            }
        }
    }

    private void prompt(boolean ask) {
        if (ask && !prefs.contains("key")) { settings(); return; }
        EditText input = new EditText(this);
        input.setHint(ask ? "Question" : "Words in the PDF");
        new AlertDialog.Builder(this).setTitle(ask ? "Ask this PDF" : "Find a passage").setView(input)
            .setPositiveButton("Find passages",(d,w) -> matches(input.getText().toString().trim(),ask))
            .setNegativeButton("Cancel",null).show();
    }

    // Some Android PDF engines return text blocks without geometry. Resolve a
    // matching term on the original page when it is opened, including from history.
    private static String anchor(Set<String> words, String text) {
        String best = "";
        String lowered = text.toLowerCase(Locale.ROOT);
        for (String quoted : words) {
            String term = quoted.substring(1,quoted.length()-1);
            if (term.length() > best.length() && lowered.contains(term)) best = term;
        }
        return best.isEmpty() ? "" : "match:"+best;
    }

    void matches(String query,boolean ask) {
        Set<String> words = new LinkedHashSet<>();
        if (query.length()>500) { notice("Use up to 500 characters."); return; }
        for (String word: query.toLowerCase(Locale.ROOT).split("[^\\p{L}\\p{N}]+"))
            if (!word.isEmpty() && words.size()<16) words.add("\""+word+"\"");
        if (words.isEmpty()) { notice("Enter a search term."); return; }
        String id = doc;
        root.removeAllViews();
        action(root,"Back to PDF",() -> open(id,page,""));
        LinearLayout items = list();
        if (ask) label(items,"Choose a passage. Sending it and your question to OpenAI may incur charges.",15);
        try (Cursor c = db.rawQuery("SELECT page,substr(body,1,3000),boxes FROM passages WHERE book=? AND body MATCH ? LIMIT 25",
                new String[]{id,String.join(" OR ",words)})) {
            if (c.getCount()==0) label(items,"No matching text. Scanned pages may have no text layer.",16);
            while (c.moveToNext()) {
                int source = c.getInt(0);
                String text = c.getString(1);
                String boxes = c.getString(2).isEmpty() ? anchor(words,text) : c.getString(2);
                label(items,text,16);
                action(items,"Open p. "+(source+1),() -> open(id,source,boxes));
                if (ask) action(items,"Send this passage",() -> {
                    root.removeAllViews();
                    label(root,"Waiting for OpenAI…",18);
                    worker.execute(() -> {
                        try {
                            String answer = Answers.ask(prefs,query,text);
                            db.execSQL("INSERT INTO answers VALUES(?,?,?,?,?)",new Object[]{id,query,answer,source,boxes});
                            runOnUiThread(() -> { if (!isDestroyed() && id.equals(doc)) history(); });
                        } catch (Exception e) {
                            runOnUiThread(() -> {
                                if (!isDestroyed() && id.equals(doc)) {
                                    open(id,source,boxes);
                                    notice("No answer received. Check your connection, model and API key.");
                                }
                            });
                        }
                    });
                });
            }
        }
    }
}
