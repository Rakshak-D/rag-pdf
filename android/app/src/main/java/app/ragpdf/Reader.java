package app.ragpdf;

import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.*;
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
    private int notebookOffset = -1;
    private boolean studying;
    private boolean comparing;
    private long first,second;
    private String highlightBoxes="";
    private volatile int revision;
    private SharedPreferences embedding;
    private SharedPreferences vision;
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
        Button b = button(parent,name);
        b.setOnClickListener(v -> run.run());
        return b;
    }

    private Button button(LinearLayout parent, String name) {
        Button b = new Button(this);
        b.setText(name);
        b.setAllCaps(false);
        b.setTextColor(new android.content.res.ColorStateList(
            new int[][]{{-android.R.attr.state_enabled},{}},new int[]{0xff747477,ink}));
        b.setBackgroundTintList(android.content.res.ColorStateList.valueOf(0xffefede8));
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
        db = openOrCreateDatabase("library.db",MODE_PRIVATE | MODE_ENABLE_WRITE_AHEAD_LOGGING,null);
        db.execSQL("CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,title TEXT,pages INTEGER)");
        db.execSQL("CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts4(book,page,body,boxes,notindexed=book,notindexed=page,notindexed=boxes,tokenize=unicode61)");
        db.execSQL("CREATE TABLE IF NOT EXISTS answers(book TEXT,question TEXT,answer TEXT,page INTEGER,boxes TEXT)");
        db.execSQL("CREATE TABLE IF NOT EXISTS saved(book TEXT,page INTEGER,body TEXT,boxes TEXT,question TEXT,UNIQUE(book,page,body,boxes))");
        Vectors.schema(db);
        vision = getSharedPreferences("vision",MODE_PRIVATE);
        embedding = getSharedPreferences("embedding",MODE_PRIVATE);
        root = column();
        root.setBackgroundColor(Color.WHITE);
        root.setOnApplyWindowInsetsListener((v,insets) -> {
            Insets pad = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
            v.setPadding(pad.left+dp(12),pad.top+dp(8),pad.right+dp(12),pad.bottom+dp(6));
            return insets;
        });
        setContentView(root);
        getOnBackInvokedDispatcher().registerOnBackInvokedCallback(0, () -> {
            if (notebookOffset >= 0) {
                if (doc!=null) notebook(notebookOffset,studying);
                else if (comparing) {
                    comparing=false;
                    notebook(notebookOffset,false);
                } else if (studying) notebook(notebookOffset,false);
                else library();
            } else if (doc == null) finish();
            else library();
        });
        if (state!=null) {
            notebookOffset=state.getInt("notebook",-1);
            studying=state.getBoolean("studying");
            comparing=state.getBoolean("comparing");
            first=state.getLong("first");
            second=state.getLong("second");
        }
        if (state != null && state.getString("id") != null) open(state.getString("id"),state.getInt("page"),state.getString("boxes",""));
        else if (state != null && state.getInt("notebook",-1)>=0)
            notebook(state.getInt("notebook"),state.getBoolean("studying"));
        else library();
        Intent incoming = getIntent();
        if (state!=null && doc==null) worker.execute(()->runOnUiThread(()->{
            if (!isDestroyed() && doc==null && notebookOffset<0) library();
        }));
        if (state == null && Intent.ACTION_SEND.equals(incoming.getAction()) &&
                "application/pdf".equals(incoming.getType())) {
            Uri uri=sharedDocument(incoming);
            if (uri==null) notice("Cannot access the shared PDF. Use Import PDF to choose it.");
            else new AlertDialog.Builder(this).setMessage("Import this PDF into your library?")
                .setPositiveButton("Import",(d,w) -> importPdf(uri)).setNegativeButton("Cancel",null).show();
        }
    }

    private Uri sharedDocument(Intent incoming) {
        // Inspect the data grant only. Never launch a nested intent or resolve a file path.
        if ((incoming.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION)==0) return null;
        try {
            Uri raw=incoming.getParcelableExtra(Intent.EXTRA_STREAM,Uri.class);
            if (raw==null || raw.toString().length()>8192) return null;
            Uri uri=Uri.parse(raw.toString());
            if (!"content".equals(uri.getScheme()) || uri.getAuthority()==null || uri.getAuthority().isEmpty())
                return null;
            int result=checkUriPermission(uri,android.os.Process.myPid(),android.os.Process.myUid(),
                Intent.FLAG_GRANT_READ_URI_PERMISSION);
            return result==android.content.pm.PackageManager.PERMISSION_GRANTED?uri:null;
        } catch (BadParcelableException | SecurityException | IllegalArgumentException e) {
            return null;
        }
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        out.putInt("notebook",notebookOffset);
        out.putBoolean("studying",studying);
        out.putBoolean("comparing",comparing);
        out.putLong("first",first);
        out.putLong("second",second);
        out.putString("id",doc);
        out.putInt("page",page);
        out.putString("boxes",highlightBoxes);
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
        comparing=false;
        notebookOffset = -1;
        root.removeAllViews();
        label(root,"RAG-PDF",26).setTypeface(Typeface.SERIF);
        LinearLayout controls = row();
        action(controls,"Import PDF", () -> startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf"),1))
            .setBackgroundTintList(android.content.res.ColorStateList.valueOf(highlight));
        action(controls,"Notebook",()->notebook(0,false));
        action(controls,"Models",this::settings);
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

    private void notebook(int offset,boolean study) {
        revision++;
        doc=null;
        notebookOffset=offset;
        studying=study;
        root.removeAllViews();
        LinearLayout controls=row();
        action(controls,study || comparing?"Notebook":"Library",()->{
            if (comparing || study) {
                comparing=false;
                notebook(offset,false);
            } else library();
        });
        if (!study && !comparing) action(controls,"Study",()->notebook(0,true));
        boolean paired=comparing && second!=0;
        String title=paired?"Compare":comparing?(first==0?"Choose a passage":"Choose another passage"):
            study?"Study":"Notebook";
        label(root,title,26).setTypeface(Typeface.SERIF);
        LinearLayout items=list();
        int limit=study?1:12;
        String sql="SELECT s.rowid,s.book,s.page,s.body,s.boxes,s.question,b.title FROM saved s " +
            "JOIN books b ON s.book=b.id "+(study?"WHERE s.question<>'' ":"")+
            "ORDER BY s.rowid DESC LIMIT ? OFFSET ?";
        boolean more;
        String[] args={String.valueOf(limit+1),String.valueOf(offset)};
        if (paired) {
            sql="SELECT s.rowid,s.book,s.page,s.body,s.boxes,s.question,b.title FROM saved s "+
                "JOIN books b ON s.book=b.id WHERE s.rowid IN (?,?) ORDER BY s.rowid=? DESC";
            args=new String[]{""+first,""+second,""+first};
        }
        try (Cursor c=db.rawQuery(sql,args)) {
            more=c.getCount()>limit;
            if (!study && !comparing && (c.getCount()>=2 || offset>0)) {
                action(controls,"Compare",()->{
                    comparing=true;
                    first=second=0;
                    notebook(offset,false);
                });
            }
            if (c.getCount()==0) {
                if (offset>0) { notebook(Math.max(0,offset-limit),study); return; }
                label(items,study?"Add a question when saving a passage to study it here.":
                    "Use Find in a PDF and save a passage here.",16);
            }
            String lastQuestion="";
            while (c.moveToNext() && c.getPosition()<limit) {
                String rowId=c.getString(0),book=c.getString(1),body=c.getString(3),boxes=c.getString(4);
                int source=c.getInt(2);
                String question=c.getString(5);
                String reference=c.getString(6)+"  ·  p. "+(source+1);
                if (comparing && !paired) {
                    long entry=c.getLong(0);
                    boolean chosen=first==entry;
                    label(items,body.substring(0,Math.min(140,body.length()))+(body.length()>140?"…":""),16);
                    action(items,(chosen?"Deselect · ":"")+reference,()->{
                        if (chosen) first=0;
                        else if (first==0) first=entry;
                        else second=entry;
                        notebook(offset,false);
                    });
                    continue;
                }
                if (!question.isEmpty() && !(paired && lastQuestion.equals(question)))
                    label(items,question,20).setTypeface(Typeface.SERIF);
                lastQuestion=question;
                TextView quote=label(items,body,16);
                quote.setTextIsSelectable(true);
                if (study) {
                    quote.setVisibility(View.GONE);
                    Button reveal=button(items,"Reveal passage");
                    reveal.setOnClickListener(v->{
                        v.setVisibility(View.GONE);
                        quote.setVisibility(View.VISIBLE);
                        quote.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
                        if (android.animation.ValueAnimator.areAnimatorsEnabled()) {
                            quote.setAlpha(0.4f);
                            quote.animate().alpha(1f).setDuration(130).start();
                        }
                    });
                }
                action(items,reference,()->open(book,source,boxes));
                if (!study && !comparing) action(items,"Remove",()->new AlertDialog.Builder(this)
                    .setMessage("Remove this passage and its question from Notebook?")
                    .setNegativeButton("Cancel",null).setPositiveButton("Remove",(d,w)->{
                        try {
                            db.delete("saved","rowid=?",new String[]{rowId});
                            notebook(offset,false);
                        } catch (android.database.SQLException e) { notice("Could not remove this passage."); }
                    }).show());
            }
        }
        if (!paired && (offset>0 || more)) {
            LinearLayout nav=row();
            action(nav,"Previous",()->notebook(offset-limit,study)).setEnabled(offset>0);
            action(nav,"Next",()->notebook(offset+limit,study)).setEnabled(more);
        }
    }

    private void settings() {
        new AlertDialog.Builder(this).setTitle("Models")
            .setItems(new String[]{"Answers · "+(prefs.contains("key")?Answers.provider(prefs):"Off"),
                                   "Cloud embeddings · "+(embedding.contains("key")?Answers.provider(embedding):"Off"),
                                   "Images · "+(vision.contains("key")?Answers.provider(vision):"Off")},
                (d,i)->configure(i)).show();
    }

    private void configure(int mode) {
        boolean search=mode==1, picture=mode==2;
        SharedPreferences slot = search ? embedding : picture ? vision : prefs;
        LinearLayout form = column();
        form.setPadding(dp(20),0,dp(20),0);
        Spinner provider = new Spinner(this);
        List<String> names = new ArrayList<>(Arrays.asList("Gemini","OpenAI"));
        if (!search) names.add("Groq");
        provider.setAdapter(new ArrayAdapter<>(this,android.R.layout.simple_spinner_dropdown_item,names));
        String current = slot.contains("key") ? Answers.provider(slot) : names.get(0);
        provider.setSelection(names.indexOf(current));
        form.addView(provider);
        EditText key = new EditText(this);
        key.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        key.setHint("API key");
        key.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        form.addView(key);
        EditText model = new EditText(this);
        model.setHint(search ? "Embedding model ID" : picture ? "Vision model ID" : "Chat model ID");
        model.setSingleLine();
        model.setText(slot.getString("model",""));
        form.addView(model);
        provider.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            String last=current;
            public void onNothingSelected(AdapterView<?> parent) {}
            public void onItemSelected(AdapterView<?> parent,View v,int position,long id) {
                String next=names.get(position);
                if (!last.equals(next)) {
                    key.setText("");
                    model.setText(next.equals(current) ? slot.getString("model","") : "");
                    last=next;
                }
            }
        });
        action(form,"List models",() -> {
            String choice=provider.getSelectedItem().toString();
            String entered=key.getText().toString().trim();
            if (!entered.matches("[!-~]{1,4096}") && !(entered.isEmpty() && choice.equals(current) && slot.contains("key"))) {
                notice("Enter an API key."); return;
            }
            worker.execute(() -> {
                try {
                    String secret=entered.isEmpty()?Answers.secret(slot,choice):entered;
                    org.json.JSONArray rows=Answers.request(choice,secret,"models",null).getJSONArray("data");
                    List<String> list=new ArrayList<>();
                    for (int i=0;i<rows.length();i++) {
                        String id=rows.getJSONObject(i).getString("id").replaceFirst("^models/","");
                        if (id.matches("[A-Za-z0-9._:/-]{1,120}") && !id.contains(secret)) list.add(id);
                    }
                    Collections.sort(list);
                    runOnUiThread(() -> {
                        if (!model.isAttachedToWindow() || !choice.equals(provider.getSelectedItem())) return;
                        new AlertDialog.Builder(this).setTitle(search?"Choose an embedding model":"Choose a chat model")
                            .setItems(list.toArray(new String[0]),(d,i)->model.setText(list.get(i))).show();
                    });
                } catch (Exception e) {
                    runOnUiThread(() -> notice(e instanceof Answers.Failure?e.getMessage():"Cannot list models. Enter an ID manually."));
                }
            });
        });
        label(form,search ? "Indexing sends text from the chosen PDF. Hybrid search sends queries. Provider charges may apply." :
            picture ? "Only the image you preview and your question are sent. Provider charges may apply." :
            "Ask sends one chosen passage and your question. Provider charges may apply.",15);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(form);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle(search?"Cloud embeddings":picture?"Images":"Answers").setView(scroll)
            .setNegativeButton("Cancel",null)
            .setNeutralButton("Remove",(d,w) -> slot.edit().remove("key").remove("iv").remove("model").remove("provider").apply())
            .setPositiveButton("Save",null).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String m=model.getText().toString().trim(), k=key.getText().toString().trim();
            String choice=provider.getSelectedItem().toString();
            try {
                if (k.isEmpty() && choice.equals(current) && slot.contains("key")) k=Answers.secret(slot,choice);
                if (!m.matches("[A-Za-z0-9._:/-]{1,120}") || !k.matches("[!-~]{1,4096}") || m.contains(k)) {
                    notice("Enter a model ID and API key."); return;
                }
                Answers.save(slot,choice,m,k);
                dialog.dismiss();
            } catch (Exception e) { notice("Could not protect the key."); }
        });
    }

    private void index(String id) {
        String cloud=embedding.contains("key")?Answers.provider(embedding)+" · "+embedding.getString("model",""):"Configure cloud embeddings";
        new AlertDialog.Builder(this).setTitle("Search this PDF")
            .setItems(new String[]{"MiniLM · on device",cloud,"Use keywords only"},(d,i) -> {
                if (i==2) {
                    db.execSQL("DELETE FROM spaces WHERE book=?",new Object[]{id});
                    db.execSQL("DELETE FROM vectors WHERE book=?",new Object[]{id});
                    notice("Keyword search enabled.");
                    return;
                }
                if (i==1 && !embedding.contains("key")) { configure(1); return; }
                int n;
                try (Cursor c=db.rawQuery("SELECT count(*) FROM passages WHERE book=?",new String[]{id})) {
                    c.moveToFirst(); n=c.getInt(0);
                }
                if (n==0 || n>5000) { notice("Use a PDF with 1 to 5,000 text passages."); return; }
                new AlertDialog.Builder(this).setMessage(i==1 ?
                    "Send "+n+" passages to "+cloud+" in "+((n+7)/8)+" requests? Hybrid search also sends queries. Charges may apply." :
                    "Index on this device? Downloads 23 MB from Hugging Face on first use.")
                    .setPositiveButton("Index",(dialog,w)->build(id,i==1)).setNegativeButton("Cancel",null).show();
            }).show();
    }

    private void build(String id,boolean cloud) {
        String expected=cloud?Vectors.cloudSpace(embedding):null;
        int ticket=++revision;
        root.removeAllViews();
        TextView info=label(root,"Preparing search…",18);
        action(root,"Cancel",()->open(id,page,""));
        worker.execute(() -> {
            String outcome="Hybrid search is ready.";
            try (Vectors vectors=new Vectors(getFilesDir(),cloud?embedding:null,true)) {
                if (cloud && !vectors.space.equals(expected)) throw new IOException();
                vectors.build(db,id,()->ticket!=revision,n->runOnUiThread(()->info.setText(getString(R.string.passage_count,n))));
            } catch (Exception | LinkageError e) {
                outcome=e instanceof Answers.Failure?e.getMessage():"Indexing failed. Check storage, network and model.";
            }
            String message=outcome;
            runOnUiThread(()->{ if (ticket==revision) { open(id,page,""); notice(message); } });
        });
    }

    @Override protected void onActivityResult(int code,int result,Intent data) {
        super.onActivityResult(code,result,data);
        if (code != 1 || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if ("content".equals(uri.getScheme())) importPdf(uri);
    }

    private void importPdf(Uri uri) {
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

    String ingest(Uri uri,TextView progress) throws Exception {
        String title = "file".equals(uri.getScheme()) ? uri.getLastPathSegment() : "Document";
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
            File dest = new File(getFilesDir(),id+".pdf");
            try (Cursor c = db.rawQuery("SELECT id FROM books WHERE id=?",new String[]{id})) {
                if (c.moveToFirst()) {
                    if (!dest.isFile() && !tmp.renameTo(dest)) throw new IOException();
                    return id;
                }
            }
            boolean complete = false;
            String safeTitle = title.substring(0,Math.min(240,title.length()));
            try {
                db.beginTransaction();
                try {
                    PdfWorker.read(getApplicationContext(),tmp,-1,"",(in,count) -> {
                        int length=0, blocks=0;
                        for (int i=0;i<count;i++) {
                            String stage = "Indexing page "+(i+1)+" of "+count;
                            runOnUiThread(() -> progress.setText(stage));
                            while (in.readBoolean()) {
                                String text = in.readUTF(), boxes = in.readUTF();
                                length += text.length()+boxes.length();
                                if (length>24000000 || ++blocks>50000 || text.length()>3000 || boxes.length()>12000)
                                    throw new IOException();
                                db.execSQL("INSERT INTO passages VALUES(?,?,?,?)",new Object[]{id,i,text,boxes});
                            }
                        }
                        db.execSQL("INSERT INTO books VALUES(?,?,?)",new Object[]{id,safeTitle,count});
                    });
                    if (!tmp.renameTo(dest)) throw new IOException();
                    db.setTransactionSuccessful();
                } finally { db.endTransaction(); }
                complete = true;
            } finally { if (!complete && !tmp.exists()) dest.delete(); }
            return id;
        } finally { tmp.delete(); }
    }

    void open(String id,int index,String boxes) {
        int ticket = ++revision;
        doc = id;
        page = index;
        highlightBoxes=boxes;
        prefs.edit().putInt(id,index).apply();
        root.removeAllViews();
        LinearLayout bar = row();
        if (notebookOffset>=0) action(bar,comparing?"Compare":studying?"Study":"Notebook",()->notebook(notebookOffset,studying));
        else action(bar,"Library",this::library);
        action(bar,"Find",() -> prompt(false));
        PageImage image = new PageImage(this);
        action(bar,"Ask",() -> new AlertDialog.Builder(this).setTitle("Ask about")
            .setItems(new String[]{"A passage","Visible page area"},(d,i)->{
                if (i==0) prompt(true);
                else if (!vision.contains("key")) configure(2);
                else preview(image,id,index);
            }).show());
        action(bar,"History",this::history);
        image.setContentDescription("PDF page "+(index+1));
        image.setTooltipText("Double-tap or pinch to zoom");
        root.addView(image,new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout nav = row();
        action(nav,"Previous",() -> open(id,index-1,"")).setEnabled(index>0);
        TextView number = label(nav,""+(index+1),16);
        action(nav,"Index",()->index(id));
        Button next = action(nav,"Next",() -> open(id,index+1,""));
        next.setEnabled(false);
        worker.execute(() -> {
            try {
                PdfWorker.read(getApplicationContext(),new File(getFilesDir(),id+".pdf"),index,boxes,(in,count) -> {
                    Bitmap bitmap = PdfWorker.bitmap(in);
                    runOnUiThread(() -> {
                        if (ticket != revision) return;
                        image.setImageBitmap(bitmap);
                        number.setText(getString(R.string.page_position,index+1,count));
                        next.setEnabled(index+1<count);
                    });
                });
            } catch (Exception e) { runOnUiThread(() -> notice("Cannot read this page.")); }
        });
    }

    private void preview(PageImage image,String id,int index) {
        RectF r=image.visiblePage();
        if (r==null) { notice("Wait for the page to open."); return; }
        Bitmap pageBitmap=((android.graphics.drawable.BitmapDrawable)image.getDrawable()).getBitmap();
        int w=pageBitmap.getWidth(), h=pageBitmap.getHeight();
        int x=Math.round(r.left*w), y=Math.round(r.top*h);
        Bitmap crop=Bitmap.createBitmap(pageBitmap,x,y,Math.round(r.right*w)-x,Math.round(r.bottom*h)-y);
        float factor=Math.min(1,1024f/Math.max(crop.getWidth(),crop.getHeight()));
        Bitmap preview=Bitmap.createScaledBitmap(crop,Math.max(1,Math.round(crop.getWidth()*factor)),
            Math.max(1,Math.round(crop.getHeight()*factor)),true);
        String boxes="view:"+r.left+" "+r.top+" "+r.right+" "+r.bottom;
        LinearLayout form=column();
        ImageView sample=new ImageView(this);
        sample.setImageBitmap(preview);
        sample.setContentDescription("Selected area of page "+(index+1));
        form.addView(sample,new LinearLayout.LayoutParams(-1,dp(180)));
        EditText query=new EditText(this);
        query.setHint("Question about this image");
        form.addView(query);
        String provider=Answers.provider(vision);
        label(form,"Send this area and question to "+provider+"? Charges may apply. Pinch to crop in the reader.",15);
        ScrollView scroll=new ScrollView(this);
        scroll.addView(form);
        new AlertDialog.Builder(this).setTitle("Page "+(index+1)).setView(scroll)
            .setNegativeButton("Cancel",null).setPositiveButton("Send image",(d,i)->{
                String question=query.getText().toString().trim();
                if (question.isEmpty() || question.length()>500) { notice("Enter a question up to 500 characters."); return; }
                int ticket=++revision;
                root.removeAllViews();
                label(root,"Waiting for "+Answers.provider(vision)+"…",18);
                worker.execute(()->{
                    try {
                        ByteArrayOutputStream bytes=new ByteArrayOutputStream();
                        if (!preview.compress(Bitmap.CompressFormat.PNG,100,bytes)) throw new IOException();
                        String answer=Answers.send(vision,provider,question,"",bytes.toByteArray(),Answers::request);
                        db.execSQL("INSERT INTO answers VALUES(?,?,?,?,?)",new Object[]{id,question,answer,index,boxes});
                        runOnUiThread(()->{ if (ticket==revision) history(); });
                    } catch (Exception e) {
                        runOnUiThread(()->{ if (ticket==revision) {
                            open(id,index,"");
                            notice(e instanceof Answers.Failure?e.getMessage():"Cannot read this image. Check size and model.");
                        } });
                    }
                });
            }).show();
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
        String space;
        try (Cursor c=db.rawQuery("SELECT space FROM spaces WHERE book=?",new String[]{doc})) {
            space=c.moveToFirst()?c.getString(0):null;
        }
        AlertDialog.Builder prompt=new AlertDialog.Builder(this);
        if (space!=null && space.startsWith("cloud:") && space.equals(Vectors.cloudSpace(embedding))) {
            prompt.setMessage("Hybrid search sends the query to "+Answers.provider(embedding)+". Charges may apply.")
                .setNeutralButton("Keywords",(d,w)->matches(input.getText().toString().trim(),ask,false));
        }
        prompt.setTitle(ask ? "Ask this PDF" : "Find a passage").setView(input)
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

    void matches(String query,boolean ask) { matches(query,ask,true); }

    private void matches(String query,boolean ask,boolean hybrid) {
        Set<String> words = new LinkedHashSet<>();
        if (query.length()>500) { notice("Use up to 500 characters."); return; }
        for (String word: query.toLowerCase(Locale.ROOT).split("[^\\p{L}\\p{N}]+"))
            if (!word.isEmpty() && words.size()<16) words.add("\""+word+"\"");
        if (words.isEmpty()) { notice("Enter a search term."); return; }
        String id = doc;
        int ticket=++revision;
        root.removeAllViews();
        action(root,"Back to PDF",() -> open(id,page,""));
        LinearLayout items = list();
        List<Long> lexical = new ArrayList<>();
        try (Cursor c=db.rawQuery("SELECT rowid FROM passages WHERE book=? AND body MATCH ? LIMIT 25",
                new String[]{id,String.join(" OR ",words)})) {
            while (c.moveToNext()) lexical.add(c.getLong(0));
        }
        String space;
        try (Cursor c=db.rawQuery("SELECT space FROM spaces WHERE book=?",new String[]{id})) {
            space=c.moveToFirst()?c.getString(0):null;
        }
        if (space==null || !hybrid) {
            display(items,id,query,words,lexical,ask);
            return;
        }
        boolean cloud=space.startsWith("cloud:");
        if (cloud && (!embedding.contains("key") || !space.equals(Vectors.cloudSpace(embedding)))) {
            notice("Embedding model changed. Using keywords.");
            display(items,id,query,words,lexical,ask);
            return;
        }
        label(items,"Searching…",16);
        worker.execute(()->{
            List<Long> result=null;
            try (Vectors vectors=new Vectors(getFilesDir(),cloud?embedding:null,false)) {
                if (ticket==revision && space.equals(vectors.space)) result=vectors.rank(db,id,query,lexical);
            } catch (Exception | LinkageError ignored) { }
            List<Long> ranked=result;
            runOnUiThread(()->{
                if (ticket!=revision) return;
                items.removeAllViews();
                if (ranked==null) notice("Vector search unavailable. Showing keyword matches.");
                display(items,id,query,words,ranked==null?lexical:ranked,ask);
            });
        });
    }

    private void display(LinearLayout items,String id,String query,Set<String> words,List<Long> ids,boolean ask) {
        String provider=Answers.provider(prefs);
        if (ask) label(items,"Choose a passage. Sending it and your question to "+provider+" may incur charges.",15);
        if (ids.isEmpty()) label(items,"No matching text. Scanned pages may have no text layer.",16);
        for (Long pid : ids) {
            try (Cursor c = db.rawQuery("SELECT page,substr(body,1,3000),boxes FROM passages WHERE book=? AND rowid=?",
                    new String[]{id,pid.toString()})) {
                if (!c.moveToFirst()) continue;
                int source = c.getInt(0);
                String text = c.getString(1);
                String boxes = c.getString(2).isEmpty() ? anchor(words,text) : c.getString(2);
                label(items,text,16).setTextIsSelectable(true);
                LinearLayout actions = new LinearLayout(this);
                items.addView(actions);
                action(actions,"Open p. "+(source+1),() -> open(id,source,boxes));
                String[] key = {id,Integer.toString(source),text,boxes};
                boolean saved;
                try (Cursor exists = db.rawQuery("SELECT 1 FROM saved WHERE book=? AND page=? AND body=? AND boxes=?",key)) {
                    saved = exists.moveToFirst();
                }
                Button save = button(actions,saved?getString(R.string.saved):"Save");
                save.setEnabled(!saved);
                save.setOnClickListener(v -> {
                    EditText question = new EditText(this);
                    question.setHint("Study question (optional)");
                    question.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
                    if (ask) question.setText(query);
                    new AlertDialog.Builder(this).setTitle("Save to Notebook").setView(question)
                        .setNegativeButton("Cancel",null).setPositiveButton("Save",(d,w)->{
                            try {
                                db.execSQL("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)",
                                    new Object[]{id,source,text,boxes,question.getText().toString().trim()});
                                save.setText(R.string.saved);
                                save.setEnabled(false);
                            } catch (android.database.SQLException e) { notice("Could not save. Check free storage."); }
                        }).show();
                });
                if (ask) action(items,"Send this passage",() -> {
                    root.removeAllViews();
                    label(root,"Waiting for "+Answers.provider(prefs)+"…",18);
                    worker.execute(() -> {
                        try {
                            String answer = Answers.send(prefs,provider,query,text,null,Answers::request);
                            db.execSQL("INSERT INTO answers VALUES(?,?,?,?,?)",new Object[]{id,query,answer,source,boxes});
                            runOnUiThread(() -> { if (!isDestroyed() && id.equals(doc)) history(); });
                        } catch (Exception e) {
                            runOnUiThread(() -> {
                                if (!isDestroyed() && id.equals(doc)) {
                                    open(id,source,boxes);
                                    notice(e instanceof Answers.Failure ? e.getMessage() : "No answer received. Check your connection, model and API key.");
                                }
                            });
                        }
                    });
                });
            }
        }
    }
}
