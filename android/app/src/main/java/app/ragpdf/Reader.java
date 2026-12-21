package app.ragpdf;

import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.*;
import android.graphics.drawable.Drawable;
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

public final class Reader extends ChatDesk {
    private static final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Dialog importConfirmation;
    private boolean immersive;
    private boolean revealed;
    private String resultQuery;
    private long[] resultRows;
    private View resultList;
    private PageImage currentPage;
    private EditText filterInput,draft;
    private Dialog draftPanel;
    private Bundle draftInfo;
    private float[] readerPosition,returnPosition;

    // Only explicitly registered, non-credential fields participate in saved state.
    private Bundle track(Dialog panel,EditText input,String kind) {
        draftPanel=panel;
        draft=input;
        draftInfo=new Bundle();
        draftInfo.putString("kind",kind);
        panel.setOnDismissListener(d->{
            if (draftPanel==panel) { draftPanel=null; draft=null; draftInfo=null; }
        });
        return draftInfo;
    }

    private void restoreDraft(Bundle info) {
        if (info==null || doc==null) return;
        String value=info.getString("value","");
        switch (info.getString("kind","")) {
            case "find": prompt(); break;
            case "save":
                saveExcerpt(doc,info.getInt("page"),info.getString("text"),info.getString("boxes"),value,()->{
                    if ("matches".equals(mode)) {
                        int scroll=resultList.getScrollY();
                        matches(resultQuery,false,resultRows);
                        View list=resultList;
                        list.post(()->list.scrollTo(0,scroll));
                    } else notice("Saved to Notebook.");
                });
                break;
            case "image":
                if (currentPage!=null) pendingCrop=info;
                return;
            default: return;
        }
        draft.setText(value);
        draft.setSelection(value.length());
    }

    @Override void screen(LinearLayout navigation,boolean canBack) {
        if (immersive) fullScreen(false);
        if (currentPage!=null) readerPosition=currentPage.viewport();
        if (doc==null) {
            readerPosition=null;
            worker.execute(()->lastRender=null);
        }
        previousPage=nextPage=pageNumber=null;
        loading=null;
        pendingCrop=null;
        resultList=null;
        currentPage=null;
        filterInput=null;
        super.screen(navigation,canBack);
    }
    private int returnPage=-1;
    private String returnBoxes="";
    @Override void back() { if (up!=null) up.run(); }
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
    @Override void notice(String message) {
        if (!isDestroyed()) Toast.makeText(this,message,Toast.LENGTH_LONG).show();
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("reader", MODE_PRIVATE);
        db = Conversations.database(this);
        db.execSQL("CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,title TEXT,pages INTEGER)");
        db.execSQL("CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts4(book,page,body,boxes,notindexed=book,notindexed=page,notindexed=boxes,tokenize=unicode61)");
        db.execSQL("CREATE TABLE IF NOT EXISTS answers(book TEXT,question TEXT,answer TEXT,page INTEGER,boxes TEXT)");
        db.execSQL("CREATE TABLE IF NOT EXISTS saved(book TEXT,page INTEGER,body TEXT,boxes TEXT,question TEXT,UNIQUE(book,page,body,boxes))");
        Vectors.schema(db);
        chats=Conversations.open(this,db);
        restoreChat(state);
        vision = getSharedPreferences("vision",MODE_PRIVATE);
        embedding = getSharedPreferences("embedding",MODE_PRIVATE);
        if (state!=null) {
            readerPosition=state.getFloatArray("viewport");
            returnPosition=state.getFloatArray("returnViewport");
            returnPage=state.getInt("returnPage",-1);
            returnBoxes=state.getString("returnBoxes","");
            revealed=state.getBoolean("revealed");
            deck=state.getLong("deck",0);
            notebookOffset=state.getInt("notebook",-1);
            studying=state.getBoolean("studying");
            comparing=state.getBoolean("comparing");
            first=state.getLong("first");
            second=state.getLong("second");
        }
        if (state!=null && state.getString("id")!=null) {
            doc=state.getString("id");
            page=state.getInt("page");
            highlightBoxes=state.getString("boxes","");
            boolean results="matches".equals(state.getString("mode")) && state.containsKey("query");
            if ("history".equals(state.getString("mode"))) history();
            else if (!results) open(doc,page,highlightBoxes);
        }
        else if (state != null && state.getInt("notebook",-1)>=0)
            notebook(state.getInt("notebook"),state.getBoolean("studying"));
        else if (state!=null && "settings".equals(state.getString("mode"))) settings();
        else if (state!=null && "library".equals(state.getString("mode"))) library();
        else conversation();
        if (state!=null && doc!=null && "matches".equals(state.getString("mode")) && state.containsKey("query")) {
            // Reopen exactly the displayed evidence without repeating a metered query.
            matches(state.getString("query"),false,state.getLongArray("rows"));
            View list=resultList;
            if (list!=null) list.post(()->list.scrollTo(0,state.getInt("scroll")));
        }
        if (state!=null) {
            if (filterInput!=null) filterInput.setText(state.getString("filter",""));
            restoreDraft(state.getBundle("draft"));
        }
        Intent incoming = getIntent();
        if (state!=null && doc==null) worker.execute(()->runOnUiThread(()->{
            if (!isDestroyed() && mode.equals("library") && state.getBoolean("importing")) library();
        }));
        if ((state==null || state.getBoolean("sharePending")) && Intent.ACTION_SEND.equals(incoming.getAction()) &&
                "application/pdf".equals(incoming.getType())) {
            Uri uri=sharedDocument(incoming);
            if (uri==null) notice("Cannot access the shared PDF. Use Import PDF to choose it.");
            else importConfirmation=confirm("Import PDF","Add this shared PDF to your library?","Import",()->importPdf(uri));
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
        if (draftPanel!=null && draftPanel.isShowing()) {
            Bundle info=new Bundle(draftInfo);
            info.putString("value",draft.getText().toString());
            out.putBundle("draft",info);
        }
        if (filterInput!=null) out.putString("filter",filterInput.getText().toString());
        out.putFloatArray("viewport",currentPage==null?readerPosition:currentPage.viewport());
        out.putFloatArray("returnViewport",returnPosition);
        if (pendingCrop!=null) out.putBundle("draft",pendingCrop);
        out.putBoolean("sharePending",importConfirmation!=null && importConfirmation.isShowing());
        out.putLong("chat",chat);
        out.putBoolean("fromChat",fromChat);
        out.putString("mode",mode);
        if (mode.equals("matches") && resultRows!=null && resultList!=null) {
            out.putString("query",resultQuery);
            out.putLongArray("rows",resultRows);
            out.putInt("scroll",resultList.getScrollY());
        }
        out.putBoolean("importing",mode.equals("importing"));
        out.putBoolean("revealed",revealed);
        out.putInt("returnPage",returnPage);
        out.putString("returnBoxes",returnBoxes);
        out.putLong("deck",deck);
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
        super.onDestroy();
    }

    @Override void startChatScreen() {
        revision++;
        doc=null;
        comparing=studying=false;
        notebookOffset=returnPage=-1;
        mode="chat";
        up=this::finish;
        screen(navigation(3),false);
    }

    private LinearLayout navigation(int active) {
        LinearLayout nav=column();
        nav.setOrientation(wide?LinearLayout.VERTICAL:LinearLayout.HORIZONTAL);
        nav.setGravity(Gravity.CENTER);
        if (wide) nav.setPadding(0,0,dp(8),0);
        else nav.setPadding(0,dp(6),0,0);
        String[] labels={"Library","Notebook","Settings","Chat"};
        int[] icons={R.drawable.folio_library,R.drawable.folio_book,R.drawable.folio_settings,R.drawable.folio_chat};
        Runnable[] destinations={this::library,()->notebook(0,false),this::settings,this::conversation};
        for (int i:new int[]{3,0,1,2}) {
            Button b=action(nav,labels[i],()->{ fromChat=false; destinations[i].run(); });
            if (!wide && getResources().getConfiguration().screenWidthDp<355*getResources().getConfiguration().fontScale) {
                b.setText("");
                b.setContentDescription(labels[i]);
                b.setTooltipText(labels[i]);
            }
            b.setTextSize(13);
            b.setTypeface(i==active?bold:medium);
            b.setSelected(i==active);
            b.setTextColor(i==active?ink:muted);
            b.setCompoundDrawables(null,symbol(icons[i],i==active?ink:muted,21),null,null);
            b.setCompoundDrawablePadding(dp(4));
            if (i==active) surface(b,sheet,radius,0);
            pad(b,4,8);
            if (wide) b.setLayoutParams(new LinearLayout.LayoutParams(Math.round(dp(92)*Math.max(1f,getResources().getConfiguration().fontScale)),WRAP));
            else flex(nav,b);
        }
        return nav;
    }

    /** A named pill in the notebook's tool strip. */
    private void tool(LinearLayout parent,String label,int icon,Runnable run) {
        Button b=action(parent,label,run);
        b.setTextSize(14);
        b.setTextColor(ink);
        b.setSingleLine(true);
        glyph(b,icon,ink,17);
        b.setCompoundDrawablePadding(dp(8));
        surface(b,sub,radius,line);
        pad(b,14,0);
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(WRAP,dp(48));
        lp.setMarginEnd(dp(8));
        b.setLayoutParams(lp);
    }

    private void pickPdf() {
        startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf"),1);
    }

    long deck;
    private List<String> exportBooks;
    private Set<String> exportNotes;
    private String exportFacts;

    void exportFiles(List<String> books,Set<String> notes) {
        exportBooks=books;
        exportNotes=notes;
        exportFacts=null;
        createExport(books==null?"Notebook.txt":"Documents.zip",books==null?"text/plain":"application/zip");
    }

    void exportComparison(String facts) {
        exportFacts=facts;
        exportBooks=null;
        exportNotes=null;
        createExport("Comparison.txt","text/plain");
    }

    private void createExport(String name,String type) {
        startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(type).putExtra(Intent.EXTRA_TITLE,name),6);
    }

    private void writeExport(Uri destination) {
        List<String> books=exportBooks;
        Set<String> notes=exportNotes;
        String facts=exportFacts;
        exportBooks=null; exportNotes=null; exportFacts=null;
        if (books==null && notes==null && facts==null) { notice("Choose the export again."); return; }
        worker.execute(()->{
            try (OutputStream out=getContentResolver().openOutputStream(destination,"wt")) {
                if (books!=null) {
                    try (java.util.zip.ZipOutputStream zip=new java.util.zip.ZipOutputStream(out)) {
                        int i=0;
                        for (String book:books) {
                            if (!book.matches("[0-9a-f]{1,64}")) throw new IOException();
                            String name=clean(title(book)).replaceAll("[^\\p{L}\\p{N} _-]","_");
                            zip.putNextEntry(new java.util.zip.ZipEntry(++i+"-"+name+".pdf"));
                            try (InputStream input=new FileInputStream(new File(getFilesDir(),book+".pdf"))) {
                                input.transferTo(zip);
                            }
                            zip.closeEntry();
                        }
                    }
                } else try (Writer writer=new OutputStreamWriter(out,java.nio.charset.StandardCharsets.UTF_8)) {
                    if (facts!=null) writer.write(facts);
                    else try (Cursor c=db.rawQuery(WorkspaceTools.NOTES,null)) {
                        while (c.moveToNext()) if (notes.isEmpty() || notes.contains(c.getString(0)))
                            writer.write(c.getString(2)+"\n"+c.getString(1)+"\n\n");
                    }
                }
                runOnUiThread(()->notice("Export saved."));
            } catch (Exception e) { runOnUiThread(()->notice("Incomplete export. Check storage and original files.")); }
        });
    }

    void library() {
        revision++;
        doc=null;
        comparing=false;
        studying=false;
        notebookOffset=-1;
        fromChat=false;
        mode="library";
        up=this::finish;
        screen(navigation(0),false);
        LinearLayout top=row(root);
        pad(top,16,8);
        TextView mark=heading(top,"RAG-PDF",18);
        Drawable logo=getDrawable(dark?R.drawable.folio_logo_dark:R.drawable.folio_logo_light);
        logo.setBounds(0,0,dp(27),dp(27));
        mark.setCompoundDrawables(logo,null,null,null);
        mark.setCompoundDrawablePadding(dp(6));
        flex(top,mark);
        LinearLayout items=list();
        int sort=prefs.getInt("sort",0);
        String q="SELECT id,title,pages FROM books ORDER BY "+(sort==1?"title COLLATE NOCASE,":sort==2?"pages DESC,":"")+"id=? DESC,rowid DESC";
        String recent=prefs.getString("recent","");
        try (Cursor c=db.rawQuery(q,new String[]{recent})) {
            if (c.getCount()==0) {
                gap(items,wide?16:64);
                heading(items,"Library",30);
                gap(items,20);
                TextView intro=text(items,"Open your first PDF",serif,26,ink);
                pad(intro,0,6);
                text(items,"Documents are stored on this device.",regular,15,muted);
                gap(items,24);
                glyph(primary(items,"Import PDF",this::pickPdf),R.drawable.folio_plus,onAccent,19);
                return;
            }
            if (getResources().getConfiguration().screenWidthDp<300*getResources().getConfiguration().fontScale) {
                Button add=icon(top,R.drawable.folio_plus,"Import PDF",this::pickPdf);
                surface(add,sub,radius,line);
            } else glyph(primary(top,"Import PDF",this::pickPdf),R.drawable.folio_plus,onAccent,18);
            gap(items,8);
            heading(items,"Library",30);
            gap(items,14);
            icon(top,R.drawable.folio_more,"Library options",()->new WorkspaceTools(this).library());
            EditText filter=filterInput=field(items,"Filter by title");
            filter.setSingleLine();
            filter.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
            glyph(filter,R.drawable.folio_search,muted,19);
            gap(items,12);
            java.util.List<View> rows=new ArrayList<>();
            while (c.moveToNext()) {
                String id=c.getString(0),title=c.getString(1);
                int pages=c.getInt(2),place=prefs.getInt(id,0);
                LinearLayout entry=column();
                items.addView(entry,FILL,WRAP);
                rows.add(entry);
                entry.setTag(title.toLowerCase(Locale.ROOT));
                String count=pages==1?"1 page":pages+" pages";
                if (recent.equals(id)) {
                    gap(entry,6);
                    LinearLayout resume=row(entry);
                    surface(resume,sub,round,line);
                    pad(resume,14,16);
                    buttonRole(resume);
                    resume.setContentDescription("Continue reading "+clean(title)+", page "+(place+1)+" of "+pages);
                    resume.setOnClickListener(v->open(id,place,""));
                    ImageView cover=new ImageView(this);
                    cover.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
                    cover.setScaleType(ImageView.ScaleType.FIT_CENTER);
                    resume.addView(cover,dp(76),dp(106));
                    gap(resume,16);
                    LinearLayout detail=column();
                    flex(resume,detail);
                    text(detail,"Continue reading",medium,13,muted);
                    gap(detail,6);
                    heading(detail,clean(title),19).setMaxLines(3);
                    gap(detail,7);
                    text(detail,"Page "+(place+1)+" of "+pages,regular,14,muted);
                    gap(detail,10);
                    meter(detail,place+1,pages);
                    gap(entry,8);
                    thumbnail(cover,id,place,revision);
                } else {
                    tool(entry,clean(title),prefs.contains(id)?"Page "+(place+1)+" of "+pages:count,
                         R.drawable.folio_file,()->open(id,place,""));
                    divider(entry);
                }
            }
            TextView none=label(items,"No matching documents.",16);
            none.setVisibility(View.GONE);
            filter.addTextChangedListener(new android.text.TextWatcher() {
                public void beforeTextChanged(CharSequence s,int start,int count,int after) {}
                public void onTextChanged(CharSequence s,int start,int before,int count) {}
                public void afterTextChanged(android.text.Editable s) {
                    String match=s.toString().trim().toLowerCase(Locale.ROOT);
                    boolean any=false;
                    for (View v:rows) {
                        boolean found=v.getTag().toString().contains(match);
                        v.setVisibility(found?View.VISIBLE:View.GONE);
                        any|=found;
                    }
                    none.setVisibility(any?View.GONE:View.VISIBLE);
                }
            });
        }
    }

    private static String clean(String title) {
        return title.replaceFirst("(?i)\\.pdf$","").replace('_',' ');
    }

    private void thumbnail(ImageView target,String id,int index,int ticket) {
        worker.execute(()->{
            if (ticket!=revision) return;
            try {
                PdfWorker.read(getApplicationContext(),new File(getFilesDir(),id+".pdf"),index,"",true,(in,count)->{
                    Bitmap small=PdfWorker.bitmap(in);
                    in.readFloat();
                    small.prepareToDraw();
                    runOnUiThread(()->{ if (ticket==revision) target.setImageBitmap(small); });
                });
            } catch (Exception e) {
                runOnUiThread(()->target.setImageDrawable(symbol(R.drawable.folio_file,muted,32)));
            }
        });
    }

    private void meter(LinearLayout box,int done,int count) {
        ProgressBar progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setProgressTintList(android.content.res.ColorStateList.valueOf(dark?lime:ink));
        progress.setProgressBackgroundTintList(android.content.res.ColorStateList.valueOf(edge));
        progress.setMax(count);
        progress.setProgress(done);
        progress.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        box.addView(progress,FILL,dp(5));
    }

    @Override void notebook(int offset,boolean study) {
        revision++;
        returnPage=-1;
        doc=null;
        mode="notebook";
        if (!study || offset!=notebookOffset) revealed=false;
        notebookOffset=offset;
        studying=study;
        if (!study) deck=0;
        String subset=deck==0?"":" AND s.rowid IN (SELECT entry FROM members WHERE deck="+deck+")";
        if (deck!=0) db.execSQL("UPDATE decks SET cursor=? WHERE id=?",new Object[]{offset,deck});
        boolean paired=comparing && second!=0;
        boolean focus=study || comparing;
        up=()->{
            if (!focus) library();
            else {
                comparing=false;
                notebook(study?0:offset,false);
            }
        };
        screen(focus?null:navigation(1),true);
        String title=study?"Study":comparing?"Compare":"Notebook";
        LinearLayout top=bar(title,focus?"Notebook":null,focus?up:null);
        divider(root);
        int count=0,questions=0;
        try (Cursor c=db.rawQuery("SELECT count(*),count(nullif(question,'')) FROM saved s WHERE 1=1"+subset,null)) {
            if (c.moveToFirst()) { count=c.getInt(0); questions=c.getInt(1); }
        }
        if (!focus) icon(top,R.drawable.folio_plus,"New note",()->editMemo(0));
        if (!focus) {
            // Keep passage comparison visible even when the study actions need to scroll.
            HorizontalScrollView strip=new HorizontalScrollView(this);
            strip.setHorizontalScrollBarEnabled(true);
            strip.setScrollbarFadingEnabled(false);
            strip.setOverScrollMode(View.OVER_SCROLL_NEVER);
            strip.setHorizontalFadingEdgeEnabled(true);
            strip.setFadingEdgeLength(dp(24));
            LinearLayout tools=new LinearLayout(this);
            tools.setGravity(Gravity.CENTER_VERTICAL);
            tools.setPadding(dp(16),dp(8),dp(16),dp(8));
            strip.addView(tools);
            if (questions>0) tool(tools,"Study",R.drawable.folio_cards,()->{ deck=0; notebook(0,true); });
            tool(tools,"Make cards",R.drawable.folio_layers,this::studyCards);
            LinearLayout secondaryTools=row(root);
            if (getResources().getConfiguration().screenWidthDp<260*getResources().getConfiguration().fontScale)
                secondaryTools.setOrientation(LinearLayout.VERTICAL);
            secondaryTools.setPadding(dp(16),0,dp(16),0);
            if (count>1) tool(secondaryTools,"Compare passages",R.drawable.folio_list,()->{
                comparing=true;
                first=second=0;
                notebook(offset,false);
            });
            tool(tools,"Fact table",R.drawable.folio_table,()->new Comparison(this,worker).pick());
            root.addView(strip,FILL,WRAP);
            secondaryTools.bringToFront();
            tool(secondaryTools,"More",R.drawable.folio_more,()->new WorkspaceTools(this).notebook());
            divider(root);
        }
        if (study && questions>0) {
            pad(text(top,(offset+1)+" / "+questions,mono,13,muted),14,0);
            meter(root,offset+1,questions);
        }
        LinearLayout items=list();
        if (!focus && offset==0) {
            try (Cursor notes=db.rawQuery("SELECT id,body,draft,turn FROM memos ORDER BY id DESC",null)) {
                while (notes.moveToNext()) {
                    long note=notes.getLong(0);
                    String text=notes.isNull(2)?notes.getString(1):notes.getString(2);
                    TextView value=quote(items,text,18);
                    value.setMaxLines(6);
                    value.setEllipsize(android.text.TextUtils.TruncateAt.END);
                    LinearLayout actions=actions(items);
                    action(actions,notes.isNull(2)?"Edit note":"Resume draft",()->editMemo(note));
                    if (!notes.isNull(3)) {
                        String origin=chats.value("SELECT chat FROM turns WHERE id=?",notes.getString(3));
                        if (origin!=null) action(actions,"Conversation",()->choose(Long.parseLong(origin)));
                    }
                    divider(items);
                }
            }
        }
        if (count==0 || (study && questions==0)) {
            gap(items,30);
            text(items,"No saved passages",serif,26,ink);
            label(items,"Use Find in a PDF, then save a passage here.",16);
            gap(items,12);
            primary(items,"Open library",this::library);
            return;
        }
        if (comparing && !paired) {
            gap(items,12);
            heading(items,first==0?"Choose a passage":"Choose another passage",19);
        }
        int limit=study?1:12;
        String select="SELECT s.rowid,s.book,s.page,s.body,s.boxes,s.question,coalesce(b.title,'Removed PDF'),b.id FROM saved s LEFT JOIN books b ON s.book=b.id ";
        String sql=select+(study?"LEFT JOIN schedule t ON t.entry=s.rowid WHERE s.question<>''"+subset+" ORDER BY coalesce(t.due,0),":"ORDER BY ")+
            "s.rowid DESC LIMIT ? OFFSET ?";
        String[] args={""+(limit+1),""+offset};
        if (paired) {
            sql=select+"WHERE s.rowid IN (?,?) ORDER BY s.rowid=? DESC";
            args=new String[]{""+first,""+second,""+first};
        }
        boolean more;
        try (Cursor c=db.rawQuery(sql,args)) {
            more=c.getCount()>limit;
            if (c.getCount()==0 && offset>0) { notebook(Math.max(0,offset-limit),study); return; }
            boolean same=false;
            if (paired && c.moveToFirst()) {
                String q=c.getString(5);
                if (c.moveToNext() && !q.isEmpty() && q.equals(c.getString(5))) {
                    same=true;
                    gap(items,16);
                    heading(items,q,21);
                }
                c.moveToPosition(-1);
            }
            LinearLayout pair=paired && wide?row(items):items;
            if (pair!=items) pair.setGravity(Gravity.TOP);
            while (c.moveToNext() && c.getPosition()<limit) {
                String book=c.getString(1),body=c.getString(3),boxes=c.getString(4),question=c.getString(5);
                long entry=c.getLong(0);
                int source=c.getInt(2);
                String reference=c.getString(6)+"  ·  p. "+(source+1);
                LinearLayout item=items;
                if (pair!=items) {
                    item=column();
                    if (c.getPosition()>0) gap(pair,24);
                    flex(pair,item);
                } else if (c.getPosition()>0) divider(items);
                gap(item,study?32:16);
                if (comparing && !paired) {
                    boolean chosen=first==entry;
                    Button choice=source(item,(chosen?"Deselect · ":"")+reference,()->{
                        if (chosen) first=0;
                        else if (first==0) first=entry;
                        else second=entry;
                        notebook(offset,false);
                    });
                    choice.setSelected(chosen);
                    if (chosen) glyph(choice,R.drawable.folio_check,olive,18);
                    TextView snippet=quote(item,body,18);
                    snippet.setMaxLines(4);
                    snippet.setEllipsize(android.text.TextUtils.TruncateAt.END);
                    snippet.setTextIsSelectable(false);
                    snippet.setMinHeight(dp(56));
                    snippet.setSelected(chosen);
                    snippet.setOnClickListener(v->choice.performClick());
                    gap(item,12);
                    continue;
                }
                if (!question.isEmpty() && !same) {
                    if (study) {
                        TextView context=text(item,clean(c.getString(6)),medium,14,muted);
                        glyph(context,R.drawable.folio_file,muted,17);
                        context.setMaxLines(2);
                        context.setEllipsize(android.text.TextUtils.TruncateAt.END);
                        gap(item,16);
                        TextView q=text(item,question,serif,29,ink);
                        q.setAccessibilityHeading(true);
                    } else heading(item,question,18);
                    gap(item,10);
                }
                if (paired) {
                    String key=c.getPosition()==0?"A":"B";
                    LinearLayout tag=row(item);
                    TextView letter=text(tag,key,bold,14,olive);
                    letter.setBackground(shape(wash,20,0));
                    pad(letter,9,5);
                    gap(tag,10);
                    TextView file=text(tag,clean(c.getString(6)),medium,15,muted);
                    file.setMaxLines(2);
                    gap(item,8);
                }
                TextView excerpt=quote(item,body,study?23:19);
                LinearLayout actions=row(item);
                Button jump=source(actions,paired || study?"Open p. "+(source+1):reference,()->open(book,source,boxes));
                jump.setEnabled(!c.isNull(7));
                jump.setContentDescription(reference);
                jump.setLayoutParams(new LinearLayout.LayoutParams(WRAP,WRAP));
                jump.setMaxWidth(dp(Math.max(170,getResources().getConfiguration().screenWidthDp-132)));
                flex(actions,new Space(this));
                jump.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);
                if (study) {
                    String progress=chats.value("SELECT known FROM review WHERE entry=?",""+entry);
                    if (progress!=null) label(item,progress.equals("1")?"Known":"Review again",14);
                    String due=chats.value("SELECT due FROM schedule WHERE entry=?",""+entry);
                    if (due!=null) label(item,Long.parseLong(due)<=System.currentTimeMillis()?"Due now":
                        "Due "+java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.SHORT,java.text.DateFormat.SHORT)
                        .format(new Date(Long.parseLong(due))),14);
                    LinearLayout rate=actions(item);
                    for (int score:new int[]{0,1}) action(rate,score==1?"Known":"Again",()->{
                        db.beginTransaction();
                        try {
                            db.execSQL("INSERT INTO grades(entry,known,reviewed) VALUES(?,?,?)",new Object[]{entry,score,System.currentTimeMillis()});
                            db.execSQL("INSERT OR REPLACE INTO review VALUES(?,?)",new Object[]{entry,score});
                            String previous=chats.value("SELECT days FROM schedule WHERE entry=?",""+entry);
                            int days=score==0?0:previous==null?1:Math.min(90,Math.max(1,Integer.parseInt(previous)*2));
                            long nextReview=System.currentTimeMillis()+(days==0?600000L:days*86400000L);
                            db.execSQL("INSERT OR REPLACE INTO schedule VALUES(?,?,?)",new Object[]{entry,days,nextReview});
                            db.setTransactionSuccessful();
                        } finally { db.endTransaction(); }
                        revealed=false;
                        notebook(0,true);
                    });
                    if (!revealed) {
                        rate.setVisibility(View.GONE);
                        excerpt.setVisibility(View.GONE);
                        actions.setVisibility(View.GONE);
                        Button reveal=button(item,"Reveal passage");
                        primaryStyle(reveal);
                        reveal.setOnClickListener(v->{
                            revealed=true;
                            v.setVisibility(View.GONE);
                            actions.setVisibility(View.VISIBLE);
                            rate.setVisibility(View.VISIBLE);
                            excerpt.setVisibility(View.VISIBLE);
                            excerpt.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
                            enter(excerpt);
                            enter(actions);
                        });
                    }
                } else if (!comparing) {
                    gap(actions,6);
                    icon(actions,R.drawable.folio_more,"Passage options",()->passageOptions(entry,body,reference,offset));
                }
                gap(item,20);
            }
        }
        if (!paired && (study || offset>0 || more)) {
            divider(root);
            LinearLayout nav=row(root);
            pad(nav,8,5);
            Button prev=action(nav,"Previous",()->notebook(offset-limit,study));
            prev.setEnabled(offset>0);
            prev.setAlpha(offset>0?1f:.45f);
            flex(nav,new Space(this));
            if (more) primary(nav,"Next",()->notebook(offset+limit,study));
            else if (study) primary(nav,"Finish",up);
        }
    }

    private void studyCards() {
        LinearLayout form=form();
        Dialog picker=panel("Create study cards",form,false);
        label(form,"Choose a PDF to preview fill-in-the-blank cards. Generated locally from its text.",15);
        try (Cursor c=db.rawQuery("SELECT id,title FROM books ORDER BY rowid DESC",null)) {
            if (c.getCount()==0) action(form,"Open library",()->{ picker.dismiss(); library(); });
            while (c.moveToNext()) {
                String book=c.getString(0);
                tool(form,c.getString(1),"",R.drawable.folio_file,()->{
                    picker.dismiss();
                    LinearLayout cards=form();
                    Dialog preview=panel("Study cards",cards,false);
                    int count=0;
                    try (Cursor passages=db.rawQuery("SELECT page,body,boxes FROM passages WHERE book=? ORDER BY rowid LIMIT 100",new String[]{book})) {
                        while (count<10 && passages.moveToNext()) {
                            int page=passages.getInt(0);
                            String body=passages.getString(1),boxes=passages.getString(2);
                            String question=StudyCards.blank(body);
                            if (question==null) continue;
                            count++;
                            label(cards,question,17);
                            quote(cards,body,17).setMaxLines(4);
                            Button save=button(cards,"Save card · p. "+(page+1));
                            save.setOnClickListener(v->{
                                db.execSQL("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)",new Object[]{book,page,body,boxes,question});
                                db.execSQL("UPDATE saved SET question=? WHERE book=? AND page=? AND body=? AND boxes=? AND question=''",
                                    new Object[]{question,book,page,body,boxes});
                                save.setText(R.string.saved);
                                save.setEnabled(false);
                            });
                            divider(cards);
                        }
                    }
                    if (count==0) label(cards,"No suitable text found. Save a passage with a question instead.",15);
                    preview.setOnDismissListener(x->{ if (!isFinishing() && !isDestroyed() && !isChangingConfigurations()) notebook(0,false); });
                });
            }
        }
    }

    private void editMemo(long id) {
        LinearLayout form=form();
        Dialog d=panel("Note",form,false);
        EditText edit=field(form,"Write a note");
        long[] note={id};
        if (id!=0) edit.setText(chats.value("SELECT coalesce(draft,body) FROM memos WHERE id=?",""+id));
        watch(edit,s->{
            if (note[0]==0) {
                ContentValues values=new ContentValues();
                values.put("body","");
                values.put("draft",s);
                note[0]=db.insertOrThrow("memos",null,values);
            } else db.execSQL("UPDATE memos SET draft=? WHERE id=?",new Object[]{s,note[0]});
        });
        d.setOnDismissListener(x->{ if (!isDestroyed() && !isFinishing() && !isChangingConfigurations()) notebook(0,false); });
        primary(form,"Save",()->{
            String text=edit.getText().toString().trim();
            if (text.isEmpty()) { edit.setError("Write a note first."); return; }
            db.execSQL("UPDATE memos SET body=?,draft=NULL WHERE id=?",new Object[]{text,note[0]});
            d.dismiss();
        });
        action(form,"Delete note",()->confirm("Delete note?","This removes the note and draft.","Delete",()->{
            db.delete("memos","id=?",new String[]{""+note[0]}); d.dismiss();
        }));
    }

    @Override void workspace(List<String> books) {
        new Comparison(this,worker).show(books);
    }

    private void passageOptions(long entry,String body,String reference,int offset) {
        LinearLayout content=form();
        Dialog options=panel("Passage",content,false);
        tool(content,"Edit study question","",R.drawable.folio_cards,()->{
            options.dismiss();
            LinearLayout edit=form();
            Dialog d=panel("Study question",edit,false);
            EditText q=field(edit,"Question");
            q.setText(chats.value("SELECT question FROM saved WHERE rowid=?",""+entry));
            primary(edit,"Save",()->{
                String question=q.getText().toString().trim();
                if (question.length()>500) { q.setError("Use up to 500 characters."); return; }
                db.execSQL("UPDATE saved SET question=? WHERE rowid=?",new Object[]{question,entry});
                d.dismiss(); notebook(offset,false);
            });
        });
        tool(content,"Copy with reference","",R.drawable.folio_copy,()->{
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Passage",body+"\n\n"+reference));
            options.dismiss();
        });
        divider(content);
        tool(content,"Remove from Notebook","",R.drawable.folio_trash,()->{
            options.dismiss();
            confirm("Remove passage?","The study question will also be removed.","Remove",()->{
                try {
                    db.delete("members","entry=?",new String[]{""+entry});
                    db.delete("grades","entry=?",new String[]{""+entry});
                    db.delete("schedule","entry=?",new String[]{""+entry});
                    db.delete("review","entry=?",new String[]{""+entry});
                    db.delete("saved","rowid=?",new String[]{""+entry});
                    notebook(offset,false);
                } catch (android.database.SQLException e) { notice("Could not remove this passage."); }
            });
        });
    }

    @Override void settings() {
        revision++;
        doc=null;
        mode="settings";
        notebookOffset=-1;
        comparing=studying=false;
        screen(navigation(2),true);
        up=this::library;
        bar("Settings",null,null);
        divider(root);
        LinearLayout items=list();
        section(items,"Models");
        String[] titles={"Answers","Cloud embeddings","Images"};
        SharedPreferences[] slots={prefs,embedding,vision};
        for (int i=0;i<slots.length;i++) {
            int target=i;
            SharedPreferences slot=slots[i];
            tool(items,titles[i],slot.contains("key")?Answers.provider(slot)+" · "+slot.getString("model",""):"Off",
                 0,()->configure(target));
            divider(items);
        }
        answerPreferences(items);
        section(items,"Privacy");
        int remembered=rememberedConsents().size();
        tool(items,"Remembered consent",remembered==0?"Nothing remembered":remembered+(remembered==1?" permission":" permissions"),
            0,this::consents);
        divider(items);
        section(items,"Appearance");
        SharedPreferences appearance=getSharedPreferences("appearance",MODE_PRIVATE);
        String theme=appearance.getString("theme","System");
        segments(items,new String[]{"System","Light","Dark"},theme,name->{
            if (theme.equals(name)) return;
            appearance.edit().putString("theme",name).apply();
            recreate();
        });
        section(items,"Storage");
        tool(items,"Back up library","Optional password protection",0,()->{
            LinearLayout body=form();
            Dialog d=panel("Back up library",body,false);
            label(body,"Includes chats, drafts, saved passages, study progress and searchable text. Keep this file private. Provider keys and settings stay on this device.",15);
            for (boolean originals:new boolean[]{true,false}) action(body,originals?"Include PDFs":"Without PDFs",()->{
                d.dismiss();
                startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,"RAG-PDF.backup"),originals?3:4);
            });
        });
        tool(items,"Restore library","Preview a backup",0,()->startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"),5));
        tool(items,"License and source","AGPL-3.0-only",0,()->startActivity(new Intent(Intent.ACTION_VIEW,
            Uri.parse("https://github.com/Rakshak-D/rag-pdf#license"))));
        File mini=new File(getFilesDir(),"mini.onnx");
        TextView size=label(items,"Measuring storage…",15);
        worker.execute(()->{
            long total=0;
            File[] files=getFilesDir().listFiles();
            if (files!=null) for (File file:files) if (file.getName().endsWith(".pdf")) total+=file.length();
            String value=android.text.format.Formatter.formatFileSize(this,total);
            runOnUiThread(()->size.setText(getString(R.string.pdf_storage,value)));
        });
        divider(items);
        if (mini.isFile()) tool(items,"MiniLM","On device · "+android.text.format.Formatter.formatFileSize(this,mini.length()),
            R.drawable.folio_layers,()->confirm("Remove MiniLM?","Your PDFs and indexes stay here. Search uses keywords until you install the model again.","Remove model",()->{
                if (!mini.delete()) notice("Could not remove the model.");
                settings();
            }));
        else label(items,"Use Index in an open PDF to install MiniLM.",15);
    }

    /** Preference keys that remember an earlier "Send" answer: general chat per provider, and chat + provider + documents. */
    private List<String> rememberedConsents() {
        List<String> keys=new ArrayList<>();
        for (Map.Entry<String,?> e:prefs.getAll().entrySet()) {
            String k=e.getKey();
            if ((k.startsWith("consent.") && Boolean.TRUE.equals(e.getValue())) || (k.startsWith("sent.") && e.getValue() instanceof String && !((String)e.getValue()).isEmpty())) keys.add(k);
        }
        Collections.sort(keys);
        return keys;
    }

    /** Forget what was agreed for one provider; the next send to it asks again. */
    void forgetConsent(String provider) {
        SharedPreferences.Editor edit=prefs.edit();
        edit.remove("consent."+provider);
        for (Map.Entry<String,?> e:prefs.getAll().entrySet())
            if (e.getKey().startsWith("sent.") && e.getValue() instanceof String && ((String)e.getValue()).startsWith(provider+"|")) edit.remove(e.getKey());
        edit.apply();
    }

    private void consents() {
        LinearLayout body=column();
        pad(body,20,4);
        LinearLayout footer=column();
        footer.setPadding(dp(16),dp(8),dp(16),dp(12));
        Dialog[] d={null};
        Runnable[] fill={null};
        fill[0]=()->{
            body.removeAllViews();
            List<String> keys=rememberedConsents();
            if (keys.isEmpty()) {
                label(body,"Every send will ask first.",16);
                return;
            }
            Map<String,int[]> byProvider=new TreeMap<>();
            for (String k:keys) {
                String provider=k.startsWith("consent.")?k.substring(8):prefs.getString(k,"").split("\\|",2)[0];
                int[] n=byProvider.computeIfAbsent(provider,x->new int[2]);
                if (k.startsWith("consent.")) n[0]=1; else n[1]++;
            }
            for (Map.Entry<String,int[]> e:byProvider.entrySet()) {
                String provider=e.getKey();
                String detail=(e.getValue()[0]>0?"General chat":"")+(e.getValue()[0]>0 && e.getValue()[1]>0?" · ":"")+
                    (e.getValue()[1]>0?e.getValue()[1]+(e.getValue()[1]==1?" chat with documents":" chats with documents"):"");
                LinearLayout row=row(body);
                row.setMinimumHeight(dp(64));
                LinearLayout names=column();
                text(names,provider,medium,16,ink);
                text(names,detail,regular,14,muted);
                flex(row,names);
                Button forget=action(row,"Forget",()->{ forgetConsent(provider); fill[0].run(); });
                forget.setContentDescription("Forget permission for "+provider);
                forget.setTextColor(danger);
                forget.setMinHeight(dp(48));
                divider(body);
            }
        };
        fill[0].run();
        Button done=primary(footer,"Done",()->{ d[0].dismiss(); settings(); });
        d[0]=sheet("Remembered consent",body,footer,false);
        d[0].show();
    }

    private void section(LinearLayout items,String name) {
        gap(items,22);
        heading(items,name,18);
        gap(items,10);
    }

    private void segments(LinearLayout form,String[] names,String current,java.util.function.Consumer<String> select) {
        LinearLayout options=row(form);
        options.setBackground(shape(tint,radius,0));
        pad(options,3,3);
        for (String name:names) {
            Button b=button(options,name);
            b.setTextSize(14);
            // At the largest text sizes three labels cannot all keep their size: shrink to fit rather than break a word.
            b.setSingleLine(true);
            b.setAutoSizeTextTypeUniformWithConfiguration(10,14,1,android.util.TypedValue.COMPLEX_UNIT_SP);
            pad(b,2,6);
            b.setMinHeight(dp(48));
            flex(options,b);
            boolean selected=name.equals(current);
            b.setSelected(selected);
            surface(b,selected?sheet:0,small,0);
            b.setOnClickListener(v->{
                for (int i=0;i<options.getChildCount();i++) {
                    View child=options.getChildAt(i);
                    child.setSelected(v==child);
                    surface(child,v==child?sheet:0,small,0);
                }
                select.accept(name);
            });
        }
    }

    @Override void configure(int target) {
        boolean search=target==1,picture=target==2;
        SharedPreferences slot=search?embedding:picture?vision:prefs;
        String current=slot.contains("key")?Answers.provider(slot):"Gemini";
        String[] selected={current};
        LinearLayout form=form();
        String[] pending={""};
        Button credentials=new Button(this,null,0);
        EditText model=new EditText(this);
        TextView error=new TextView(this);
        String[] names=search?new String[]{"Gemini","OpenAI"}:new String[]{"Gemini","OpenAI","Groq","xAI","Anthropic","OpenRouter"};
        String title=search?"Cloud embeddings":picture?"Images":"Answers";
        String saved="Replace saved key";
        Button providerChoice=button(form,current);
        Button remove=new Button(this,null,0);
        int[] revision={0};
        boolean[] writing={false};
        providerChoice.setOnClickListener(v->{
            if (writing[0]) return;
            LinearLayout options=form();
            Dialog picker=panel("Choose provider",options,true);
            for (String name:names) {
                boolean known=Answers.saved(slot,name);
                String detail=known?"Key saved · "+Answers.model(slot,name):"Not configured";
                tool(options,name,detail,0,()->{
                    picker.dismiss();
                    if (name.equals(selected[0])) return;
                    revision[0]++;
                    selected[0]=name;
                    providerChoice.setText(name);
                    pending[0]="";
                    error.setText("");
                    credentials.setText(known?saved:"Add API key");
                    remove.setVisibility(known?View.VISIBLE:View.GONE);
                    model.setText(Answers.model(slot,name));
                });
            }
        });
        gap(form,18);
        styleButton(credentials,Answers.saved(slot,current)?saved:"Add API key");
        surface(credentials,sub,radius,line);
        form.addView(credentials,FILL,WRAP);
        gap(form,6);
        LinearLayout modelBar=row(form);
        flex(modelBar,text(modelBar,"Model",medium,14,ink));
        Button discover=button(modelBar,"List models");
        glyph(discover,R.drawable.folio_refresh,muted,16);
        styleField(form,model,search?"Embedding model ID":picture?"Vision model ID":"Chat model ID");
        model.setSingleLine();
        model.setText(Answers.model(slot,current));
        model.setSaveEnabled(false);
        gap(form,14);
        text(form,search?"Indexing sends passages from this PDF. Hybrid search sends queries. Charges may apply.":
            picture?"Only the previewed image and your question are sent. Charges may apply.":
            "Chat sends recent messages and any selected evidence. Charges may apply.",regular,14,muted);
        error.setTextColor(danger);
        error.setTypeface(medium);
        error.setTextSize(14);
        form.addView(error,FILL,WRAP);
        error.setVisibility(View.GONE);
        error.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence s,int start,int count,int after) {}
            public void onTextChanged(CharSequence s,int start,int before,int count) {}
            public void afterTextChanged(android.text.Editable s) { error.setVisibility(s.length()==0?View.GONE:View.VISIBLE); }
        });
        gap(form,12);
        error.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        pad(error,0,8);
        Dialog dialog=panel(title,form,true);
        dialog.setOnDismissListener(d->pending[0]="");
        credentials.setOnClickListener(v->{
            LinearLayout entry=form();
            EditText key=field(entry,"API key");
            key.setSingleLine();
            key.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
            key.setSaveEnabled(false);
            key.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
            key.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
            key.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
            gap(entry,14);
            Dialog secure=panel(selected[0]+" API key",entry,true);
            secure.setOnDismissListener(d->key.setText(""));
            primary(entry,"Use key",()->{
                String value=key.getText().toString().trim();
                if (!value.matches("[!-~]{1,4096}")) { key.setError(getString(R.string.enter_key)); return; }
                dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
                revision[0]++;
                pending[0]=value;
                credentials.setText(R.string.replace_key);
                error.setText("");
                secure.dismiss();
            });
            showKeyboard(key);
        });
        discover.setOnClickListener(v->{
            String choice=selected[0];
            String entered=pending[0];
            if (!entered.matches("[!-~]{1,4096}") && !(entered.isEmpty() && Answers.saved(slot,choice))) {
                error.setText(R.string.enter_key); return;
            }
            int request=++revision[0];
            discover.setEnabled(false);
            error.setText("");
            worker.execute(()->{
                List<String> models=new ArrayList<>();
                String issue="";
                try {
                    String secret=entered.isEmpty()?Answers.stored(slot,choice):entered;
                    models.addAll(ModelCatalog.list(choice,secret,target,Answers::request));
                    if (models.isEmpty()) issue="No models listed. Enter an ID manually.";
                } catch (Exception e) {
                    issue=e instanceof Answers.Failure?e.getMessage():"Cannot list models. Enter an ID manually.";
                }
                String failure=issue;
                runOnUiThread(()->{
                    discover.setEnabled(true);
                    if (!model.isAttachedToWindow() || request!=revision[0] || !choice.equals(selected[0])) return;
                    if (!failure.isEmpty()) { error.setText(failure); return; }
                    LinearLayout list=form();
                    Dialog picker=panel("Choose a model",list,true);
                    for (String id:models) tool(list,id,"",0,()->{ model.setText(id); picker.dismiss(); });
                });
            });
        });
        LinearLayout footer=actions(form);
        styleButton(remove,"Remove key");
        remove.setTextColor(danger);
        remove.setVisibility(Answers.saved(slot,current)?View.VISIBLE:View.GONE);
        footer.addView(remove,WRAP,WRAP);
        java.util.function.Consumer<Boolean> persist=deleting->{
            if (writing[0]) return;
            String m=model.getText().toString().trim(), k=pending[0], choice=selected[0];
            if (!deleting && (!m.matches("[A-Za-z0-9._:/-]{1,120}") ||
                    (k.isEmpty() && !Answers.saved(slot,choice)) || (!k.isEmpty() && m.contains(k)))) {
                error.setText(R.string.enter_model); return;
            }
            writing[0]=true;
            revision[0]++;
            credentials.setEnabled(false);
            model.setEnabled(false);
            discover.setEnabled(false);
            worker.execute(()->{
                try {
                    if (deleting) Answers.remove(slot,choice);
                    else Answers.save(slot,choice,m,k);
                    // A different credential is a different account that would receive the data: ask again.
                    if (slot==prefs && (deleting || !k.isEmpty())) forgetConsent(choice);
                } catch (Exception e) {
                    runOnUiThread(()->{
                        writing[0]=false;
                        credentials.setEnabled(true);
                        model.setEnabled(true);
                        discover.setEnabled(true);
                        error.setText(R.string.key_failure);
                    });
                    return;
                }
                runOnUiThread(()->{
                    if (!dialog.isShowing() || isDestroyed()) return;
                    dialog.dismiss();
                    if ("settings".equals(mode)) settings();
                    else if ("chat".equals(mode)) conversation();
                    else notice(deleting?"Key removed.":"Model saved.");
                });
            });
        };
        remove.setOnClickListener(v->confirm("Remove "+selected[0]+" key?",
            "Only the saved key for "+title.toLowerCase(Locale.ROOT)+" will be removed.",
            "Remove",()->persist.accept(true)));
        primary(footer,"Save",()->persist.accept(false));
    }

    private void index(String id) {
        String cloud=embedding.contains("key")?Answers.provider(embedding)+" · "+embedding.getString("model",""):"Configure cloud embeddings";
        LinearLayout form=form();
        String active="Keywords only";
        try (Cursor c=db.rawQuery("SELECT space FROM spaces WHERE book=?",new String[]{id})) {
            if (c.moveToFirst()) active=c.getString(0).startsWith("cloud:")?"Cloud embeddings":"MiniLM";
        }
        Dialog d=panel("Search this PDF",form,false);
        text(form,"Current index · "+active,medium,14,muted);
        gap(form,8);
        tool(form,"MiniLM","On this device",R.drawable.folio_layers,()->{d.dismiss(); chooseIndex(id,false,cloud);});
        divider(form);
        tool(form,"Cloud embeddings",cloud,R.drawable.folio_external,()->{
            d.dismiss();
            if (!embedding.contains("key")) configure(1); else chooseIndex(id,true,cloud);
        });
        divider(form);
        tool(form,"Keywords only","No model required",R.drawable.folio_search,()->{
            d.dismiss();
            confirm("Use keywords only?","Remove this PDF’s vector index? You can rebuild it later.","Use keywords",()->{
                db.beginTransaction();
                try {
                    db.execSQL("DELETE FROM spaces WHERE book=?",new Object[]{id});
                    db.execSQL("DELETE FROM vectors WHERE book=?",new Object[]{id});
                    db.setTransactionSuccessful();
                    notice("Keyword search enabled.");
                } finally { db.endTransaction(); }
            });
        });
    }

    private void chooseIndex(String id,boolean remote,String cloud) {
        int n;
        try (Cursor c=db.rawQuery("SELECT count(*) FROM passages WHERE book=?",new String[]{id})) {
            c.moveToFirst(); n=c.getInt(0);
        }
        if (n==0 || n>5000) { notice("Use a PDF with 1 to 5,000 text passages."); return; }
        confirm("Index this PDF?",remote?
            "Send "+n+" passages to "+cloud+" in "+((n+7)/8)+" requests? Hybrid search also sends queries. Charges may apply.":
            "Index on this device. Downloads 23 MB from Hugging Face on first use.","Index",()->build(id,remote));
    }

    private void build(String id,boolean cloud) {
        String expected=cloud?Vectors.cloudSpace(embedding):null;
        int ticket=++revision;
        mode="indexing";
        up=()->open(id,page,highlightBoxes);
        TextView info=busy("Preparing search…");
        action((LinearLayout)info.getParent(),"Cancel",up);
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

    private void backupPrompt(int code,Uri uri) {
        LinearLayout body=form();
        Dialog dialog=panel(code==5?"Open backup":"Protect backup",body,true);
        label(body,code==5?"Enter the password for an encrypted backup. Leave blank for unencrypted files.":
            "Without a password the backup is unencrypted. Encrypted backups are limited to 16 MiB. Keep the password safe.",15);
        EditText input=field(body,"Backup password");
        input.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        input.setSaveEnabled(false);
        input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        input.setFreezesText(false);
        action(body,code==5?"Preview":"Save backup",()->{
            if (code!=5 && input.length()>0 && input.length()<12) {
                input.setError("Use at least 12 characters."); return;
            }
            char[] pass=new char[input.length()];
            input.getText().getChars(0,pass.length,pass,0);
            input.setText("");
            dialog.dismiss();
            backup(code,uri,null,pass);
        });
    }

    private void backup(int code,Uri uri,LibraryBackup.Preview approved,char[] password) {
        if (chats.busy()) { notice("Stop the active answer first."); return; }
        busy(code==5?"Checking backup…":"Writing backup…");
        worker.execute(()->{
            try {
                if (code==5) {
                    LibraryBackup.Preview preview;
                    try (InputStream raw=getContentResolver().openInputStream(uri)) {
                        preview=LibraryBackup.read(ProtectedBackup.reader(raw,password),db,prefs,getFilesDir(),approved);
                    }
                    if (approved==null) {
                        char[] copy=password.clone();
                        runOnUiThread(()->{
                            if (isDestroyed()) { Arrays.fill(copy,(char)0); return; }
                            settings();
                            confirm("Restore library?",preview.summary(),"Restore",()->backup(5,uri,preview,copy.clone()))
                                .setOnDismissListener(x->Arrays.fill(copy,(char)0));
                        });
                        return;
                    }
                } else {
                    ProtectedBackup.save(getCacheDir(),password,()->getContentResolver().openOutputStream(uri,"wt"),
                        stream->LibraryBackup.write(db,prefs,getFilesDir(),stream,code==3));
                }
                runOnUiThread(()->{
                    if (isDestroyed()) return;
                    if (code==5) { chat=0; choose(0); } else settings();
                    notice(code==5?"Library restored. Configure providers separately.":"Backup saved. Keep the file private.");
                });
            } catch (Exception error) {
                runOnUiThread(()->{
                    if (!isDestroyed()) { settings(); notice(error instanceof ProtectedBackup.TooLarge
                        ? "Encrypted backups support up to 16 MiB. Try backing up without PDFs."
                        : "Check the password, file size and free space. Restore needs an empty library."); }
                });
            } finally { Arrays.fill(password,(char)0); }
        });
    }

    @Override protected void onActivityResult(int code,int result,Intent data) {
        super.onActivityResult(code,result,data);
        if (code==6) {
            if (result==RESULT_OK && data!=null && data.getData()!=null && "content".equals(data.getData().getScheme()))
                writeExport(data.getData());
            return;
        }
        if (code>=3 && code<=5 && result==RESULT_OK && data!=null && data.getData()!=null &&
                "content".equals(data.getData().getScheme())) {
            backupPrompt(code,data.getData());
            return;
        }
        if ((code != 1 && code != 2) || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if ("content".equals(uri.getScheme())) {
            if (code==2) importForChat(uri);
            else importPdf(uri);
        }
    }

    @Override void attachImport() {
        if (chats.books(chat).size()>=6) { notice("Choose up to six PDFs."); return; }
        startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("application/pdf"),2);
    }

    void importForChat(Uri uri) {
        final long owner=chat;
        final int ticket=++revision;
        mode="importing";
        up=this::conversation;
        TextView progress=busy("Reading PDF…");
        worker.execute(()->{
            try {
                String book=ingest(uri,progress);
                runOnUiThread(()->{
                    if (ticket!=revision) return;
                    List<String> ids=chats.books(owner);
                    if (!ids.contains(book)) ids.add(book);
                    else notice("Already attached.");
                    chats.attach(owner,ids);
                    conversation();
                });
            } catch (Exception e) {
                runOnUiThread(()->{ if (ticket==revision) { conversation(); notice("Cannot attach this PDF. Check the file and storage."); } });
            }
        });
    }

    private void importPdf(Uri uri) {
        int ticket=++revision;
        mode="importing";
        up=this::library;
        TextView progress=busy("Reading PDF…");
        worker.execute(() -> {
            try {
                String id = ingest(uri,progress);
                runOnUiThread(() -> { if (ticket==revision && mode.equals("importing")) open(id,prefs.getInt(id,0),""); });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (ticket==revision && mode.equals("importing")) {
                        library();
                        confirm("Could not import PDF","Choose an unlocked PDF up to 64 MB and 500 pages.","Choose PDF",this::pickPdf);
                    }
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

    String title(String id) {
        try (Cursor c=db.rawQuery("SELECT title FROM books WHERE id=?",new String[]{id})) {
            return c.moveToFirst()?clean(c.getString(0)):"PDF";
        }
    }

    // Serialize access on worker. A source sheet and its reader use exactly the same pixels.
    private static final class Render {
        String id,boxes;
        int page,count;
        Bitmap bitmap;
        float focus;
    }
    private Render lastRender;

    private Render render(String id,int index,String boxes) throws Exception {
        Render old=lastRender;
        if (old!=null && old.page==index && old.id.equals(id) && old.boxes.equals(boxes)) return old;
        lastRender=null;
        Render result=new Render();
        result.id=id;
        result.page=index;
        result.boxes=boxes;
        PdfWorker.read(getApplicationContext(),new File(getFilesDir(),id+".pdf"),index,boxes,(in,count)->{
            result.count=count;
            result.bitmap=PdfWorker.bitmap(in);
            float target=in.readFloat();
            if (!Float.isFinite(target)) throw new IOException();
            result.focus=Math.max(0,Math.min(1,target));
        });
        result.bitmap.prepareToDraw();
        lastRender=result;
        return result;
    }

    private TextView loading;
    private Button previousPage,nextPage,pageNumber;
    private Bundle pendingCrop;

    @Override void open(String id,int index,String boxes) {
        if (doc!=null && (!doc.equals(id) || page!=index || !highlightBoxes.equals(boxes))) readerPosition=null;
        boolean reuse=currentPage!=null && id.equals(doc);
        doc=id;
        page=index;
        mode="reader";
        highlightBoxes=boxes;
        prefs.edit().putInt(id,returnPage<0?index:returnPage).putString("recent",id).apply();
        if (!reuse) readerLayout(id);
        int ticket=++revision;
        PageImage image=currentPage;
        image.animate().cancel();
        image.setTranslationY(0);
        image.setAlpha(1f);
        image.turn=null;
        image.setImageDrawable(null);
        image.setVisibility(View.VISIBLE);
        image.restore(readerPosition);
        image.setContentDescription("PDF page "+(index+1));
        loading.setText(R.string.opening);
        loading.setVisibility(View.INVISIBLE);
        // Short reads should never flash a loading message.
        image.postDelayed(()->{
            if (ticket==revision && image.getDrawable()==null) loading.setVisibility(View.VISIBLE);
        },180);
        previousPage.setEnabled(index>0);
        previousPage.setAlpha(index>0?1f:.35f);
        nextPage.setEnabled(false);
        nextPage.setAlpha(.35f);
        pageNumber.setEnabled(false);
        pageNumber.setText(String.format(Locale.getDefault(),"%d",index+1));
        worker.execute(()->{
            if (ticket!=revision) return;
            try {
                Render result=render(id,index,boxes);
                runOnUiThread(()->{
                    if (ticket!=revision) return;
                    loading.setVisibility(View.INVISIBLE);
                    image.focusY=result.focus;
                    image.setImageBitmap(result.bitmap);
                    int count=result.count;
                    pageNumber.setText(getString(R.string.page_position,index+1,count));
                    pageNumber.setContentDescription("Page "+(index+1)+" of "+count+". Go to page");
                    pageNumber.setOnClickListener(v->goTo(id,count));
                    pageNumber.setEnabled(true);
                    nextPage.setEnabled(index+1<count);
                    nextPage.setAlpha(nextPage.isEnabled()?1:.35f);
                    image.turn=by->{ if (index+by>=0 && index+by<count) open(id,index+by,""); };
                    if (!boxes.isEmpty()) enter(image);
                    if (pendingCrop!=null) {
                        Bundle info=pendingCrop;
                        pendingCrop=null;
                        preview(image,id,index,info.getParcelable("region",RectF.class),info.getString("value",""));
                    }
                });
            } catch (Exception e) {
                runOnUiThread(()->{ if (ticket==revision) {
                    loading.setText(R.string.cannot_read);
                    loading.setVisibility(View.VISIBLE);
                    image.setVisibility(View.INVISIBLE);
                }});
            }
        });
    }

    private void readerLayout(String id) {
        screen(null,true);
        String backTo=fromChat || returnPage>=0?"Conversation":notebookOffset>=0?
            comparing?"Compare":studying?"Study":"Notebook":"Library";
        up=()->{
            if (immersive) { fullScreen(false); return; }
            if (fromChat) { conversation(); return; }
            if (returnPage>=0) {
                page=returnPage;
                highlightBoxes=returnBoxes;
                returnPage=-1;
                readerPosition=returnPosition;
                returnPosition=null;
                currentPage=null;
                history();
            } else if (notebookOffset>=0) notebook(notebookOffset,studying);
            else library();
        };
        LinearLayout top=bar(title(id),backTo,up);
        icon(top,R.drawable.folio_text,"Page text",()->pageText(id,page));
        icon(top,R.drawable.folio_search,"Find",()->prompt());
        icon(top,R.drawable.folio_more,"Reader options",()->{
            LinearLayout menu=form();
            Dialog d=panel("Reader",menu,false);
            tool(menu,"Bookmarks","Save or reopen pages",R.drawable.folio_bookmark,()->{
                d.dismiss();
                LinearLayout list=form();
                Dialog bookmarks=panel("Bookmarks",list,false);
                boolean present=chats.value("SELECT page FROM bookmarks WHERE book=? AND page=?",id,""+page)!=null;
                action(list,present?"Remove this bookmark":"Bookmark this page",()->{
                    db.execSQL(present?"DELETE FROM bookmarks WHERE book=? AND page=?":"INSERT OR IGNORE INTO bookmarks VALUES(?,?)",
                        new Object[]{id,page});
                    bookmarks.dismiss();
                });
                try (Cursor pages=db.rawQuery("SELECT page FROM bookmarks WHERE book=? ORDER BY page",new String[]{id})) {
                    while (pages.moveToNext()) {
                        int target=pages.getInt(0);
                        action(list,"Page "+(target+1),()->{ bookmarks.dismiss(); open(id,target,""); });
                    }
                }
            });
            tool(menu,"Full screen","Use Back to restore controls",0,()->{ d.dismiss(); fullScreen(true); });
            tool(menu,"Index","Search settings for this PDF",R.drawable.folio_layers,()->{d.dismiss(); index(id);});
            tool(menu,"Manage document","Rename or remove this PDF",0,()->{d.dismiss(); manage(id);});
        });
        divider(root);
        FrameLayout canvas=new FrameLayout(this);
        canvas.setBackgroundColor(paper);
        pad(canvas,10,10);
        flex(root,canvas);
        loading=new TextView(this);
        loading.setText(R.string.opening);
        loading.setTextColor(muted);
        loading.setTypeface(regular);
        loading.setGravity(Gravity.CENTER);
        canvas.addView(loading,FILL,FILL);
        PageImage image=currentPage=new PageImage(this);
        image.setTooltipText("Double-tap or pinch to zoom");
        canvas.addView(image,FILL,FILL);
        divider(root);
        LinearLayout nav=row(root);
        pad(nav,4,5);
        previousPage=icon(nav,R.drawable.folio_left,"Previous",()->open(id,page-1,""));
        pageNumber=button(nav,"");
        pageNumber.setTypeface(mono);
        pageNumber.setTextSize(13);
        pageNumber.setContentDescription("Go to page");
        pad(pageNumber,4,0);
        nextPage=icon(nav,R.drawable.folio_right,"Next",()->open(id,page+1,""));
        flex(nav,new Space(this));
        icon(nav,R.drawable.folio_crop,"Ask about visible area",()->preview(image,id,page,image.visiblePage(),""));
        if (returnPage<0 && !fromChat) {
            Button ask=primary(nav,"Ask",this::history);
            pad(ask,14,6);
            glyph(ask,R.drawable.folio_chat,onAccent,18);
        } else icon(nav,R.drawable.folio_chat,"Return to conversation",up);
    }

    void fullScreen(boolean on) {
        immersive=on;
        for (int i=0;i<root.getChildCount();i++) {
            View child=root.getChildAt(i);
            if (!(child instanceof FrameLayout)) child.setVisibility(on?View.GONE:View.VISIBLE);
        }
        WindowInsetsController system=getWindow().getInsetsController();
        if (on) {
            system.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            system.hide(WindowInsets.Type.systemBars());
        } else system.show(WindowInsets.Type.systemBars());
    }

    private void manage(String id) {
        LinearLayout body=form();
        Dialog d=panel("Document",body,false);
        EditText name=field(body,"Document name");
        name.setText(title(id));
        action(body,"Rename",()->{
            String title=name.getText().toString().trim();
            if (title.isBlank() || title.length()>200) { name.setError("Enter 1 to 200 characters."); return; }
            db.execSQL("UPDATE books SET title=? WHERE id=?",new Object[]{title,id});
            d.dismiss(); library();
        });
        action(body,"Remove from library",()->{
            d.dismiss();
            confirm("Remove PDF?","Remove the local copy and index. Messages and saved excerpts stay, but the original page will be unavailable.","Remove",()->{
                if (chats.busy()) { notice("Finish the current answer first."); return; }
                if (!id.matches("[0-9a-f]{1,64}")) return;
                int ticket=++revision;
                busy("Removing PDF…");
                worker.execute(()->{
                    try {
                        db.beginTransaction();
                        try {
                            db.execSQL("UPDATE chats SET epoch=epoch+1 WHERE id IN (SELECT chat FROM attached WHERE book=?)",new Object[]{id});
                            for (String table:new String[]{"attached","spaces","vectors","passages","facts","bookmarks"})
                                db.delete(table,"book=?",new String[]{id});
                            db.delete("books","id=?",new String[]{id});
                            db.setTransactionSuccessful();
                        } finally { db.endTransaction(); }
                        lastRender=null;
                        File file=new File(getFilesDir(),id+".pdf");
                        if (file.exists() && !file.delete()) throw new IOException();
                        prefs.edit().remove(id).apply();
                    } catch (Exception e) { runOnUiThread(()->notice("Could not finish removing the local copy.")); }
                    runOnUiThread(()->{ if (ticket==revision) library(); });
                });
            });
        });
    }

    private void goTo(String id,int count) {
        LinearLayout content=form();
        EditText pageNumber=field(content,"Page 1–"+count);
        pageNumber.setInputType(InputType.TYPE_CLASS_NUMBER);
        gap(content,16);
        Dialog dialog=panel("Go to page",content,false);
        primary(content,"Open",()->{
            try {
                int n=Integer.parseInt(pageNumber.getText().toString());
                if (n>=1 && n<=count) {
                    dialog.dismiss();
                    open(id,n-1,"");
                    return;
                }
            } catch (NumberFormatException ignored) { }
            pageNumber.setError("Choose a page from 1 to "+count);
        });
    }

    private void preview(PageImage image,String id,int index,RectF r,String initial) {
        if (r==null) { notice("Wait for the page to open."); return; }
        Bitmap pageBitmap=((android.graphics.drawable.BitmapDrawable)image.getDrawable()).getBitmap();
        int w=pageBitmap.getWidth(), h=pageBitmap.getHeight();
        int x=Math.round(r.left*w), y=Math.round(r.top*h);
        Rect source=new Rect(x,y,Math.max(x+1,Math.round(r.right*w)),Math.max(y+1,Math.round(r.bottom*h)));
        String boxes="view:"+r.left+" "+r.top+" "+r.right+" "+r.bottom;
        LinearLayout form=form();
        ImageView sample=new ImageView(this);
        sample.setScaleType(ImageView.ScaleType.FIT_CENTER);
        sample.setContentDescription("Selected area of page "+(index+1));
        form.addView(sample,new LinearLayout.LayoutParams(-1,dp(180)));
        gap(form,12);
        EditText query=field(form,"Question about this image");
        query.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
        Dialog d=panel("Page "+(index+1),form,false);
        worker.execute(()->{
            if (!d.isShowing()) return;
            float factor=Math.min(1,1024f/Math.max(source.width(),source.height()));
            Bitmap crop=Bitmap.createBitmap(Math.max(1,Math.round(source.width()*factor)),
                Math.max(1,Math.round(source.height()*factor)),Bitmap.Config.ARGB_8888);
            new Canvas(crop).drawBitmap(pageBitmap,source,new Rect(0,0,crop.getWidth(),crop.getHeight()),
                new Paint(Paint.FILTER_BITMAP_FLAG));
            crop.prepareToDraw();
            runOnUiThread(()->{ if (d.isShowing()) sample.setImageBitmap(crop); });
        });
        if (!vision.contains("key")) {
            query.setVisibility(View.GONE);
            label(form,"Pinch to crop in the reader before sending an image.",15);
            primary(form,"Set up images",()->{d.dismiss(); configure(2);});
            return;
        }
        track(d,query,"image").putParcelable("region",r);
        query.setText(initial);
        String provider=Answers.provider(vision);
        label(form,"Send this area and question to "+provider+"? Charges may apply.",15);
        primary(form,"Send image",()->{
                if (sample.getDrawable()==null) { notice("Wait for the preview."); return; }
                Bitmap preview=((android.graphics.drawable.BitmapDrawable)sample.getDrawable()).getBitmap();
                String question=query.getText().toString().trim();
                if (question.isEmpty() || question.length()>500) { notice("Enter a question up to 500 characters."); return; }
                d.dismiss();
                askSelection(id,title(id),index,boxes,"",question,vision,preview);
        });
    }

    @Override void evidence(String id,int index,String boxes) {
        LinearLayout form=form();
        FrameLayout frame=new FrameLayout(this);
        form.addView(frame,FILL,dp(wide?160:290));
        TextView status=new TextView(this);
        status.setText(R.string.opening);
        status.setTextColor(muted);
        status.setGravity(Gravity.CENTER);
        PageImage preview=new PageImage(this);
        preview.setContentDescription("Evidence on page "+(index+1)+". Double-tap to zoom.");
        preview.setBackgroundColor(paper);
        frame.addView(preview,FILL,FILL);
        frame.addView(status,FILL,FILL);
        gap(form,12);
        String heading=title(id);
        Dialog d=panel(heading==null || heading.isEmpty()?"Source · p. "+(index+1):heading+" · p. "+(index+1),form,false);
        Button openIt=primary(form,"Open in reader",()->{
            d.dismiss();
            if ("notebook".equals(mode)) { open(id,index,boxes); return; }
            if ("chat".equals(mode)) {
                fromChat=true;
                open(id,index,boxes);
                return;
            }
            returnPosition=readerPosition;
            readerPosition=null;
            returnPage=page;
            returnBoxes=highlightBoxes;
            open(id,index,boxes);
        });
        openIt.setLayoutParams(new LinearLayout.LayoutParams(FILL,dp(52)));
        worker.execute(()->{
            if (!d.isShowing()) return;
            try {
                Render result=render(id,index,boxes);
                runOnUiThread(()->{
                    if (!d.isShowing()) return;
                    status.setVisibility(View.INVISIBLE);
                    preview.focusY=result.focus;
                    preview.fitWidth=true;
                    preview.setImageBitmap(result.bitmap);
                    enter(preview);
                });
            } catch (Exception e) { runOnUiThread(()->status.setText(R.string.cannot_read)); }
        });
    }

    private void pageText(String id,int index) {
        LinearLayout form=form();
        StringBuilder body=new StringBuilder();
        try (Cursor c=db.rawQuery("SELECT body FROM passages WHERE book=? AND page=CAST(? AS INTEGER) ORDER BY rowid",
                new String[]{id,""+index})) {
            while (c.moveToNext() && body.length()<60000) {
                if (body.length()>0) body.append("\n\n");
                body.append(c.getString(0));
            }
        }
        if (body.length()==0) {
            label(form,"No selectable text on this page.",16);
            panel("Page "+(index+1),form,false);
            return;
        }
        TextView content=quote(form,body.toString(),19);
        Dialog dialog=panel("Page text · "+(index+1),form,false);
        content.setCustomSelectionActionModeCallback(new ActionMode.Callback() {
            public boolean onCreateActionMode(ActionMode mode,Menu menu) {
                menu.add("Ask about selection");
                menu.add(0,R.id.save_excerpt,0,"Save to Notebook").setShowAsAction(MenuItem.SHOW_AS_ACTION_IF_ROOM);
                return true;
            }
            public boolean onPrepareActionMode(ActionMode mode,Menu menu) { return false; }
            public boolean onActionItemClicked(ActionMode mode,MenuItem item) {
                boolean ask="Ask about selection".contentEquals(item.getTitle());
                if (!ask && item.getItemId()!=R.id.save_excerpt) return false;
                int a=content.getSelectionStart(),b=content.getSelectionEnd();
                if (a<0 || b<0 || a==b) return false;
                String selected=body.substring(Math.min(a,b),Math.max(a,b)).trim();
                if (selected.isEmpty() || selected.length()>3000) { notice("Select up to 3,000 characters."); return true; }
                mode.finish();
                dialog.dismiss();
                if (ask) { selectedQuestion(id,index,selected); return true; }
                saveExcerpt(id,index,selected,"match:"+selected,"",()->notice("Saved to Notebook."));
                return true;
            }
            public void onDestroyActionMode(ActionMode mode) {}
        });
    }

    private void saveExcerpt(String id,int index,String text,String boxes,String initial,Runnable done) {
        LinearLayout form=form();
        TextView preview=quote(form,text,18);
        preview.setMaxLines(4);
        preview.setEllipsize(android.text.TextUtils.TruncateAt.END);
        gap(form,10);
        EditText question=field(form,"Study question (optional)");
        question.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
        question.setText(initial);
        gap(form,16);
        Dialog d=panel("Save to Notebook",form,false);
        Bundle info=track(d,question,"save");
        info.putInt("page",index);
        info.putString("text",text);
        info.putString("boxes",boxes);
        Button submit=primary(form,"Save",()->{
            try {
                db.execSQL("INSERT OR IGNORE INTO saved VALUES(?,?,?,?,?)",
                    new Object[]{id,index,text,boxes,question.getText().toString().trim()});
                done.run();
                d.dismiss();
            } catch (android.database.SQLException e) { notice("Could not save. Check free storage."); }
        });
        submit.setId(android.R.id.button1);
    }

    // A PDF text block may contain a whole page, including labels from a plot.
    private CharSequence excerpt(String text,Set<String> words) {
        int center=0,best=0;
        for (String quoted:words) {
            String term=quoted.substring(1,quoted.length()-1);
            if (term.length()<=best) continue;
            java.util.regex.Matcher m=termPattern(term).matcher(text);
            if (m.find()) {center=m.start(); best=term.length();}
        }
        if (text.length()<=245 && text.lines().limit(6).count()<6) return marked(text,words);
        int start=Math.max(0,center-76);
        if (start>0) while (start<center && !Character.isWhitespace(text.charAt(start-1))) start++;
        int end=Math.min(text.length(),start+216);
        if (end<text.length()) while (end>center+20 && !Character.isWhitespace(text.charAt(end))) end--;
        String summary=text.substring(start,end).trim().replaceAll("\\s+"," ");
        return marked((start>0?"… ":"")+summary+(end<text.length()?" …":""),words);
    }

    private static java.util.regex.Pattern termPattern(String term) {
        return java.util.regex.Pattern.compile(java.util.regex.Pattern.quote(term),
            java.util.regex.Pattern.CASE_INSENSITIVE|java.util.regex.Pattern.UNICODE_CASE);
    }

    private CharSequence marked(String text,Set<String> words) {
        android.text.SpannableString marked=new android.text.SpannableString(text);
        int budget=96;
        for (String word:words) {
            java.util.regex.Matcher hit=termPattern(word.substring(1,word.length()-1)).matcher(text);
            while (budget>0 && hit.find()) {
                marked.setSpan(new android.text.style.BackgroundColorSpan(wash),hit.start(),hit.end(),0);
                budget--;
            }
        }
        return marked;
    }

    private void history() {
        if (fromChat) { conversation(); return; }
        String existing=chats.value("SELECT chat FROM attached WHERE book=? AND "+
            "(SELECT count(*) FROM attached b WHERE b.chat=attached.chat)=1 ORDER BY chat DESC LIMIT 1",doc);
        long id=existing==null?chats.create(""):Long.parseLong(existing);
        chats.attach(id,Collections.singletonList(doc));
        choose(id);
    }

    private void selectedQuestion(String book,int index,String text) {
        LinearLayout form=form();
        quote(form,text,17);
        Dialog d=panel("Ask about selection",form,false);
        if (!prefs.contains("key")) { primary(form,"Set up answers",()->{ d.dismiss(); configure(0); }); return; }
        EditText q=field(form,"Question");
        label(form,"Send this selection and question to "+Answers.provider(prefs)+"? Charges may apply.",15);
        primary(form,"Send selection",()->{
            String value=q.getText().toString().trim();
            if (value.isEmpty() || value.length()>8000) { q.setError("Enter up to 8,000 characters."); return; }
            d.dismiss();
            askSelection(book,title(book),index,"match:"+text,text,value,prefs,null);
        });
    }

    private void prompt() {
        LinearLayout form=form();
        EditText input=field(form,"Words in the PDF");
        input.setSingleLine();
        input.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
        glyph(input,R.drawable.folio_search,muted,18);
        gap(form,14);
        Dialog dialog=panel("Find a passage",form,false);
        track(dialog,input,"find");
        Runnable go=()->{
            if (input.getText().toString().isBlank()) {input.setError("Enter a search term."); return;}
            dialog.dismiss();
            submit(input);
        };
        input.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(500)});
        input.setOnEditorActionListener((v,action,e)->{
            if (e==null || e.getAction()==KeyEvent.ACTION_DOWN) go.run();
            return true;
        });
        primary(form,"Find passages",go);
        showKeyboard(input);
    }

    private void showKeyboard(EditText input) {
        input.requestFocus();
        input.post(()->{
            if (input.isAttachedToWindow()) input.getWindowInsetsController().show(WindowInsets.Type.ime());
        });
    }

    private void submit(EditText input) {
        String query=input.getText().toString().trim();
        if (query.isEmpty() || query.length()>500) { notice("Enter up to 500 characters."); return; }
        getWindow().getInsetsController().hide(WindowInsets.Type.ime());
        String space;
        try (Cursor c=db.rawQuery("SELECT space FROM spaces WHERE book=?",new String[]{doc})) {
            space=c.moveToFirst()?c.getString(0):null;
        }
        if (space!=null && space.startsWith("cloud:") && space.equals(Vectors.cloudSpace(embedding))) {
            LinearLayout form=form();
            label(form,"Hybrid search sends the query to "+Answers.provider(embedding)+". Charges may apply.",16);
            Dialog d=panel("Search this PDF",form,false);
            primary(form,"Hybrid search",()->{ d.dismiss(); matches(query,true); });
            action(form,"Keywords only",()->{ d.dismiss(); matches(query,false); });
        } else matches(query,true);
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

    void matches(String query,boolean hybrid) {
        matches(query,hybrid,null);
    }

    private void matches(String query,boolean hybrid,long[] restored) {
        Set<String> words = new LinkedHashSet<>();
        if (query.length()>500) { notice("Use up to 500 characters."); return; }
        for (String word: query.toLowerCase(Locale.ROOT).split("[^\\p{L}\\p{N}]+"))
            if (!word.isEmpty() && words.size()<16) words.add("\""+word+"\"");
        if (words.isEmpty()) { notice("Enter a search term."); return; }
        String id = doc;
        int ticket=++revision;
        mode="matches";
        up=()->open(id,page,highlightBoxes);
        screen(null,true);
        LinearLayout tools=bar("Search results","Back to PDF",up);
        icon(tools,R.drawable.folio_search,"New search",()->prompt());
        divider(root);
        LinearLayout items=list();
        resultRows=null;
        List<Long> lexical = new ArrayList<>();
        if (restored!=null) {
            for (long pid:restored) lexical.add(pid);
            display(items,id,query,words,lexical);
            return;
        }
        try (Cursor c=db.rawQuery("SELECT rowid FROM passages WHERE book=? AND body MATCH ? LIMIT 25",
                new String[]{id,String.join(" OR ",words)})) {
            while (c.moveToNext()) lexical.add(c.getLong(0));
        }
        String space;
        try (Cursor c=db.rawQuery("SELECT space FROM spaces WHERE book=?",new String[]{id})) {
            space=c.moveToFirst()?c.getString(0):null;
        }
        if (space==null || !hybrid) {
            display(items,id,query,words,lexical);
            return;
        }
        boolean cloud=space.startsWith("cloud:");
        if (cloud && (!embedding.contains("key") || !space.equals(Vectors.cloudSpace(embedding)))) {
            notice("Embedding model changed. Using keywords.");
            display(items,id,query,words,lexical);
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
                display(items,id,query,words,ranked==null?lexical:ranked);
            });
        });
    }

    private void display(LinearLayout items,String id,String query,Set<String> words,List<Long> ids) {
        resultQuery=query;
        resultRows=ids.stream().mapToLong(Long::longValue).toArray();
        resultList=(View)items.getParent();
        gap(items,12);
        heading(items,query,20);
        gap(items,8);
        if (ids.isEmpty()) label(items,"No matching text. Scanned pages may have no text layer.",16);
        for (Long pid : ids) {
            try (Cursor c = db.rawQuery("SELECT page,substr(body,1,3000),boxes FROM passages WHERE book=? AND rowid=?",
                    new String[]{id,pid.toString()})) {
                if (!c.moveToFirst()) continue;
                int source = c.getInt(0);
                String text = c.getString(1);
                String boxes = c.getString(2).isEmpty() ? anchor(words,text) : c.getString(2);
                divider(items);
                gap(items,10);
                TextView passage=quote(items,text,19);
                CharSequence preview=excerpt(text,words);
                passage.setText(preview);
                if (!text.contentEquals(preview)) {
                    Button expand=button(items,"Full passage");
                    expand.setOnClickListener(v->{
                        boolean show=!v.isSelected();
                        v.setSelected(show);
                        passage.setText(show?marked(text,words):preview);
                        expand.setText(show?R.string.collapse:R.string.expand);
                    });
                }
                LinearLayout actions=row(items);
                source(actions,"Open p. "+(source+1),()->open(id,source,boxes));
                flex(actions,new Space(this));
                String[] key = {id,Integer.toString(source),text,boxes};
                boolean saved;
                try (Cursor exists = db.rawQuery("SELECT 1 FROM saved WHERE book=? AND page=? AND body=? AND boxes=?",key)) {
                    saved = exists.moveToFirst();
                }
                Button save = button(actions,saved?getString(R.string.saved):"Save");
                save.setEnabled(!saved);
                glyph(save,saved?R.drawable.folio_check:R.drawable.folio_bookmark,muted,18);
                gap(items,16);
                save.setOnClickListener(v -> saveExcerpt(id,source,text,boxes,"",()->{
                    save.setText(R.string.saved);
                    save.setEnabled(false);
                    glyph(save,R.drawable.folio_check,olive,18);
                }));
                action(items,"Ask about passage",()->selectedQuestion(id,source,text));
            }
        }
    }
}
