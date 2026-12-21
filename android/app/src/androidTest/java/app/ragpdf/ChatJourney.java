package app.ragpdf;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.os.*;
import android.view.*;
import android.view.inspector.WindowInspector;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;

/** Runs only in the instrumentation APK on a disposable emulator. No provider network requests. */
final class ChatJourney {
    private final Instrumentation test;
    private final Reader a;
    private final Conversations store;
    private boolean demo,shots;
    private final AtomicInteger calls=new AtomicInteger();
    private volatile String sent;
    ChatJourney(Instrumentation t,Reader reader) { test=t; a=reader; store=a.chats; }

    private void backupRoundTrip(String secret) throws Exception {
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        LibraryBackup.write(store.db,a.prefs,a.getFilesDir(),out,true);
        byte[] data=out.toByteArray();
        char[] password="test only fixture".toCharArray();
        ByteArrayOutputStream encrypted=new ByteArrayOutputStream();
        ProtectedBackup.save(a.getCacheDir(),password,()->encrypted,sink->sink.write(data));
        try {
            ProtectedBackup.save(a.getCacheDir(),password,()->{throw new AssertionError("destination opened");},
                sink->sink.write(new byte[16*1024*1024+1]));
            throw new AssertionError("oversized backup accepted");
        } catch (ProtectedBackup.TooLarge expected) { /* previous backup untouched */ }
        byte[] locked=encrypted.toByteArray();
        check(Arrays.equals(data,ProtectedBackup.reader(new ByteArrayInputStream(locked),password).readAllBytes()),"encrypted backup");
        try {
            ProtectedBackup.reader(new ByteArrayInputStream(locked),"wrong".toCharArray());
            throw new AssertionError("wrong password accepted");
        } catch (javax.crypto.AEADBadTagException expected) { /* no plaintext returned */ }
        check(!new String(data,StandardCharsets.ISO_8859_1).contains(secret),"keys excluded");
        LibraryBackup.Preview preview=LibraryBackup.read(new ByteArrayInputStream(data),null,null,null,null);
        check(preview.books>=2 && preview.chats>=2 && preview.notes>0,"backup preview");
        try (android.database.sqlite.SQLiteDatabase copy=android.database.sqlite.SQLiteDatabase.create(null);
             android.database.Cursor schema=store.db.rawQuery("SELECT sql FROM sqlite_master WHERE type='table' AND name IN "+
             "('books','passages','chats','attached','turns','sources','memos','review','facts','saved','pins','schedule','bookmarks','decks','members','grades')",null)) {
            while (schema.moveToNext()) copy.execSQL(schema.getString(0));
            SharedPreferences empty=a.getSharedPreferences("restore_test",0);
            data[data.length-1]^=1;
            try {
                LibraryBackup.read(new ByteArrayInputStream(data),copy,empty,a.getCacheDir(),preview);
                throw new AssertionError("corruption accepted");
            } catch (IOException expected) {
                check(android.database.DatabaseUtils.queryNumEntries(copy,"chats")==0,"atomic rollback");
            }
            data[data.length-1]^=1;
            LibraryBackup.read(new ByteArrayInputStream(data),copy,empty,a.getCacheDir(),preview);
            check(android.database.DatabaseUtils.queryNumEntries(copy,"chats","draft='Remember my draft'")==1,"restored draft");
            check(android.database.DatabaseUtils.queryNumEntries(copy,"sources")>0,"restored evidence");
            try {
                LibraryBackup.read(new ByteArrayInputStream(data),copy,empty,a.getCacheDir(),preview);
                throw new AssertionError("duplicate accepted");
            } catch (IOException expected) {
                check(android.database.DatabaseUtils.queryNumEntries(copy,"chats")==preview.chats,"preserved on conflict");
            }
        }
    }

    static String contract(SharedPreferences prefs,String name,String question,String passage,byte[] image,
                           Answers.Transport mock) throws Exception {
        JSONObject body=Cloud.payload(name,Answers.model(prefs,name),512,"Only evidence",new JSONArray(),
            question+" "+passage,image);
        JSONObject result=mock.call(name,Answers.secret(prefs,name),"chat/completions",body);
        return result.getJSONArray("choices").getJSONObject(0).getJSONObject("message").getString("content");
    }

    private static final String TECHNICAL=
        "## Softmax and its gradient\n"+
        "\n"+
        "Softmax turns scores $z_i$ into probabilities that sum to $1$. It costs about $0.002 per call in this example.\n"+
        "\n"+
        "$$\\text{softmax}(z)_i = \\frac{e^{z_i}}{\\sum_j e^{z_j}}$$\n"+
        "\n"+
        "For a loss $L$, the gradient flows back through the Jacobian:\n"+
        "\n"+
        "$$J = \\begin{pmatrix} p_1(1-p_1) & -p_1 p_2 \\\\ -p_2 p_1 & p_2(1-p_2) \\end{pmatrix}$$\n"+
        "\n"+
        "Things to check:\n"+
        "\n"+
        "- Subtract $\\max_i z_i$ first, so $e^{z_i}$ cannot overflow\n"+
        "  - Use `float32` unless the range is huge\n"+
        "  - Keep the subtraction inside the function\n"+
        "- Log-softmax is more stable than `log(softmax(z))`\n"+
        "\n"+
        "```python\n"+
        "import numpy as np\n"+
        "\n"+
        "def softmax(z, axis=-1):\n"+
        "    z = z - z.max(axis=axis, keepdims=True)  # stability\n"+
        "    e = np.exp(z)\n"+
        "    return e / e.sum(axis=axis, keepdims=True)\n"+
        "```\n"+
        "\n"+
        "| Function | Output range | Gradient at 0 |\n"+
        "| --- | --- | --- |\n"+
        "| Sigmoid | $(0, 1)$ | $1/4$ |\n"+
        "| Softmax | simplex | depends on the other scores |\n"+
        "| ReLU | $[0, \\infty)$ | undefined |\n"+
        "\n"+
        "Longer reading: https://example.org/references/numerical-stability/softmax-and-log-sum-exp-in-practice";

    private String technicalSample() {
        try (InputStream in=test.getContext().getAssets().open("technical_answer.md")) {
            return new String(in.readAllBytes(),StandardCharsets.UTF_8);
        } catch (IOException e) { throw new UncheckedIOException(e); }
    }

    private static void check(boolean good,String label) {
        if (!good) throw new AssertionError(label);
    }
    private void until(BooleanSupplier ready,String label) throws Exception {
        for (int i=0;i<120;i++) { if (ready.getAsBoolean()) return; Thread.sleep(80); }
        throw new AssertionError(label);
    }
    private View find(View v,String text) {
        if (v.getVisibility()!=View.VISIBLE) return null;
        if (text.equals("Ask a question") && v instanceof TextView && !(v instanceof EditText)) return null;
        if (text.equals(v.getContentDescription()) ||
            (v instanceof TextView && text.contentEquals(((TextView)v).getText())) ||
            (text.equals("@page") && v instanceof PageImage && ((PageImage)v).getDrawable()!=null))
            return v;
        if (v instanceof ViewGroup) {
            ViewGroup group=(ViewGroup)v;
            for (int i=0;i<group.getChildCount();i++) {
                View hit=find(group.getChildAt(i),text);
                if (hit!=null) return hit;
            }
        }
        return null;
    }
    private View locate(String text) {
        View[] hit={null};
        test.runOnMainSync(()->{
            List<View> windows=WindowInspector.getGlobalWindowViews();
            for (int i=windows.size()-1;i>=0 && hit[0]==null;i--) hit[0]=find(windows.get(i),text);
        });
        return hit[0];
    }
    private View waitFor(String text) throws Exception {
        until(()->locate(text)!=null,"Missing "+text);
        return locate(text);
    }
    private void tap(String text) throws Exception {
        View v=waitFor(text);
        boolean[] ok={false};
        test.runOnMainSync(()->{
            View button=v;
            while (!button.isClickable() && button.getParent() instanceof View) button=(View)button.getParent();
            if (button.isEnabled()) ok[0]=button.performClick();
        });
        check(ok[0],"Inactive "+text);
        test.waitForIdleSync();
        if (demo) Thread.sleep(540);
    }
    private void type(String q) throws Exception {
        EditText edit=(EditText)waitFor("Ask a question");
        test.runOnMainSync(()->edit.setText(q));
        if (demo) Thread.sleep(420);
    }
    private String sql(String select) { return store.value(select); }
    private String latest(String col) { return sql("SELECT "+col+" FROM turns ORDER BY id DESC LIMIT 1"); }

    private String mock(Cloud job,String provider,String secret,JSONObject body,java.util.function.Consumer<String> text) throws Exception {
        calls.incrementAndGet();
        sent=body.toString();
        check(!sent.contains(secret) && body.getBoolean("stream"),"secret or stream");
        JSONArray messages=body.getJSONArray("messages");
        String q=messages.getJSONObject(messages.length()-1).getString("content");
        if (q.equals("Limit")) throw new Answers.Failure(429);
        if (q.equals("Unauthorized")) throw new Answers.Failure(401);
        if (q.equals("Pause")) {
            text.accept("One moment");
            for (int i=0;i<250 && !job.cancelled;i++) Thread.sleep(40);
            return "Cancelled";
        }
        if (q.equals("Disconnect")) { text.accept("Saved fragment"); throw new EOFException(); }
        String reply=q.contains("technical sample")?technicalSample():q.contains("softmax")?TECHNICAL:q.contains("Separate the measurements")?
            "Ridge produced 184 watts at noon. Valley reached 162 watts at noon.":q.contains("evidence")?"The survey recorded 184 watts at noon.":
            q.contains("second")?"Another thread.":q.contains("unit")?"Energy is measured in joules.":"Power is energy transferred per second.";
        text.accept(reply.substring(0,8));
        Thread.sleep(demo?550:90);
        text.accept(reply.substring(8));
        return q.equals("Short")?"Truncated":"Complete";
    }

    private void ask(String q,boolean confirm,String state) throws Exception {
        int n=calls.get();
        type(q); tap("Send message");
        if (confirm) tap("Send");
        until(()->!store.busy() && calls.get()>n,"completion");
        until(()->locate("Send message")!=null,"composer restored");
        check(state.equals(latest("state")) && calls.get()==n+1,"status or duplicate "+q);
    }

    private void scrollThread(int by) throws Exception {
        test.runOnMainSync(()->{
            List<View> windows=WindowInspector.getGlobalWindowViews();
            ScrollView[] hit={null};
            for (View w:windows) if (hit[0]==null) hit[0]=scroller(w);
            if (hit[0]!=null) hit[0].scrollBy(0,by);
        });
        test.waitForIdleSync();
    }
    private ScrollView scroller(View v) {
        if (v instanceof ScrollView) return (ScrollView)v;
        if (v instanceof ViewGroup) for (int i=0;i<((ViewGroup)v).getChildCount();i++) {
            ScrollView hit=scroller(((ViewGroup)v).getChildAt(i));
            if (hit!=null) return hit;
        }
        return null;
    }

    private void capture(String name) throws Exception {
        if (!demo && !shots) return;
        Thread.sleep(380);
        Bitmap bitmap=test.getUiAutomation().takeScreenshot();
        try (OutputStream out=a.openFileOutput(name+".png",0)) {
            bitmap.compress(Bitmap.CompressFormat.PNG,100,out);
        } finally { bitmap.recycle(); }
    }

    private void contracts() throws Exception {
        List<String> found=ModelCatalog.list("Gemini","synthetic",1,(provider,key,path,body)->{
            if (path.equals("models?pageSize=100"))
                return new JSONObject("{\"models\":[{\"name\":\"models/g\",\"supportedGenerationMethods\":[\"generateContent\"]}],\"nextPageToken\":\"a&b\"}");
            check(path.equals("models?pageSize=100&pageToken=a%26b"),"escaped cursor");
            return new JSONObject("{\"models\":[{\"name\":\"models/e\",\"supportedGenerationMethods\":[\"embedContent\"]}]}");
        });
        check(found.equals(Collections.singletonList("e")),"embedding capabilities");
        check(ModelCatalog.list("OpenRouter","synthetic",2,(p,k,r,b)->new JSONObject(
                "{\"data\":[{\"id\":\"text\",\"architecture\":{\"input_modalities\":[\"text\"]}}]}")).isEmpty(),"vision filter");
        check(ModelCatalog.list("Anthropic","synthetic",0,(p,k,r,b)->r.equals("models")?
            new JSONObject("{\"data\":[{\"id\":\"a\"}],\"has_more\":true,\"last_id\":\"a\"}"):
            new JSONObject("{\"data\":[{\"id\":\"b\"}]}")).size()==2,"cursor pagination");
        for (String name:new String[]{"OpenAI","Groq","xAI","Gemini","OpenRouter","Anthropic"}) {
            boolean claude="Anthropic".equals(name);
            JSONObject body=Cloud.payload(name,"test",4096,"Instruction",new JSONArray(),"hello",new byte[]{1});
            check(body.getInt(name.matches("Groq|OpenAI")?"max_completion_tokens":"max_tokens")==4096,"output limit");
            check(body.has("system")==claude && body.toString().contains(claude?"media_type":"image_url"),"image schema");
            String events=claude?
                "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"thinking_delta\",\"thinking\":\"hidden\"}}\n\n"+
                "data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"ok\"}}\n\n"+
                "data: {\"type\":\"message_delta\",\"delta\":{\"stop_reason\":\"end_turn\"}}\n\ndata: {\"type\":\"message_stop\"}\n":
                ": comment\n\ndata: {\"choices\":[{\"delta\":{\"reasoning\":\"hidden\",\"content\":\"ok\"},\"finish_reason\":null}]}\n\n"+
                "data: {\"choices\":[{\"delta\":{},\"finish_reason\":\"stop\"}]}\n\ndata: [DONE]\n";
            StringBuilder answer=new StringBuilder();
            String status=new Cloud().read(new ByteArrayInputStream(events.getBytes(StandardCharsets.UTF_8)),claude,answer::append);
            check(status.equals("Complete") && answer.toString().equals("ok"),"public SSE only");
        }
    }

    /** The frontmost window. Call on the main thread. */
    private View top() {
        List<View> w=WindowInspector.getGlobalWindowViews();
        return w.get(w.size()-1);
    }
    private void layout(String state) throws Exception {
        Thread.sleep(700);
        int touch=Math.round(a.getResources().getDisplayMetrics().density*40);
        List<String> found=new ArrayList<>();
        test.runOnMainSync(()->found.addAll(Layout.problems(top(),touch)));
        check(found.isEmpty(),state+": "+found);
    }
    private void attachTo(int count) throws Exception {
        List<String> ids=new ArrayList<>();
        try (android.database.Cursor c=store.db.rawQuery("SELECT id FROM books ORDER BY rowid",null)) {
            while (c.moveToNext() && ids.size()<count) ids.add(c.getString(0));
        }
        test.runOnMainSync(()->{ store.attach(a.chat,ids); a.conversation(); });
        test.waitForIdleSync();
    }

    /** The first screen in each state a person can arrive in: new, configured, and returning with reading and chats to resume. */
    private void homes() throws Exception {
        View[] seen={null};
        waitFor("Ask a question");
        waitFor("Set up answers");
        layout("new user");
        capture("home-new");
        Answers.save(a.prefs,"xAI","grok-3","seed-xai");
        test.runOnMainSync(()->a.choose(0));
        waitFor("Ask a question");
        check(locate("Set up answers")==null,"configured home shows the provider");
        layout("configured");
        capture("home-configured");
        TextView[] progress={null};
        test.runOnMainSync(()->progress[0]=new TextView(a));
        FieldNotes.prepare(a,progress[0]);
        String book=store.value("SELECT id FROM books ORDER BY rowid DESC LIMIT 1");
        check(!book.isEmpty(),"seeded a document");
        store.create("Schur complement of a block matrix");
        store.create("Why subtract the maximum before softmax");
        store.db.execSQL("UPDATE chats SET updated=updated-1000 WHERE title LIKE 'Schur%'");
        a.prefs.edit().putString("recent",book).putInt(book,1).commit();
        test.runOnMainSync(()->a.choose(0));
        waitFor("Ask a question");
        waitFor("Recent documents");
        if (locate("Hide conversation history")!=null) {
            // The pane already lists chats; closing it gives the room back and the home offers them instead.
            check(locate("Earlier chats")==null,"chats listed twice beside the pane");
            tap("Hide conversation history");
            waitFor("Show conversation history");
            layout("pane closed"); capture("home-pane-closed");
            tap("Show conversation history");
            waitFor("Hide conversation history");
        } else if (locate("Show conversation history")!=null) {
            tap("Show conversation history");
            waitFor("Hide conversation history");
            tap("Hide conversation history");
        }
        if (locate("Hide conversation history")==null) waitFor("Earlier chats");
        check(locate("Continue on page 2")!=null || find("Continue on page")!=null,"continue reading offered");
        layout("returning");
        capture("home-returning");
    }

    /** Library, Notebook, Study, Compare and Settings with real content: no clipped control, no cut word, targets reachable. */
    private void workspaces() throws Exception {
        TextView[] progress={null};
        test.runOnMainSync(()->progress[0]=new TextView(a));
        FieldNotes.prepare(a,progress[0]);
        Answers.save(a.prefs,"xAI","grok-3","seed-xai");
        String ridge=store.value("SELECT id FROM books WHERE title LIKE 'Ridge%'");
        store.db.execSQL("INSERT OR IGNORE INTO saved(book,page,body,boxes,question) VALUES(?,0,?,?,?)",new Object[]{ridge,
            "At noon, the ridge array produced 184 watts, which is 22 watts more than the valley array measured at the same hour.","","What was produced at noon?"});
        store.db.execSQL("INSERT OR IGNORE INTO saved(book,page,body,boxes,question) VALUES(?,1,?,?,?)",new Object[]{ridge,
            "Panels were tilted 32 degrees and cleaned weekly.","",""});
        String[][] steps={{"Library","library"},{"Notebook","notebook"}};
        tap("Library");
        Thread.sleep(900);
        capture("library");
        layout("library");
        tap("Notebook");
        waitFor("Study");
        layout("notebook"); capture("notebook");
        tap("Study");
        Thread.sleep(700);
        layout("study"); capture("study");
        tap("Notebook");
        tap("Compare passages");
        Thread.sleep(700);
        layout("compare"); capture("compare");
        tap("Notebook");
        tap("Fact table");
        Thread.sleep(700);
        layout("fact table"); capture("fact-table");
        tap("Close");
        tap("Settings");
        waitFor("Settings");
        Thread.sleep(500);
        layout("settings"); capture("settings");
        // Remembered consent can be reviewed and revoked; a replaced key forgets it too.
        a.prefs.edit().putBoolean("consent.xAI",true).putString("sent.7","xAI|"+store.value("SELECT id FROM books LIMIT 1")).commit();
        test.runOnMainSync(()->a.settings());
        tap("Remembered consent");
        waitFor("Forget permission for xAI");
        layout("consent"); capture("consent");
        tap("Forget permission for xAI");
        until(()->!a.prefs.getBoolean("consent.xAI",false) && !a.prefs.contains("sent.7"),"consent forgotten");
        check(locate("Every send will ask first.")!=null,"nothing left to forget");
        tap("Done");
    }

    /** A paced walk through the product for the screen recording: home states, a technical answer, evidence, workspaces. */
    private void tour() throws Exception {
        demo=true; shots=true;
        waitFor("Set up answers"); Thread.sleep(2200);
        Answers.save(a.prefs,"xAI","grok-3","seed-xai");
        test.runOnMainSync(()->a.choose(0));
        waitFor("Ask a question"); Thread.sleep(1500);
        TextView[] progress={null};
        test.runOnMainSync(()->progress[0]=new TextView(a));
        FieldNotes.prepare(a,progress[0]);
        String book=store.value("SELECT id FROM books WHERE title LIKE 'Ridge%'");
        store.create("Why subtract the maximum before softmax");
        store.create("Schur complement of a block matrix");
        store.db.execSQL("INSERT OR IGNORE INTO saved(book,page,body,boxes,question) VALUES(?,0,?,?,?)",new Object[]{book,
            "At noon, the ridge array produced 184 watts, which is 22 watts more than the valley array.","","What was produced at noon?"});
        a.prefs.edit().putString("recent",book).putInt(book,1).commit();
        test.runOnMainSync(()->a.choose(0));
        waitFor("Recent documents"); Thread.sleep(2600);
        ask("Show the technical sample",true,"Complete");
        Thread.sleep(900);
        scrollThread(-Integer.MAX_VALUE/4);
        for (int i=0;i<9;i++) { Thread.sleep(900); scrollThread(a.getResources().getDisplayMetrics().heightPixels/3); }
        Thread.sleep(900);
        scrollThread(-Integer.MAX_VALUE/4); Thread.sleep(700);
        test.runOnMainSync(()->clickFirst(top(),Typeset.MathView.class));
        waitFor("Copy LaTeX"); Thread.sleep(2200);
        tap("Close");
        tap("New chat");
        tap("Attach documents"); tap("Ridge solar survey.pdf"); tap("Valley solar survey.pdf"); Thread.sleep(1600); tap("Apply");
        ask("What was produced at noon?",true,"Complete");
        Thread.sleep(900);
        String label=sql("SELECT title||' · p. '||(page+1) FROM sources ORDER BY rowid DESC LIMIT 1");
        tap(label); waitFor("@page"); Thread.sleep(2200); capture("ridge-preview");
        tap("Open in reader"); waitFor("@page"); Thread.sleep(2200); capture("ridge-reader");
        test.runOnMainSync(a::back);
        Thread.sleep(900);
        tap("Library"); Thread.sleep(1800);
        tap("Notebook"); Thread.sleep(1800);
        tap("Study"); Thread.sleep(1200); tap("Reveal passage"); Thread.sleep(1800); tap("Next"); Thread.sleep(1200);
        tap("Notebook"); Thread.sleep(700);
        tap("Compare passages"); Thread.sleep(1600);
        tap("Notebook"); Thread.sleep(500);
        tap("Settings"); Thread.sleep(1500);
        tap("Remembered consent"); Thread.sleep(2000); tap("Done"); Thread.sleep(800);
        tap("Chat"); Thread.sleep(1500);
    }

    private View find(String part) {
        View[] hit={null};
        test.runOnMainSync(()->hit[0]=findDescription(top(),part));
        return hit[0];
    }

    private View findDescription(View v,String part) {
        CharSequence d=v.getContentDescription();
        if (d!=null && d.toString().contains(part)) return v;
        if (v instanceof ViewGroup) for (int i=0;i<((ViewGroup)v).getChildCount();i++) { View f=findDescription(((ViewGroup)v).getChildAt(i),part); if (f!=null) return f; }
        return null;
    }

    /** University-level answer: every block typeset, nothing wider than the screen, no word cut across lines. */
    private void mathScreens() throws Exception {
        Answers.save(a.prefs,"xAI","grok-3","seed-xai");
        test.runOnMainSync(()->a.choose(0));
        ask("Show the technical sample",true,"Complete");
        waitFor("Copy code");
        List<String> found=new ArrayList<>();
        test.runOnMainSync(()->found.addAll(Layout.problems(top(),Math.round(a.getResources().getDisplayMetrics().density*40))));
        check(found.isEmpty(),"technical answer: "+found);
        View root=top();
        int[] size=new int[2];
        test.runOnMainSync(()->{ size[0]=widest(root); size[1]=root.getWidth(); });
        check(size[0]<=size[1],"content wider than the screen: "+size[0]+" > "+size[1]);
        int[] drawn={0};
        List<String> fallbacks=new ArrayList<>();
        test.runOnMainSync(()->tally(top(),drawn,fallbacks));
        check(drawn[0]%1000>=4 && drawn[0]/1000>=2,"formulas typeset natively: "+drawn[0]%1000+" display, "+drawn[0]/1000+" inline");
        check(fallbacks.isEmpty(),"scripts left as plain text: "+fallbacks);
        scrollThread(-Integer.MAX_VALUE/4);
        for (int i=0;i<7;i++) { capture("math-"+i); scrollThread(a.getResources().getDisplayMetrics().heightPixels*3/4); }
        scrollThread(-Integer.MAX_VALUE/4);
        boolean[] opened={false};
        test.runOnMainSync(()->opened[0]=clickFirst(top(),Typeset.MathView.class));
        check(opened[0],"equation opens full size");
        waitFor("Copy LaTeX");
        List<String> sheet=new ArrayList<>();
        Thread.sleep(500);
        test.runOnMainSync(()->sheet.addAll(Layout.problems(top(),Math.round(a.getResources().getDisplayMetrics().density*40))));
        check(sheet.isEmpty(),"equation sheet: "+sheet);
        capture("math-inspector");
    }

    /** Counts drawn formulas and collects text where a script fell back to "^(...)" or "_(...)". */
    private void tally(View v,int[] drawn,List<String> fallbacks) {
        if (v instanceof Typeset.MathView) drawn[0]++;
        if (v instanceof TextView && !(v instanceof EditText)) {
            // Text under a drawn formula is only its accessible form; what shows is what is left outside the spans.
            android.text.SpannableStringBuilder shown=new android.text.SpannableStringBuilder(((TextView)v).getText());
            android.text.style.ReplacementSpan[] drawnSpans=shown.getSpans(0,shown.length(),android.text.style.ReplacementSpan.class);
            for (android.text.style.ReplacementSpan span:drawnSpans) {
                int from=shown.getSpanStart(span),to=shown.getSpanEnd(span);
                if (from>=0 && to>=from) shown.replace(from,to,"▮");
                drawn[0]+=1000;
            }
            String t=shown.toString();
            if (t.contains("^(") || t.contains("_(")) fallbacks.add(t.length()>40?t.substring(0,40):t);
        }
        if (v instanceof ViewGroup) for (int i=0;i<((ViewGroup)v).getChildCount();i++) tally(((ViewGroup)v).getChildAt(i),drawn,fallbacks);
    }

    private boolean clickFirst(View v,Class<?> type) {
        if (v.getVisibility()!=View.VISIBLE) return false;
        if (type.isInstance(v)) return v.performClick();
        if (v instanceof ViewGroup) for (int i=0;i<((ViewGroup)v).getChildCount();i++) if (clickFirst(((ViewGroup)v).getChildAt(i),type)) return true;
        return false;
    }

    /** Widest direct child of any block that would not scroll: guards against content widening the thread. */
    private int widest(View v) {
        if (!(v instanceof ViewGroup) || v instanceof HorizontalScrollView) return v.getWidth();
        int width=0;
        ViewGroup g=(ViewGroup)v;
        for (int i=0;i<g.getChildCount();i++) if (g.getChildAt(i).getVisibility()==View.VISIBLE) width=Math.max(width,widest(g.getChildAt(i)));
        return Math.max(width,0);
    }

    /** The document sheet must stay readable with none, one and six documents, long names and large text. */
    private void sheets() throws Exception {
        TextView[] progress={null};
        test.runOnMainSync(()->progress[0]=new TextView(a));
        FieldNotes.prepare(a,progress[0]);
        String[] names={"Annual report of the intergovernmental panel on climate change 2026 synthesis volume final.pdf",
            "Handbuch_Strömungsmechanik_Übersetzung_Kapitel_3_Grenzschichttheorie.pdf",
            "Pneumonoultramicroscopicsilicovolcanoconiosis-case-series-reviewed.pdf","CS229 Lecture Notes.pdf"};
        for (int i=0;i<names.length;i++)
            store.db.execSQL("INSERT OR IGNORE INTO books VALUES(?,?,?)",new Object[]{"extra"+i,names[i],12});
        test.runOnMainSync(()->a.choose(0));
        a.prefs.edit().putBoolean("consent.xAI",true).commit();
        for (int count:new int[]{0,1,2,6}) {
            attachTo(count);
            tap("Attach documents");
            waitFor("Apply");
            check((locate("Detach all")!=null)==(count>0),"detach visibility "+count);
            check((locate("Compare documents")!=null)==(count>1),"compare visibility "+count);
            layout(count+" attached");
            capture("sheet-"+count);
            tap("Close");
            until(()->locate("Apply")==null,"sheet closed");
        }
    }

    void run(String mode) throws Exception {
        store.transport=this::mock;
        demo=mode.equals("demo");
        shots=mode.startsWith("sheet") || mode.startsWith("shots");
        check("chat".equals(a.mode),"chat home");
        if (mode.equals("geometry")) {
            EditText input=(EditText)waitFor("Ask a question");
            test.runOnMainSync(()->{ input.requestFocus(); input.getWindowInsetsController().show(WindowInsets.Type.ime()); });
            Thread.sleep(1200);
            WindowInsets bars=input.getRootWindowInsets();
            check(bars.isVisible(WindowInsets.Type.ime()),"no keyboard");
            Insets safe=bars.getInsets(WindowInsets.Type.displayCutout()|WindowInsets.Type.ime()|WindowInsets.Type.systemBars());
            for (String name:new String[]{"Send message","Ask a question","Conversation history"}) {
                View control=waitFor(name);
                int[] xy=new int[2]; control.getLocationInWindow(xy);
                check(xy[0]>=safe.left && xy[1]>=safe.top && xy[0]+control.getWidth()<=input.getRootView().getWidth()-safe.right &&
                    xy[1]+control.getHeight()<=input.getRootView().getHeight()-safe.bottom && control.getWidth()>0,"unsafe "+name);
            }
            return;
        }
        if (mode.equals("sheet")) { sheets(); return; }
        if (mode.equals("shots-tools")) {
            TextView[] progress={null};
            test.runOnMainSync(()->progress[0]=new TextView(a));
            FieldNotes.prepare(a,progress[0]);
            String id=sql("SELECT id FROM books WHERE title LIKE 'Ridge%'");
            store.db.execSQL("INSERT OR IGNORE INTO saved(book,page,body,boxes,question) VALUES(?,1,?,?,?)",
                    new Object[]{id,"At noon, the ridge array produced 184 watts.","","What was produced at noon?"});
            store.db.execSQL("INSERT INTO memos(body) VALUES('Check the noon meter readings.')");
            store.db.execSQL("INSERT OR IGNORE INTO bookmarks VALUES(?,1)",new Object[]{id});
            long original=store.create("Survey discussion");
            store.attach(original,Collections.singletonList(id));
            store.db.execSQL("INSERT INTO turns(chat,epoch,question,answer,state,provider,model,scope) VALUES(?,1,'Which station?','Ridge','Complete','xAI','grok-3','PDF')",new Object[]{original});
            store.db.execSQL("INSERT INTO turns(chat,epoch,question,answer,state,provider,model,scope) VALUES(?,1,'Dependent?','Later','Complete','xAI','grok-3','PDF')",new Object[]{original});
            long branch=store.branch(original,Long.parseLong(sql("SELECT max(id) FROM turns")),"Edited question");
            check("1".equals(sql("SELECT count(*) FROM turns WHERE chat="+branch)),"only previous context");
            check("2".equals(sql("SELECT count(*) FROM turns WHERE chat="+original)),"preserved branch");
            check(!store.authorized(a.prefs,branch,store.books(branch),"xAI"),"new consent");
            tap("Library"); tap("Library options"); waitFor("Most pages"); capture("sorting"); tap("Title");
            tap("Notebook"); tap("More"); waitFor("Export selected"); capture("notes-export");
            tap("Study decks"); tap("Create deck"); waitFor("Save deck");
            EditText deckName=(EditText)waitFor("Deck name");
            test.runOnMainSync(()->deckName.setText("Solar survey"));
            android.widget.CheckBox pick=(android.widget.CheckBox)waitFor("What was produced at noon?");
            test.runOnMainSync(pick::performClick);
            check(pick.isChecked(),"selected question");
            tap("Save deck"); waitFor("Review deck"); capture("decks");
            tap("Review deck"); waitFor("Reveal passage"); tap("Reveal passage"); tap("Known");
            check("1".equals(sql("SELECT count(*) FROM grades")),"review history");
            try (OutputStream output=a.openFileOutput("migration.backup",0)) {
                LibraryBackup.write(store.db,a.prefs,a.getFilesDir(),output,true);
            }
            return;
        }
        if (mode.equals("shots-math")) { mathScreens(); return; }
        if (mode.equals("shots-home")) { homes(); return; }
        if (mode.equals("shots-work")) { workspaces(); return; }
        if (mode.equals("tour")) { tour(); return; }
        if (mode.equals("kill")) {
            test.runOnMainSync(()->a.choose(0));
            a.prefs.edit().putBoolean("consent."+Answers.provider(a.prefs),true).commit();
            type("Pause"); tap("Send message"); waitFor("One moment");
            type("Next question");
            Thread.sleep(15000);
            throw new AssertionError("Awaited process termination");
        }
        if (mode.equals("afterKill")) {
            check("Interrupted".equals(latest("state")) && "One moment".equals(latest("answer")),"process kill state");
            check("Next question".contentEquals(((EditText)waitFor("Ask a question")).getText()),"draft after kill");
            check(calls.get()==0,"unexpected retry");
            return;
        }
        if (mode.equals("resume")) {
            check("Remember my draft".contentEquals(((EditText)waitFor("Ask a question")).getText()),"draft restart");
            check("Interrupted".equals(latest("state")),"in-flight recovery");
            check("Saved fragment".equals(latest("answer")),"saved fragment");
            check(sql("SELECT id FROM turns WHERE question='Define power'")!=null &&
                sql("SELECT id FROM turns WHERE question='A second chat' AND chat<>"+a.chat)!=null,"thread count");
            check(Answers.saved(a.prefs,"Groq") && Answers.saved(a.prefs,"Gemini") && Answers.saved(a.prefs,"xAI"),"restart keys");
            tap("Conversation history"); tap("A second chat"); waitFor("Another thread.");
            return;
        }
        if (mode.equals("upgrade")) {
            check("1".equals(sql("PRAGMA user_version")),"migration");
            check(sql("SELECT id FROM turns WHERE answer LIKE 'The ridge array produced%'")!=null,"legacy conversation");
            check(sql("SELECT book FROM saved WHERE body LIKE '%watts%'")!=null,"old notebook");
            check(Answers.stored(a.getSharedPreferences("test",0),"Gemini").equals("gemini-test"),"old key");
            return;
        }
        if (mode.equals("fresh")) check("0".equals(sql("SELECT count(*) FROM books")),"empty library");
        contracts();
        String seed=UUID.randomUUID().toString();
        boolean configured=false;
        for (String name:new String[]{"xAI","Gemini","Groq","xAI"}) {
            Answers.save(a.prefs,name,name.equals("xAI")?"grok-3":name.equals("Gemini")?"gemini-2.5-flash":"llama-3.3-70b-versatile",
                configured && name.equals("xAI")?"":seed+name);
            configured=true;
            check(Answers.saved(a.prefs,name),"profile");
        }
        a.prefs.edit().remove("consent.xAI").remove("consent.Groq").remove("consent.Gemini").commit();
        test.runOnMainSync(()->a.choose(0));
        ask("Define power",true,"Complete");
        long first=a.chat;
        check(!sent.contains("passage") && !sent.contains("evidence"),"general prompt");
        ask("What is the energy unit?",false,"Complete");
        check(sent.contains("Define power") && sent.contains("transferred"),"follow-up");
        capture("direct");
        // A technical answer is typeset natively: math, code, a table and a long URL, all inside the screen.
        ask("Explain softmax",false,"Complete");
        check(latest("answer").contains("\\frac"),"technical answer kept as written");
        waitFor("softmax(z)ᵢ = (e^(zᵢ))/(∑ⱼ e^(zⱼ))");
        waitFor("Copy code");
        capture("technical-end");
        scrollThread(-Integer.MAX_VALUE/4);
        capture("technical-start");
        scrollThread(1500);
        capture("technical-mid");
        tap("New chat"); ask("A second chat",false,"Complete");
        check(!sent.contains("Define power") && first!=a.chat,"isolated");
        tap("Conversation history"); capture("history"); tap("Define power");
        check(a.chat==first,"history resume");
        if (mode.equals("fresh")) return;
        if (mode.equals("ci") || demo) {
            TextView[] progress={null};
            test.runOnMainSync(()->progress[0]=new TextView(a));
            FieldNotes.prepare(a,progress[0]);
        }
        tap("Attach documents"); tap("Ridge solar survey.pdf"); capture("attach"); tap("Apply");
        if (!demo) {
            int initial=calls.get();
            type("Qzxyyjunk9876"); tap("Send message"); tap("Send");
            waitFor("Missing evidence. Nothing sent.");
            check(calls.get()==initial,"no evidence was sent");
        }
        // Consent covers one chat, provider and document set. The rejected send above already confirmed it,
        // so the next send in this context is not asked again; a changed set (below) is.
        ask("What was produced at noon?",demo,"Complete");
        check(sent.contains("184") && !sent.contains("energy unit"),"grounding");
        String label=sql("SELECT title||' · p. '||(page+1) FROM sources ORDER BY rowid DESC LIMIT 1");
        tap(label); waitFor("@page"); capture("citation"); tap("Open in reader"); waitFor("@page");
        test.runOnMainSync(()->a.fullScreen(true));
        test.runOnMainSync(a::back);
        tap("Conversation");
        if (mode.equals("ci")) {
            File file=new File(a.getCacheDir(),"Valley solar survey.pdf");
            test.runOnMainSync(()->a.importForChat(android.net.Uri.fromFile(file)));
            waitFor("2 PDFs");
        } else { tap("Attach documents"); tap("Valley solar survey.pdf"); tap("Apply"); }
        ask("What was produced at noon?",true,"Complete");
        check(sent.contains("162") && sent.contains("184"),"multiple sources");
        check("1".equals(sql("SELECT count(*) FROM sources WHERE turn=(SELECT max(id) FROM turns)")),"only supported sources");
        check(sql("SELECT body FROM sources ORDER BY rowid DESC LIMIT 1").contains("184"),"Ridge supports 184");
        check(!"match:at".equals(sql("SELECT boxes FROM sources ORDER BY rowid DESC LIMIT 1")),"no stopword highlight");
        capture("multiple");
        ask("Compare noon watts",false,"Complete");
        check(sent.contains("162") && sent.contains("184"),"comparison context");
        check(latest("answer").contains("162") && latest("answer").contains("184"),"complete partial mock with source excerpt");
        check("2".equals(sql("SELECT count(DISTINCT book) FROM sources WHERE turn=(SELECT max(id) FROM turns)")),"comparison attribution");
        capture("completed");
        ask("Separate the measurements at noon",false,"Complete");
        check("2".equals(sql("SELECT count(DISTINCT book) FROM sources WHERE turn=(SELECT max(id) FROM turns)")),"separate claims");
        check("0".equals(sql("SELECT count(*) FROM sources WHERE title LIKE 'Valley%' AND body LIKE '%184%'")),"no cross attribution");
        capture("comparison-answer");
        if (!demo) {
            tap("Attach documents"); tap("Compare documents");
            EditText fact=(EditText)waitFor("Fact or phrase");
            test.runOnMainSync(()->fact.setText("noon"));
            tap("Find evidence");
            EditText cell=(EditText)waitFor("Your value");
            test.runOnMainSync(()->cell.setText("184 W"));
            check("184 W".equals(sql("SELECT value FROM facts WHERE fact='noon' LIMIT 1")),"comparison value");
            tap("Close");
        }
        tap("Attach documents"); tap("Detach all");
        ask("Back to general",false,"Complete");
        check(!sent.contains("noon") && !sent.contains("184") && !sent.contains("evidence"),"detached documents");
        tap("xAI · grok-3"); tap("xAI"); tap("Groq"); tap("Save");
        waitFor("Groq · llama-3.3-70b-versatile"); capture("provider");
        if (demo) return;
        tap("Save answer"); tap("Save answer");
        check("1".equals(sql("SELECT count(*) FROM memos WHERE turn=(SELECT min(id) FROM turns WHERE chat="+a.chat+")")),"deduplicate");
        tap("Notebook"); tap("Make cards"); tap("Ridge solar survey.pdf");
        check(StudyCards.blank("At noon, the ridge array produced 184 watts.").contains("____"),"cloze");
        tap("Close");
        tap("Chat");
        type("Pause"); tap("Send message"); tap("Send");
        waitFor("One moment");
        Answers.save(a.prefs,"Gemini","gemini-2.5-flash","");
        tap("Stop"); waitFor("Cancelled");
        check("One moment".equals(latest("answer")) && latest("provider").equals("Groq"),"partial cancellation");
        ask("Unauthorized",true,"Check your key and account access.");
        ask("Limit",false,"Provider limit reached. Try later.");
        check(Answers.stored(a.prefs,"Gemini").equals(seed+"Gemini"),"auth retained");
        ask("Short",false,"Truncated");
        ask("Disconnect",false,"Interrupted");
        check("Saved fragment".equals(latest("answer")),"partial recovery");
        type("Remember my draft");
        backupRoundTrip(seed);
        a.forgetConsent("Gemini");
        int sentBefore=calls.get();
        long revoked=store.create("Revocation test");
        check(store.send(revoked,"Revoked request",a.prefs,null,null,512,""),"queued");
        until(()->!store.busy(),"revocation check");
        check(sentBefore==calls.get(),"revocation enforced at transport");
        store.delete(revoked);
        store.db.execSQL("UPDATE turns SET state='Sending' WHERE id=(SELECT max(id) FROM turns)");
    }
}
